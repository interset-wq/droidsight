"""Small per-device cache for the last captured snapshot."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re

from .model import Snapshot


def cache_dir() -> Path:
    override = os.environ.get("DROIDSIGHT_CACHE_DIR")
    if override:
        root = Path(override)
    elif os.name == "nt":
        root = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "droidsight"
    elif os.uname().sysname == "Darwin":
        root = Path.home() / "Library" / "Caches" / "droidsight"
    else:
        root = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "droidsight"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _safe_serial(serial: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", serial) or "default"


def snapshot_path(serial: str) -> Path:
    folder = cache_dir() / "snapshots"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{_safe_serial(serial)}.json"


def load_last_snapshot(serial: str) -> Snapshot | None:
    path = snapshot_path(serial)
    if not path.exists():
        return None
    try:
        return Snapshot.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None


def save_last_snapshot(snapshot: Snapshot) -> Path:
    path = snapshot_path(snapshot.serial)
    path.write_text(
        json.dumps(snapshot.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def clear_last_snapshot(serial: str) -> None:
    try:
        snapshot_path(serial).unlink(missing_ok=True)
    except OSError:
        pass
