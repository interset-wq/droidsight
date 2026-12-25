import os
import tempfile
import unittest
from unittest import mock

from droidsight.actions import (
    SelectionError,
    input_text,
    resolve_node,
    resolve_ref,
    scroll_region,
    tap,
)
from droidsight.adb import Adb
from droidsight.cache import load_last_snapshot, save_last_snapshot
from droidsight.model import Bounds, Snapshot, UiNode


class FakeAdb(Adb):
    def __init__(self):
        super().__init__(serial="fake-serial")
        self.commands: list[str] = []

    def shell_text(self, command, *, check=True, timeout=None):
        self.commands.append(command)
        return ""

    def shell(self, command, *, check=True, timeout=None):
        self.commands.append(command)
        return mock.Mock(text="")


class ActionTest(unittest.TestCase):
    def test_input_text_escapes_spaces_and_rejects_unicode(self):
        adb = FakeAdb()
        with mock.patch("droidsight.actions.time.sleep"):
            input_text(adb, "hello world", enter=True)
        self.assertEqual(adb.commands, ["input text hello%sworld", "input keyevent 66"])
        with self.assertRaises(ValueError):
            input_text(adb, "中文")

    def test_tap_and_scroll_send_expected_commands(self):
        adb = FakeAdb()
        tap(adb, 100, 200, settle_ms=0)
        self.assertEqual(adb.commands, ["input tap 100 200"])
        coords = scroll_region(adb, "down", (0, 0, 1000, 2000), fraction=0.5)
        self.assertEqual(coords, (500, 1500, 500, 500))
        self.assertEqual(adb.commands[-1], "input swipe 500 1500 500 500 300")

    def test_resolve_ref_uses_cached_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            os.environ, {"DROIDSIGHT_CACHE_DIR": tmp}
        ):
            node = UiNode(
                source="a11y",
                text="Login",
                bounds=Bounds(10, 20, 110, 120),
                ref="e7",
            )
            save_last_snapshot(Snapshot(serial="fake-serial", nodes=[node]))
            loaded = load_last_snapshot("fake-serial")
            self.assertIsNotNone(loaded)
            resolved = resolve_ref(FakeAdb(), "E7")
            self.assertEqual(resolved.text, "Login")

    def test_resolve_ref_errors_without_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            os.environ, {"DROIDSIGHT_CACHE_DIR": tmp}
        ):
            with self.assertRaises(SelectionError):
                resolve_ref(FakeAdb(), "e1")


if __name__ == "__main__":
    unittest.main()
