"""Background accessibility-event capture for transient UI changes (toasts)."""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
import subprocess
import threading
import time
from typing import Iterable

from .adb import Adb

_CATEGORY = {
    "TYPE_NOTIFICATION_STATE_CHANGED": "toast",
    "TYPE_WINDOW_STATE_CHANGED": "window",
    "TYPE_VIEW_TEXT_CHANGED": "text",
    "TYPE_WINDOW_CONTENT_CHANGED": "content",
    "TYPE_ANNOUNCEMENT": "announcement",
}


@dataclass
class UiEvent:
    event_type: str
    package: str = ""
    class_name: str = ""
    text: str = ""
    desc: str = ""
    timestamp_ms: int = 0
    raw: str = ""

    @property
    def category(self) -> str:
        return _CATEGORY.get(self.event_type, "event")

    @property
    def label(self) -> str:
        return self.text or self.desc

    def to_dict(self) -> dict[str, object]:
        return {
            "category": self.category,
            "type": self.event_type,
            "package": self.package,
            "class": self.class_name,
            "text": self.text,
            "desc": self.desc,
            "timestamp_ms": self.timestamp_ms,
        }


def _field(line: str, name: str) -> str:
    match = re.search(rf"(?<![A-Za-z]){name}:\s*(.*?)(?=;\s*[A-Za-z][A-Za-z0-9_]*:|;\s*recordCount:|\s*\]\s*$)", line)
    if not match:
        return ""
    value = match.group(1).strip()
    if value in {"null", "[]"}:
        return ""
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    return value.strip()


def parse_event_line(line: str) -> UiEvent | None:
    line = line.strip()
    if not line or "EventType:" not in line:
        return None
    type_match = re.search(r"EventType:\s*([A-Za-z0-9_]+)", line)
    if not type_match:
        return None
    time_match = re.search(r"EventTime:\s*(\d+)", line)
    package = _field(line, "PackageName")
    class_name = _field(line, "ClassName")
    text_match = re.search(r"(?<![A-Za-z])Text:\s*\[(.*?)\];", line)
    text = text_match.group(1).strip() if text_match else ""
    if text in {"[]", "null"}:
        text = ""
    desc_match = re.search(r"ContentDescription:\s*(.*?);", line)
    desc = desc_match.group(1).strip() if desc_match else ""
    if desc in {"[]", "null"}:
        desc = ""
    return UiEvent(
        event_type=type_match.group(1),
        package=package,
        class_name=class_name,
        text=text,
        desc=desc,
        timestamp_ms=int(time_match.group(1)) if time_match else 0,
        raw=line,
    )


def meaningful_events(events: Iterable[UiEvent], *, limit: int = 20) -> list[UiEvent]:
    out: list[UiEvent] = []
    seen: set[tuple[str, str, str]] = set()
    for event in events:
        if event.event_type not in _CATEGORY:
            continue
        if event.category == "toast" and not event.label:
            continue
        if event.category == "window" and not (event.label or event.class_name):
            continue
        if event.category in {"text", "content", "announcement"} and not event.label:
            continue
        key = (event.event_type, event.label, event.class_name)
        if key in seen:
            continue
        seen.add(key)
        out.append(event)
        if len(out) >= limit:
            break
    return out


def format_feedback(events: Iterable[UiEvent], *, watch_ms: int = 0) -> str:
    relevant = meaningful_events(events)
    if not relevant:
        return "feedback: no relevant UI/notification events observed"
    lines = [f"feedback: {len(relevant)} event(s)"]
    for event in relevant[:12]:
        detail = event.label or event.class_name or "(no text)"
        cls = ""
        if event.class_name:
            short = event.class_name.rsplit(".", 1)[-1]
            if short and short != "null":
                cls = f" ({short})"
        pkg = f" pkg={event.package}" if event.package else ""
        lines.append(
            f"  [{event.category}] {json.dumps(detail, ensure_ascii=False)}{cls}{pkg}"
        )
    return "\n".join(lines)


