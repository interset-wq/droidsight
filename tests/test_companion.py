import unittest
from unittest import mock

from droidsight.actions import input_text, swipe, tap
from droidsight.adb import Adb
from droidsight.companion import CompanionError, CompanionClient
from droidsight.device import capture_snapshot
from droidsight.events import events_from_records
from droidsight.model import Bounds, UiNode


class FakeAdb(Adb):
    def __init__(self):
        super().__init__(serial="fake-serial")
        self.commands = []

    def shell(self, command, *, check=True, timeout=None):
        self.commands.append(command)
        return mock.Mock(text="")

    def shell_text(self, command, *, check=True, timeout=None):
        self.commands.append(command)
        return ""


class FakeCompanion:
    def __init__(self):
        self.calls = []
        self.cursor = 41
        self.events = [
            {
                "type": "TYPE_NOTIFICATION_STATE_CHANGED",
                "package": "com.example.app",
                "class": "android.widget.Toast",
                "text": "Saved",
                "desc": "",
                "timestamp_ms": 1,
            }
        ]

    def snapshot(self):
        return {
            "ok": True,
            "package": "com.example.app",
            "activity": "com.example.app.MainActivity",
            "screen_width": 1080,
            "screen_height": 2400,
            "density_dpi": 480,
            "rotation": 0,
            "nodes": [
                {
                    "source": "a11y",
                    "text": "Login",
                    "desc": "",
                    "resource_id": "com.example.app:id/btn",
                    "class": "android.widget.Button",
                    "package": "com.example.app",
                    "bounds": [100, 200, 300, 280],
                    "depth": 1,
                    "flags": ["click"],
                    "enabled": True,
                }
            ],
        }

    def peek_cursor(self):
        return self.cursor

    def events_since(self, cursor, wait_ms):
        self.calls.append(("events", cursor, wait_ms))
        return self.events

    def tap(self, x, y, *, long=False, node=None):
        self.calls.append(("tap", x, y, long, node))
        return {"ok": True, "method": "accessibility-click"}

    def input_text(self, text, *, enter=False):
        self.calls.append(("input", text, enter))
        return {"ok": True, "method": "accessibility-set-text", "enter": enter}

    def swipe(self, x1, y1, x2, y2, *, duration_ms=300):
        self.calls.append(("swipe", x1, y1, x2, y2, duration_ms))
        return {"ok": True, "method": "gesture"}


class CompanionIntegrationTest(unittest.TestCase):
    def test_capture_snapshot_uses_companion(self):
        adb = FakeAdb()
        fake = FakeCompanion()
        adb.companion = fake
        snapshot = capture_snapshot(adb, ocr_mode="never")
        self.assertEqual(snapshot.package, "com.example.app")
        self.assertEqual(snapshot.activity, "com.example.app.MainActivity")
        self.assertEqual(snapshot.density_dpi, 480)
        self.assertEqual(len(snapshot.nodes), 1)
        self.assertEqual(snapshot.nodes[0].ref, "e1")
        self.assertEqual(adb.commands, [])

    def test_actions_route_through_companion_and_allow_unicode(self):
        adb = FakeAdb()
        fake = FakeCompanion()
        adb.companion = fake
        node = UiNode(
            source="a11y",
            text="Login",
            class_name="android.widget.Button",
            bounds=Bounds(100, 200, 300, 280),
            clickable=True,
            ref="e1",
        )
        tap(adb, 200, 240, settle_ms=0, node=node)
        input_text(adb, "你好 DroidSight", enter=True)
        swipe(adb, 1, 2, 3, 4, duration_ms=0)
        self.assertEqual(fake.calls[0][0], "tap")
        self.assertEqual(fake.calls[0][4]["bounds"], [100, 200, 300, 280])
        self.assertEqual(fake.calls[1], ("input", "你好 DroidSight", True))
        self.assertEqual(fake.calls[2], ("swipe", 1, 2, 3, 4, 0))
        self.assertEqual(adb.commands, [])

    def test_events_from_records_maps_companion_payload(self):
        events = events_from_records(FakeCompanion().events)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].category, "toast")
        self.assertEqual(events[0].text, "Saved")


if __name__ == "__main__":
    unittest.main()
