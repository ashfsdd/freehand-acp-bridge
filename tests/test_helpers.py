"""Platform-independent unit tests for bridge.py helpers (no FreeHand needed)."""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bridge


class HelperTests(unittest.TestCase):
    def test_valid_model_value(self):
        self.assertTrue(bridge.valid_model_value("group/free-first"))
        self.assertTrue(bridge.valid_model_value("auto/hy4-flash-free"))
        self.assertFalse(bridge.valid_model_value("-bad"))
        self.assertFalse(bridge.valid_model_value(""))
        self.assertFalse(bridge.valid_model_value("a" * 201))
        self.assertFalse(bridge.valid_model_value(None))

    def test_valid_sid_and_session(self):
        self.assertTrue(bridge.valid_sid("fh-0123456789ab"))
        self.assertFalse(bridge.valid_sid("../../etc"))
        self.assertFalse(bridge.valid_sid(""))
        self.assertTrue(bridge.valid_fh_session("20261227-190232-040f7c"))
        self.assertFalse(bridge.valid_fh_session("-rf"))
        self.assertFalse(bridge.valid_fh_session("a/b"))

    def test_valid_mode(self):
        self.assertTrue(bridge.valid_mode_value("read-only"))
        self.assertTrue(bridge.valid_mode_value("workspace-write"))
        self.assertTrue(bridge.valid_mode_value("accept-edits"))
        self.assertTrue(bridge.valid_mode_value("bypass"))
        self.assertFalse(bridge.valid_mode_value("readonly "))
        self.assertFalse(bridge.valid_mode_value("hacker"))
        # DS Bot maps its permission presets to these ACP mode ids; the picker must advertise them.
        self.assertEqual(bridge.canon_mode("accept-edits"), "workspace-write")
        self.assertEqual(bridge.canon_mode("bypass"), "danger-full-access")
        advertised = [o["value"] for o in bridge.MODE_OPTIONS]
        self.assertEqual(advertised, ["read-only", "accept-edits", "bypass"])
        self.assertEqual(bridge.mode_option("workspace-write")["currentValue"], "accept-edits")
        self.assertEqual(bridge.mode_option("read-only")["currentValue"], "read-only")

    def test_free_by_pricing(self):
        self.assertTrue(bridge._free_by_pricing({"pricing": {"prompt": "0", "completion": "0.00"}}))
        self.assertFalse(bridge._free_by_pricing({"pricing": {"prompt": "0.1", "completion": "0"}}))
        self.assertIsNone(bridge._free_by_pricing({}))
        self.assertIsNone(bridge._free_by_pricing({"pricing": {"prompt": "", "completion": ""}}))

    def test_valid_model_value_generic_ids(self):
        for value in ("gpt-4o-mini", "claude-sonnet-4", "openai/gpt-4o", "@cf/meta/llama-3",
                      "llama3:8b", "anthropic.claude-v2"):
            self.assertTrue(bridge.valid_model_value(value), value)
        self.assertFalse(bridge.valid_model_value("--model"))

    def test_items_from_entries_and_labels(self):
        rows = [
            {"id": "route/model-a", "display_name": "Routed A"},
            {"id": "model-free", "display_name": "Free One", "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "other/x", "display_name": "X"},
            {"id": "paid-model", "display_name": "Paid", "pricing": {"prompt": "0.1", "completion": "0"}},
            "plain-id",
        ]
        items = bridge._items_from_entries(rows)
        self.assertEqual([i["value"] for i in items],
                         ["route/model-a", "model-free", "other/x", "paid-model", "plain-id"])
        flags = {i["value"]: i["free"] for i in items}
        self.assertIsNone(flags["route/model-a"])
        self.assertIs(flags["model-free"], True)
        self.assertIsNone(flags["other/x"])
        self.assertIs(flags["paid-model"], False)
        self.assertEqual(bridge._label_for("route/model-a", "Routed A", None), "Routed A")
        self.assertIn("免费", bridge._label_for("model-free", "Free One", True))
        self.assertIn("按量", bridge._label_for("paid-model", "Paid", False))

    def test_configured_key_envs(self):
        self.assertEqual(bridge._configured_key_envs({
            "provider": "openai-chat", "api_key_env": "MY_CUSTOM_KEY"}), ["MY_CUSTOM_KEY"])
        self.assertEqual(bridge._configured_key_envs({
            "provider": "openai-chat",
            "gateway": {"api_base": "http://127.0.0.1:4000/v1", "api_key_env": "LOCAL_GW_KEY"},
            "api_key_env": "OTHER_KEY"}), ["LOCAL_GW_KEY", "OTHER_KEY"])
        self.assertEqual(bridge._configured_key_envs({"provider": "openai-responses"}), ["OPENAI_API_KEY"])
        self.assertEqual(bridge._configured_key_envs({"provider": "anthropic"}), ["ANTHROPIC_API_KEY"])
        self.assertEqual(bridge._configured_key_envs({"provider": "openai-chat"}), [])

    def test_models_base_prefers_config_then_env(self):
        old_base = os.environ.pop("FREEHAND_BRIDGE_MODELS_BASE", None)
        old_alias = os.environ.pop("FREEHAND_BRIDGE_GATEWAY_BASE", None)
        try:
            cfg = {"provider": "openai-chat", "api_base": "https://api.example.com/v1"}
            self.assertEqual(bridge._models_base(cfg), "https://api.example.com/v1")
            self.assertEqual(bridge._models_base({
                "provider": "openai-chat",
                "gateway": {"api_base": "http://127.0.0.1:4000/v1/"}}), "http://127.0.0.1:4000/v1")
            self.assertEqual(bridge._models_base({"provider": "anthropic", "api_base": "https://api.anthropic.com"}), "")
            os.environ["FREEHAND_BRIDGE_MODELS_BASE"] = "https://models.example.com/v1/"
            self.assertEqual(bridge._models_base(cfg), "https://models.example.com/v1")
        finally:
            os.environ.pop("FREEHAND_BRIDGE_MODELS_BASE", None)
            if old_base is not None:
                os.environ["FREEHAND_BRIDGE_MODELS_BASE"] = old_base
            if old_alias is not None:
                os.environ["FREEHAND_BRIDGE_GATEWAY_BASE"] = old_alias

    def test_saved_connection_models_and_missing_model_option(self):
        cfg = {"active_connection": "c1", "connections": {"c1": {
            "name": "my endpoint", "config": {"provider": "anthropic", "model": "claude-sonnet-4"},
            "models": ["claude-sonnet-4", "claude-haiku-4"]}}}
        self.assertEqual([i["value"] for i in bridge._saved_connection_models(cfg)],
                         ["claude-sonnet-4", "claude-haiku-4"])
        self.assertIsNone(bridge.model_option(""))
        opts = bridge.config_options("read-only", "")
        self.assertEqual([o["id"] for o in opts], ["mode"])

    def test_model_filter_from_config_and_env_precedence(self):
        old = os.environ.pop("FREEHAND_BRIDGE_MODEL_FILTER", None)
        try:
            items = [{"value": "group/free-first", "name": "free-first"},
                     {"value": "auto/hy4-flash-free", "name": "HY4"},
                     {"value": "gpt-4o-mini", "name": "GPT"}]
            cfg = {"acp_bridge": {"model_filter": "^(group|auto)/"}}
            self.assertEqual([i["value"] for i in bridge._apply_model_filter(items, cfg)],
                             ["group/free-first", "auto/hy4-flash-free"])
            os.environ["FREEHAND_BRIDGE_MODEL_FILTER"] = "^gpt-"
            self.assertEqual([i["value"] for i in bridge._apply_model_filter(items, cfg)],
                             ["gpt-4o-mini"])
            # explicit FREEHAND_BRIDGE_MODELS list: config-file filter is bypassed, env filter still applies
            self.assertEqual([i["value"] for i in bridge._apply_model_filter(items, cfg, explicit=True)],
                             ["gpt-4o-mini"])
            os.environ.pop("FREEHAND_BRIDGE_MODEL_FILTER", None)
            self.assertEqual([i["value"] for i in bridge._apply_model_filter(items, cfg, explicit=True)],
                             ["group/free-first", "auto/hy4-flash-free", "gpt-4o-mini"])
        finally:
            os.environ.pop("FREEHAND_BRIDGE_MODEL_FILTER", None)
            if old is not None:
                os.environ["FREEHAND_BRIDGE_MODEL_FILTER"] = old

    def test_pick_bridge_home_rules(self):
        root = tempfile.mkdtemp(prefix="fhab-helpers-")
        old_bh = os.environ.pop("FREEHAND_BRIDGE_HOME", None)
        old_sys_home = bridge.SYSTEM_FREEHAND_HOME
        try:
            main = os.path.join(root, "FreeHand-data", "home")
            bridge.SYSTEM_FREEHAND_HOME = main
            self.assertEqual(bridge._pick_bridge_home(), os.path.normpath(os.path.join(root, "FreeHand-data", "bridge-home")))

            bridge.SYSTEM_FREEHAND_HOME = os.path.join(root, ".freehand")
            self.assertTrue(bridge._pick_bridge_home().endswith(".freehand-acp-bridge"))

            custom = os.path.join(root, "custom-home")
            os.environ["FREEHAND_BRIDGE_HOME"] = custom
            self.assertEqual(bridge._pick_bridge_home(), os.path.normpath(custom))
        finally:
            bridge.SYSTEM_FREEHAND_HOME = old_sys_home
            os.environ.pop("FREEHAND_BRIDGE_HOME", None)
            if old_bh is not None:
                os.environ["FREEHAND_BRIDGE_HOME"] = old_bh
            shutil.rmtree(root, ignore_errors=True)

    def test_stale_freehand_bash_is_replaced(self):
        # A FREEHAND_BASH pointing at a missing WorkBuddy version must not survive into FreeHand's env.
        root = tempfile.mkdtemp(prefix="fhab-bash-")
        fake_bash = os.path.join(root, "bash.exe")
        with open(fake_bash, "wb") as fp:
            fp.write(b"MZ")
        old_env = os.environ.get("FREEHAND_BASH")
        old_which = bridge.shutil.which
        try:
            os.environ["FREEHAND_BASH"] = os.path.join(root, "gone", "bash.exe")
            bridge.shutil.which = lambda name: fake_bash if name in ("bash.exe", "bash") else old_which(name)
            env = bridge.clean_env()
            self.assertEqual(env.get("FREEHAND_BASH"), fake_bash)
            # A valid FREEHAND_BASH is kept as-is.
            os.environ["FREEHAND_BASH"] = fake_bash
            self.assertEqual(bridge.clean_env().get("FREEHAND_BASH"), fake_bash)
        finally:
            bridge.shutil.which = old_which
            if old_env is None:
                os.environ.pop("FREEHAND_BASH", None)
            else:
                os.environ["FREEHAND_BASH"] = old_env
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
