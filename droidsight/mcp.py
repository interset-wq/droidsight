"""Small stdio MCP server exposing droidsight tools (stdlib only)."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
from typing import Any, Callable

from . import __version__
from .adb import Adb
from .cli import (
    cmd_audit,
    cmd_events,
    cmd_find,
    cmd_input,
    cmd_key,
    cmd_launch,
    cmd_logs,
    cmd_scroll,
    cmd_skip,
    cmd_snapshot,
    cmd_state,
    cmd_stop,
    cmd_tap,
    cmd_wait,
)

TOOLS: list[dict[str, Any]] = [
    {
        "name": "android_state",
        "description": "Show current Android foreground package/activity, screen size, IME state and device info.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "android_snapshot",
        "description": (
            "Dump the current screen as a compact text accessibility tree with stable refs "
            "(e1, e2, ...). Falls back to OCR on WebView/Flutter surfaces without labels. "
            "Optional diff reports semantic changes since the previous snapshot."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ocr": {"type": "string", "enum": ["auto", "always", "never"], "default": "auto"},
                "ocr_lang": {"type": "string", "default": "chi_sim+eng"},
                "full_text": {"type": "boolean", "default": False},
                "include_bounds": {"type": "boolean", "default": True},
                "diff": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "android_find",
        "description": "Find accessibility/OCR elements by text, desc, id or class without tapping.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "text": {"type": "string"},
                "desc": {"type": "string"},
                "id": {"type": "string"},
                "class": {"type": "string"},
                "ocr": {"type": "string", "enum": ["auto", "always", "never"], "default": "auto"},
                "full_text": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "android_audit",
        "description": (
            "Heuristic layout/design audit of the current screen: dp sizes, touch "
            "targets below 48dp, partial overlaps, clipping, estimated text contrast "
            "from screenshot pixels, dominant palette and common left edges."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ocr": {"type": "string", "enum": ["auto", "always", "never"], "default": "auto"},
                "ocr_lang": {"type": "string", "default": "chi_sim+eng"},
                "min_touch_dp": {"type": "number", "default": 48.0},
                "min_contrast": {"type": "number", "default": 4.5},
                "large_contrast": {"type": "number", "default": 3.0},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "android_tap",
        "description": "Tap an element by query, text/desc/id/class, last-snapshot ref (e.g. e12), or raw x/y coordinates.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "ref": {"type": "string"},
                "text": {"type": "string"},
                "desc": {"type": "string"},
                "id": {"type": "string"},
                "class": {"type": "string"},
                "index": {"type": "integer"},
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "long": {"type": "boolean", "default": False},
                "ocr": {"type": "string", "enum": ["auto", "always", "never"], "default": "auto"},
                "settle_ms": {"type": "integer", "default": 250},
                "watch_ms": {"type": "integer", "default": 1500},
                "verify": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "android_input",
        "description": "Type printable ASCII text into the focused field; optional enter key.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "enter": {"type": "boolean", "default": False},
                "watch_ms": {"type": "integer", "default": 1500},
                "verify": {"type": "boolean", "default": False},
                "ocr": {"type": "string", "enum": ["auto", "always", "never"], "default": "auto"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "android_key",
        "description": "Send an Android key event by name (back/home/enter/del/tab/esc/...) or numeric keycode.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "key": {"type": "string"},
                "watch_ms": {"type": "integer", "default": 1500},
                "verify": {"type": "boolean", "default": False},
                "ocr": {"type": "string", "enum": ["auto", "always", "never"], "default": "auto"},
            },
            "required": ["key"],
            "additionalProperties": False,
        },
    },
    {
        "name": "android_skip_ad",
        "description": (
            "Detect an in-app ad/splash screen and tap its skip/close control, then "
            "report transient events and foreground app changes (auto-jump alert)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "watch_ms": {"type": "integer", "default": 1200},
                "verify": {"type": "boolean", "default": False},
                "ocr": {"type": "string", "enum": ["auto", "always", "never"], "default": "auto"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "android_events",
        "description": (
            "Listen to accessibility events for a few seconds and report transient "
            "toasts, window changes and text changes. Useful for catching messages "
            "that disappear before a screenshot/snapshot can see them."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "seconds": {"type": "number", "default": 3.0},
                "grep": {"type": "string"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "android_scroll",
        "description": "Scroll up/down/left/right on the screen or inside a matching/ref element.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
                "query": {"type": "string"},
                "ref": {"type": "string"},
                "text": {"type": "string"},
                "desc": {"type": "string"},
                "id": {"type": "string"},
                "class": {"type": "string"},
                "index": {"type": "integer"},
                "fraction": {"type": "number", "default": 0.65},
                "duration_ms": {"type": "integer", "default": 300},
            },
            "required": ["direction"],
            "additionalProperties": False,
        },
    },
    {
        "name": "android_wait",
        "description": "Poll the UI until a matching element appears (or disappears with gone=true).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "text": {"type": "string"},
                "desc": {"type": "string"},
                "id": {"type": "string"},
                "class": {"type": "string"},
                "gone": {"type": "boolean", "default": False},
                "timeout_ms": {"type": "integer", "default": 10000},
                "interval_ms": {"type": "integer", "default": 500},
                "ocr": {"type": "string", "enum": ["auto", "always", "never"], "default": "auto"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "android_logs",
        "description": "Read current app logcat (or crash buffer) filtered by pid/package.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "lines": {"type": "integer", "default": 80},
                "level": {"type": "string", "default": "V"},
                "grep": {"type": "string"},
                "package": {"type": "string"},
                "crash": {"type": "boolean", "default": False},
                "clear": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "android_launch",
        "description": "Launch an app by package or open a deeplink URI.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "package": {"type": "string"},
                "deeplink": {"type": "string"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "android_stop",
        "description": "Force-stop an app (defaults to foreground app if package is omitted).",
        "inputSchema": {
            "type": "object",
            "properties": {"package": {"type": "string"}},
            "additionalProperties": False,
        },
    },
]


def _ns(**kwargs: Any) -> argparse.Namespace:
    return argparse.Namespace(**kwargs)


def _run(
    fn: Callable[[argparse.Namespace, Adb], int],
    args: argparse.Namespace,
    adb: Adb,
) -> dict[str, Any]:
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = fn(args, adb)
    text = out.getvalue()
    if err.getvalue():
        text = (text + err.getvalue()).strip()
    result: dict[str, Any] = {
        "content": [{"type": "text", "text": text.strip() or f"(exit {code})"}]
    }
    if code != 0 and fn is not cmd_find and fn is not cmd_wait:
        result["isError"] = True
    return result


def _call_tool(adb: Adb, name: str, args: dict[str, Any]) -> dict[str, Any]:
    ocr = args.get("ocr", "auto")
    ocr_lang = args.get("ocr_lang", "chi_sim+eng")
    if name == "android_state":
        return _run(cmd_state, _ns(json=False), adb)
    if name == "android_snapshot":
        return _run(
            cmd_snapshot,
            _ns(
                ocr=ocr,
                ocr_lang=ocr_lang,
                ocr_psm=3,
                json=False,
                full_text=bool(args.get("full_text", False)),
                no_bounds=not bool(args.get("include_bounds", True)),
                diff=bool(args.get("diff", False)),
            ),
            adb,
        )
    if name == "android_find":
        args_ns = _ns(
            ocr=ocr,
            ocr_lang=ocr_lang,
            ocr_psm=3,
            query=args.get("query"),
            text=args.get("text"),
            desc=args.get("desc"),
            resource_id=args.get("id"),
            class_name=args.get("class"),
            json=False,
            full_text=bool(args.get("full_text", False)),
        )
        return _run(cmd_find, args_ns, adb)
    if name == "android_audit":
        return _run(
            cmd_audit,
            _ns(
                ocr=ocr,
                ocr_lang=ocr_lang,
                ocr_psm=3,
                json=False,
                min_touch_dp=float(args.get("min_touch_dp", 48.0)),
                min_contrast=float(args.get("min_contrast", 4.5)),
                large_text_contrast=float(args.get("large_contrast", 3.0)),
            ),
            adb,
        )
    if name == "android_tap":
        return _run(
            cmd_tap,
            _ns(
                ocr=ocr,
                ocr_lang=ocr_lang,
                ocr_psm=3,
                query=args.get("query"),
                ref=args.get("ref"),
                text=args.get("text"),
                desc=args.get("desc"),
                resource_id=args.get("id"),
                class_name=args.get("class"),
                index=args.get("index"),
                x=args.get("x"),
                y=args.get("y"),
                long=bool(args.get("long", False)),
                settle_ms=int(args.get("settle_ms", 250)),
                watch_ms=int(args.get("watch_ms", 1500)),
                verify=bool(args.get("verify", False)),
            ),
            adb,
        )
    if name == "android_input":
        if args.get("text") is None and not args.get("enter", False):
            raise ValueError("provide text or enter=true")
        return _run(
            cmd_input,
            _ns(
                ocr=ocr,
                ocr_lang=ocr_lang,
                ocr_psm=3,
                text=args.get("text"),
                enter=bool(args.get("enter", False)),
                watch_ms=int(args.get("watch_ms", 1500)),
                verify=bool(args.get("verify", False)),
            ),
            adb,
        )
    if name == "android_key":
        return _run(
            cmd_key,
            _ns(
                ocr=ocr,
                ocr_lang=ocr_lang,
                ocr_psm=3,
                key=str(args.get("key", "")),
                watch_ms=int(args.get("watch_ms", 1500)),
                verify=bool(args.get("verify", False)),
            ),
            adb,
        )
    if name == "android_skip_ad":
        return _run(
            cmd_skip,
            _ns(
                ocr=ocr,
                ocr_lang=ocr_lang,
                ocr_psm=3,
                watch_ms=int(args.get("watch_ms", 1200)),
                verify=bool(args.get("verify", False)),
            ),
            adb,
        )
    if name == "android_events":
        return _run(
            cmd_events,
            _ns(
                seconds=float(args.get("seconds", 3.0)),
                grep=args.get("grep"),
                json=False,
            ),
            adb,
        )
    if name == "android_scroll":
        return _run(
            cmd_scroll,
    cmd_skip,
            _ns(
                ocr=ocr,
                ocr_lang=ocr_lang,
                ocr_psm=3,
                query=args.get("query"),
                text=args.get("text"),
                desc=args.get("desc"),
                resource_id=args.get("id"),
                class_name=args.get("class"),
                ref=args.get("ref"),
                index=args.get("index"),
                direction=args.get("direction"),
                fraction=float(args.get("fraction", 0.65)),
                duration_ms=int(args.get("duration_ms", 300)),
            ),
            adb,
        )
    if name == "android_wait":
        return _run(
            cmd_wait,
            _ns(
                ocr=ocr,
                ocr_lang=ocr_lang,
                ocr_psm=3,
                query=args.get("query"),
                text=args.get("text"),
                desc=args.get("desc"),
                resource_id=args.get("id"),
                class_name=args.get("class"),
                gone=bool(args.get("gone", False)),
                timeout_ms=int(args.get("timeout_ms", 10000)),
                interval_ms=int(args.get("interval_ms", 500)),
            ),
            adb,
        )
    if name == "android_logs":
        return _run(
            cmd_logs,
            _ns(
                lines=int(args.get("lines", 80)),
                level=str(args.get("level", "V")),
                grep=args.get("grep"),
                package=args.get("package"),
                crash=bool(args.get("crash", False)),
                clear=bool(args.get("clear", False)),
            ),
            adb,
        )
    if name == "android_launch":
        return _run(
            cmd_launch,
            _ns(package=args.get("package"), deeplink=args.get("deeplink")),
            adb,
        )
    if name == "android_stop":
        return _run(cmd_stop, _ns(package=args.get("package")), adb)
    raise ValueError(f"unknown tool: {name}")


def _send(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def serve_mcp(adb: Adb) -> None:
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            _send(
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": "Parse error"},
                }
            )
            continue
        if not isinstance(message, dict):
            continue
        if "id" not in message:
            continue
        msg_id = message.get("id")
        method = message.get("method")
        params = message.get("params") or {}
        try:
            if method == "initialize":
                result: dict[str, Any] = {
                    "protocolVersion": params.get("protocolVersion", "2024-11-05"),
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "droidsight", "version": __version__},
                }
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                tool_name = params.get("name")
                tool_args = params.get("arguments") or {}
                if not isinstance(tool_args, dict):
                    raise ValueError("arguments must be an object")
                result = _call_tool(adb, str(tool_name), tool_args)
            elif method == "ping":
                result = {}
            else:
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "error": {"code": -32601, "message": f"Method not found: {method}"},
                    }
                )
                continue
            _send({"jsonrpc": "2.0", "id": msg_id, "result": result})
        except Exception as exc:  # noqa: BLE001 - JSON-RPC should report tool failures
            if method == "tools/call":
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "result": {
                            "content": [{"type": "text", "text": f"error: {exc}"}],
                            "isError": True,
                        },
                    }
                )
            else:
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "error": {"code": -32603, "message": str(exc)},
                    }
                )
