"""Heuristic detection of ads/splash screens and skip/close controls."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any

from .model import Snapshot, UiNode

_SKIP_RE = re.compile(
    r"(跳过广告|跳过|关闭广告|关闭此广告|关闭推广|skip\s*ad|skip)",
    re.IGNORECASE,
)
_AD_CLOSE_RE = re.compile(
    r"(关闭广告|关闭此推广|关闭推广|close\s*ad|dismiss\s*ad|close\s*advert)",
    re.IGNORECASE,
)
_CLOSE_RE = re.compile(r"^(关闭|close|×|x)$", re.IGNORECASE)
_COUNTDOWN_RE = re.compile(
    r"(跳过\s*\d+|\d+\s*(?:s|秒)(?:\s*后)?(?:\s*(?:跳过|关闭))?|^\s*\d+\s*[s秒]\s*$)",
    re.IGNORECASE,
)
_AD_KEYWORDS = [
    "广告",
    "赞助",
    "推广",
    "立即下载",
    "立即安装",
    "立即体验",
    "下载体验",
    "查看详情",
    "了解更多",
    "打开应用",
    "打开app",
    "领取福利",
    "sponsored",
    "install now",
    "download now",
    "learn more",
    "advertisement",
]
_AD_ID_WORDS = [
    "splashad",
    "adview",
    "ttad",
    "gdt",
    "ksad",
    "pangle",
    "csj",
    "interstitial",
    "banner",
    "advert",
    "skip_view",
    "btn_skip",
    "countdown",
    "splash_ad",
    "ad_splash",
]
_SPLASH_WORDS = [
    "splash",
    "launchactivity",
    "launch_activity",
    "startup",
]


@dataclass
class ScreenInsight:
    kind: str = "app"  # app | ad | splash | splash_ad
    score: int = 0
    confidence: str = "low"
    reasons: list[str] = field(default_factory=list)
    skip_refs: list[str] = field(default_factory=list)
    close_refs: list[str] = field(default_factory=list)

    @property
    def is_ad(self) -> bool:
        return self.kind in {"ad", "splash_ad"}

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "score": self.score,
            "confidence": self.confidence,
            "reasons": self.reasons,
            "skip_refs": self.skip_refs,
            "close_refs": self.close_refs,
        }

    def to_text(self) -> str:
        if self.kind == "app":
            return "insight: app"
        details = []
        if self.reasons:
            details.append(" · ".join(self.reasons))
        if self.skip_refs:
            details.append("skip=" + ",".join(self.skip_refs))
        suffix = f" · {' · '.join(details)}" if details else ""
        return f"insight: {self.kind.upper()} ({self.confidence}, score={self.score}){suffix}"


def _node_texts(node: UiNode) -> list[str]:
    values = [
        node.text,
        node.desc,
        node.tooltip,
        node.hint,
        node.state_description,
        node.error,
        node.inferred_label,
    ]
    return [v for v in values if v]


def _node_identifiers(node: UiNode) -> str:
    return f"{node.resource_id} {node.class_name}".lower()


def _control_priority(node: UiNode) -> tuple[int, int, int]:
    # Prefer top-right skip controls: topmost then rightmost.
    return (node.bounds.top, -node.bounds.right, node.depth)


def classify_screen(snapshot: Snapshot) -> ScreenInsight:
    score = 0
    reasons: list[str] = []
    skip_nodes: list[UiNode] = []
    close_nodes: list[UiNode] = []
    ad_keywords: set[str] = set()
    ad_ids: set[str] = set()
    splash_signal = False

    activity = snapshot.activity.lower()
    package = snapshot.package.lower()
    if any(word in activity or word in package for word in _SPLASH_WORDS):
        splash_signal = True
        score += 1
        reasons.append("splash-activity")

    for node in snapshot.nodes:
        labels = _node_texts(node)
        joined = " ".join(labels)
        lowered = joined.lower()
        ids = _node_identifiers(node)

        is_skip = bool(_SKIP_RE.search(joined)) or "skip" in ids
        is_ad_close = bool(_AD_CLOSE_RE.search(joined)) or "close_ad" in ids
        if is_skip or is_ad_close:
            if node not in skip_nodes:
                skip_nodes.append(node)
            score += 4
            reasons.append(f"skip-control:[{node.ref}] {joined[:40]!r}")
        elif _CLOSE_RE.match(joined.strip()):
            close_nodes.append(node)

        if _COUNTDOWN_RE.search(joined):
            score += 3
            reasons.append(f"countdown:[{node.ref}] {joined[:30]!r}")

        for keyword in _AD_KEYWORDS:
            if keyword in lowered:
                ad_keywords.add(keyword)
        for word in _AD_ID_WORDS:
            if word in ids:
                ad_ids.add(word)

        node_splash = any(word in ids for word in _SPLASH_WORDS)
        if node_splash:
            splash_signal = True

    explicit_ad_label = bool(
        {"广告", "赞助", "sponsored", "advertisement"} & ad_keywords
    )
    if ad_keywords:
        score += min(4, len(ad_keywords)) + (2 if explicit_ad_label else 0)
        reasons.append("ad-keywords=" + ",".join(sorted(ad_keywords)))
    if ad_ids:
        score += min(4, len(ad_ids) * 2)
        reasons.append("ad-ids=" + ",".join(sorted(ad_ids)))
    if splash_signal and not reasons:
        reasons.append("splash-signal")

    skip_nodes.sort(key=_control_priority)
    close_nodes.sort(key=_control_priority)
    skip_refs = [n.ref for n in skip_nodes]
    close_refs = [n.ref for n in close_nodes]
    has_ad_evidence = bool(ad_keywords or ad_ids or any("countdown" in r for r in reasons))

    kind = "app"
    confidence = "low"
    if skip_nodes and has_ad_evidence:
        kind = "splash_ad" if (splash_signal or any("countdown" in r for r in reasons)) else "ad"
        confidence = "high"
    elif skip_nodes:
        kind = "ad"
        confidence = "medium"
    elif close_nodes and explicit_ad_label:
        kind = "ad"
        confidence = "medium"
    elif score >= 5 and (ad_keywords or ad_ids):
        kind = "ad"
        confidence = "high" if score >= 7 else "medium"
    elif splash_signal and len(snapshot.nodes) <= 25:
        labels = sum(1 for n in snapshot.nodes if n.text or n.desc)
        if labels <= 6:
            kind = "splash"
            confidence = "medium" if score >= 2 else "low"

    if kind not in {"ad", "splash_ad"}:
        close_refs = []
    return ScreenInsight(
        kind=kind,
        score=score,
        confidence=confidence,
        reasons=reasons,
        skip_refs=skip_refs,
        close_refs=close_refs,
    )


def find_dismiss_targets(snapshot: Snapshot, insight: ScreenInsight) -> list[UiNode]:
    by_ref = {node.ref: node for node in snapshot.nodes}
    targets: list[UiNode] = []
    strong: list[UiNode] = []
    for ref in insight.skip_refs:
        node = by_ref.get(ref)
        if node is None:
            continue
        joined = " ".join(_node_texts(node))
        if _SKIP_RE.search(joined) or _AD_CLOSE_RE.search(joined):
            strong.append(node)
        else:
            targets.append(node)
    strong.sort(key=_control_priority)
    if insight.is_ad:
        for ref in insight.close_refs:
            node = by_ref.get(ref)
            if node is not None:
                targets.append(node)
    return strong + targets
