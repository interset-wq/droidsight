import unittest

from droidsight.events import (
    UiEvent,
    format_feedback,
    meaningful_events,
    parse_event_line,
)

WINDOW_LINE = (
    "12-25 17:02:01.182 EventType: TYPE_WINDOW_STATE_CHANGED; "
    "EventTime: 11339473; PackageName: com.example.app; MovementGranularity: 0; "
    "Action: 0; ContentChangeTypes: []; WindowChangeTypes: [] [ "
    "ClassName: com.example.app.LoginActivity; Text: [Login]; "
    "ContentDescription: null; ItemCount: -1; CurrentItemIndex: -1; "
    "Enabled: true; Password: false; Checked: false; FullScreen: true; "
    "Scrollable: false; BeforeText: null; FromIndex: -1; ToIndex: -1; "
    "ScrollX: 0; ScrollY: 0; MaxScrollX: 0; MaxScrollY: 0; "
    "ScrollDeltaX: -1; ScrollDeltaY: -1; AddedCount: -1; RemovedCount: -1; "
    "ParcelableData: null ]; recordCount: 0"
)

TOAST_LINE = (
    "12-25 17:02:02.182 EventType: TYPE_NOTIFICATION_STATE_CHANGED; "
    "EventTime: 11340473; PackageName: com.example.app; MovementGranularity: 0; "
    "Action: 0; ContentChangeTypes: []; WindowChangeTypes: [] [ "
    "ClassName: android.widget.Toast; Text: [Login failed: invalid token]; "
    "ContentDescription: null; ItemCount: -1; CurrentItemIndex: -1; "
    "Enabled: true; Password: false; Checked: false; FullScreen: false; "
    "Scrollable: false; BeforeText: null; FromIndex: -1; ToIndex: -1; "
    "ScrollX: 0; ScrollY: 0; MaxScrollX: 0; MaxScrollY: 0; "
    "ScrollDeltaX: -1; ScrollDeltaY: -1; AddedCount: -1; RemovedCount: -1; "
    "ParcelableData: null ]; recordCount: 0"
)

EMPTY_CONTENT_LINE = (
    "12-25 17:02:03.182 EventType: TYPE_WINDOW_CONTENT_CHANGED; "
    "EventTime: 11341473; PackageName: com.example.app; MovementGranularity: 0; "
    "Action: 0; ContentChangeTypes: [CONTENT_CHANGE_TYPE_SUBTREE]; "
    "WindowChangeTypes: [] [ ClassName: null; Text: []; "
    "ContentDescription: null; ItemCount: -1; CurrentItemIndex: -1; "
    "Enabled: false; Password: false; Checked: false; FullScreen: false; "
    "Scrollable: false; BeforeText: null; FromIndex: -1; ToIndex: -1; "
    "ScrollX: 0; ScrollY: 0; MaxScrollX: 0; MaxScrollY: 0; "
    "ScrollDeltaX: -1; ScrollDeltaY: -1; AddedCount: -1; RemovedCount: -1; "
    "ParcelableData: null ]; recordCount: 0"
)


class EventParsingTest(unittest.TestCase):
    def test_parses_window_and_toast_events(self):
        window = parse_event_line(WINDOW_LINE)
        self.assertIsNotNone(window)
        self.assertEqual(window.event_type, "TYPE_WINDOW_STATE_CHANGED")
        self.assertEqual(window.package, "com.example.app")
        self.assertEqual(window.class_name, "com.example.app.LoginActivity")
        self.assertEqual(window.text, "Login")
        self.assertEqual(window.category, "window")

        toast = parse_event_line(TOAST_LINE)
        self.assertIsNotNone(toast)
        self.assertEqual(toast.category, "toast")
        self.assertEqual(toast.text, "Login failed: invalid token")
        self.assertEqual(toast.class_name, "android.widget.Toast")
        self.assertIsNone(parse_event_line("garbage"))

    def test_meaningful_filters_empty_content_and_dedupes(self):
        window = parse_event_line(WINDOW_LINE)
        toast = parse_event_line(TOAST_LINE)
        empty = parse_event_line(EMPTY_CONTENT_LINE)
        events = meaningful_events([window, window, toast, empty])  # type: ignore[list-item]
        self.assertEqual([e.category for e in events], ["window", "toast"])
        text = format_feedback(events)
        self.assertIn("feedback: 2 event(s)", text)
        self.assertIn('[toast] "Login failed: invalid token" (Toast)', text)
        self.assertIn('[window] "Login" (LoginActivity)', text)

    def test_announcement_events_are_meaningful(self):
        line = (
            "12-25 17:02:04.182 EventType: TYPE_ANNOUNCEMENT; EventTime: 11342473; "
            "PackageName: com.example.app; MovementGranularity: 0; Action: 0; "
            "ContentChangeTypes: []; WindowChangeTypes: [] [ ClassName: null; "
            "Text: [Saved successfully]; ContentDescription: null ]; recordCount: 0"
        )
        event = parse_event_line(line)
        self.assertEqual(event.category, "announcement")
        self.assertEqual(event.label, "Saved successfully")
        self.assertEqual(len(meaningful_events([event])), 1)

    def test_format_feedback_empty(self):
        self.assertEqual(
            format_feedback([]),
            "feedback: no relevant UI/notification events observed",
        )
        event = UiEvent(event_type="TYPE_NOTIFICATION_STATE_CHANGED")
        self.assertEqual(meaningful_events([event]), [])


if __name__ == "__main__":
    unittest.main()
