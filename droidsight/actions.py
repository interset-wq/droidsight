"""Selector resolution and device action helpers."""

from __future__ import annotations

import shlex
import time

from .adb import Adb, AdbError
from .device import capture_snapshot
from .model import Snapshot, UiNode
from .ui import find_matches, format_node

KEYCODES: dict[str, int] = {
    "back": 4,
    "home": 3,
    "enter": 66,
    "del": 67,
    "delete": 67,
    "tab": 61,
    "esc": 111,
    "escape": 111,
    "space": 62,
    "up": 19,
    "down": 20,
    "left": 21,
    "right": 22,
    "menu": 82,
    "search": 84,
    "volume_up": 24,
    "volume_down": 25,
    "power": 26,
}


class SelectionError(RuntimeError):
    """Raised when a UI target cannot be resolved unambiguously."""


def resolve_node(
    adb: Adb,
    *,
    query: str | None = None,
    text: str | None = None,
    desc: str | None = None,
    resource_id: str | None = None,
    class_name: str | None = None,
    index: int | None = None,
    ocr_mode: str = "auto",
    ocr_lang: str = "chi_sim+eng",
) -> tuple[UiNode, Snapshot]:
    has_selector = any(v is not None for v in (query, text, desc, resource_id, class_name))
    if not has_selector:
        raise SelectionError("specify --ref, a query/text/desc/id/class selector, or --x/--y")

    snapshot = capture_snapshot(
        adb, ocr_mode="never" if ocr_mode == "never" else "auto", ocr_lang=ocr_lang
    )
    matches = _prefer_interactive(
        find_matches(
            snapshot,
            query=query,
            text=text,
            desc=desc,
            resource_id=resource_id,
            class_name=class_name,
        )
    )
    if not matches and ocr_mode != "never":
        snapshot = capture_snapshot(adb, ocr_mode="always", ocr_lang=ocr_lang)
        matches = _prefer_interactive(
            find_matches(
                snapshot,
                query=query,
                text=text,
                desc=desc,
                resource_id=resource_id,
                class_name=class_name,
                source="ocr"
                if not any(v is not None for v in (resource_id, class_name))
                else None,
            )
        )
    if not matches:
        raise SelectionError("no element matched the selector")
    if index is not None:
        if index < 0 or index >= len(matches):
            raise SelectionError(
                f"match index {index} out of range (0..{len(matches) - 1})"
            )
        return matches[index], snapshot
    if len(matches) > 1:
        preview = "\n".join(
            f"  [{i}] {format_node(n, full_text=False)}" for i, n in enumerate(matches[:12])
        )
        raise SelectionError(
            f"{len(matches)} elements matched; pass --index N (0-based):\n{preview}"
        )
    return matches[0], snapshot


def _prefer_interactive(matches: list[UiNode]) -> list[UiNode]:
    interactive = [
        node
        for node in matches
        if node.clickable or node.long_clickable or node.editable or node.checkable
    ]
    return interactive or matches


def resolve_ref(adb: Adb, ref: str) -> UiNode:
    from .cache import load_last_snapshot

    snapshot = load_last_snapshot(adb.serial)
    if snapshot is None:
        raise SelectionError(
            f"no cached snapshot for {adb.serial}; run `droidsight snapshot` first"
        )
    wanted = ref.lower()
    for node in snapshot.nodes:
        if node.ref.lower() == wanted:
            return node
    raise SelectionError(
        f"ref {ref!r} not found in last snapshot for {adb.serial}; run snapshot again"
    )


def tap(
    adb: Adb,
    x: int,
    y: int,
    *,
    long: bool = False,
    settle_ms: int = 250,
    node: UiNode | None = None,
) -> None:
    companion = getattr(adb, "companion", None)
    if companion is not None:
        selector = None
        if node is not None:
            selector = {
                "text": node.text,
                "desc": node.desc,
                "resource_id": node.resource_id,
                "class": node.class_name,
                "bounds": node.bounds.to_list(),
            }
        try:
            result = companion.tap(x, y, long=long, node=selector)
            if result.get("ok"):
                if settle_ms > 0:
                    time.sleep(settle_ms / 1000.0)
                return
        except Exception:  # noqa: BLE001 - fall back to adb input
            pass
    if long:
        adb.shell(f"input swipe {x} {y} {x} {y} 650")
    else:
        adb.shell(f"input tap {x} {y}")
    if settle_ms > 0:
        time.sleep(settle_ms / 1000.0)


