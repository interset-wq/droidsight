"""Heuristic visual/layout audit on top of snapshots + screenshots."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import io
from typing import Any

from .model import Bounds, Snapshot, UiNode


@dataclass
class Issue:
    severity: str
    code: str
    message: str
    ref: str = ""
    bounds: list[int] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "code": self.code,
            "ref": self.ref,
            "message": self.message,
            "bounds": self.bounds,
        }


@dataclass
class AuditReport:
    package: str = ""
    activity: str = ""
    screen_width: int = 0
    screen_height: int = 0
    density_dpi: int = 0
    element_count: int = 0
    interactive_count: int = 0
    text_count: int = 0
    palette: list[tuple[str, float]] = field(default_factory=list)
    common_left_edges: list[tuple[float, int]] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def density_scale(self) -> float:
        return self.density_dpi / 160.0 if self.density_dpi > 0 else 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "package": self.package,
            "activity": self.activity,
            "screen": {
                "width": self.screen_width,
                "height": self.screen_height,
                "density_dpi": self.density_dpi,
                "density_scale": self.density_scale,
                "width_dp": round(self.screen_width / self.density_scale, 1),
                "height_dp": round(self.screen_height / self.density_scale, 1),
            },
            "counts": {
                "elements": self.element_count,
                "interactive": self.interactive_count,
                "text": self.text_count,
            },
            "palette": [
                {"color": color, "percent": round(percent, 1)}
                for color, percent in self.palette
            ],
            "common_left_edges_dp": [
                {"dp": dp, "count": count} for dp, count in self.common_left_edges
            ],
            "issues": [issue.to_dict() for issue in self.issues],
            "notes": self.notes,
        }

    def to_text(self) -> str:
        width_dp = self.screen_width / self.density_scale
        height_dp = self.screen_height / self.density_scale
        lines = [
            f"screen: {self.package}/{self.activity} · "
            f"{self.screen_width}x{self.screen_height}px "
            f"({width_dp:.0f}x{height_dp:.0f}dp @ {self.density_dpi}dpi, "
            f"{self.density_scale:.2f}x)",
            f"elements: {self.element_count} · interactive={self.interactive_count} · "
            f"text={self.text_count}",
        ]
        if self.palette:
            lines.append(
                "palette: "
                + " · ".join(
                    f"{color} {percent:.0f}%" for color, percent in self.palette
                )
            )
        if self.common_left_edges:
            lines.append(
                "left_edges_dp: "
                + " · ".join(
                    f"{dp:g}dp×{count}" for dp, count in self.common_left_edges
                )
            )
        if self.issues:
            lines.append(f"issues: {len(self.issues)}")
            for issue in self.issues:
                lines.append(f"  [{issue.severity}] {issue.code} {issue.message}")
        else:
            lines.append("issues: 0 (no heuristic issues found)")
        for note in self.notes:
            lines.append(f"note: {note}")
        return "\n".join(lines)


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#%02x%02x%02x" % rgb


def _linear(channel: int) -> float:
    value = channel / 255.0
    return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4


def luminance(rgb: tuple[int, int, int]) -> float:
    return 0.2126 * _linear(rgb[0]) + 0.7152 * _linear(rgb[1]) + 0.0722 * _linear(rgb[2])


def contrast_ratio(
    a: tuple[int, int, int], b: tuple[int, int, int]
) -> float:
    la = luminance(a)
    lb = luminance(b)
    lighter = max(la, lb)
    darker = min(la, lb)
    return (lighter + 0.05) / (darker + 0.05)


def _load_image(png: bytes):
    if not png:
        return None
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        return Image.open(io.BytesIO(png)).convert("RGB")
    except Exception:  # noqa: BLE001 - malformed test bytes simply skip pixel analysis
        return None


def _palette_summary(image, top: int = 6) -> list[tuple[str, float]]:
    total = image.width * image.height
    if total <= 0:
        return []
    q = image.quantize(colors=10)
    palette = q.getpalette() or []
    entries = []
    for count, index in q.getcolors() or []:
        base = index * 3
        if base + 2 >= len(palette):
            continue
        rgb = (palette[base], palette[base + 1], palette[base + 2])
        entries.append((count, rgb))
    entries.sort(key=lambda item: item[0], reverse=True)
    return [
        (_hex(rgb), count * 100.0 / total) for count, rgb in entries[:top]
    ]


def _estimate_contrast(
    image, bounds: Bounds
) -> tuple[float, tuple[int, int, int], tuple[int, int, int]] | None:
    left = max(0, bounds.left)
    top = max(0, bounds.top)
    right = min(image.width, bounds.right)
    bottom = min(image.height, bounds.bottom)
    if right - left < 2 or bottom - top < 2:
        return None
    crop = image.crop((left, top, right, bottom))
    if crop.width > 8 and crop.height > 8:
        # Ignore 1px border strokes from cards/buttons where possible.
        crop = crop.crop((1, 1, crop.width - 1, crop.height - 1))
    total = crop.width * crop.height
    if total <= 0:
        return None
    q = crop.quantize(colors=8)
    palette = q.getpalette() or []
    entries = []
    for count, index in q.getcolors() or []:
        base = index * 3
        if base + 2 >= len(palette):
            continue
        rgb = (palette[base], palette[base + 1], palette[base + 2])
        entries.append((count, rgb))
    if not entries:
        return None
    entries.sort(key=lambda item: item[0], reverse=True)
    background = entries[0][1]
    if entries[0][0] / total < 0.45:
        return None  # busy image/gradient background: contrast heuristic is noisy
    best = None
    for count, rgb in entries[1:]:
        if count / total < 0.01:
            continue
        ratio = contrast_ratio(background, rgb)
        if ratio > 1.08 and (best is None or ratio > best[0]):
            best = (ratio, background, rgb)
    return best


def _is_interactive(node: UiNode) -> bool:
    return bool(
        node.clickable
        or node.long_clickable
        or node.editable
        or node.checkable
    )


def _contains(outer: Bounds, inner: Bounds) -> bool:
    return (
        outer.left <= inner.left
        and outer.top <= inner.top
        and outer.right >= inner.right
        and outer.bottom >= inner.bottom
    )


def _intersection_area(a: Bounds, b: Bounds) -> int:
    width = max(0, min(a.right, b.right) - max(a.left, b.left))
    height = max(0, min(a.bottom, b.bottom) - max(a.top, b.top))
    return width * height


def audit_snapshot(
    snapshot: Snapshot,
    png: bytes,
    *,
    min_touch_dp: float = 48.0,
    min_contrast: float = 4.5,
    large_text_contrast: float = 3.0,
    large_text_dp: float = 24.0,
    max_contrast_checks: int = 120,
) -> AuditReport:
    scale = snapshot.density_dpi / 160.0 if snapshot.density_dpi > 0 else 1.0
    report = AuditReport(
        package=snapshot.package,
        activity=snapshot.activity,
        screen_width=snapshot.screen_width,
        screen_height=snapshot.screen_height,
        density_dpi=snapshot.density_dpi,
        element_count=len(snapshot.nodes),
        interactive_count=sum(1 for n in snapshot.nodes if _is_interactive(n)),
        text_count=sum(1 for n in snapshot.nodes if n.text),
    )
    if snapshot.density_dpi <= 0:
        report.notes.append("density unknown; dp values assume density 1.0")

    image = _load_image(png)
    if image is not None:
        report.palette = _palette_summary(image)
    else:
        report.notes.append(
            "pixel analysis skipped (install Pillow to enable palette/contrast checks)"
        )

    # Common left-edge alignment in dp, a quick layout rhythm signal.
    edges: Counter[float] = Counter()
    width_dp = snapshot.screen_width / scale
    for node in snapshot.nodes:
        if _is_interactive(node) or node.text:
            if node.bounds.width / scale > width_dp * 0.85:
                continue
            dp = round(node.bounds.left / scale, 1)
            if dp >= 0:
                edges[dp] += 1
    report.common_left_edges = sorted(
        edges.items(), key=lambda item: (-item[1], item[0])
    )[:5]

    screen_area = max(1, snapshot.screen_width * snapshot.screen_height)
    layout_nodes = [
        node
        for node in snapshot.nodes
        if _is_interactive(node)
        and (node.bounds.width * node.bounds.height) < screen_area * 0.6
        and "WebView" not in node.class_name
    ]

    # Touch target size checks.
    for node in layout_nodes:
        width_dp = node.bounds.width / scale
        height_dp = node.bounds.height / scale
        smallest = min(width_dp, height_dp)
        if smallest + 0.5 < min_touch_dp:
            report.issues.append(
                Issue(
                    severity="warn",
                    code="touch-target",
                    ref=node.ref,
                    bounds=node.bounds.to_list(),
                    message=(
                        f"[{node.ref}] {node.short_class} {node.label!r} "
                        f"{width_dp:.0f}x{height_dp:.0f}dp "
                        f"(min {min_touch_dp:g}dp)"
                    ),
                )
            )

    # Partial overlap/occlusion checks between interactive controls.
    overlap_found = 0
    for i, a in enumerate(layout_nodes):
        if overlap_found >= 12:
            break
        for b in layout_nodes[i + 1 :]:
            intersection = _intersection_area(a.bounds, b.bounds)
            if intersection <= 0:
                continue
            if _contains(a.bounds, b.bounds) or _contains(b.bounds, a.bounds):
                continue
            if _drift_ancestor(a, b):
                continue
            smaller = max(1, min(
                a.bounds.width * a.bounds.height,
                b.bounds.width * b.bounds.height,
            ))
            ratio = intersection / smaller
            if ratio >= 0.35:
                report.issues.append(
                    Issue(
                        severity="warn",
                        code="overlap",
                        ref=a.ref,
                        bounds=a.bounds.to_list(),
                        message=(
                            f"[{a.ref}] {a.label!r} overlaps "
                            f"[{b.ref}] {b.label!r} by {ratio * 100:.0f}%"
                        ),
                    )
                )
                overlap_found += 1
                if overlap_found >= 12:
                    break

    # Off-screen/clipped bounds.
    for node in snapshot.nodes:
        b = node.bounds
        if (
            b.left < -1
            or b.top < -1
            or b.right > snapshot.screen_width + 1
            or b.bottom > snapshot.screen_height + 1
        ):
            report.issues.append(
                Issue(
                    severity="warn",
                    code="clipped",
                    ref=node.ref,
                    bounds=b.to_list(),
                    message=(
                        f"[{node.ref}] {node.short_class} {node.label!r} extends "
                        f"outside screen bounds {b.format()}"
                    ),
                )
            )

    # Estimated text contrast using screenshot pixels.
    if image is not None:
        checked = 0
        for node in snapshot.nodes:
            if checked >= max_contrast_checks:
                break
            if not node.text or node.source == "a11y" and not node.bounds.valid:
                continue
            if node.source == "a11y" and not node.text:
                continue
            checked += 1
            estimate = _estimate_contrast(image, node.bounds)
            if estimate is None:
                continue
            ratio, background, foreground = estimate
            height_dp = node.bounds.height / scale
            threshold = large_text_contrast if height_dp >= large_text_dp else min_contrast
            if ratio + 0.05 < threshold:
                report.issues.append(
                    Issue(
                        severity="warn",
                        code="contrast",
                        ref=node.ref,
                        bounds=node.bounds.to_list(),
                        message=(
                            f"[{node.ref}] {node.label!r} contrast ~{ratio:.1f}:1 "
                            f"(fg {_hex(foreground)} on bg {_hex(background)}, "
                            f"need {threshold:g}:1)"
                        ),
                    )
                )

    # Keep stable ordering: severe/layout issues first by code, then ref order.
    order = {"touch-target": 0, "overlap": 1, "clipped": 2, "contrast": 3}
    report.issues.sort(key=lambda issue: (order.get(issue.code, 9), issue.ref))
    return report


def _drift_ancestor(a: UiNode, b: UiNode) -> bool:
    """Skip likely parent/child pairs from flattened a11y hierarchy."""
    if a.source != b.source:
        return False
    return abs(a.depth - b.depth) >= 1 and _contains(a.bounds, b.bounds) or (
        abs(a.depth - b.depth) >= 1 and _contains(b.bounds, a.bounds)
    )
