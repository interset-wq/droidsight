"""Data model for Android UI snapshots."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
import re

_BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


@dataclass(frozen=True)
class Bounds:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)

    @property
    def center(self) -> tuple[int, int]:
        return ((self.left + self.right) // 2, (self.top + self.bottom) // 2)

    @property
    def valid(self) -> bool:
        return self.width > 0 and self.height > 0

    def to_list(self) -> list[int]:
        return [self.left, self.top, self.right, self.bottom]

    @classmethod
    def from_list(cls, values: list[int]) -> "Bounds":
        return cls(int(values[0]), int(values[1]), int(values[2]), int(values[3]))

    @classmethod
    def parse(cls, raw: str | None) -> "Bounds | None":
        if not raw:
            return None
        match = _BOUNDS_RE.fullmatch(raw.strip())
        if not match:
            return None
        return cls(*(int(v) for v in match.groups()))

    def format(self) -> str:
        return f"[{self.left},{self.top},{self.right},{self.bottom}]"


@dataclass
class UiNode:
    source: str  # "a11y" or "ocr"
    text: str = ""
    desc: str = ""
    resource_id: str = ""
    class_name: str = ""
    package: str = ""
    tooltip: str = ""
    hint: str = ""
    state_description: str = ""
    error: str = ""
    inferred_label: str = ""
    bounds: Bounds = field(default_factory=lambda: Bounds(0, 0, 0, 0))
    depth: int = 0
    clickable: bool = False
    long_clickable: bool = False
    checkable: bool = False
    checked: bool = False
    scrollable: bool = False
    editable: bool = False
    focused: bool = False
    selected: bool = False
    enabled: bool = True
    confidence: float | None = None
    ref: str = ""

    @property
    def short_class(self) -> str:
        if not self.class_name:
            return "OCR" if self.source == "ocr" else "Node"
        return self.class_name.rsplit(".", 1)[-1]

    @property
    def short_id(self) -> str:
        if not self.resource_id:
            return ""
        return self.resource_id.rsplit("/", 1)[-1]

    @property
    def label(self) -> str:
        return (
            self.text
            or self.desc
            or self.tooltip
            or self.hint
            or self.state_description
            or self.error
            or self.inferred_label
            or self.short_id
            or self.short_class
        )

    @property
    def flags(self) -> list[str]:
        flags: list[str] = []
        if self.clickable:
            flags.append("click")
        if self.long_clickable:
            flags.append("longclick")
        if self.scrollable:
            flags.append("scroll")
        if self.editable:
            flags.append("edit")
        if self.checkable:
            flags.append("checked" if self.checked else "checkable")
        if self.focused:
            flags.append("focused")
        if self.selected:
            flags.append("selected")
        if not self.enabled:
            flags.append("disabled")
        return flags

    def to_dict(self) -> dict[str, Any]:
        return {
            "ref": self.ref,
            "source": self.source,
            "text": self.text,
            "desc": self.desc,
            "resource_id": self.resource_id,
            "class": self.class_name,
            "package": self.package,
            "tooltip": self.tooltip,
            "hint": self.hint,
            "state_description": self.state_description,
            "error": self.error,
            "inferred_label": self.inferred_label,
            "bounds": self.bounds.to_list(),
            "center": list(self.bounds.center),
            "depth": self.depth,
            "flags": self.flags,
            "enabled": self.enabled,
            "confidence": self.confidence,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "UiNode":
        flags = set(data.get("flags") or [])
        enabled = bool(data.get("enabled", True)) and "disabled" not in flags
        return cls(
            source=data.get("source", "a11y"),
            text=data.get("text", ""),
            desc=data.get("desc", ""),
            resource_id=data.get("resource_id", ""),
            class_name=data.get("class", ""),
            package=data.get("package", ""),
            tooltip=data.get("tooltip", ""),
            hint=data.get("hint", ""),
            state_description=data.get("state_description", ""),
            error=data.get("error", ""),
            inferred_label=data.get("inferred_label", ""),
            bounds=Bounds.from_list(data.get("bounds", [0, 0, 0, 0])),
            depth=int(data.get("depth", 0)),
            clickable="click" in flags,
            long_clickable="longclick" in flags,
            scrollable="scroll" in flags,
            editable="edit" in flags,
            checkable="checkable" in flags or "checked" in flags,
            checked="checked" in flags,
            focused="focused" in flags,
            selected="selected" in flags,
            enabled=enabled,
            confidence=data.get("confidence"),
            ref=data.get("ref", ""),
        )


@dataclass
class Snapshot:
    serial: str
    package: str = ""
    activity: str = ""
    screen_width: int = 0
    screen_height: int = 0
    rotation: int = 0
    density_dpi: int = 0
    nodes: list[UiNode] = field(default_factory=list)
    captured_at: str = ""
    ocr_used: bool = False

    def a11y_nodes(self) -> list[UiNode]:
        return [n for n in self.nodes if n.source == "a11y"]

    def ocr_nodes(self) -> list[UiNode]:
        return [n for n in self.nodes if n.source == "ocr"]

    def to_dict(self) -> dict[str, Any]:
        return {
            "serial": self.serial,
            "package": self.package,
            "activity": self.activity,
            "screen_width": self.screen_width,
            "screen_height": self.screen_height,
            "rotation": self.rotation,
            "density_dpi": self.density_dpi,
            "captured_at": self.captured_at,
            "ocr_used": self.ocr_used,
            "nodes": [n.to_dict() for n in self.nodes],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Snapshot":
        return cls(
            serial=str(data.get("serial", "")),
            package=str(data.get("package", "")),
            activity=str(data.get("activity", "")),
            screen_width=int(data.get("screen_width", 0)),
            screen_height=int(data.get("screen_height", 0)),
            rotation=int(data.get("rotation", 0)),
            density_dpi=int(data.get("density_dpi", 0)),
            captured_at=str(data.get("captured_at", "")),
            ocr_used=bool(data.get("ocr_used", False)),
            nodes=[UiNode.from_dict(n) for n in data.get("nodes", [])],
        )
