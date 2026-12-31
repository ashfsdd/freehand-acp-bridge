"""ACP v1 bridge: any ACP client (DS Bot, DSH, Zed, ...) -> native Windows FreeHand headless CLI.

The default entrypoint is an ACP agent over stdio. Two extra entrypoints let agents that do not
speak ACP reuse the same FreeHand plumbing: `bridge.py ask "<task>"` (one-shot CLI for anything
that can run shell commands) and `bridge.py mcp` (an MCP stdio server exposing freehand_run /
freehand_list_models). Nothing here depends on DS Bot.

No WSL/Linux required, no FreeHand desktop app required. Uses `freehand -p --json`
for streaming JSON events so DS Bot sees continuous activity and never hits its
10-minute local-agent idle timeout on upstream model retries.

v7.1 (provider-agnostic) + v7 (portable, publishable release):
  - stdio is UTF-8 byte-level (works even when the parent gives Python an ASCII/GBK pipe)
  - uses whatever FreeHand is already configured with (account sign-in, API-key provider,
    or any OpenAI-compatible endpoint / gateway). The model picker reads, in order:
    explicit `FREEHAND_BRIDGE_MODELS`, the active connection's saved model list, an
    optional live `GET <api_base>/models` call, FreeHand's cached `models.json`, and
    the current model from `config.json`. None of these is required: if no model is
    known the bridge omits `--model` and lets FreeHand use its own default.
  - progress notices go through `agent_thought_chunk` (not chat text)
  - session -> FreeHand session mapping is persisted so a restarted bridge can
    still resume the same FreeHand conversation on `session/load`
  - cancel-safe prompt concurrency (internal token, no rid ABA), atomic state/config writes
  - portable paths: FREEHAND_BIN / FREEHAND_BRIDGE_HOME / FREEHAND_BRIDGE_ENV_FILE
    with auto-detection, nothing user-specific hard-coded
  - legacy ACP compatibility: session/set_model and session/set_mode

Changing models needs no code change: change the model in FreeHand's own settings, or
pass it in with FREEHAND_BRIDGE_MODELS / pick one that your endpoint lists.

Security notes: FreeHand has no sandbox; the read-only mode is a prompt-level
soft guard only. Provider API keys are not forwarded to FreeHand unless
FREEHAND_BRIDGE_PASS_PROVIDER_KEYS=1 is set explicitly.
"""
import base64
import hashlib
import json
import os
import re
import shutil
import tempfile
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid

__version__ = "7.3.0"
APP_DIR = os.path.dirname(os.path.abspath(__file__))
USER_HOME = os.path.expanduser("~")
SYSTEM_FREEHAND_HOME = os.environ.get("FREEHAND_HOME") or ""
DEBUG_LOG_LIMIT = 5 * 1024 * 1024


def _pick_bridge_home():
    """Bridge 的专属数据目录。故意不直接使用系统级 FREEHAND_HOME（那是 FreeHand 桌面端主目录，
    DS Bot 启动桥接时会继承它，若沿用就会与桌面端共用 config/会话/锁）。"""
    explicit = os.environ.get("FREEHAND_BRIDGE_HOME")
    if explicit:
        return os.path.normpath(os.path.abspath(os.path.expanduser(explicit)))
    if SYSTEM_FREEHAND_HOME:
        main = os.path.abspath(os.path.expanduser(SYSTEM_FREEHAND_HOME))
        if os.path.basename(main).lower() == ".freehand":
            return os.path.join(USER_HOME, ".freehand-acp-bridge")
        return os.path.join(os.path.dirname(main), "bridge-home")
    return os.path.join(USER_HOME, ".freehand-acp-bridge")


def _pick_freehand_bin():
    explicit = os.environ.get("FREEHAND_BIN")
    if explicit and os.path.isfile(explicit):
        return explicit
    candidates = [
        os.path.join(os.path.dirname(APP_DIR), "FreeHand", ".venv", "Scripts", "freehand.exe"),
    ]
    if SYSTEM_FREEHAND_HOME:
        main = os.path.abspath(os.path.expanduser(SYSTEM_FREEHAND_HOME))
        candidates.append(os.path.join(os.path.dirname(os.path.dirname(main)), "FreeHand",
                                       ".venv", "Scripts", "freehand.exe"))
    for name in ("freehand.exe", "freehand"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
            root, ext = os.path.splitext(found)
            if ext.lower() != ".exe":
                candidates.append(root + ".exe")
    candidates.append(os.path.join(USER_HOME, "FreeHand", ".venv", "Scripts", "freehand.exe"))
    for cand in candidates:
        if cand and os.path.isfile(cand):
            return cand
    return explicit or candidates[0]


FREEHAND = _pick_freehand_bin()
FREEHAND_HOME = _pick_bridge_home()
try:
    os.makedirs(FREEHAND_HOME, exist_ok=True)
except Exception:
    pass
ENV_FILE = os.environ.get("FREEHAND_BRIDGE_ENV_FILE") or ""
DEBUG_LOG = os.path.join(FREEHAND_HOME, "bridge-debug.log")
CONFIG_FILE = os.path.join(FREEHAND_HOME, "config.json")
MODELS_FILE = os.path.join(FREEHAND_HOME, "models.json")
MODELS_SNAPSHOT_FILE = os.path.join(FREEHAND_HOME, "bridge-models.json")
AUTH_FILE = os.path.join(FREEHAND_HOME, "auth.json")
STATE_FILE = os.path.join(FREEHAND_HOME, "bridge-sessions.json")
DEFAULT_MODEL = os.environ.get("FREEHAND_BRIDGE_DEFAULT_MODEL") or ""
MODELS_CACHE_TTL = 60
GATEWAY_TIMEOUT = 3
MAX_PROMPT_CHARS = 200000
# Windows caps a whole process command line at 32767 characters, so prompts longer than this
# travel to FreeHand through a temp file on stdin (freehand -p -) instead of argv.
STDIN_PROMPT_OVER = 12000
IMAGE_MAX_COUNT = 8
IMAGE_MAX_BYTES = 16 * 1024 * 1024
MODEL_RE = re.compile(r"^(?!-)[A-Za-z0-9@][A-Za-z0-9._:/@+\-]{0,199}$")
SID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
FH_SESSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MODE_VALUES = {"read-only", "workspace-write", "danger-full-access"}
# DS Bot maps its permission presets to these ACP mode ids (see ds-bot local-agents engines.js):
#   read-only -> read-only; workspace-write -> accept-edits; danger-full-access -> bypass.
# The bridge keeps canonical names in state and shows the ACP-compatible ids to clients.
MODE_ALIASES = {
    "read-only": "read-only", "readonly": "read-only", "plan": "read-only", "ask": "read-only",
    "workspace-write": "workspace-write", "accept-edits": "workspace-write",
    "accept_edits": "workspace-write", "acceptEdits": "workspace-write",
    "danger-full-access": "danger-full-access", "bypass": "danger-full-access",
    "bypassPermissions": "danger-full-access", "bypass-permissions": "danger-full-access",
    "yolo": "danger-full-access", "full-access": "danger-full-access",
    "auto-approve": "danger-full-access", "full_access": "danger-full-access",
}
MODE_ADVERTISED = {"read-only": "read-only", "workspace-write": "accept-edits",
                   "danger-full-access": "bypass"}
READONLY_MODES = {"read-only"}
MODE_OPTIONS = [
    {"value": "read-only", "name": "只读"},
    {"value": "accept-edits", "name": "工作区内修改"},
    {"value": "bypass", "name": "完全访问"},
]
ERROR_HINTS = ("error", "failed", "http 4", "http 5", "quota", "retry", "retrying",
               "limit", "refused", "timeout", "exception", "traceback")
SECRET_RE = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]+|sk-[A-Za-z0-9_\-]{8,}|"
                       r"((?:api[_-]?key|token|secret)\s*[=:]\s*)\S+")


