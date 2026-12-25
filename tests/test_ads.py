import unittest

from droidsight.ads import classify_screen, find_dismiss_targets
from droidsight.model import Bounds, Snapshot, UiNode


def _snap(nodes, *, package="com.example.app", activity=".MainActivity"):
    return Snapshot(
        serial="dev",
        package=package,
        activity=activity,
        screen_width=1080,
        screen_height=2400,
        nodes=nodes,
    )


class AdDetectionTest(unittest.TestCase):
    def test_splash_ad_with_skip_and_countdown(self):
        skip = UiNode(
            source="a11y",
            text="跳过 3",
            class_name="android.widget.TextView",
            bounds=Bounds(900, 100, 1050, 180),
            clickable=True,
            ref="e1",
        )
        ad = UiNode(
            source="a11y",
            text="广告 · 立即下载",
            class_name="android.widget.TextView",
            bounds=Bounds(100, 400, 700, 500),
            ref="e2",
        )
        image = UiNode(
            source="a11y",
            resource_id="com.example.app:id/splash_ad_image",
            class_name="android.widget.ImageView",
            bounds=Bounds(0, 180, 1080, 2200),
            ref="e3",
        )
        snap = _snap(
            [skip, ad, image],
            activity=".SplashActivity",
        )
        insight = classify_screen(snap)
        self.assertEqual(insight.kind, "splash_ad")
        self.assertEqual(insight.confidence, "high")
        self.assertIn("e1", insight.skip_refs)
        targets = find_dismiss_targets(snap, insight)
        self.assertEqual(targets[0].ref, "e1")

    def test_ad_without_skip_button_but_strong_ids(self):
        node1 = UiNode(
            source="a11y",
            resource_id="com.example.app:id/ttAdView",
            class_name="com.bytedance.sdk.openadsdk.AdView",
            bounds=Bounds(0, 1000, 1080, 1600),
            ref="e1",
        )
        node2 = UiNode(
            source="a11y",
            text="查看详情",
            bounds=Bounds(100, 1600, 600, 1700),
            clickable=True,
            ref="e2",
        )
        insight = classify_screen(_snap([node1, node2]))
        self.assertTrue(insight.is_ad)
        self.assertEqual(insight.kind, "ad")
        self.assertGreaterEqual(insight.score, 5)

    def test_normal_app_page_is_not_ad(self):
        nodes = [
            UiNode(
                source="a11y",
                text="Login",
                class_name="android.widget.Button",
                bounds=Bounds(100, 1800, 900, 1900),
                clickable=True,
                ref="e1",
            ),
            UiNode(
                source="a11y",
                text="Email",
                class_name="android.widget.EditText",
                bounds=Bounds(100, 600, 900, 700),
                clickable=True,
                editable=True,
                ref="e2",
            ),
        ]
        insight = classify_screen(_snap(nodes))
        self.assertEqual(insight.kind, "app")
        self.assertFalse(insight.is_ad)
        self.assertEqual(find_dismiss_targets(_snap(nodes), insight), [])

    def test_close_button_becomes_dismiss_target_only_when_ad(self):
        ad_node = UiNode(
            source="a11y",
            text="广告",
            bounds=Bounds(100, 100, 400, 180),
            ref="e1",
        )
        close = UiNode(
            source="a11y",
            text="关闭",
            class_name="android.widget.ImageView",
            bounds=Bounds(950, 100, 1040, 190),
            clickable=True,
            ref="e2",
        )
        snap = _snap([ad_node, close])
        insight = classify_screen(snap)
        self.assertEqual(insight.kind, "ad")
        self.assertIn("e2", insight.close_refs)
        self.assertEqual([n.ref for n in find_dismiss_targets(snap, insight)], ["e2"])


if __name__ == "__main__":
    unittest.main()