def events_from_records(records: Iterable[dict]) -> list[UiEvent]:
    events: list[UiEvent] = []
    for item in records:
        if not isinstance(item, dict):
            continue
        events.append(
            UiEvent(
                event_type=str(item.get("type", "")),
                package=str(item.get("package", "")),
                class_name=str(item.get("class", "")),
                text=str(item.get("text", "")),
                desc=str(item.get("desc", "")),
                timestamp_ms=int(item.get("timestamp_ms", 0) or 0),
            )
        )
    return events


class EventWatcher:
    """Runs `adb shell uiautomator events` and collects parsed events."""

    def __init__(self, adb: Adb) -> None:
        self.adb = adb
        self._proc: subprocess.Popen[str] | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._events: list[UiEvent] = []
        self._first = threading.Event()

    def start(self, *, timeout: float = 1.5) -> bool:
        cmd = [
            self.adb.adb_path,
            "-s",
            self.adb.serial,
            "shell",
            "uiautomator",
            "events",
        ]
        try:
            self._proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except OSError:
            self._proc = None
            return False
        self._thread = threading.Thread(target=self._read_loop, daemon=True)
        self._thread.start()
        self._first.wait(timeout)
        return self._proc is not None and self._proc.poll() is None

    def _read_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                parsed = parse_event_line(line)
                if parsed is not None:
                    with self._lock:
                        self._events.append(parsed)
                    self._first.set()
        finally:
            self._first.set()

    def clear(self) -> None:
        with self._lock:
            self._events.clear()

    def snapshot(self) -> list[UiEvent]:
        with self._lock:
            return list(self._events)

    def stop(self) -> list[UiEvent]:
        proc = self._proc
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2.0)
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        events = self.snapshot()
        self._proc = None
        self._thread = None
        return events


class FeedbackSession:
    """Collects transient UI events around a user action."""

    def __init__(self, adb: Adb, watch_ms: int) -> None:
        self.watch_ms = max(0, watch_ms)
        self.adb = adb
        self.companion = getattr(adb, "companion", None)
        self.watcher = (
            EventWatcher(adb)
            if self.watch_ms > 0 and self.companion is None
            else None
        )
        self.available = False
        self.cursor = 0
        self.before_package = ""
        self.after_package = ""

    def begin(self) -> None:
        if self.companion is not None:
            try:
                health = self.companion.health()
                self.before_package = str(health.get("package") or "")
            except Exception:  # noqa: BLE001
                pass
        if not self.before_package:
            try:
                from .cache import load_last_snapshot

                cached = load_last_snapshot(self.adb.serial)  # type: ignore[attr-defined]
                if cached is not None:
                    self.before_package = cached.package
            except Exception:  # noqa: BLE001
                pass
        if self.watch_ms <= 0:
            return
        if self.companion is not None:
            try:
                self.cursor = self.companion.peek_cursor()
                self.available = True
                return
            except Exception:  # noqa: BLE001 - fall back to device event process
                self.available = False
        if self.watcher is not None:
            self.available = self.watcher.start()
            if self.available:
                self.watcher.clear()

    def abort(self) -> None:
        if self.watcher is not None:
            self.watcher.stop()

    def finish(self) -> list[UiEvent]:
        if self.watch_ms <= 0:
            if self.companion is not None:
                try:
                    health = self.companion.health()
                    live_package = str(health.get("package") or "")
                    if live_package:
                        self.after_package = live_package
                except Exception:  # noqa: BLE001
                    pass
            return []
        if self.companion is not None and self.available:
            try:
                records = self.companion.events_since(self.cursor, self.watch_ms)
                events = events_from_records(records)
            except Exception:  # noqa: BLE001
                return []
        elif self.watcher is not None:
            if not self.available:
                self.watcher.stop()
                return []
            time.sleep(self.watch_ms / 1000.0)
            events = self.watcher.stop()
        else:
            return []
        package = self.before_package
        for event in events:
            if (
                event.event_type == "TYPE_WINDOW_STATE_CHANGED"
                and event.package
                and "inputmethod" not in event.package.lower()
            ):
                package = event.package
        if self.companion is not None:
            try:
                health = self.companion.health()
                live_package = str(health.get("package") or "")
                if live_package:
                    package = live_package
            except Exception:  # noqa: BLE001
                pass
        self.after_package = package
        return events
