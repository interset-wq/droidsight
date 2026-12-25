"""Parse uiautomator XML, format compact snapshots and diff screens."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import json
import re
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


def _has_semantics(node: UiNode) -> bool:
    return bool(
        node.text
        or node.desc
        or node.tooltip
        or node.hint
        or node.state_description
        or node.error
        or node.inferred_label
    )


def _is_interactive(node: UiNode) -> bool:
    return bool(
        node.clickable
        or node.long_clickable
        or node.editable
        or node.checkable
        or node.scrollable
    )


def humanize_resource_id(resource_id: str) -> str:
    if not resource_id:
        return ""
    rid = resource_id.rsplit("/", 1)[-1]
    rid = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", rid)
    rid = re.sub(r"[_\-.]+", " ", rid)
    words = [w.lower() for w in rid.split() if w]
    if not words:
        return ""
    generic = {
        "icon",
        "image",
        "view",
        "background",
        "content",
        "root",
        "container",
        "layout",
        "selectablebackground",
        "iconplaceholder",
    }
    if all(w in generic for w in words):
        return ""
    return " ".join(words)


def _merge_node_into(primary: UiNode, other: UiNode) -> None:
    if not primary.text and other.text:
        primary.text = other.text
    if not primary.desc and other.desc:
        primary.desc = other.desc
    if not primary.tooltip and other.tooltip:
        primary.tooltip = other.tooltip
    if not primary.hint and other.hint:
        primary.hint = other.hint
    if not primary.state_description and other.state_description:
        primary.state_description = other.state_description
    if not primary.error and other.error:
        primary.error = other.error
    if not primary.inferred_label and other.inferred_label:
        primary.inferred_label = other.inferred_label
    if not primary.resource_id and other.resource_id:
        primary.resource_id = other.resource_id
    primary.clickable = primary.clickable or other.clickable
    primary.long_clickable = primary.long_clickable or other.long_clickable
    primary.checkable = primary.checkable or other.checkable
    primary.checked = primary.checked or other.checked
    primary.scrollable = primary.scrollable or other.scrollable
    primary.editable = primary.editable or other.editable
    primary.focused = primary.focused or other.focused
    primary.selected = primary.selected or other.selected
    primary.enabled = primary.enabled and other.enabled


def enrich_a11y_nodes(nodes: list[UiNode]) -> list[UiNode]:
    """Merge accessibility duplicates and derive readable labels for icons.

    uiautomator and Android accessibility often expose a clickable wrapper with
    no label next to its labeled/icon child with identical bounds, or a
    clickable tab whose only text is a child TextView. This pass merges safe
    same-bounds duplicates, propagates descendant labels to unlabeled
    interactive containers, derives hints from camelCase resource ids and drops
    generic unlabeled icon children inside labeled interactive controls.
    """
    if not nodes:
        return []
    def bounds_close(a: Bounds, b: Bounds, tolerance: int = 3) -> bool:
        return (
            abs(a.left - b.left) <= tolerance
            and abs(a.top - b.top) <= tolerance
            and abs(a.right - b.right) <= tolerance
            and abs(a.bottom - b.bottom) <= tolerance
        )

    def compatible_labels(a: UiNode, b: UiNode) -> bool:
        if not _has_semantics(a) or not _has_semantics(b):
            return True
        return a.label == b.label

    merged: list[UiNode] = []
    for node in nodes:
        existing_index = None
        for idx, existing in enumerate(merged):
            if bounds_close(existing.bounds, node.bounds) and compatible_labels(
                existing, node
            ):
                existing_index = idx
                break
        if existing_index is None:
            merged.append(node)
            continue
        existing = merged[existing_index]
        primary, other = existing, node
        if _is_interactive(node) and not _is_interactive(existing):
            primary, other = node, existing
            merged[existing_index] = primary
        _merge_node_into(primary, other)

    # Propagate descendant label to unlabeled interactive containers.
    for i, node in enumerate(merged):
        if not _is_interactive(node) or _has_semantics(node):
            continue
        label = ""
        for child in merged[i + 1 :]:
            if child.depth <= node.depth:
                break
            if child.bounds.left < node.bounds.left or child.bounds.top < node.bounds.top:
                continue
            if child.bounds.right > node.bounds.right or child.bounds.bottom > node.bounds.bottom:
                continue
            if _has_semantics(child):
                candidate = child.label
                if candidate and len(candidate) <= 80:
                    label = candidate
                    break
        if not label:
            label = humanize_resource_id(node.resource_id)
        if label:
            node.inferred_label = label

    # Drop generic unlabeled icon/background children nested inside an
    # interactive ancestor that already has a semantic label.
    result: list[UiNode] = []
    for node in merged:
        if not _is_interactive(node) and not _has_semantics(node):
            ancestor_labeled = False
            for prev in reversed(result):
                if prev.depth >= node.depth:
                    continue
                if (
                    prev.bounds.left <= node.bounds.left
                    and prev.bounds.top <= node.bounds.top
                    and prev.bounds.right >= node.bounds.right
                    and prev.bounds.bottom >= node.bounds.bottom
                    and _is_interactive(prev)
                    and _has_semantics(prev)
                ):
                    ancestor_labeled = True
                    break
                if prev.depth == 0:
                    break
            if ancestor_labeled:
                continue
            if not node.resource_id:
                continue
        result.append(node)
    return result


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
    if node.tooltip and node.tooltip not in {node.text, node.desc}:
        parts.append(f"tooltip={_quote(node.tooltip, full_text)}")
    if node.hint and node.hint not in {node.text, node.desc}:
        parts.append(f"hint={_quote(node.hint, full_text)}")
    if node.state_description:
        parts.append(f"state={_quote(node.state_description, full_text)}")
    if node.error:
        parts.append(f"error={_quote(node.error, full_text)}")
    if node.inferred_label:
        parts.append(f"inferred={_quote(node.inferred_label, full_text)}")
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
            return [
                n.text,
                n.desc,
                n.tooltip,
                n.hint,
                n.state_description,
                n.inferred_label,
                n.resource_id,
                n.short_id,
                n.class_name,
                n.short_class,
            ]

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
