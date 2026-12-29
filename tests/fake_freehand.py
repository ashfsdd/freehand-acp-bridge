"""Fake FreeHand CLI used by the offline bridge tests when FreeHand is not installed.

It emulates the small part of `freehand --json -p <prompt> [--model M] [--resume ID]` that
bridge.py relies on:
  * reads the active config in FREEHAND_HOME (the bridge's isolated home),
  * optionally sends one Chat Completions request to the configured api_base so the mock
    gateway used by the tests still sees the selected model,
  * prints the JSON event lines the bridge parses (`session`, `model_call`, `text`, `result`).

Real FreeHand is still preferred whenever it is installed; this file only keeps the bridge
tests runnable on machines (and CI runners) that do not have it.
"""
import json
import os
import re
import sys
import urllib.request
import uuid


def emit(event):
    sys.stdout.write(json.dumps(event, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def read_config():
    home = os.environ.get("FREEHAND_HOME") or os.path.expanduser("~/.freehand")
    try:
        with open(os.path.join(home, "config.json"), encoding="utf-8") as fp:
            cfg = json.load(fp)
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


def active_conn_config(cfg):
    conns = cfg.get("connections")
    active = cfg.get("active_connection")
    if isinstance(conns, dict) and isinstance(active, str) and isinstance(conns.get(active), dict):
        conf = conns[active].get("config")
        if isinstance(conf, dict):
            return conf
    return {}


def api_base_of(cfg):
    conf = active_conn_config(cfg)
    for holder in (cfg, conf):
        gw = holder.get("gateway")
        if isinstance(gw, dict) and isinstance(gw.get("api_base"), str) and gw["api_base"]:
            return gw["api_base"]
    for holder in (conf, cfg):
        if isinstance(holder.get("api_base"), str) and holder["api_base"]:
            return holder["api_base"]
    return ""


def parse_args(argv):
    prompt, model, resume = "", "", ""
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg in ("-p", "--print") and i + 1 < len(argv):
            prompt = argv[i + 1]
            i += 2
            continue
        if arg.startswith("--print="):
            prompt = arg.split("=", 1)[1]
        elif arg == "--model" and i + 1 < len(argv):
            model = argv[i + 1]
            i += 2
            continue
        elif arg.startswith("--model="):
            model = arg.split("=", 1)[1]
        elif arg == "--resume" and i + 1 < len(argv):
            resume = argv[i + 1]
            i += 2
            continue
        elif arg.startswith("--resume="):
            resume = arg.split("=", 1)[1]
        i += 1
    return prompt, model, resume


def call_mock_gateway(cfg, model, prompt):
    """Send one request to the configured api_base so tests can assert on the chosen model.

    The mock gateway may deliberately delay its reply (MOCK_DELAY); blocking here is what keeps
    this process alive long enough for the cancel / busy tests to exercise the bridge.
    """
    base = api_base_of(cfg)
    if not base:
        return
    body = json.dumps({
        "model": model or cfg.get("model") or "",
        "stream": False,
        "messages": [{"role": "user", "content": prompt}],
    }).encode("utf-8")
    req = urllib.request.Request(base.rstrip("/") + "/chat/completions", data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=60) as resp:
            resp.read()
    except Exception:
        pass


def attached_images(prompt):
    """None when the prompt carries no image note; otherwise how many listed files are readable images."""
    if "已保存在本机" not in prompt or "附带了" not in prompt:
        return None
    paths = re.findall(r"(?:[A-Za-z]:\\|/)[^；\s\"'\]]+?\.(?:png|jpe?g|gif|webp)", prompt, re.I)
    readable = 0
    for path in paths:
        try:
            with open(path, "rb") as fp:
                head = fp.read(16)
            if head.startswith(b"\x89PNG\r\n\x1a\n") or head[:3] == b"\xff\xd8\xff" or head[:4] == b"RIFF":
                readable += 1
        except OSError:
            pass
    return readable


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stdin.reconfigure(encoding="utf-8-sig", errors="replace")
    except Exception:
        pass
    prompt, model, resume = parse_args(sys.argv[1:])
    if prompt == "-":
        prompt = sys.stdin.read()  # freehand -p - : the task arrives on stdin (long prompts)
    cfg = read_config()
    call_mock_gateway(cfg, model, prompt)
    session_id = resume or ("fh-" + uuid.uuid4().hex[:12])
    images = attached_images(prompt)
    if images is not None:
        reply = "IMAGE_OK:%d" % images
    elif "LONG_PROMPT_PROBE" in prompt:
        reply = "LONG_OK:%d:%s" % (len(prompt), prompt.rstrip()[-6:])
    else:
        reply = "BRIDGE_OK"
    emit({"type": "session", "id": session_id})
    emit({"type": "model_call", "model": model or cfg.get("model") or ""})
    emit({"type": "text", "delta": reply})
    emit({"type": "result", "status": "replied", "summary": reply})
    return 0


if __name__ == "__main__":
    sys.exit(main())