def _env_int(name, default):
    try:
        value = int(os.environ.get(name, default))
        return value if value > 0 else default
    except Exception:
        return default


def _env_flag(name):
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


TIMEOUT = _env_int("FREEHAND_BRIDGE_TIMEOUT", 600)
DEBUG_ENABLED = _env_flag("FREEHAND_BRIDGE_DEBUG")
PASS_PROVIDER_KEYS = _env_flag("FREEHAND_BRIDGE_PASS_PROVIDER_KEYS")


def _redact(text):
    try:
        return SECRET_RE.sub(lambda m: (m.group(1) or m.group(2) or "") + "***", str(text))
    except Exception:
        return str(text)[:300]


def dbg(line):
    if not DEBUG_ENABLED:
        return
    try:
        if os.path.isfile(DEBUG_LOG) and os.path.getsize(DEBUG_LOG) > DEBUG_LOG_LIMIT:
            os.replace(DEBUG_LOG, DEBUG_LOG + ".1")
        with open(DEBUG_LOG, "a", encoding="utf-8") as fp:
            fp.write(f"{time.time():.3f} {_redact(line)}\n")
    except Exception:
        pass


ENV_ALLOW = (
    "PATH", "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP",
    "SYSTEMROOT", "COMSPEC", "WINDIR", "SYSTEMDRIVE", "PATHEXT", "PROGRAMDATA",
    "LANG", "LC_ALL", "FREEHAND_BASH",
    "UV_CACHE_DIR", "UV_PYTHON_INSTALL_DIR",
)
PROVIDER_KEY_VARS = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY")

sessions = {}
active = {}
pending_prompts = {}
runtime_lock = threading.RLock()
out_lock = threading.Lock()
state_lock = threading.Lock()
model_lock = threading.Lock()
CLOSED = threading.Event()
models_cache = {"at": 0.0, "items": []}


def send(obj):
    line = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
    with out_lock:
        if CLOSED.is_set():
            return
        try:
            buf = getattr(sys.stdout, "buffer", None)
            if buf is not None:
                buf.write(line)
                buf.flush()
            else:
                sys.stdout.write(line.decode("utf-8"))
                sys.stdout.flush()
        except Exception:
            CLOSED.set()


def notify(sid, text, kind="agent_message_chunk"):
    if not text or CLOSED.is_set():
        return
    send({
        "jsonrpc": "2.0",
        "method": "session/update",
        "params": {
            "sessionId": sid,
            "update": {"sessionUpdate": kind, "content": {"type": "text", "text": text}},
        },
    })


def thought(sid, text):
    """进度/工具/重试提示：走思考块，不污染回复正文。"""
    notify(sid, text, kind="agent_thought_chunk")


def error_reply(rid, code, message):
    send({"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}})


# ---------- 配置、模型列表、会话持久化 ----------

def _read_json(path, fallback):
    try:
        with open(path, encoding="utf-8") as fp:
            return json.load(fp)
    except Exception:
        return fallback


def _write_json_atomic(path, data):
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fp:
            json.dump(data, fp, ensure_ascii=False, indent=2)
            fp.flush()
            try:
                os.fsync(fp.fileno())
            except Exception:
                pass
        last = None
        for _ in range(4):
            try:
                os.replace(tmp, path)
                return
            except OSError as exc:
                last = exc
                time.sleep(0.05)
        raise last or OSError("replace failed")
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass


def _settings():
    cfg = _read_json(CONFIG_FILE, {})
    return cfg if isinstance(cfg, dict) else {}


def _active_connection(cfg):
    conns = cfg.get("connections")
    active = cfg.get("active_connection")
    if isinstance(conns, dict) and isinstance(active, str):
        conn = conns.get(active)
        if isinstance(conn, dict):
            return conn
    return {}


def _active_conn_config(cfg):
    conf = _active_connection(cfg).get("config")
    return conf if isinstance(conf, dict) else {}


def _models_key_env(cfg=None):
    """Environment variable FreeHand would use for the active provider (any name, not vendor-specific)."""
    cfg = _settings() if cfg is None else cfg
    conf = _active_conn_config(cfg)
    names = []
    for gw in (cfg.get("gateway"), conf.get("gateway")):
        if isinstance(gw, dict) and isinstance(gw.get("api_key_env"), str):
            names.append(gw["api_key_env"])
    names.extend([cfg.get("api_key_env"), conf.get("api_key_env")])
    provider = str(conf.get("provider") or cfg.get("provider") or "openai-responses").lower()
    if provider == "openai-responses":
        names.append("OPENAI_API_KEY")
    elif provider == "anthropic":
        names.append("ANTHROPIC_API_KEY")
    for name in names:
        if isinstance(name, str) and re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name):
            return name
    return ""


def _models_base(cfg=None):
    """Where optional GET /models discovery goes: env override, then the endpoint FreeHand is configured to use."""
    override = (os.environ.get("FREEHAND_BRIDGE_MODELS_BASE")
                or os.environ.get("FREEHAND_BRIDGE_GATEWAY_BASE"))
    if override:
        return override.rstrip("/")
    cfg = _settings() if cfg is None else cfg
    conf = _active_conn_config(cfg)
    provider = str(conf.get("provider") or cfg.get("provider") or "openai-responses").lower()
    if provider == "anthropic":
        return ""  # Anthropic's /models uses other headers; rely on FreeHand's saved list / manual list
    for holder in (cfg, conf):
        gw = holder.get("gateway")
        if isinstance(gw, dict) and isinstance(gw.get("api_base"), str) and gw["api_base"]:
            return gw["api_base"].rstrip("/")
    for holder in (cfg, conf):
        base = holder.get("api_base")
        if isinstance(base, str) and base:
            return base.rstrip("/")
    return ""


def _models_key(cfg=None):
    override = os.environ.get("FREEHAND_BRIDGE_MODELS_KEY")
    if override:
        return override
    cfg = _settings() if cfg is None else cfg
    name = _models_key_env(cfg)
    if not name:
        return ""
    value = os.environ.get(name)
    if value:
        return value
    auth = _read_json(AUTH_FILE, {})
    keys = auth.get("api_keys") if isinstance(auth, dict) else None
    if isinstance(keys, dict) and isinstance(keys.get(name), str):
        return keys[name]
    return ""


def _label_for(value, name, free=None):
    name = name or value
    suffix = []
    if DEFAULT_MODEL and value == DEFAULT_MODEL:
        suffix.append("默认")
    if free is True:
        suffix.append("免费")
    elif free is False:
        suffix.append("按量")
    return f"{name}（{'，'.join(suffix)}）" if suffix else name


def _is_zero_price(value):
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text) == 0.0
    except ValueError:
        return None


def _free_by_pricing(info):
    pricing = info.get("pricing") if isinstance(info, dict) else None
    if not isinstance(pricing, dict):
        return None
    prompt = _is_zero_price(pricing.get("prompt", ""))
    completion = _is_zero_price(pricing.get("completion", ""))
    if prompt is True and completion is True:
        return True
    if prompt is False or completion is False:
        return False
    return None


def _has_free_hint(value, name):
    low_v, low_n = str(value).lower(), str(name).lower()
    return "free" in low_v or "免费" in low_v or "free" in low_n or "免费" in low_n


