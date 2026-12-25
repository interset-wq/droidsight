"""Optional OCR fallback using the local `tesseract` binary."""

from __future__ import annotations

import csv
import io
import os
import struct
import subprocess
import tempfile
import unicodedata
from dataclasses import dataclass

from .model import Bounds


class OcrError(RuntimeError):
    """Raised when OCR is requested but unavailable or fails."""


@dataclass
class OcrLine:
    text: str
    bounds: Bounds
    confidence: float


def png_size(data: bytes) -> tuple[int, int]:
    if len(data) < 24 or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("not a PNG image")
    width, height = struct.unpack(">II", data[16:24])
    return int(width), int(height)


def _is_cjk(ch: str) -> bool:
    if not ch:
        return False
    code = ord(ch)
    return (
        0x3400 <= code <= 0x9FFF
        or 0xF900 <= code <= 0xFAFF
        or 0x20000 <= code <= 0x2FA1F
        or 0x3040 <= code <= 0x30FF
        or 0xAC00 <= code <= 0xD7AF
    )


def _is_wordish(ch: str) -> bool:
    return ch.isalnum()


def join_ocr_tokens(tokens: list[str]) -> str:
    out = ""
    for token in tokens:
        token = token.strip()
        if not token:
            continue
        if not out:
            out = token
            continue
        prev = out[-1]
        cur = token[0]
        if _is_cjk(prev) and _is_cjk(cur):
            out += token
        elif cur in ",.;:!?)，。；：！？、)]}%" and not _is_wordish(cur):
            out += token
        elif prev in "([{（/-":
            out += token
        elif unicodedata.category(cur).startswith("P") and cur in "/-":
            out += token
        else:
            out += " " + token
    return out.strip()


def ocr_png(
    png_bytes: bytes,
    *,
    lang: str = "chi_sim+eng",
    psm: int = 3,
    min_confidence: float = 30.0,
) -> list[OcrLine]:
    """Run tesseract TSV OCR and group words into compact text lines."""
    if not png_bytes:
        return []
    env_lang = os.environ.get("DROIDSIGHT_OCR_LANG")
    if env_lang:
        lang = env_lang
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as handle:
        handle.write(png_bytes)
        path = handle.name
    try:
        output = _run_tesseract(path, lang, psm)
        if output is None and lang != "eng":
            output = _run_tesseract(path, "eng", psm)
            lang = "eng"
        if output is None:
            raise OcrError(
                f"tesseract failed with language {lang!r}; check installed "
                "languages (`tesseract --list-langs`) or pass --ocr-lang"
            )
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    return _parse_tsv(output, min_confidence=min_confidence)


def _run_tesseract(path: str, lang: str, psm: int) -> str | None:
    try:
        proc = subprocess.run(
            ["tesseract", path, "stdout", "-l", lang, "--psm", str(psm), "tsv"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
    except FileNotFoundError as exc:
        raise OcrError(
            "tesseract is not installed. Install tesseract-ocr and language "
            "data, or pass --ocr never."
        ) from exc
    if proc.returncode != 0:
        return None
    return proc.stdout


def _parse_tsv(tsv: str, *, min_confidence: float) -> list[OcrLine]:
    if not tsv.strip():
        return []
    grouped: dict[tuple[str, str, str], list[dict[str, str]]] = {}
    order: list[tuple[str, str, str]] = []
    reader = csv.DictReader(io.StringIO(tsv), delimiter="\t")
    for row in reader:
        if row.get("level") != "5":
            continue
        word = (row.get("text") or "").strip()
        if not word:
            continue
        try:
            conf = float(row.get("conf") or -1)
        except ValueError:
            conf = -1
        if conf < min_confidence:
            continue
        key = (
            row.get("block_num") or "0",
            row.get("par_num") or "0",
            row.get("line_num") or "0",
        )
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append(row)
    lines: list[OcrLine] = []
    for key in order:
        words = grouped[key]
        text = join_ocr_tokens([w.get("text", "") for w in words])
        if not text:
            continue
        try:
            left = min(int(w["left"]) for w in words)
            top = min(int(w["top"]) for w in words)
            right = max(int(w["left"]) + int(w["width"]) for w in words)
            bottom = max(int(w["top"]) + int(w["height"]) for w in words)
            confs = [float(w.get("conf") or 0) for w in words]
        except (KeyError, ValueError):
            continue
        bounds = Bounds(left, top, right, bottom)
        if not bounds.valid:
            continue
        lines.append(
            OcrLine(
                text=text,
                bounds=bounds,
                confidence=sum(confs) / len(confs) if confs else 0.0,
            )
        )
    return lines
