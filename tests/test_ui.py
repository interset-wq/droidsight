import unittest

from droidsight.model import Bounds, Snapshot, UiNode
from droidsight.ui import (
    assign_refs,
    enrich_a11y_nodes,
    humanize_resource_id,
    diff_snapshots,
    find_matches,
    format_snapshot,
    parse_ui_dump,
)

SAMPLE_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node index="0" text="" resource-id="" class="android.widget.FrameLayout" package="com.example.app" content-desc="" clickable="false" enabled="true" focused="false" scrollable="false" bounds="[0,0][1080,2289]">
    <node index="0" text="Login" resource-id="com.example.app:id/btn_login" class="android.widget.Button" package="com.example.app" content-desc="Sign in" clickable="true" enabled="true" focused="false" scrollable="false" bounds="[120,1650][960,1770]" />
    <node index="1" text="" resource-id="com.example.app:id/email" class="android.widget.EditText" package="com.example.app" content-desc="Email" clickable="true" enabled="true" focused="true" scrollable="false" bounds="[120,460][960,580]" />
    <node index="2" text="Hidden" resource-id="" class="android.widget.TextView" package="com.example.app" content-desc="" clickable="false" visible-to-user="false" bounds="[0,0][100,100]" />
    <node index="3" text="Offscreen" resource-id="" class="android.widget.TextView" package="com.example.app" content-desc="" clickable="false" bounds="[0,0][0,0]" />
    <node index="4" text="" resource-id="" class="android.widget.FrameLayout" package="com.example.app" content-desc="" clickable="false" scrollable="true" bounds="[0,0][1080,2289]">
      <node index="0" text="Scrolling content" resource-id="" class="android.widget.TextView" package="com.example.app" content-desc="" clickable="false" bounds="[48,288][1032,402]" />
    </node>
  </node>