def press_key(adb: Adb, key: str) -> None:
    lowered = key.lower()
    code = KEYCODES.get(lowered)
    if code is None:
        try:
            code = int(key)
        except ValueError as exc:
            raise ValueError(
                f"unknown key {key!r}; use one of {', '.join(sorted(KEYCODES))} or a keycode"
            ) from exc
    adb.shell(f"input keyevent {code}")


def input_text(adb: Adb, text: str, *, enter: bool = False) -> None:
    companion = getattr(adb, "companion", None)
    if companion is not None:
        try:
            result = companion.input_text(text, enter=enter)
            if result.get("ok"):
                if enter and not result.get("enter"):
                    adb.shell("input keyevent 66")
                return
        except Exception:  # noqa: BLE001 - fall back to adb input
            pass
    if any(ord(ch) > 126 or ord(ch) < 32 for ch in text):
        raise ValueError(
            "adb `input text` only supports printable ASCII reliably; "
            "install/enable the droidsight accessibility agent for Unicode "
            "text input"
        )
    encoded = text.replace(" ", "%s")
    adb.shell(f"input text {shlex.quote(encoded)}")
    if enter:
        adb.shell("input keyevent 66")


def swipe(
    adb: Adb,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    *,
    duration_ms: int = 300,
) -> None:
    companion = getattr(adb, "companion", None)
    if companion is not None:
        try:
            result = companion.swipe(
                x1, y1, x2, y2, duration_ms=duration_ms
            )
            if result.get("ok"):
                if duration_ms > 0:
                    time.sleep(duration_ms / 1000.0)
                return
        except Exception:  # noqa: BLE001 - fall back to adb input
            pass
    adb.shell(f"input swipe {x1} {y1} {x2} {y2} {duration_ms}")


def scroll_region(
    adb: Adb,
    direction: str,
    bounds: tuple[int, int, int, int],
    *,
    fraction: float = 0.65,
    duration_ms: int = 300,
) -> tuple[int, int, int, int]:
    left, top, right, bottom = bounds
    width = max(1, right - left)
    height = max(1, bottom - top)
    cx = (left + right) // 2
    cy = (top + bottom) // 2
    frac = max(0.1, min(0.95, fraction))
    if direction in {"down", "up"}:
        distance = int(height * frac)
        half = distance // 2
        if direction == "down":
            x1, y1, x2, y2 = cx, cy + half, cx, cy - half
        else:
            x1, y1, x2, y2 = cx, cy - half, cx, cy + half
    elif direction in {"left", "right"}:
        distance = int(width * frac)
        half = distance // 2
        if direction == "left":
            x1, y1, x2, y2 = cx + half, cy, cx - half, cy
        else:
            x1, y1, x2, y2 = cx - half, cy, cx + half, cy
    else:
        raise ValueError("direction must be up, down, left or right")
    swipe(adb, x1, y1, x2, y2, duration_ms=duration_ms)
    return x1, y1, x2, y2


def resolve_launcher_activity(adb: Adb, package: str) -> str | None:
    try:
        output = adb.shell_text(
            f"cmd package resolve-activity --brief -c android.intent.category.LAUNCHER {shlex.quote(package)}"
        )
    except AdbError:
        output = ""
    for line in reversed(output.splitlines()):
        line = line.strip()
        if "/" in line and " " not in line:
            return line
    # Fallback to monkey-free dumpsys resolution.
    try:
        output = adb.shell_text(
            f"pm dump {shlex.quote(package)} | grep -A1 'android.intent.action.MAIN'"
        )
    except AdbError:
        return None
    return None


def launch_app(adb: Adb, package: str) -> str:
    component = resolve_launcher_activity(adb, package)
    if component:
        adb.shell(f"am start -W -n {shlex.quote(component)}")
        return component
    adb.shell(f"monkey -p {shlex.quote(package)} -c android.intent.category.LAUNCHER 1")
    return package


def open_deeplink(adb: Adb, uri: str) -> None:
    adb.shell(
        "am start -W -a android.intent.action.VIEW -d " + shlex.quote(uri)
    )


def clear_app_logs(adb: Adb) -> None:
    adb.shell("logcat -c")
