"""Device state and snapshot capture."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import re
import time

from .adb import Adb, AdbError
from .model import Snapshot, UiNode
from .ocr import OcrError, ocr_png, png_size
from .ui import assign_refs, enrich_a11y_nodes, parse_ui_dump


class SnapshotError(RuntimeError):
    """Raised when the current UI hierarchy cannot be captured."""


@dataclass
class DeviceInfo:
    serial: str = ""
    model: str = ""
    android_release: str = ""
    sdk: str = ""
    screen_width: int = 0
    screen_height: int = 0
    density: str = ""
    package: str = ""
    activity: str = ""
    focus: str = ""
    resumed: str = ""
    ime_visible: bool | None = None
    extras: dict[str, str] = field(default_factory=dict)

    def to_text(self) -> str:
        lines = [
            f"serial: {self.serial}",
            f"device: {self.model} · Android {self.android_release} (API {self.sdk})",
            f"screen: {self.screen_width}x{self.screen_height} · density={self.density}",
            f"foreground: {self.package}/{self.activity}" if self.package else "foreground: ?",
        ]
        if self.focus:
            lines.append(f"focus: {self.focus}")
        if self.resumed and self.resumed != f"{self.package}/{self.activity}":
            lines.append(f"resumed: {self.resumed}")
        if self.ime_visible is not None:
            lines.append(f"ime_visible: {'yes' if self.ime_visible else 'no'}")
        return "\n".join(lines)


def _parse_wm_size(output: str) -> tuple[int, int]:
    override = re.search(r"Override size:\s*(\d+)x(\d+)", output)
    physical = re.search(r"Physical size:\s*(\d+)x(\d+)", output)
    match = override or physical
    if not match:
        return 0, 0
    return int(match.group(1)), int(match.group(2))


def screen_size(adb: Adb) -> tuple[int, int]:
    return _parse_wm_size(adb.shell_text("wm size"))


def _parse_wm_density(output: str) -> str:
    override = re.search(r"Override density:\s*(\d+)", output)
    physical = re.search(r"Physical density:\s*(\d+)", output)
    match = override or physical
    return match.group(1) if match else ""


def screen_density_dpi(adb: Adb) -> int:
    try:
        return int(_parse_wm_density(adb.shell_text("wm density")) or 0)
    except (AdbError, ValueError):
        return 0


def _parse_focus(window_dump: str) -> tuple[str, str, str]:
    focus_line = ""
    package = ""
    activity = ""
    match = re.search(
        r"mCurrentFocus=Window\{[^}]*?\s+([A-Za-z0-9_.]+)/([^\s}]+)",
        window_dump,
    )
    if match:
        focus_line = f"{match.group(1)}/{match.group(2)}"
        package, activity = match.group(1), match.group(2)
    app_match = re.search(
        r"mFocusedApp=ActivityRecord\{[^}]*?\s+([A-Za-z0-9_.]+)/([^\s}]+)",
        window_dump,
    )
    if app_match and (not package or package in {"android"}):
        package, activity = app_match.group(1), app_match.group(2)
        if not focus_line:
            focus_line = f"{package}/{activity}"
    if activity.startswith(".") and package:
        activity = package + activity
    return focus_line, package, activity


def _parse_resumed(activity_dump: str) -> str:
    match = re.search(
        r"(?:mResumedActivity|topResumedActivity):?\s*ActivityRecord\{[^}]*?\s+([A-Za-z0-9_.]+)/([^\s}]+)",
        activity_dump,
    )
    if not match:
        return ""
    package, activity = match.group(1), match.group(2)
    if activity.startswith("."):
        activity = package + activity
    return f"{package}/{activity}"


def get_device_info(adb: Adb, *, include_ime: bool = True) -> DeviceInfo:
    props = adb.shell_text(
        "getprop ro.product.model; "
        "getprop ro.build.version.release; "
        "getprop ro.build.version.sdk"
    ).splitlines()
    props += ["", "", ""]
    wm_size = adb.shell_text("wm size")
    wm_density = adb.shell_text("wm density")
    window_dump = adb.shell_text("dumpsys window")
    focus, package, activity = _parse_focus(window_dump)
    activity_dump = adb.shell_text("dumpsys activity activities")
    resumed = _parse_resumed(activity_dump)
    ime_visible: bool | None = None
    if include_ime:
        try:
            ime_dump = adb.shell_text("dumpsys input_method")
            shown = re.search(r"mInputShown=(true|false)", ime_dump)
            if shown:
                ime_visible = shown.group(1) == "true"
        except AdbError:
            ime_visible = None
    width, height = _parse_wm_size(wm_size)
    return DeviceInfo(
        serial=adb.serial,
        model=props[0].strip(),
        android_release=props[1].strip(),
        sdk=props[2].strip(),
        screen_width=width,
        screen_height=height,
        density=_parse_wm_density(wm_density),
        package=package,
        activity=activity,
        focus=focus,
        resumed=resumed,
        ime_visible=ime_visible,
    )


def get_foreground(adb: Adb) -> tuple[str, str]:
    try:
        window_dump = adb.shell_text("dumpsys window")
    except AdbError:
        return "", ""
    _, package, activity = _parse_focus(window_dump)
    return package, activity


def dump_ui_xml(adb: Adb, *, retries: int = 2) -> str:
    remote = "/sdcard/droidsight_ui.xml"
    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            adb.shell(f"rm -f {remote}; uiautomator dump {remote}", timeout=30)
            result = adb.exec_out(["cat", remote], timeout=20)
            text = result.text
            if text.lstrip().startswith("<?xml") or "<hierarchy" in text:
                return text
            last_error = SnapshotError(
                f"uiautomator dump did not produce XML (attempt {attempt + 1}): "
                f"{result.error_text.strip() or text.strip()[:200]}"
            )
        except AdbError as exc:
            last_error = exc
        if attempt + 1 < retries:
            time.sleep(0.35)
    raise SnapshotError(str(last_error or "uiautomator dump failed"))


def capture_snapshot(
    adb: Adb,
    *,
    ocr_mode: str = "auto",
    ocr_lang: str = "chi_sim+eng",
    ocr_psm: int = 3,
    min_confidence: float = 35.0,
    screenshot: bytes | None = None,
) -> Snapshot:
    if ocr_mode not in {"auto", "always", "never"}:
        raise ValueError("ocr_mode must be auto, always or never")
    companion = getattr(adb, "companion", None)
    package = ""
    activity = ""
    rotation = 0
    density_dpi = 0
    width = 0
    height = 0
    a11y_nodes: list[UiNode] = []
    used_companion = False
    if companion is not None:
        try:
            data = companion.snapshot()
            if not data.get("ok"):
                raise RuntimeError(str(data.get("error", "companion snapshot failed")))
            a11y_nodes = [
                UiNode.from_dict(item)
                for item in (data.get("nodes") or [])
                if isinstance(item, dict)
            ]
            package = str(data.get("package") or "")
            activity = str(data.get("activity") or "")
            rotation = int(data.get("rotation") or 0)
            density_dpi = int(data.get("density_dpi") or 0)
            width = int(data.get("screen_width") or 0)
            height = int(data.get("screen_height") or 0)
            used_companion = True
        except Exception:  # noqa: BLE001 - fall back to adb/uiautomator
            used_companion = False
            a11y_nodes = []
    if not used_companion:
        xml_text = dump_ui_xml(adb)
        try:
            parsed = parse_ui_dump(xml_text)
        except ValueError as exc:
            raise SnapshotError(str(exc)) from exc
        a11y_nodes = parsed.nodes
        package = parsed.package
        rotation = parsed.rotation

    a11y_nodes = enrich_a11y_nodes(a11y_nodes)
    labeled = [n for n in a11y_nodes if n.text or n.desc or n.tooltip or n.hint]
    label_chars = sum(len(n.text) + len(n.desc) for n in labeled)
    has_webview = any("WebView" in n.class_name for n in a11y_nodes)
    auto_ocr = label_chars < 20 or (has_webview and len(labeled) < 5)
    want_ocr = ocr_mode == "always" or (ocr_mode == "auto" and auto_ocr)

    png: bytes | None = screenshot
    ocr_nodes: list[UiNode] = []
    ocr_used = False
    if want_ocr:
        if png is None:
            try:
                png = adb.screencap()
            except AdbError:
                if ocr_mode == "always":
                    raise
                png = None
        if png:
            try:
                lines = ocr_png(
                    png,
                    lang=ocr_lang,
                    psm=ocr_psm,
                    min_confidence=min_confidence,
                )
                ocr_used = True
                ocr_nodes = [
                    UiNode(
                        source="ocr",
                        text=line.text,
                        class_name="",
                        bounds=line.bounds,
                        confidence=line.confidence,
                    )
                    for line in lines
                ]
                ocr_nodes.sort(key=lambda n: (n.bounds.top, n.bounds.left))
            except OcrError:
                if ocr_mode == "always":
                    raise
                ocr_nodes = []

    if png:
        width, height = png_size(png)
    elif width <= 0 or height <= 0:
        width, height = _parse_wm_size(adb.shell_text("wm size"))

    if not used_companion:
        package_fg, activity_fg = get_foreground(adb)
        package = package_fg or package
        activity = activity_fg
        density_dpi = screen_density_dpi(adb)
    elif not activity or activity.startswith("android."):
        package_fg, activity_fg = get_foreground(adb)
        if not package:
            package = package_fg
        if activity_fg:
            activity = activity_fg
        if density_dpi <= 0:
            density_dpi = screen_density_dpi(adb)
    nodes = [*a11y_nodes, *ocr_nodes]
    assign_refs(nodes)
    return Snapshot(
        serial=adb.serial,
        package=package,
        activity=activity,
        screen_width=width,
        screen_height=height,
        rotation=rotation,
        density_dpi=density_dpi,
        nodes=nodes,
        captured_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        ocr_used=ocr_used,
    )
