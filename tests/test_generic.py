"""Offline tests for the generic entrypoints: `bridge.py ask` (CLI) and `bridge.py mcp` (MCP stdio).

These do not touch ACP or DS Bot at all: they only need tests/fake_freehand.py, so they run
anywhere (and exercise the same FreeHand plumbing other agents reuse)."""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BRIDGE = REPO / "bridge.py"
FAKE_FREEHAND = Path(__file__).resolve().parent / "fake_freehand.py"


def _fake_launcher():
    tmpdir = Path(tempfile.mkdtemp(prefix="fhab-gen-"))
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


def _generic_env():
    home = Path(tempfile.mkdtemp(prefix="fhab-genhome-"))
    atexit.register(shutil.rmtree, str(home), ignore_errors=True)
    (home / "config.json").write_text(json.dumps({
        "provider": "openai-chat",
        "model": "test-model-a",
        "active_connection": "local",
        "connections": {"local": {"name": "local", "config": {"model": "test-model-a"}}},
    }), encoding="utf-8")
    env = os.environ.copy()
    for key in ("FREEHAND_BRIDGE_MODELS", "FREEHAND_BRIDGE_MODEL_FILTER", "FREEHAND_BRIDGE_HOME"):
        env.pop(key, None)
    env["FREEHAND_BIN"] = _fake_launcher()
    env["FREEHAND_BRIDGE_HOME"] = str(home)
    env["FREEHAND_HOME"] = str(home)
    env["FREEHAND_BRIDGE_TIMEOUT"] = "30"
    return env


class GenericEntryTests(unittest.TestCase):
    def test_cli_ask_plain_and_json(self):
        env = _generic_env()
        p = subprocess.run([sys.executable, str(BRIDGE), "ask", "hello"], env=env,
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), "BRIDGE_OK")
        p = subprocess.run([sys.executable, str(BRIDGE), "ask", "hello", "--json"], env=env,
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
        data = json.loads(p.stdout)
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["text"], "BRIDGE_OK")
        self.assertTrue(str(data["session"]).startswith("fh-"))
        self.assertEqual(data["model"], "test-model-a")
        p = subprocess.run([sys.executable, str(BRIDGE), "ask", "--list-models"], env=env,
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertIn("test-model-a", p.stdout)

    def test_cli_ask_long_prompt_from_stdin(self):
        env = _generic_env()
        text = "LONG_PROMPT_PROBE " + ("长" * 13000) + " TAIL9Z"
        p = subprocess.run([sys.executable, str(BRIDGE), "ask", "-", "--json"], input=text, env=env,
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
        data = json.loads(p.stdout)
        self.assertTrue(data["ok"], data.get("error"))
        self.assertTrue(data["text"].startswith("LONG_OK:"), data["text"][:80])
        self.assertTrue(data["text"].endswith(":TAIL9Z"), data["text"][-40:])

    def test_mcp_server(self):
        env = _generic_env()
        proc = subprocess.Popen([sys.executable, str(BRIDGE), "mcp"], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                                text=True, encoding="utf-8")

        def rpc(obj):
            proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
            proc.stdin.flush()
            line = proc.stdout.readline()
            self.assertTrue(line.strip(), "no reply from the MCP server")
            return json.loads(line)

        try:
            init = rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                        "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                   "clientInfo": {"name": "probe", "version": "1"}}})
            self.assertEqual(init["result"]["protocolVersion"], "2025-06-18")
            self.assertEqual(init["result"]["serverInfo"]["name"], "freehand-acp-bridge")
            self.assertIn("tools", init["result"]["capabilities"])
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
            proc.stdin.flush()
            tools = rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            self.assertEqual([t["name"] for t in tools["result"]["tools"]],
                             ["freehand_run", "freehand_list_models"])
            call = rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                        "params": {"name": "freehand_run", "arguments": {"task": "hello"}}})
            res = call["result"]
            self.assertFalse(res["isError"])
            self.assertEqual(res["content"][0]["text"], "BRIDGE_OK")
            self.assertTrue(res["structuredContent"]["ok"])
            self.assertTrue(str(res["structuredContent"]["session_id"]).startswith("fh-"))
            models = rpc({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                          "params": {"name": "freehand_list_models", "arguments": {}}})
            self.assertFalse(models["result"]["isError"])
            self.assertIn("test-model-a", models["result"]["content"][0]["text"])
            bad = rpc({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                       "params": {"name": "nope", "arguments": {}}})
            self.assertEqual(bad["error"]["code"], -32602)
            miss = rpc({"jsonrpc": "2.0", "id": 6, "method": "nope/method", "params": {}})
            self.assertEqual(miss["error"]["code"], -32601)
        finally:
            try:
                proc.stdin.close()
            except Exception:
                pass
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()


if __name__ == "__main__":
    unittest.main(verbosity=1)
