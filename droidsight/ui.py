"""Parse uiautomator XML, format compact snapshots and diff screens."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import json
import xml.etree.ElementTree as ET

from .model import Bounds, Snapshot, UiNode

_MAX_TEXT_DEFAULT = 180


@dataclass
class ParsedHierarchy:
    package: str
    rotation: int
    root_bounds: Bounds | None
    nodes: list[UiNode]


def _truthy(value: str | None) -> bool:
    return value == "true"


def parse_ui_dump(xml_text: str) -> ParsedHierarchy:
    """Parse `uiautomator dump` XML into compact, meaningful nodes."""
    if not xml_text or not xml_text.strip():
        raise ValueError("empty uiautomator dump")
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ValueError(f"invalid uiautomator XML: {exc}") from exc
    if root.tag != "hierarchy":
        raise ValueError("uiautomator dump root is not <hierarchy>")
    rotation = int(root.attrib.get("rotation", "0") or 0)
    top_nodes = [child for child in list(root) if child.tag == "node"]
    if not top_nodes:
        raise ValueError("uiautomator dump has no nodes")

    root_bounds: Bounds | None = None
    package = ""
    for child in top_nodes:
        bounds = Bounds.parse(child.attrib.get("bounds"))
        if bounds and root_bounds is None:
            root_bounds = bounds
        if not package:
            package = child.attrib.get("package", "")

    nodes: list[UiNode] = []
    max_nodes = 800

    def visit(element: ET.Element, depth: int) -> None:
        if len(nodes) >= max_nodes:
            return
        attrs = element.attrib
        bounds = Bounds.parse(attrs.get("bounds"))
        if bounds is None or not bounds.valid:
            for child in list(element):
                if child.tag == "node":
                    visit(child, depth)
            return
        if attrs.get("visible-to-user") == "false":
            return
        text = attrs.get("text", "").strip()
        desc = attrs.get("content-desc", "").strip()
        rid = attrs.get("resource-id", "").strip()
        class_name = attrs.get("class", "").strip()
        clickable = _truthy(attrs.get("clickable"))
        long_clickable = _truthy(attrs.get("long-clickable"))
        checkable = _truthy(attrs.get("checkable"))
        checked = _truthy(attrs.get("checked"))
        scrollable = _truthy(attrs.get("scrollable"))
        editable = class_name.endswith("EditText")
        focused = _truthy(attrs.get("focused"))
        selected = _truthy(attrs.get("selected"))
        enabled = attrs.get("enabled", "true") != "false"
        meaningful = bool(
            text
            or desc
            or rid
            or clickable
            or long_clickable
            or checkable
            or checked
            or scrollable
            or editable
            or focused
            or selected
        )
        next_depth = depth
        if meaningful:
            nodes.append(
                UiNode(
                    source="a11y",
                    text=text,
                    desc=desc,
                    resource_id=rid,
                    class_name=class_name,
                    package=attrs.get("package", ""),
                    bounds=bounds,
                    depth=depth,
                    clickable=clickable,
                    long_clickable=long_clickable,
                    checkable=checkable,
                    checked=checked,
                    scrollable=scrollable,
                    editable=editable,
                    focused=focused,
                    selected=selected,
                    enabled=enabled,
                )
            )
            next_depth = depth + 1
        for child in list(element):
            if child.tag == "node":
                visit(child, next_depth)

    for top in top_nodes:
        visit(top, 0)
    return ParsedHierarchy(
        package=package,
        rotation=rotation,
        root_bounds=root_bounds,
        nodes=nodes,
    )


def assign_refs(nodes: list[UiNode]) -> None:
    for index, node in enumerate(nodes, 1):
        node.ref = f"e{index}"


def _quote(text: str, full_text: bool) -> str:
    if not full_text and len(text) > _MAX_TEXT_DEFAULT:
        text = text[: _MAX_TEXT_DEFAULT - 1] + "…"
    return json.dumps(text, ensure_ascii=False)


def format_node(
    node: UiNode,
    *,
    full_text: bool = False,
    density_dpi: int = 0,
) -> str:
    parts = [f"[{node.ref}]"]
    if node.source == "ocr":
        parts.append("OCR")
    else:
        parts.append(node.short_class)
    if node.text:
        parts.append(f"text={_quote(node.text, full_text)}")
    if node.desc and node.desc != node.text:
        parts.append(f"desc={_quote(node.desc, full_text)}")
    if node.short_id:
        parts.append(f"id={node.short_id}")
    cx, cy = node.bounds.center
    parts.append(f"center=({cx},{cy})")
    parts.append(f"bounds={node.bounds.format()}")
    if density_dpi > 0:
        scale = density_dpi / 160.0
        dw = node.bounds.width / scale
        dh = node.bounds.height / scale
        parts.append(f"dp={dw:.0f}x{dh:.0f}")
    if node.source == "ocr" and node.confidence is not None:
        parts.append(f"conf={node.confidence:.0f}")
    flags = node.flags
    if flags:
        parts.append(" ".join(flags))
    return " ".join(parts)


def format_snapshot(
    snapshot: Snapshot,
    *,
    full_text: bool = False,
    include_bounds: bool = True,
    show_dp: bool = False,
) -> str:
    package_activity = snapshot.package or "?"
    if snapshot.activity:
        package_activity = f"{package_activity}/{snapshot.activity}"
    density = f" · {snapshot.density_dpi}dpi" if snapshot.density_dpi > 0 else ""
    header = (
        f"screen: {package_activity} · "
        f"{snapshot.screen_width}x{snapshot.screen_height}{density} · "
        f"rot={snapshot.rotation} · nodes={len(snapshot.nodes)}"
    )
    density_arg = snapshot.density_dpi if show_dp else 0
    lines = [header]
    a11y = snapshot.a11y_nodes()
    ocr = snapshot.ocr_nodes()
    if a11y:
        lines.append("a11y:")
        for node in a11y:
            line = format_node(node, full_text=full_text, density_dpi=density_arg)
            if not include_bounds:
                line = line.replace(f" bounds={node.bounds.format()}", "")
            indent = "  " * min(node.depth, 3)
            lines.append(f"{indent}{line}")
    if ocr:
        lines.append("ocr:")
        for node in ocr:
            line = format_node(node, full_text=full_text, density_dpi=density_arg)
            if not include_bounds:
                line = line.replace(f" bounds={node.bounds.format()}", "")
            lines.append(f"  {line}")
    if not snapshot.nodes:
        lines.append("(no accessible elements found)")
    return "\n".join(lines)


def _node_key(node: UiNode) -> tuple[str, ...]:
    if node.source == "ocr":
        return ("ocr", " ".join(node.text.lower().split()))
    return (
        "a11y",
        node.text.lower(),
        node.desc.lower(),
        node.resource_id,
        node.short_class,
    )


def _short_label(node: UiNode, limit: int = 60) -> str:
    label = node.text or node.desc or node.short_id or node.short_class
    return label if len(label) <= limit else label[: limit - 1] + "…"


def diff_snapshots(before: Snapshot, after: Snapshot) -> list[str]:
    """Return concise semantic changes between two snapshots."""
    old_by_key: dict[tuple[str, ...], list[UiNode]] = defaultdict(list)
    new_by_key: dict[tuple[str, ...], list[UiNode]] = defaultdict(list)
    for node in before.nodes:
        old_by_key[_node_key(node)].append(node)
    for node in after.nodes:
        new_by_key[_node_key(node)].append(node)

    changes: list[str] = []
    for key in new_by_key:
        old_nodes = old_by_key.get(key, [])
        new_nodes = new_by_key[key]
        common = min(len(old_nodes), len(new_nodes))
        for index in range(common):
            old_node = old_nodes[index]
            new_node = new_nodes[index]
            old_cx, old_cy = old_node.bounds.center
            new_cx, new_cy = new_node.bounds.center
            if abs(old_cx - new_cx) > 4 or abs(old_cy - new_cy) > 4:
                changes.append(
                    f"~ {new_node.source} {_short_label(new_node)!r} "
                    f"moved ({old_cx},{old_cy})->({new_cx},{new_cy})"
                )
        for excess in new_nodes[common:]:
            changes.append(
                f"+ {excess.source} {_short_label(excess)!r} "
                f"center={excess.bounds.center}"
            )
    for key, old_nodes in old_by_key.items():
        new_nodes = new_by_key.get(key, [])
        common = min(len(old_nodes), len(new_nodes))
        for excess in old_nodes[common:]:
            changes.append(
                f"- {excess.source} {_short_label(excess)!r} "
                f"center={excess.bounds.center}"
            )
    return changes


def format_diff(changes: list[str], limit: int = 80) -> str:
    if not changes:
        return "diff: no visible semantic changes"
    lines = [f"diff: {len(changes)} change(s)"]
    lines.extend(changes[:limit])
    if len(changes) > limit:
        lines.append(f"… {len(changes) - limit} more change(s)")
    return "\n".join(lines)


def find_matches(
    snapshot: Snapshot,
    *,
    query: str | None = None,
    text: str | None = None,
    desc: str | None = None,
    resource_id: str | None = None,
    class_name: str | None = None,
    source: str | None = None,
    dedupe: bool = True,
) -> list[UiNode]:
    """Match nodes with exact-first, case-insensitive substring fallback."""

    def norm(value: str) -> str:
        return value.casefold()

    candidates = list(snapshot.nodes)
    if source:
        candidates = [n for n in candidates if n.source == source]

    def matches_field(value: str, wanted: str, *, exact_only: bool) -> bool:
        value_n = norm(value)
        wanted_n = norm(wanted)
        if exact_only:
            return value_n == wanted_n or value_n.endswith("/" + wanted_n)
        return wanted_n in value_n

    if resource_id is not None:
        candidates = [
            n
            for n in candidates
            if n.resource_id
            and (
                norm(n.resource_id) == norm(resource_id)
                or norm(n.short_id) == norm(resource_id)
                or norm(n.resource_id).endswith("/" + norm(resource_id))
            )
        ]
    if class_name is not None:
        candidates = [
            n
            for n in candidates
            if norm(n.short_class) == norm(class_name)
            or norm(n.class_name) == norm(class_name)
        ]
    if desc is not None:
        candidates = [n for n in candidates if matches_field(n.desc, desc, exact_only=False)]
    if text is not None:
        candidates = [n for n in candidates if matches_field(n.text, text, exact_only=False)]
    if query is not None:
        def searchable(n: UiNode) -> list[str]:
            return [n.text, n.desc, n.resource_id, n.short_id, n.class_name, n.short_class]

        def qmatch(n: UiNode, exact: bool) -> bool:
            for field in searchable(n):
                if not field:
                    continue
                if exact:
                    if norm(field) == norm(query) or norm(field).endswith("/" + norm(query)):
                        return True
                elif norm(query) in norm(field):
                    return True
            return False

        exact_matches = [n for n in candidates if qmatch(n, True)]
        candidates = exact_matches or [n for n in candidates if qmatch(n, False)]

    if not dedupe:
        return candidates
    # uiautomator often exposes the same clickable control as nested nodes with
    # identical bounds (parent View + TextView + Semantics wrapper). Collapse
    # them, preferring interactive/semantic nodes so `tap` does not report a
    # fake ambiguity.
    by_bounds: dict[tuple[int, int, int, int], UiNode] = {}
    order: list[tuple[int, int, int, int]] = []
    for node in candidates:
        key = tuple(node.bounds.to_list())
        if key not in by_bounds:
            by_bounds[key] = node
            order.append(key)
            continue
        current = by_bounds[key]
        if _node_priority(node) > _node_priority(current):
            by_bounds[key] = node
    return [by_bounds[key] for key in order]


def _node_priority(node: UiNode) -> tuple[int, int, int]:
    interactive = 1 if (node.clickable or node.editable or node.checkable) else 0
    semantic = 1 if (node.text or node.desc) else 0
    return (interactive, semantic, -node.depth)