def _items_from_entries(entries):
    """Normalize model rows from any OpenAI-style /models payload, saved list or cache (no vendor filter)."""
    items = []
    seen = set()
    for entry in entries or []:
        if isinstance(entry, str):
            info = {}
            value, name = entry, entry
        elif isinstance(entry, dict):
            info = entry
            value = entry.get("id") or entry.get("value")
            name = entry.get("display_name") or entry.get("name") or value
        else:
            continue
        if not valid_model_value(value):
            continue
        value = str(value)
        name = str(name or value)
        if value in seen:
            continue
        seen.add(value)
        free = _free_by_pricing(info)
        if free is None and _has_free_hint(value, name):
            free = True
        items.append({"value": value, "name": name, "free": free})
    return items


def _persist_models_snapshot(items):
    """Cache the last successful /models response in bridge-models.json (never rewrites FreeHand's models.json)."""
    if not items:
        return
    rows = [{"id": it["value"], "display_name": it["name"], "free": it.get("free")} for it in items]
    try:
        _write_json_atomic(MODELS_SNAPSHOT_FILE, {"fetched": time.time(), "models": rows})
    except Exception as exc:
        dbg(f"SAVE_MODELS_FAIL {type(exc).__name__}: {exc}")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _manual_models():
    raw = os.environ.get("FREEHAND_BRIDGE_MODELS")
    if not raw:
        return []
    return _items_from_entries([p.strip() for p in re.split(r"[,;\n]", raw) if p.strip()])


def _saved_connection_models(cfg):
    models = _active_connection(cfg).get("models")
    if isinstance(models, list):
        return _items_from_entries([m for m in models if isinstance(m, str)])
    return []