</hierarchy>
"""


class UiParsingTest(unittest.TestCase):
    def test_parse_filters_noise_and_keeps_hierarchy_depth(self):
        parsed = parse_ui_dump(SAMPLE_XML)
        self.assertEqual(parsed.package, "com.example.app")
        self.assertEqual(parsed.rotation, 0)
        self.assertEqual(parsed.root_bounds, Bounds(0, 0, 1080, 2289))
        texts = [n.text for n in parsed.nodes]
        self.assertIn("Login", texts)
        self.assertIn("Scrolling content", texts)
        self.assertNotIn("Hidden", texts)
        self.assertNotIn("Offscreen", texts)
        login = parsed.nodes[0]
        self.assertEqual(login.desc, "Sign in")
        self.assertEqual(login.short_class, "Button")
        self.assertTrue(login.clickable)
        self.assertFalse(login.editable)
        email = parsed.nodes[1]
        self.assertTrue(email.editable)
        self.assertTrue(email.focused)
        scroll = parsed.nodes[2]
        self.assertTrue(scroll.scrollable)
        assign_refs(parsed.nodes)
        self.assertEqual(
            [n.ref for n in parsed.nodes], ["e1", "e2", "e3", "e4"]
        )

    def test_parse_invalid_xml_raises_value_error(self):
        with self.assertRaises(ValueError):
            parse_ui_dump("")
        with self.assertRaises(ValueError):
            parse_ui_dump("<not-xml")

    def test_format_snapshot_lists_a11y_and_ocr(self):
        nodes = [
            UiNode(
                source="a11y",
                text="Login",
                class_name="android.widget.Button",
                package="com.example.app",
                bounds=Bounds(120, 1650, 960, 1770),
                clickable=True,
                ref="e1",
            ),
            UiNode(
                source="ocr",
                text="说明",
                bounds=Bounds(48, 288, 1032, 402),
                confidence=91.2,
                ref="e2",
            ),
        ]
        snapshot = Snapshot(
            serial="device",
            package="com.example.app",
            activity=".MainActivity",
            screen_width=1080,
            screen_height=2388,
            nodes=nodes,
        )
        text = format_snapshot(snapshot)
        self.assertIn("screen: com.example.app/.MainActivity · 1080x2388", text)
        self.assertIn('a11y:', text)
        self.assertIn('[e1] Button text="Login"', text)
        self.assertIn("center=(540,1710)", text)
        self.assertIn("click", text)
        self.assertIn('ocr:', text)
        self.assertIn('[e2] OCR text="说明"', text)
        self.assertIn("conf=91", text)

    def test_long_text_truncated_unless_full_text(self):
        node = UiNode(
            source="a11y",
            text="x" * 300,
            bounds=Bounds(0, 0, 100, 100),
            ref="e1",
        )
        snap = Snapshot(serial="d", nodes=[node])
        short = format_snapshot(snap)
        self.assertNotIn("x" * 300, short)
        self.assertIn("…", short)
        full = format_snapshot(snap, full_text=True)
        self.assertIn("x" * 300, full)


class EnrichNodesTest(unittest.TestCase):
    def test_merges_duplicate_clickable_wrapper_and_labeled_child(self):
        wrapper = UiNode(
            source="a11y",
            resource_id="com.app:id/menuAvatar",
            class_name="android.view.View",
            bounds=Bounds(87, 294, 237, 510),
            depth=2,
            clickable=True,
            ref="e1",
        )
        child = UiNode(
            source="a11y",
            desc="Profile",
            class_name="android.view.View",
            bounds=Bounds(88, 294, 236, 510),
            depth=3,
            ref="e2",
        )
        icon = UiNode(
            source="a11y",
            resource_id="com.app:id/icon",
            class_name="android.widget.ImageView",
            bounds=Bounds(100, 310, 200, 400),
            depth=4,
            ref="e3",
        )
        nodes = enrich_a11y_nodes([wrapper, child, icon])
        self.assertEqual(len(nodes), 1)
        merged = nodes[0]
        self.assertEqual(merged.desc, "Profile")
        self.assertTrue(merged.clickable)
        self.assertEqual(merged.resource_id, "com.app:id/menuAvatar")

    def test_infers_descendant_label_and_humanizes_icon_id(self):
        button = UiNode(
            source="a11y",
            class_name="android.view.View",
            bounds=Bounds(100, 100, 500, 180),
            depth=1,
            clickable=True,
            ref="e1",
        )
        label = UiNode(
            source="a11y",
            text="Start",
            class_name="android.widget.TextView",
            bounds=Bounds(120, 110, 300, 170),
            depth=2,
            ref="e2",
        )
        overflow = UiNode(
            source="a11y",
            resource_id="com.app:id/overflowTab",
            class_name="android.view.ViewGroup",
            bounds=Bounds(900, 2200, 1040, 2340),
            depth=1,
            clickable=True,
            ref="e3",
        )
        nodes = enrich_a11y_nodes([button, label, overflow])
        self.assertEqual(nodes[0].inferred_label, "Start")
        self.assertEqual(nodes[2].inferred_label, "overflow tab")
        self.assertEqual(humanize_resource_id("com.app:id/menuAvatar"), "menu avatar")
        self.assertEqual(humanize_resource_id("com.app:id/icon"), "")

class MatchAndDiffTest(unittest.TestCase):
    def _snapshot(self, nodes):
        assign_refs(nodes)
        return Snapshot(serial="d", nodes=nodes)

    def test_find_matches_exact_beats_substring(self):
        exact = UiNode(
            source="a11y",
            text="Login",
            bounds=Bounds(0, 0, 100, 100),
        )
        partial = UiNode(
            source="a11y",
            text="Login with Google",
            bounds=Bounds(0, 100, 100, 200),
        )
        snap = self._snapshot([partial, exact])
        matches = find_matches(snap, query="login")
        self.assertEqual(matches, [exact])
        matches = find_matches(snap, query="google")
        self.assertEqual(matches, [partial])

    def test_find_matches_dedupes_same_bounds_preferring_clickable(self):
        parent = UiNode(
            source="a11y",
            text="Submit",
            class_name="android.view.View",
            bounds=Bounds(100, 100, 300, 160),
            depth=1,
            ref="e1",
        )
        child = UiNode(
            source="a11y",
            text="Submit",
            class_name="android.widget.TextView",
            bounds=Bounds(100, 100, 300, 160),
            depth=3,
            ref="e2",
        )
        button = UiNode(
            source="a11y",
            desc="Submit",
            class_name="android.widget.Button",
            bounds=Bounds(100, 100, 300, 160),
            clickable=True,
            depth=2,
            ref="e3",
        )
        snap = self._snapshot([parent, child, button])
        matches = find_matches(snap, query="Submit")
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].ref, "e3")

    def test_find_matches_by_id_suffix_and_class(self):
        node = UiNode(
            source="a11y",
            resource_id="com.example.app:id/btn_login",
            class_name="android.widget.Button",
            bounds=Bounds(0, 0, 10, 10),
            ref="e1",
        )
        snap = self._snapshot([node])
        self.assertEqual(find_matches(snap, resource_id="btn_login"), [node])
        self.assertEqual(find_matches(snap, class_name="Button"), [node])
        self.assertEqual(find_matches(snap, desc="nope"), [])

    def test_diff_reports_added_removed_and_moved(self):
        a = UiNode(
            source="a11y",
            text="Login",
            class_name="android.widget.Button",
            bounds=Bounds(0, 0, 100, 100),
            ref="e1",
        )
        b = UiNode(
            source="a11y",
            text="Old",
            class_name="android.widget.TextView",
            bounds=Bounds(0, 200, 100, 300),
            ref="e2",
        )
        before = self._snapshot([a, b])
        a2 = UiNode(
            source="a11y",
            text="Login",
            class_name="android.widget.Button",
            bounds=Bounds(0, 20, 100, 120),
            ref="e1",
        )
        c = UiNode(
            source="a11y",
            text="Welcome",
            class_name="android.widget.TextView",
            bounds=Bounds(0, 300, 100, 400),
            ref="e2",
        )
        after = self._snapshot([a2, c])
        changes = diff_snapshots(before, after)
        joined = "\n".join(changes)
        self.assertIn("moved", joined)
        self.assertIn("+ a11y 'Welcome'", joined)
        self.assertIn("- a11y 'Old'", joined)


if __name__ == "__main__":
    unittest.main()
