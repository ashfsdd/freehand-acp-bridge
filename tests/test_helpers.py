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
        self.assertFalse(bridge.valid_mode_value("readonly "))
        self.assertFalse(bridge.valid_mode_value("hacker"))

    def test_free_by_pricing(self):
        self.assertTrue(bridge._free_by_pricing({"pricing": {"prompt": "0", "completion": "0.00"}}))
        self.assertFalse(bridge._free_by_pricing({"pricing": {"prompt": "0.1", "completion": "0"}}))
        self.assertIsNone(bridge._free_by_pricing({}))
        self.assertIsNone(bridge._free_by_pricing({"pricing": {"prompt": "", "completion": ""}}))

    def test_items_from_gateway_filter_and_labels(self):
        rows = [
            {"id": "group/new-group", "display_name": "New"},
            {"id": "auto/new-free", "display_name": "NF", "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "other/x", "display_name": "X"},
        ]
        items = bridge._items_from_gateway(rows)
        self.assertEqual([i["value"] for i in items], ["group/new-group", "auto/new-free"])
        self.assertTrue(items[1]["free"])
        self.assertIn("路由组", bridge._label_for("group/new-group", "New", False, True))
        self.assertIn("免费", bridge._label_for("auto/new-free", "NF", True, False))
        self.assertIn("付费", bridge._label_for("auto/paid", "Paid", False, False))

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