def _fetch_models(base, key=""):
    """Optional live discovery from any OpenAI-compatible GET <base>/models; failures fall back to local lists."""
    url = base.rstrip("/") + "/models"
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("model endpoint URL must be http(s)")
    if parsed.scheme == "http" and parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("plain http model endpoint only allowed on localhost")
    headers = {"Accept": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, headers=headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    with opener.open(req, timeout=GATEWAY_TIMEOUT) as resp:
        data = json.loads(resp.read(1_000_000).decode("utf-8", "replace"))
    if not isinstance(data, dict):
        return []
    if isinstance(data.get("data"), list):
        return _items_from_entries(data["data"])
    models = data.get("models")
    if isinstance(models, list):
        return _items_from_entries(models)
    if isinstance(models, dict):
        rows = []
        for key_id, info in models.items():
            if isinstance(key_id, str):
                rows.append({"id": key_id,
                             "display_name": (info or {}).get("display_name")
                             if isinstance(info, dict) else key_id})
        return _items_from_entries(rows)
    return []


def _snapshot_models():
    data = _read_json(MODELS_SNAPSHOT_FILE, {})
    models = data.get("models") if isinstance(data, dict) else None
    if isinstance(models, list):
        return _items_from_entries(models)
    return []


def _freehand_cached_models():
    data = _read_json(MODELS_FILE, {})
    models = data.get("models") if isinstance(data, dict) else None
    rows = []
    if isinstance(models, dict):
        for key_id, info in models.items():
            if isinstance(key_id, str):
                rows.append({"id": key_id, "display_name": (info or {}).get("display_name")
                             if isinstance(info, dict) else key_id})
    return _items_from_entries(rows)


def _cached_models():
    return _snapshot_models() or _freehand_cached_models()


def _model_filter_pattern(cfg=None):
    env_pattern = os.environ.get("FREEHAND_BRIDGE_MODEL_FILTER")
    if env_pattern:
        return env_pattern
    if isinstance(cfg, dict):
        bridge_cfg = cfg.get("acp_bridge")
        if isinstance(bridge_cfg, dict):
            pattern = bridge_cfg.get("model_filter")
            if isinstance(pattern, str) and pattern:
                return pattern
    return ""


def _apply_model_filter(items, cfg=None, explicit=False):
    """Shorten a model list. FREEHAND_BRIDGE_MODEL_FILTER applies to every source; the config-file
    acp_bridge.model_filter only trims discovered/saved lists and never an explicit
    FREEHAND_BRIDGE_MODELS list (which is already a hand-picked allow-list)."""
    env_pattern = os.environ.get("FREEHAND_BRIDGE_MODEL_FILTER", "")
    pattern = env_pattern or ("" if explicit else _model_filter_pattern(cfg))
    if not pattern:
        return items
    try:
        rx = re.compile(pattern)
    except re.error as exc:
        dbg(f"MODEL_FILTER_INVALID {exc}")
        return items
    return [it for it in items if rx.search(it["value"]) or rx.search(it["name"])]


def _all_model_items(cfg=None):
    """Model list precedence: FREEHAND_BRIDGE_MODELS -> saved connection list -> GET /models -> caches."""
    with model_lock:
        now = time.time()
        if models_cache["at"] and now - models_cache["at"] < MODELS_CACHE_TTL:
            return list(models_cache["items"])
        cfg = _settings() if cfg is None else cfg
        items = _manual_models()
        explicit = bool(items)
        if not items:
            items = _saved_connection_models(cfg)
        if not items:
            base = _models_base(cfg)
            if base:
                try:
                    items = _fetch_models(base, _models_key(cfg))
                except urllib.error.HTTPError as exc:
                    dbg(f"MODELS_HTTP {exc.code}")
                except Exception as exc:
                    dbg(f"MODELS_FAIL {type(exc).__name__}: {exc}")
                if items:
                    _persist_models_snapshot(items)
            if not items:
                items = _cached_models()
        items = _apply_model_filter(items, cfg, explicit=explicit)
        models_cache["items"] = items
        models_cache["at"] = now
        return list(items)


def valid_model_value(value):
    return isinstance(value, str) and bool(MODEL_RE.match(value))


def canon_mode(value):
    """Canonical mode name for a bridge or DS Bot / ACP mode id; None when unknown."""
    return MODE_ALIASES.get(value) if isinstance(value, str) else None


def valid_mode_value(value):
    return canon_mode(value) is not None


def valid_sid(value):
    return isinstance(value, str) and bool(SID_RE.match(value))


def valid_fh_session(value):
    return isinstance(value, str) and bool(FH_SESSION_RE.match(value))


def read_current_model():
    """Model from FreeHand's config (env fallback), then the first available picker model; "" means FreeHand default."""
    cfg = _settings()
    conf = _active_conn_config(cfg)
    for candidate in (cfg.get("model"), conf.get("model"), DEFAULT_MODEL):
        if valid_model_value(candidate):
            return str(candidate)
    try:
        choices = model_choices("")
    except Exception:
        choices = []
    return choices[0][0] if choices else ""


def _read_config_strict():
    """读 config.json；给并发写留重试，仍读不到就返回 None（宁可不写也不覆盖损坏别人的配置）。"""
    for _ in range(3):
        if not os.path.isfile(CONFIG_FILE):
            return {}
        data = _read_json(CONFIG_FILE, None)
        if isinstance(data, dict):
            return data
        time.sleep(0.05)
    return None


def save_current_model(value):
    with model_lock:
        cfg = _read_config_strict()
        if cfg is None:
            dbg("SAVE_MODEL_SKIP config unreadable")
            return False
        cfg["model"] = value
        conn = _active_connection(cfg)
        if conn:
            conn_cfg = conn.get("config")
            if not isinstance(conn_cfg, dict):
                conn_cfg = {}
                conn["config"] = conn_cfg
            conn_cfg["model"] = value
        try:
            _write_json_atomic(CONFIG_FILE, cfg)
            return True
        except Exception as exc:
            dbg(f"SAVE_MODEL_FAIL {type(exc).__name__}: {exc}")
            return False


def model_choices(current):
    try:
        items = _all_model_items()
    except Exception as exc:
        dbg(f"MODEL_LIST_FAIL {type(exc).__name__}: {exc}")
        items = []
    choices = []
    seen = set()
    for item in items:
        key = item["value"]
        if key in seen:
            continue
        seen.add(key)
        choices.append((key, _label_for(key, item["name"], item.get("free"))))
    if current and current not in seen:
        free = True if _has_free_hint(current, current) else None
        choices.insert(0, (current, _label_for(current, current, free)))
    return choices


def model_option(current):
    if not current:
        return None  # no known model: omit the option instead of forcing a wrong --model value
    options = [{"value": k, "name": n} for k, n in model_choices(current)]
    return {"id": "model", "name": "模型", "type": "select", "currentValue": current, "options": options}


def mode_option(value):
    canonical = canon_mode(value) or "read-only"
    return {"id": "mode", "name": "权限模式", "type": "select",
            "currentValue": MODE_ADVERTISED[canonical], "options": MODE_OPTIONS}


def config_options(mode, model):
    options = [mode_option(mode)]
    mo = model_option(model)
    if mo is not None:
        options.append(mo)
    return options


def _touch(sid):
    sess = sessions.get(sid)
    if isinstance(sess, dict):
        sess["last_used"] = time.time()


def _load_state():
    data = _read_json(STATE_FILE, {})
    if not isinstance(data, dict):
        return
    for sid, value in data.items():
        if not valid_sid(sid) or not isinstance(value, dict):
            continue
        cwd = value.get("cwd")
        if not isinstance(cwd, str) or not cwd:
            cwd = os.getcwd()
        mode = canon_mode(value.get("mode")) or "read-only"
        model = value.get("model")
        if not valid_model_value(model):
            model = read_current_model()
        fh_session = value.get("fh_session")
        if not valid_fh_session(fh_session):
            fh_session = None
        sessions.setdefault(sid, {"cwd": cwd, "mode": mode, "model": model,
                                  "fh_session": fh_session,
                                  "last_used": float(value.get("last_used") or 0)})


def _save_state():
    with state_lock:
        out = {}
        ordered = sorted(sessions.items(),
                         key=lambda kv: (kv[1] or {}).get("last_used", 0) if isinstance(kv[1], dict) else 0)
        for sid, sess in ordered[-300:]:
            if not isinstance(sess, dict):
                continue
            out[sid] = {
                "cwd": sess.get("cwd"),
                "mode": sess.get("mode"),
                "model": sess.get("model"),
                "fh_session": sess.get("fh_session"),
                "last_used": sess.get("last_used"),
            }
        try:
            _write_json_atomic(STATE_FILE, out)
        except Exception as exc:
            dbg(f"SAVE_STATE_FAIL {type(exc).__name__}: {exc}")


def kill_tree(proc):
    if proc is None or proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        else:
            os.killpg(os.getpgid(proc.pid), 15)
    except Exception:
        pass
    try:
        proc.terminate()
        proc.wait(timeout=3)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _image_ext(data):
    """File extension for a PNG/JPEG/GIF/WEBP signature; "" when the bytes are not a supported image."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return ""


def prompt_parts(prompt):
    """Split ACP prompt content blocks into (text, images, rejected_image_count).

    DS Bot sends image blocks as {"type": "image", "mimeType": ..., "data": "<base64>"}."""
    if isinstance(prompt, str):
        return prompt.strip(), [], 0
    texts, images, rejected = [], [], 0
    for item in prompt or []:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind == "text" and isinstance(item.get("text"), str):
            texts.append(item["text"])
        elif kind == "image":
            data = item.get("data")
            raw = b""
            if isinstance(data, str) and len(data) <= IMAGE_MAX_BYTES * 2:
                try:
                    raw = base64.b64decode(data, validate=True)
                except Exception:
                    raw = b""
            if raw and len(raw) <= IMAGE_MAX_BYTES and _image_ext(raw):
                images.append(raw)
            else:
                rejected += 1
        elif isinstance(item.get("content"), dict) and item["content"].get("type") == "text":
            texts.append(item["content"].get("text", ""))
    return "\n".join(texts).strip(), images, rejected


def text_of_prompt(prompt):
    return prompt_parts(prompt)[0]


def _save_prompt_images(images):
    """Write attached images to a shared temp folder FreeHand is allowed to read, content-addressed."""
    folder = os.path.join(tempfile.gettempdir(), "freehand-acp-bridge", "images")
    os.makedirs(folder, exist_ok=True)
    paths = []
    for raw in images:
        name = hashlib.sha256(raw).hexdigest()[:24] + _image_ext(raw)
        path = os.path.join(folder, name)
        if not os.path.isfile(path):
            tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
            try:
                with open(tmp, "wb") as fp:
                    fp.write(raw)
                os.replace(tmp, path)
            finally:
                if os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except Exception:
                        pass
        paths.append(path)
    return paths


def _save_prompt_text(prompt):
    """Write a long prompt to a temp UTF-8 file so FreeHand can read it from stdin (-p -)."""
    folder = os.path.join(tempfile.gettempdir(), "freehand-acp-bridge", "prompts")
    os.makedirs(folder, exist_ok=True)
    digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:24]
    path = os.path.join(folder, f"{digest}-{os.getpid()}.txt")
    with open(path, "w", encoding="utf-8", newline="\n") as fp:
        fp.write(prompt)
    return path


def _drop_prompt_text(path):
    if not path:
        return
    try:
        os.remove(path)
    except OSError:
        pass


def _image_prompt_note(paths):
    """Headless FreeHand has no image flag; its system prompt already teaches the model to view an image by
    adding it to transcript.json. Tell the model where the attached files are so it can do that first.
    Kept on one line so Windows .cmd shims and other argv carriers keep the whole note intact."""
    return (f"[用户在本条消息里附带了 {len(paths)} 张图片，已保存在本机："
            + "；".join(paths)
            + "。请先按你系统提示里的方法把这些图片加入你的上下文并查看（编辑本次会话的 "
              "transcript.json 属于查看附图的必要步骤，不算修改用户文件），再回答下面的用户消息。]")


def _configured_key_envs(cfg):
    """Environment variables the active FreeHand config may use for credentials (deduplicated, in order)."""
    conf = _active_conn_config(cfg)
    explicit = []
    for holder in (cfg, conf):
        gw = holder.get("gateway")
        if isinstance(gw, dict) and isinstance(gw.get("api_key_env"), str):
            explicit.append(gw["api_key_env"])
        if isinstance(holder.get("api_key_env"), str):
            explicit.append(holder["api_key_env"])
    if not explicit:
        provider = str(conf.get("provider") or cfg.get("provider") or "openai-responses").lower()
        if provider == "openai-responses":
            explicit.append("OPENAI_API_KEY")
        elif provider == "anthropic":
            explicit.append("ANTHROPIC_API_KEY")
    names, seen = [], set()
    for name in explicit:
        if isinstance(name, str) and re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name) and name not in seen:
            seen.add(name)
            names.append(name)
    return names


def _read_env_file(path):
    values = {}
    try:
        with open(path, encoding="utf-8", errors="ignore") as fp:
            for line in fp:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                name, value = line.split("=", 1)
                name = name.strip()
                if name.startswith("export "):
                    name = name[7:].strip()
                values[name] = value.strip().strip('"').strip("'")
    except Exception:
        pass
    return values


def _bash_candidates():
    cands = []
    if os.environ.get("FREEHAND_BASH"):
        cands.append(os.environ["FREEHAND_BASH"])
    for name in ("bash.exe", "bash"):
        found = shutil.which(name)
        if found:
            cands.append(found)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        cands.append(os.path.join(local, "Programs", "Git", "bin", "bash.exe"))
        wb = os.path.join(local, "Programs", "WorkBuddy", "versions")
        if os.path.isdir(wb):
            for v in sorted(os.listdir(wb), reverse=True)[:3]:
                cands.append(os.path.join(wb, v, "resources", "vendor", "PortableGit", "bin", "bash.exe"))
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if base:
            cands.append(os.path.join(base, "Git", "bin", "bash.exe"))
    wbb = os.path.join(USER_HOME, ".workbuddy", "binaries", "PortableGit", "versions")
    if os.path.isdir(wbb):
        for v in sorted(os.listdir(wbb), reverse=True)[:3]:
            cands.append(os.path.join(wbb, v, "bin", "bash.exe"))
            cands.append(os.path.join(wbb, v, "usr", "bin", "bash.exe"))
    return cands


def _resolve_bash():
    """A bash.exe that actually exists. FREEHAND_BASH may be stale after a WorkBuddy / Git upgrade;
    FreeHand refuses to start when FREEHAND_BASH points at a missing file."""
    for path in _bash_candidates():
        if path and os.path.isfile(path):
            return path
    return ""


def clean_env():
    env = {k: os.environ[k] for k in ENV_ALLOW if k in os.environ}
    bash = _resolve_bash()
    if bash:
        env["FREEHAND_BASH"] = bash
    else:
        env.pop("FREEHAND_BASH", None)
    env["FREEHAND_HOME"] = FREEHAND_HOME
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("ELECTRON_RUN_AS_NODE", None)
    env.pop("NODE_OPTIONS", None)
    file_values = _read_env_file(ENV_FILE) if ENV_FILE and os.path.isfile(ENV_FILE) else {}
    # Only credentials referenced by the active FreeHand config are forwarded, whatever their names are.
    for name in _configured_key_envs(_settings()):
        if name in os.environ:
            env[name] = os.environ[name]
        elif name in file_values:
            env[name] = file_values[name]
    if PASS_PROVIDER_KEYS:
        for key in PROVIDER_KEY_VARS:
            if key in os.environ:
                env[key] = os.environ[key]
    return env


def _is_cancelled(sid, token):
    entry = pending_prompts.get(sid)
    return CLOSED.is_set() or not entry or entry.get("token") != token


def _run_freehand_turn(sid, sess, token, prompt, model):
    """Spawn one FreeHand turn, stream events, return stopReason string."""
    cwd = sess.get("cwd") if isinstance(sess.get("cwd"), str) else os.getcwd()
    if not os.path.isdir(cwd):
        cwd = os.path.expanduser("~")
    try:
        cmd, stdin_fh, prompt_path = _freehand_argv(prompt, model, sess.get("fh_session"))
    except OSError as exc:
        dbg(f"PROMPT_FILE_FAIL {type(exc).__name__}: {exc}")
        notify(sid, "[消息较长且临时文件写入失败，未发送；请稍后再试或拆分消息]\n")
        return "end_turn"
    popen_kwargs = {}
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True  # 让 killpg 只杀 FreeHand 进程组，不误伤桥接自己
    try:
        proc = subprocess.Popen(
            cmd, cwd=cwd,
            # 不能继承 ACP 的 stdin 管道，否则 FreeHand 会等待输入直到超时；长提示词走临时文件 stdin
            stdin=stdin_fh if stdin_fh is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            env=clean_env(), **popen_kwargs,
        )
    except Exception as exc:
        _drop_prompt_text(prompt_path)
        notify(sid, f"[FreeHand 启动失败] {type(exc).__name__}: {str(exc)[:200]}\n")
        return "end_turn"
    finally:
        if stdin_fh is not None:
            try:
                stdin_fh.close()
            except OSError:
                pass
    with runtime_lock:
        if _is_cancelled(sid, token):
            kill_tree(proc)
            _drop_prompt_text(prompt_path)
            return "cancelled"
        active[sid] = proc
    dbg(f"START pid={proc.pid} home={FREEHAND_HOME} model={model or '-'} cwd={cwd} "
        f"resume={sess.get('fh_session') or '-'} prompt_len={len(prompt)}")
    timed_out = [False]
    got_text = [False]
    last_activity = [time.time()]
    stderr_seen = [0]

    def watchdog():
        while proc.poll() is None:
            if time.time() - last_activity[0] > TIMEOUT:
                timed_out[0] = True
                notify(sid, f"[FreeHand 超时 {TIMEOUT}s，已终止本次请求]\n")
                kill_tree(proc)
                return
            time.sleep(2)

    def drain_stderr():
        try:
            for line in proc.stderr:
                try:
                    dbg("STDERR " + line.rstrip()[:300])
                    low = line.lower()
                    if any(h in low for h in ERROR_HINTS) and stderr_seen[0] < 8:
                        stderr_seen[0] += 1
                        thought(sid, "[FreeHand] " + _redact(line.strip())[:300] + "\n")
                except Exception:
                    pass
        except Exception:
            pass

    threading.Thread(target=watchdog, daemon=True).start()
    threading.Thread(target=drain_stderr, daemon=True).start()
    thought(sid, "[FreeHand 处理中…]\n")
    try:
        for line in proc.stdout:
            if _is_cancelled(sid, token):
                kill_tree(proc)
                break
            line = line.strip()
            if not line:
                continue
            last_activity[0] = time.time()
            dbg("STDOUT " + line[:300])
            try:
                ev = json.loads(line)
            except Exception:
                notify(sid, line + "\n")
                continue
            if not isinstance(ev, dict):
                continue
            kind = ev.get("type")
            if kind == "session":
                new_id = ev.get("id")
                if valid_fh_session(new_id) and sess.get("fh_session") != new_id:
                    sess["fh_session"] = new_id
                    _save_state()
            elif kind == "text":
                delta = ev.get("delta")
                if isinstance(delta, str) and delta:
                    got_text[0] = True
                    notify(sid, delta)
            elif kind == "reasoning":
                pass  # 不把思考过程刷给聊天窗口
            elif kind == "model_call":
                thought(sid, "[调用模型…]\n")
            elif kind in ("retry", "transport_fallback"):
                thought(sid, f"[{kind}：上游重试，请稍候]\n")
            elif kind == "tool_start":
                tool_name = str(ev.get("name") or "")[:40]
                thought(sid, f"[执行工具 {tool_name}]\n")
            elif kind == "result":
                status = str(ev.get("status") or "")
                error_code = str(ev.get("error_code") or "")
                summary = ev.get("summary")
                summary = summary if isinstance(summary, str) else ""
                if status not in ("replied", "done") and summary:
                    notify(sid, f"[FreeHand 未完成：{status}] {summary[:500]}\n")
                    session_lost = error_code in ("session_not_found", "session_not_unique") or \
                        "no single session matches" in summary.lower() or "no earlier session" in summary.lower()
                    if sess.get("fh_session") and session_lost:
                        sess.pop("fh_session", None)
                        _save_state()
                        notify(sid, "[旧 FreeHand 会话已失效，下一条消息会自动开启新会话]\n")
                elif not got_text[0] and summary:
                    notify(sid, summary[:4000] + "\n")
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            kill_tree(proc)
    except Exception as exc:
        dbg(f"TURN_ERR sid={sid} err={type(exc).__name__}: {exc}")
        kill_tree(proc)
    finally:
        with runtime_lock:
            if active.get(sid) is proc:
                active.pop(sid, None)
        _drop_prompt_text(prompt_path)
    if proc.returncode not in (0, None) and not got_text[0] and not timed_out[0] and not _is_cancelled(sid, token):
        notify(sid, f"[FreeHand 退出码 {proc.returncode}，未生成回复；请检查模型额度或网关状态]\n")
    return "end_turn"


def _session_for_prompt(sid, params):
    sess = sessions.get(sid)
    if not isinstance(sess, dict):
        cwd = params.get("cwd")
        if not isinstance(cwd, str) or not os.path.isabs(cwd) or not os.path.isdir(cwd):
            cwd = os.getcwd()
        sess = {"cwd": cwd, "mode": "read-only", "model": read_current_model()}
        sessions[sid] = sess
    sess.setdefault("model", read_current_model())
    return sess


def handle(msg, token=None):
    method = msg.get("method")
    params = msg.get("params") or {}
    if not isinstance(params, dict):
        params = {}

    if method == "initialize":
        return {
            "protocolVersion": 1,
            "agentInfo": {"name": "freehand-acp-bridge", "version": __version__},
            "agentCapabilities": {
                "loadSession": True,
                "mcpCapabilities": {"http": False},
                "sessionCapabilities": {"load": {}, "close": {}},
                "promptCapabilities": {"image": True},
            },
            "authMethods": [],
        }

    if method == "authenticate":
        return {}

    if method == "session/new":
        sid = "fh-" + uuid.uuid4().hex[:12]
        cwd = params.get("cwd")
        if not isinstance(cwd, str) or not os.path.isabs(cwd) or not os.path.isdir(cwd):
            cwd = os.getcwd()
        model = read_current_model()
        sessions[sid] = {"cwd": cwd, "mode": "read-only", "model": model, "last_used": time.time()}
        _save_state()
        return {"sessionId": sid, "configOptions": config_options("read-only", model)}

    if method == "session/load":
        sid = params.get("sessionId") or ("fh-" + uuid.uuid4().hex[:12])
        cwd = params.get("cwd")
        sess = sessions.get(sid)
        if not isinstance(sess, dict):
            sess = {"cwd": cwd if isinstance(cwd, str) and os.path.isabs(cwd) and os.path.isdir(cwd)
                    else os.getcwd(),
                    "mode": "read-only", "model": read_current_model()}
            sessions[sid] = sess
        sess.setdefault("model", read_current_model())
        if "last_used" not in sess:
            sess["last_used"] = time.time()
        _touch(sid)
        _save_state()
        return {"sessionId": sid, "configOptions": config_options(sess["mode"], sess["model"])}

    if method == "session/set_config_option":
        sid = params.get("sessionId")
        sess = sessions.setdefault(sid, {"cwd": os.getcwd(), "mode": "read-only",
                                         "model": read_current_model(), "last_used": time.time()})
        if not isinstance(sess, dict):
            sess = {"cwd": os.getcwd(), "mode": "read-only", "model": read_current_model()}
            sessions[sid] = sess
        sess.setdefault("model", read_current_model())
        config_id = params.get("configId")
        value = params.get("value")
        if config_id == "model":
            value = str(value or "").strip()
            if valid_model_value(value):
                sess["model"] = value
                save_current_model(value)
                _save_state()
                dbg(f"SET_MODEL sid={sid} model={value}")
            else:
                dbg(f"SET_MODEL_INVALID sid={sid}")
        elif config_id in ("mode", None):
            sess["mode"] = canon_mode(str(value or "")) or "read-only"
            _save_state()
        _touch(sid)
        return {"configOptions": config_options(sess["mode"], sess["model"])}

    if method == "session/prompt":
        sid = params.get("sessionId")
        sess = _session_for_prompt(sid, params)
        _touch(sid)
        if _is_cancelled(sid, token):
            return {"stopReason": "cancelled"}
        # 取消残留的旧进程先收尾，避免同一 FreeHand 会话并发写
        old = active.get(sid)
        if old is not None and old.poll() is None:
            for _ in range(30):
                if old.poll() is not None or active.get(sid) is not old or _is_cancelled(sid, token):
                    break
                time.sleep(0.1)
            if active.get(sid) is old:
                kill_tree(old)
                with runtime_lock:
                    if active.get(sid) is old:
                        active.pop(sid, None)
        if _is_cancelled(sid, token):
            return {"stopReason": "cancelled"}
        prompt, images, rejected = prompt_parts(params.get("prompt"))
        if rejected:
            notify(sid, f"[有 {rejected} 张图片格式不支持或超过 {IMAGE_MAX_BYTES // (1024 * 1024)}MB，未发送]\n")
        if len(images) > IMAGE_MAX_COUNT:
            notify(sid, f"[一条消息最多附带 {IMAGE_MAX_COUNT} 张图片，多余的未发送]\n")
            images = images[:IMAGE_MAX_COUNT]
        if not prompt and not images:
            return {"stopReason": "end_turn"}
        if "\x00" in prompt:
            notify(sid, "[消息包含非法空字符（NUL），未发送]\n")
            return {"stopReason": "end_turn"}
        if len(prompt) > MAX_PROMPT_CHARS:
            notify(sid, f"[消息太长（超过 {MAX_PROMPT_CHARS} 字符），未发送；请精简后再试]\n")
            return {"stopReason": "end_turn"}
        if sess.get("mode", "").lower() in READONLY_MODES:
            prompt = (
                "[权限模式：只读。FreeHand 无沙箱，请勿写入、修改、删除用户文件或运行有副作用的命令；"
                "只做阅读、分析和回答。唯一例外：为了查看用户附图，允许按系统提示把图片加入本次会话自己的 "
                "transcript.json（只许改这一个内部文件，用完即止）。]\n" + prompt
            )
        if images:
            try:
                paths = _save_prompt_images(images)
            except Exception as exc:
                dbg(f"IMAGE_SAVE_FAIL {type(exc).__name__}: {exc}")
                notify(sid, "[图片保存失败，未发送；请重试或改用文字描述]\n")
                return {"stopReason": "end_turn"}
            dbg(f"IMAGES sid={sid} count={len(paths)}")
            note = _image_prompt_note(paths)
            prompt = note + ("\n" + prompt if prompt else "")
        model = sess.get("model")
        if not valid_model_value(model):
            model = read_current_model()
        return {"stopReason": _run_freehand_turn(sid, sess, token, prompt, model)}

    if method == "session/cancel":
        sid = params.get("sessionId")
        entry = _cancel_locked(sid)
        if entry is not None:
            threading.Thread(target=kill_tree, args=(entry[0],), daemon=True).start()
            send({"jsonrpc": "2.0", "id": entry[1]["rid"], "result": {"stopReason": "cancelled"}})
        return {}

    if method == "session/close":
        sid = params.get("sessionId")
        entry = _cancel_locked(sid)
        if entry is not None:
            threading.Thread(target=kill_tree, args=(entry[0],), daemon=True).start()
            send({"jsonrpc": "2.0", "id": entry[1]["rid"], "result": {"stopReason": "cancelled"}})
        sessions.pop(sid, None)
        _save_state()
        return {}

    # 兼容旧 ACP 客户端（只通过 session/set_model、session/set_mode 切模型/模式）
    if method == "session/set_model":
        sid = params.get("sessionId")
        value = str(params.get("modelId") or "").strip()
        if valid_sid(sid) and valid_model_value(value):
            sess = sessions.setdefault(sid, {"cwd": os.getcwd(), "mode": "read-only",
                                             "model": read_current_model()})
            sess["model"] = value
            save_current_model(value)
            _touch(sid)
            _save_state()
            dbg(f"SET_MODEL_LEGACY sid={sid} model={value}")
        return {}

    if method == "session/set_mode":
        sid = params.get("sessionId")
        value = str(params.get("modeId") or "")
        if valid_sid(sid):
            sess = sessions.setdefault(sid, {"cwd": os.getcwd(), "mode": "read-only",
                                             "model": read_current_model()})
            sess["mode"] = canon_mode(value) or "read-only"
            _touch(sid)
            _save_state()
        return {}

    return None


def _cancel_locked(sid):
    with runtime_lock:
        proc = active.pop(sid, None)
        entry = pending_prompts.pop(sid, None)
    return (proc, entry) if entry is not None else None


def cancel_session(sid):
    """DS Bot 的 session/cancel 是无 id 通知；必须在 3s 内回原 prompt 的 JSON-RPC，否则被判 wedged。"""
    entry = _cancel_locked(sid)
    if entry is None:
        return
    threading.Thread(target=kill_tree, args=(entry[0],), daemon=True).start()
    send({"jsonrpc": "2.0", "id": entry[1]["rid"], "result": {"stopReason": "cancelled"}})


def dispatch(msg, token=None):
    rid = msg["id"]
    method = msg.get("method")
    params = msg.get("params") or {}
    if not isinstance(params, dict):
        params = {}
    sid = params.get("sessionId")
    is_prompt = method == "session/prompt" and valid_sid(sid)
    if isinstance(sid, str) and sid and not valid_sid(sid):
        error_reply(rid, -32602, "invalid sessionId")
        return
    try:
        result = handle(msg, token)
        if is_prompt:
            with runtime_lock:
                entry = pending_prompts.get(sid)
                if not entry or entry.get("token") != token:
                    return  # cancel/close 已经提前回过这条 prompt
                pending_prompts.pop(sid, None)
        if result is None:
            error_reply(rid, -32601, "method not found")
        else:
            send({"jsonrpc": "2.0", "id": rid, "result": result})
    except Exception as exc:
        dbg(f"DISPATCH_ERR method={method} err={type(exc).__name__}: {exc}\n{traceback.format_exc(limit=4)}")
        if is_prompt:
            with runtime_lock:
                entry = pending_prompts.get(sid)
                if entry and entry.get("token") == token:
                    pending_prompts.pop(sid, None)
        try:
            error_reply(rid, -32603, "internal error")
        except Exception:
            pass


def _freehand_argv(prompt, model=None, fh_session=None):
    """Command for one headless FreeHand turn. Returns (argv, stdin_file, prompt_path).

    The caller closes stdin_file and removes prompt_path after the turn."""
    prompt_path = None
    stdin_fh = None
    if len(prompt) > STDIN_PROMPT_OVER:
        prompt_path = _save_prompt_text(prompt)
        try:
            stdin_fh = open(prompt_path, "rb")
        except OSError:
            _drop_prompt_text(prompt_path)
            raise
        cmd = [FREEHAND, "--json", "-p", "-"]
    elif prompt.startswith("-"):
        cmd = [FREEHAND, "--json", f"--print={prompt}"]
    else:
        cmd = [FREEHAND, "--json", "-p", prompt]
    if valid_model_value(model):
        cmd += ["--model", model]
    if valid_fh_session(fh_session):
        cmd += ["--resume", fh_session]
    return cmd, stdin_fh, prompt_path


def run_freehand_task(task, cwd=None, model=None, session_id=None, timeout=None, progress=None):
    """Run one FreeHand task headlessly without ACP (used by `ask` and the MCP server).

    Returns {"ok", "text", "session", "model", "status", "error", "elapsed"}."""
    started = time.time()

    def _result(ok=False, text="", session=None, chosen="", status="error", error=""):
        return {"ok": ok, "text": text, "session": session, "model": chosen, "status": status,
                "error": error, "elapsed": round(time.time() - started, 2)}

    if not isinstance(task, str) or not task.strip():
        return _result(error="empty task")
    work = os.path.abspath(os.path.expanduser(cwd)) if isinstance(cwd, str) and cwd.strip() else os.getcwd()
    if not os.path.isdir(work):
        return _result(error=f"working directory not found: {work}")
    chosen = model if valid_model_value(model) else read_current_model()
    try:
        cmd, stdin_fh, prompt_path = _freehand_argv(task, chosen, session_id)
    except OSError as exc:
        return _result(chosen=chosen, error=f"cannot prepare prompt: {exc}")

    limit = timeout if isinstance(timeout, (int, float)) and timeout > 0 else TIMEOUT
    text_parts, stderr_tail = [], []
    session_out = session_id if valid_fh_session(session_id) else None
    status, summary, timed_out = "", "", [False]
    proc = None
    try:
        popen_kwargs = {"start_new_session": True} if os.name != "nt" else {}
        proc = subprocess.Popen(
            cmd, cwd=work,
            stdin=stdin_fh if stdin_fh is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            env=clean_env(), **popen_kwargs)
        if stdin_fh is not None:
            try:
                stdin_fh.close()
            except OSError:
                pass
            stdin_fh = None

        def drain():
            try:
                for line in proc.stderr:
                    stderr_tail.append(line.rstrip())
                    if len(stderr_tail) > 20:
                        stderr_tail.pop(0)
            except Exception:
                pass

        def watchdog():
            deadline = time.time() + limit
            while time.time() < deadline:
                if proc.poll() is not None:
                    return
                time.sleep(0.5)
            if proc.poll() is None:
                timed_out[0] = True
                kill_tree(proc)

        threading.Thread(target=drain, daemon=True).start()
        threading.Thread(target=watchdog, daemon=True).start()
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except Exception:
                continue
            if not isinstance(ev, dict):
                continue
            kind = ev.get("type")
            if kind == "session" and valid_fh_session(ev.get("id")):
                session_out = ev["id"]
            elif kind == "text":
                delta = ev.get("delta")
                if isinstance(delta, str) and delta:
                    text_parts.append(delta)
                    if callable(progress):
                        try:
                            progress(delta)
                        except Exception:
                            pass
            elif kind == "result":
                status = str(ev.get("status") or "")
                if isinstance(ev.get("summary"), str):
                    summary = ev["summary"]
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            kill_tree(proc)
    except OSError as exc:
        if stdin_fh is not None:
            try:
                stdin_fh.close()
            except OSError:
                pass
        _drop_prompt_text(prompt_path)
        return _result(chosen=chosen, error=f"cannot start FreeHand: {exc}")
    finally:
        if stdin_fh is not None:
            try:
                stdin_fh.close()
            except OSError:
                pass
        _drop_prompt_text(prompt_path)

    reply = "".join(text_parts).strip()
    if timed_out[0]:
        return _result(chosen=chosen, status=status or "timeout", session=session_out,
                       error=f"FreeHand timed out after {int(limit)}s")
    if not reply and summary:
        if status and status not in ("done", "replied", "success", "ok"):
            return _result(chosen=chosen, status=status, session=session_out,
                           error=f"FreeHand status {status}: {summary[:300]}")
        reply = summary[:4000]
    if not reply:
        code = proc.returncode if proc is not None else None
        tail = stderr_tail[-1][:300] if stderr_tail else ""
        return _result(chosen=chosen, status=status or "error", session=session_out,
                       error=f"FreeHand returned no reply (exit {code}) {tail}".strip())
    return _result(ok=True, text=reply, session=session_out, chosen=chosen, status=status or "done")


MCP_PROTOCOL_FALLBACK = "2024-11-05"


def _mcp_tools():
    return [
        {
            "name": "freehand_run",
            "description": "Run a task with the locally installed FreeHand CLI (headless) and return its reply. "
                           "Pass the returned session_id back as session_id to continue the same conversation.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "task": {"type": "string", "description": "The task or message for FreeHand."},
                    "cwd": {"type": "string", "description": "Working directory (absolute path). Defaults to the server's current directory."},
                    "model": {"type": "string", "description": "FreeHand model id; defaults to the bridge's saved model."},
                    "session_id": {"type": "string", "description": "Session id from an earlier freehand_run result, to continue that conversation."},
                },
                "required": ["task"],
            },
        },
        {
            "name": "freehand_list_models",
            "description": "List the model ids FreeHand can use right now (the same list as the bridge's model picker).",
            "inputSchema": {"type": "object", "properties": {}},
        },
    ]


def mcp_main():
    """MCP server over stdio (newline-delimited JSON-RPC): freehand_run + freehand_list_models."""
    def write(obj):
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        sys.stdout.flush()

    def reply(rid, result):
        write({"jsonrpc": "2.0", "id": rid, "result": result})

    def error(rid, code, message):
        write({"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}})

    try:
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            error(None, -32700, "parse error")
            continue
        if not isinstance(msg, dict):
            error(None, -32600, "invalid request")
            continue
        if "id" not in msg:
            continue  # notifications such as notifications/initialized need no reply
        rid = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        if method == "initialize":
            reply(rid, {
                "protocolVersion": params.get("protocolVersion") or MCP_PROTOCOL_FALLBACK,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "freehand-acp-bridge", "version": __version__},
            })
        elif method == "ping":
            reply(rid, {})
        elif method == "tools/list":
            reply(rid, {"tools": _mcp_tools()})
        elif method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            if name == "freehand_run":
                res = run_freehand_task(args.get("task", ""), cwd=args.get("cwd"), model=args.get("model"),
                                        session_id=args.get("session_id"))
                reply(rid, {
                    "content": [{"type": "text", "text": res["text"] if res["ok"] else ("FreeHand error: " + res["error"])}],
                    "isError": not res["ok"],
                    "structuredContent": {"ok": res["ok"], "session_id": res["session"], "model": res["model"],
                                          "status": res["status"], "elapsed": res["elapsed"]},
                })
            elif name == "freehand_list_models":
                try:
                    items = _all_model_items()
                except Exception as exc:
                    reply(rid, {"content": [{"type": "text", "text": f"error: {exc}"}], "isError": True})
                else:
                    if not items:
                        cur = read_current_model()
                        items = [{"value": cur, "name": cur}] if cur else []
                    reply(rid, {"content": [{"type": "text", "text": "\n".join(f"{i['value']} - {i['name']}" for i in items)}],
                                "isError": False})
            else:
                error(rid, -32602, f"unknown tool: {name}")
        else:
            error(rid, -32601, f"method not found: {method}")
    return 0


_USAGE = """freehand-acp-bridge - use the local FreeHand CLI from any agent

Modes:
  (no arguments)        ACP agent over stdio: point any ACP client at `python bridge.py`
  mcp                   MCP server over stdio: tools `freehand_run` and `freehand_list_models`
  ask "<task>"          one-shot CLI: prints FreeHand's reply
                        options: --cwd DIR  --model M  --session ID  --timeout SEC  --json
  ask --list-models     print the models FreeHand can use

Environment: FREEHAND_BIN, FREEHAND_BRIDGE_HOME, FREEHAND_BRIDGE_MODELS, FREEHAND_BRIDGE_MODEL_FILTER, FREEHAND_BRIDGE_TIMEOUT
"""


def cli_ask(argv):
    import argparse
    parser = argparse.ArgumentParser(prog="bridge.py ask",
                                     description="Run one FreeHand task headlessly and print the reply.")
    parser.add_argument("task", nargs="?", help="task text, or - to read it from stdin")
    parser.add_argument("--cwd", help="working directory (default: current directory)")
    parser.add_argument("--model", help="FreeHand model id (default: bridge's saved model)")
    parser.add_argument("--session", help="FreeHand session id from an earlier run, to continue it")
    parser.add_argument("--timeout", type=float, help="seconds before the task is stopped (default: FREEHAND_BRIDGE_TIMEOUT or 900)")
    parser.add_argument("--json", action="store_true", help="print the full JSON result")
    parser.add_argument("--list-models", action="store_true", help="print available model ids and exit")
    args = parser.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    if args.list_models:
        items = _all_model_items()
        if not items:
            cur = read_current_model()
            items = [{"value": cur, "name": cur}] if cur else []
        for item in items:
            print(f"{item['value']} - {item['name']}")
        return 0
    task = args.task
    if task == "-":
        try:
            sys.stdin.reconfigure(encoding="utf-8-sig", errors="replace")
        except Exception:
            pass
        task = sys.stdin.read()
    if not task:
        parser.print_usage(sys.stderr)
        return 2
    res = run_freehand_task(task, cwd=args.cwd, model=args.model, session_id=args.session, timeout=args.timeout)
    if args.json:
        print(json.dumps(res, ensure_ascii=False))
    elif res["ok"]:
        print(res["text"])
    else:
        print("FreeHand error: " + res["error"], file=sys.stderr)
    return 0 if res["ok"] else 1


def main():
    try:
        sys.stdin.reconfigure(encoding="utf-8-sig", errors="replace", newline="\n")
    except Exception:
        pass
    _load_state()
    try:
        for line in sys.stdin:
            if CLOSED.is_set():
                break
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception as exc:
                dbg(f"BAD_JSON {type(exc).__name__}: {line[:200]}")
                send({"jsonrpc": "2.0", "id": None,
                      "error": {"code": -32700, "message": "parse error"}})
                continue
            if not isinstance(msg, dict):
                send({"jsonrpc": "2.0", "id": None,
                      "error": {"code": -32600, "message": "invalid request"}})
                continue
            method = msg.get("method")
            if not isinstance(method, str) or not method:
                continue
            params = msg.get("params") or {}
            sid = params.get("sessionId") if isinstance(params, dict) else None
            if "id" not in msg:
                if method == "session/cancel" and valid_sid(sid):
                    cancel_session(sid)
                continue
            rid = msg.get("id")
            if isinstance(rid, bool) or not isinstance(rid, (str, int)):
                send({"jsonrpc": "2.0", "id": None,
                      "error": {"code": -32600, "message": "invalid request id"}})
                continue
            if isinstance(sid, str) and sid and not valid_sid(sid):
                error_reply(rid, -32602, "invalid sessionId")
                continue
            if method == "session/prompt" and valid_sid(sid):
                token = uuid.uuid4().hex
                with runtime_lock:
                    if pending_prompts.get(sid) is not None:
                        error_reply(rid, -32000, "session busy: a prompt is already running")
                        continue
                    pending_prompts[sid] = {"rid": rid, "token": token}
                threading.Thread(target=dispatch, args=(msg, token), daemon=True).start()
                continue
            threading.Thread(target=dispatch, args=(msg,), daemon=True).start()
    finally:
        CLOSED.set()
        with runtime_lock:
            procs = list(active.values())
            active.clear()
            pending_prompts.clear()
        for proc in procs:
            kill_tree(proc)


if __name__ == "__main__":
    _cli_args = sys.argv[1:]
    if _cli_args[:1] == ["mcp"]:
        sys.exit(mcp_main())
    elif _cli_args[:1] == ["ask"]:
        sys.exit(cli_ask(_cli_args[1:]))
    elif _cli_args[:1] in (["-h"], ["--help"]):
        print(_USAGE)
    elif _cli_args[:1] == ["--version"]:
        print("freehand-acp-bridge " + __version__)
    else:
        main()
