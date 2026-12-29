"""Offline tests for bridge.py (stdlib unittest).

Run from the repo root:
    python -m unittest discover -s tests -v

The tests spin up a tiny mock model gateway on a random local port and drive
the bridge over ACP stdio exactly like DS Bot does. A locally installed
FreeHand is used when found (set FREEHAND_BIN to point at it); otherwise the
bundled tests/fake_freehand.py stands in for the CLI, so the whole suite also
runs on machines and CI runners without FreeHand. Set FREEHAND_TEST_FAKE=1 to
force the fake. No real model API is called, so the tests cost nothing.
"""
import atexit
import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BRIDGE = REPO / "bridge.py"
FAKE_FREEHAND = Path(__file__).resolve().parent / "fake_freehand.py"

CATALOG = {
    "data": [
        {"id": "test-model-a", "display_name": "Test Model A", "pricing": {"prompt": "0", "completion": "0"}},
        {"id": "org/model-b", "display_name": "Model B"},
        {"id": "plain-model-c", "display_name": "Model C", "pricing": {"prompt": "0.1", "completion": "0.2"}},
        {"id": "vendor/route-model", "display_name": "Routed Model"},
    ]
}


def _fake_freehand_launcher():
    """Create an executable launcher for tests/fake_freehand.py (used when FreeHand is absent)."""
    if not FAKE_FREEHAND.is_file():
        return None
    tmpdir = Path(tempfile.mkdtemp(prefix="fhab-fake-"))
    atexit.register(shutil.rmtree, str(tmpdir), ignore_errors=True)
    if os.name == "nt":
        launcher = tmpdir / "freehand.cmd"
        launcher.write_text('@echo off\r\n"{}" "{}" %*\r\n'.format(sys.executable, FAKE_FREEHAND),
                            encoding="utf-8")
    else:
        launcher = tmpdir / "freehand"
        launcher.write_text('#!/bin/sh\nexec "{}" "{}" "$@"\n'.format(sys.executable, FAKE_FREEHAND),
                            encoding="utf-8")
        launcher.chmod(0o755)
    return str(launcher)


def find_freehand_bin():
    if os.environ.get("FREEHAND_TEST_FAKE", "").strip().lower() in ("1", "true", "yes", "on"):
        return _fake_freehand_launcher()
    explicit = os.environ.get("FREEHAND_BIN")
    if explicit and os.path.isfile(explicit):
        return explicit
    sibling = REPO.parent / "FreeHand" / ".venv" / "Scripts" / "freehand.exe"
    if sibling.is_file():
        return str(sibling)
    for name in ("freehand.exe", "freehand"):
        found = shutil.which(name)
        if found and found.lower().endswith(".exe"):
            return found
    return _fake_freehand_launcher()


class MockHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path.endswith("/models"):
            if self.headers.get("Authorization") != "Bearer test-key":
                self.send_response(401)
                self.end_headers()
                self.wfile.write(b'{"error":"unauthorized"}')
                return
            body = json.dumps(CATALOG).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        try:
            self._post()
        except (ConnectionError, OSError):
            pass  # the client was cancelled/killed mid-request (cancel test); nothing to answer

    def _post(self):
        n = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(n)
        try:
            body = json.loads(raw.decode("utf-8", "replace"))
            log_path = os.environ.get("MOCK_LOG")
            if log_path:
                with open(log_path, "a", encoding="utf-8") as fp:
                    fp.write(json.dumps({"path": self.path, "model": body.get("model")}) + "\n")
        except Exception:
            pass
        delay = float(os.environ.get("MOCK_DELAY", "0") or 0)
        if delay:
            time.sleep(delay)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if self.path.rstrip("/").endswith("/chat/completions"):
            # OpenAI-compatible Chat Completions streaming (provider: openai-chat)
            chunks = [
                {"id": "chatcmpl-mock", "object": "chat.completion.chunk", "created": 0, "model": "mock",
                 "choices": [{"index": 0, "delta": {"role": "assistant", "content": "BRIDGE_OK"}, "finish_reason": None}]},
                {"id": "chatcmpl-mock", "object": "chat.completion.chunk", "created": 0, "model": "mock",
                 "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                 "usage": {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13}},
            ]
            for chunk in chunks:
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return
        events = [
            ("response.output_text.delta", {"type": "response.output_text.delta", "delta": "BRIDGE_OK"}),
            ("response.output_item.done", {"type": "response.output_item.done",
                                           "item": {"type": "message", "role": "assistant",
                                                    "content": [{"type": "output_text", "text": "BRIDGE_OK"}]}}),
            ("response.completed", {"type": "response.completed",
                                    "response": {"status": "completed",
                                                 "usage": {"input_tokens": 10, "output_tokens": 3}}}),
        ]
        for name, payload in events:
            self.wfile.write(f"event: {name}\ndata: {json.dumps(payload)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


class BridgeClient:
    """Starts one bridge child process on a temp bridge HOME and speaks ACP to it."""

    def __init__(self, home, api_base, extra_env=None, freehand_bin=None, system_home=None,
                 bridge_home_env=True, config_extra=None):
        self.home = Path(home)
        self.home.mkdir(parents=True, exist_ok=True)
        self.mock_log = self.home / "mock-requests.log"
        self.debug_log = self.home / "bridge-debug.log"
        cfg = {
            "provider": "openai-chat",
            "auth": "api_key",
            "model": "test-model-a",
            "api_base": api_base,
            "api_key_env": "TEST_API_KEY",
            "active_connection": "local",
            "connections": {"local": {"name": "local", "config": {
                "provider": "openai-chat",
                "auth": "api_key",
                "model": "test-model-a",
                "api_base": api_base,
                "api_key_env": "TEST_API_KEY"}}},
        }
        if config_extra:
            cfg.update(config_extra)
        (self.home / "config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        (self.home / "auth.json").write_text(json.dumps({"api_keys": {"TEST_API_KEY": "test-key"}}),
                                             encoding="utf-8")
        env = os.environ.copy()
        if bridge_home_env:
            env["FREEHAND_BRIDGE_HOME"] = str(self.home)
        else:
            env.pop("FREEHAND_BRIDGE_HOME", None)
        env["FREEHAND_HOME"] = system_home or str(Path.home() / ".freehand")
        env["MOCK_LOG"] = str(self.mock_log)
        env["FREEHAND_BRIDGE_TIMEOUT"] = "30"
        env["FREEHAND_BRIDGE_DEBUG"] = "1"
        env["PYTHONIOENCODING"] = "ascii"  # DS Bot's pipe is not always UTF-8
        env["FREEHAND_BRIDGE_ENV_FILE"] = str(self.home / "missing.env")
        if freehand_bin:
            env["FREEHAND_BIN"] = freehand_bin
        if extra_env:
            env.update(extra_env)
        self.proc = subprocess.Popen([sys.executable, str(BRIDGE)], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, encoding="utf-8", errors="replace", env=env)
        self.chunks = []

    def request(self, obj):
        self.proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def read_reply(self, target, timeout=60):
        t0 = time.time()
        while time.time() - t0 < timeout:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("bridge closed")
            d = json.loads(line)
            if d.get("id") == target:
                return d
            if d.get("method") == "session/update":
                u = d["params"]["update"]
                self.chunks.append((u.get("sessionUpdate"), u.get("content", {}).get("text", "")))
        raise RuntimeError("timeout waiting id=%s" % target)

    def initialize(self):
        self.request({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                      "params": {"protocolVersion": 1, "clientCapabilities": {},
                                 "clientInfo": {"name": "unittest", "version": "1"}}})
        return self.read_reply(1, 15)

    def new_session(self, cwd=None):
        cid = self._next_id()
        self.request({"jsonrpc": "2.0", "id": cid, "method": "session/new",
                      "params": {"cwd": cwd or os.path.expanduser("~")}})
        return self.read_reply(cid, 15), cid

    def _next_id(self):
        self._id = getattr(self, "_id", 1) + 1
        return self._id

    def close(self):
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.terminate()
            self.proc.wait(timeout=5)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass
        for stream in (self.proc.stdout, self.proc.stderr):
            try:
                stream.close()
            except Exception:
                pass

    def read_log(self):
        out = []
        if self.mock_log.is_file():
            for line in self.mock_log.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    try:
                        out.append(json.loads(line))
                    except Exception:
                        pass
        return out

    def read_debug(self):
        if self.debug_log.is_file():
            return self.debug_log.read_text(encoding="utf-8", errors="replace")
        return ""


class BridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.freehand = find_freehand_bin()
        if not cls.freehand:
            raise unittest.SkipTest("FreeHand CLI and tests/fake_freehand.py are both unavailable")
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
        cls.port = cls.srv.server_address[1]
        cls.api_base = "http://127.0.0.1:%d/v1" % cls.port
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fhab-test-"))
        self.os_mock_log = str(self.tmp / "mock-requests.log")
        os.environ["MOCK_DELAY"] = "0"
        self.client = None

    def tearDown(self):
        os.environ["MOCK_DELAY"] = "0"
        if self.client:
            self.client.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def start(self, extra_env=None, home=None, system_home=None, config_extra=None):
        self.client = BridgeClient(home or (self.tmp / "bridge-home"), self.api_base,
                                   extra_env=extra_env, freehand_bin=self.freehand,
                                   system_home=system_home, config_extra=config_extra)
        # MOCK_LOG is set by BridgeClient for the gateway process (shared env), point it at tmp
        os.environ["MOCK_LOG"] = str(self.client.mock_log)
        self.client.initialize()
        return self.client

    def test_catalog_and_ascii_pipe(self):
        c = self.start()
        t0 = time.time()
        reply, _ = c.new_session()
        self.assertLess(time.time() - t0, 5)
        opts = reply["result"]["configOptions"]
        model = next(o for o in opts if o["id"] == "model")
        self.assertEqual(model["currentValue"], "test-model-a")
        vals = [o["value"] for o in model["options"]]
        names = {o["value"]: o["name"] for o in model["options"]}
        # Every model returned by an OpenAI-compatible endpoint is listed, regardless of prefix.
        self.assertEqual(set(vals), {"test-model-a", "org/model-b", "plain-model-c", "vendor/route-model"})
        self.assertIn("免费", names["test-model-a"])
        self.assertIn("按量", names["plain-model-c"])
        self.assertEqual(names["org/model-b"], "Model B")
        self.assertTrue((c.home / "bridge-models.json").is_file())
        self.assertFalse((c.home / "models.json").exists())

    def test_manual_model_list(self):
        # The explicit list is used as-is: a config-file model_filter must not hide its entries.
        c = self.start(extra_env={"FREEHAND_BRIDGE_MODELS": "local-a, local-b"},
                       config_extra={"acp_bridge": {"model_filter": "^never-matches$"}})
        reply, _ = c.new_session()
        model = next(o for o in reply["result"]["configOptions"] if o["id"] == "model")
        vals = [o["value"] for o in model["options"]]
        self.assertIn("local-a", vals)
        self.assertIn("local-b", vals)
        self.assertEqual(model["currentValue"], "test-model-a")

    def test_image_prompt_forwarded(self):
        if "fhab-fake" not in str(self.freehand):
            self.skipTest("image forwarding e2e is asserted with the bundled fake CLI; real FreeHand is verified separately")
        c = self.start()
        init = c.initialize()
        caps = init["result"]["agentCapabilities"]["promptCapabilities"]
        self.assertIs(caps.get("image"), True)
        reply, _ = c.new_session()
        sid = reply["result"]["sessionId"]
        png_b64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        self.assertTrue(base64.b64decode(png_b64).startswith(b"\x89PNG\r\n\x1a\n"))
        c.chunks.clear()
        c.request({"jsonrpc": "2.0", "id": 13, "method": "session/prompt",
                   "params": {"sessionId": sid, "prompt": [
                       {"type": "text", "text": "这是什么图"},
                       {"type": "image", "mimeType": "image/png", "data": png_b64}]}})
        r = c.read_reply(13, 60)
        self.assertEqual(r["result"]["stopReason"], "end_turn")
        msgs = "".join(t for k, t in c.chunks if k == "agent_message_chunk")
        self.assertEqual(msgs.strip(), "IMAGE_OK:1")

    def test_dsbot_permission_mode_ids(self):
        c = self.start()
        reply, _ = c.new_session()
        sid = reply["result"]["sessionId"]
        c.request({"jsonrpc": "2.0", "id": 14, "method": "session/set_config_option",
                   "params": {"sessionId": sid, "configId": "mode", "value": "accept-edits"}})
        r = c.read_reply(14, 15)
        mode = next(o for o in r["result"]["configOptions"] if o["id"] == "mode")
        self.assertEqual(mode["currentValue"], "accept-edits")
        self.assertEqual([o["value"] for o in mode["options"]], ["read-only", "accept-edits", "bypass"])
        state = json.loads((c.home / "bridge-sessions.json").read_text(encoding="utf-8"))
        self.assertEqual(state[sid]["mode"], "workspace-write")
        c.request({"jsonrpc": "2.0", "id": 15, "method": "session/set_mode",
                   "params": {"sessionId": sid, "modeId": "bypass"}})
        self.assertEqual(c.read_reply(15, 15)["result"], {})
        state = json.loads((c.home / "bridge-sessions.json").read_text(encoding="utf-8"))
        self.assertEqual(state[sid]["mode"], "danger-full-access")

    def test_long_prompt_via_stdin(self):
        # Prompts over the old 16000-char limit must reach FreeHand; >STDIN_PROMPT_OVER goes via stdin.
        if "fhab-fake" not in str(self.freehand):
            self.skipTest("long-prompt stdin path is asserted with the bundled fake CLI; real FreeHand is verified separately")
        c = self.start()
        init = c.initialize()
        self.assertIs(init["result"]["agentCapabilities"]["promptCapabilities"]["image"], True)
        reply, _ = c.new_session()
        sid = reply["result"]["sessionId"]
        text = "LONG_PROMPT_PROBE " + ("长" * 20000) + " TAIL9Z"
        c.chunks.clear()
        c.request({"jsonrpc": "2.0", "id": 16, "method": "session/prompt",
                   "params": {"sessionId": sid, "prompt": [{"type": "text", "text": text}]}})
        r = c.read_reply(16, 60)
        self.assertEqual(r["result"]["stopReason"], "end_turn")
        msgs = "".join(t for k, t in c.chunks if k == "agent_message_chunk").strip()
        self.assertTrue(msgs.startswith("LONG_OK:"), msgs[:80])
        self.assertTrue(msgs.endswith(":TAIL9Z"), msgs[-40:])
        shown = int(msgs.split(":")[1])
        self.assertGreater(shown, 20000)
        notes = "".join(t for k, t in c.chunks if k == "agent_thought_chunk")
        self.assertNotIn("消息太长", notes)

    def test_switch_model_and_channels(self):
        c = self.start()
        reply, _ = c.new_session()
        sid = reply["result"]["sessionId"]
        c.request({"jsonrpc": "2.0", "id": 10, "method": "session/set_config_option",
                   "params": {"sessionId": sid, "configId": "model", "value": "plain-model-c"}})
        r = c.read_reply(10, 15)
        model = next(o for o in r["result"]["configOptions"] if o["id"] == "model")
        self.assertEqual(model["currentValue"], "plain-model-c")
        saved = json.loads((c.home / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["model"], "plain-model-c")
        self.assertEqual(saved["connections"]["local"]["config"]["model"], "plain-model-c")
        c.chunks.clear()
        c.request({"jsonrpc": "2.0", "id": 11, "method": "session/prompt",
                   "params": {"sessionId": sid, "prompt": [{"type": "text", "text": "只回复 OK"}]}})
        r = c.read_reply(11, 60)
        self.assertEqual(r["result"]["stopReason"], "end_turn")
        msgs = "".join(t for k, t in c.chunks if k == "agent_message_chunk")
        thoughts = "".join(t for k, t in c.chunks if k == "agent_thought_chunk")
        self.assertEqual(msgs.strip(), "BRIDGE_OK")
        self.assertIn("处理中", thoughts)
        self.assertEqual(c.read_log()[-1]["model"], "plain-model-c")

    def test_resume_after_restart(self):
        c = self.start()
        reply, _ = c.new_session()
        sid = reply["result"]["sessionId"]
        c.request({"jsonrpc": "2.0", "id": 12, "method": "session/prompt",
                   "params": {"sessionId": sid, "prompt": [{"type": "text", "text": "第一轮"}]}})
        c.read_reply(12, 60)
        state = json.loads((c.home / "bridge-sessions.json").read_text(encoding="utf-8"))
        fh_id = state[sid]["fh_session"]
        self.assertTrue(fh_id)
        c.close()
        c2 = self.start(home=c.home)
        # 重启后同一 sid 应恢复模型与 FreeHand 会话
        c2.request({"jsonrpc": "2.0", "id": 20, "method": "session/load",
                    "params": {"sessionId": sid, "cwd": os.path.expanduser("~")}})
        r = c2.read_reply(20, 15)
        self.assertEqual(next(o for o in r["result"]["configOptions"] if o["id"] == "model")["currentValue"],
                         "test-model-a")
        c2.request({"jsonrpc": "2.0", "id": 21, "method": "session/prompt",
                    "params": {"sessionId": sid, "prompt": [{"type": "text", "text": "第二轮"}]}})
        c2.read_reply(21, 60)
        self.assertIn("resume=" + fh_id, c2.read_debug())

    def test_cancel_notification_and_close(self):
        os.environ["MOCK_DELAY"] = "5"
        c = self.start()
        reply, _ = c.new_session()
        sid = reply["result"]["sessionId"]
        c.request({"jsonrpc": "2.0", "id": 30, "method": "session/prompt",
                   "params": {"sessionId": sid, "prompt": [{"type": "text", "text": "慢请求"}]}})
        time.sleep(0.4)
        c.request({"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": sid}})
        r = c.read_reply(30, 10)
        self.assertEqual(r["result"]["stopReason"], "cancelled")
        c.request({"jsonrpc": "2.0", "id": 31, "method": "session/close", "params": {"sessionId": sid}})
        self.assertEqual(c.read_reply(31, 10)["result"], {})

    def test_concurrent_prompt_busy(self):
        os.environ["MOCK_DELAY"] = "3"
        c = self.start()
        reply, _ = c.new_session()
        sid = reply["result"]["sessionId"]
        c.request({"jsonrpc": "2.0", "id": 40, "method": "session/prompt",
                   "params": {"sessionId": sid, "prompt": [{"type": "text", "text": "第一"}]}})
        time.sleep(0.3)
        c.request({"jsonrpc": "2.0", "id": 41, "method": "session/prompt",
                   "params": {"sessionId": sid, "prompt": [{"type": "text", "text": "第二"}]}})
        r41 = c.read_reply(41, 5)
        self.assertEqual(r41.get("error", {}).get("code"), -32000)
        self.assertEqual(c.read_reply(40, 20)["result"]["stopReason"], "end_turn")

    def test_invalid_values_and_legacy_methods(self):
        c = self.start()
        reply, _ = c.new_session()
        sid = reply["result"]["sessionId"]
        c.request({"jsonrpc": "2.0", "id": 50, "method": "session/set_config_option",
                   "params": {"sessionId": sid, "configId": "model", "value": "-bad-model"}})
        r = c.read_reply(50, 15)
        self.assertEqual(next(o for o in r["result"]["configOptions"] if o["id"] == "model")["currentValue"],
                         "test-model-a")
        c.request({"jsonrpc": "2.0", "id": 51, "method": "session/set_config_option",
                   "params": {"sessionId": sid, "configId": "mode", "value": "hacker"}})
        r = c.read_reply(51, 15)
        self.assertEqual(next(o for o in r["result"]["configOptions"] if o["id"] == "mode")["currentValue"],
                         "read-only")
        c.request({"jsonrpc": "2.0", "id": 52, "method": "session/set_model",
                   "params": {"sessionId": sid, "modelId": "plain-model-c"}})
        self.assertEqual(c.read_reply(52, 15)["result"], {})
        c.request({"jsonrpc": "2.0", "id": 53, "method": "session/set_mode",
                   "params": {"sessionId": sid, "modeId": "workspace-write"}})
        self.assertEqual(c.read_reply(53, 15)["result"], {})
        state = json.loads((c.home / "bridge-sessions.json").read_text(encoding="utf-8"))
        self.assertEqual(state[sid]["model"], "plain-model-c")
        self.assertEqual(state[sid]["mode"], "workspace-write")

    def test_inherited_freehand_home_is_ignored(self):
        fake_main = self.tmp / "mainhome"
        fake_main.mkdir()
        expected = self.tmp / "bridge-home"
        c = BridgeClient(expected, self.api_base, freehand_bin=self.freehand, system_home=str(fake_main),
                         bridge_home_env=False)
        self.client = c
        os.environ["MOCK_LOG"] = str(c.mock_log)
        c.initialize()
        reply, _ = c.new_session()
        self.assertTrue((expected / "bridge-sessions.json").is_file())
        self.assertFalse((fake_main / "bridge-sessions.json").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
