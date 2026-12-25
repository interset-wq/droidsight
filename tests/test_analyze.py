import io
import unittest

from droidsight.analyze import audit_snapshot, contrast_ratio, luminance
from droidsight.model import Bounds, Snapshot, UiNode


class ColorMathTest(unittest.TestCase):
    def test_contrast_ratio_black_white(self):
        self.assertEqual(contrast_ratio((0, 0, 0), (255, 255, 255)), 21.0)
        self.assertAlmostEqual(luminance((255, 255, 255)), 1.0)
        self.assertAlmostEqual(luminance((0, 0, 0)), 0.0)


class AuditTest(unittest.TestCase):
    def test_layout_issues_without_pixels(self):
        nodes = [
            UiNode(
                source="a11y",
                text="Tiny",
                class_name="android.widget.Button",
                bounds=Bounds(100, 100, 160, 160),  # 20x20dp at 480dpi
                clickable=True,
                ref="e1",
            ),
            UiNode(
                source="a11y",
                text="A",
                class_name="android.widget.Button",
                bounds=Bounds(100, 300, 400, 500),
                clickable=True,
                ref="e2",
            ),
            UiNode(
                source="a11y",
                text="B",
                class_name="android.widget.Button",
                bounds=Bounds(250, 300, 550, 500),  # overlaps A by 50%
                clickable=True,
                ref="e3",
            ),
            UiNode(
                source="a11y",
                text="Clipped",
                class_name="android.widget.TextView",
                bounds=Bounds(900, 100, 1200, 200),
                ref="e4",
            ),
        ]
        snapshot = Snapshot(
            serial="dev",
            package="com.example.app",
            activity=".Main",
            screen_width=1080,
            screen_height=1920,
            density_dpi=480,
            nodes=nodes,
        )
        report = audit_snapshot(snapshot, b"")
        codes = {issue.code for issue in report.issues}
        self.assertIn("touch-target", codes)
        self.assertIn("overlap", codes)
        self.assertIn("clipped", codes)
        self.assertEqual(report.interactive_count, 3)
        self.assertEqual(report.text_count, 4)
        self.assertTrue(any("pixel analysis skipped" in n for n in report.notes))
        self.assertIn("issues:", report.to_text())

    def test_low_contrast_text_is_detected(self):
        try:
            from PIL import Image, ImageDraw
        except ImportError:
            self.skipTest("Pillow not installed")
        image = Image.new("RGB", (400, 300), (255, 255, 255))
        draw = ImageDraw.Draw(image)
        # Node text bounds [50,50,250,130]: light gray background + slightly
        # darker gray text patch -> low contrast, background coverage > 45%.
        draw.rectangle([50, 50, 250, 130], fill=(204, 204, 204))
        draw.rectangle([80, 70, 220, 110], fill=(170, 170, 170))
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        node = UiNode(
            source="a11y",
            text="Low contrast",
            class_name="android.widget.TextView",
            bounds=Bounds(50, 50, 250, 130),
            ref="e1",
        )
        snapshot = Snapshot(
            serial="dev",
            package="com.example.app",
            screen_width=400,
            screen_height=300,
            density_dpi=160,
            nodes=[node],
        )
        report = audit_snapshot(snapshot, buffer.getvalue())
        contrast_issues = [i for i in report.issues if i.code == "contrast"]
        self.assertEqual(len(contrast_issues), 1)
        self.assertIn("contrast ~", contrast_issues[0].message)
        self.assertTrue(report.palette)

    def test_high_contrast_clean_screen_has_no_issues(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow not installed")
        image = Image.new("RGB", (300, 100), (255, 255, 255))
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        node = UiNode(
            source="a11y",
            text="Hello",
            class_name="android.widget.TextView",
            bounds=Bounds(20, 20, 200, 80),
            ref="e1",
        )
        # White crop is uniform: no foreground contrast cluster -> no issue.
        snapshot = Snapshot(
            serial="dev",
            screen_width=300,
            screen_height=100,
            density_dpi=160,
            nodes=[node],
        )
        report = audit_snapshot(snapshot, buffer.getvalue())
        self.assertFalse([i for i in report.issues if i.code == "contrast"])


if __name__ == "__main__":
    unittest.main()
