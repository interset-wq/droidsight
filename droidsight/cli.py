"""Command-line interface for droidsight."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import time

from . import __version__
from .actions import (
    SelectionError,
    clear_app_logs,
    input_text,
    launch_app,
    open_deeplink,
    press_key,
    resolve_launcher_activity,
    resolve_node,
    resolve_ref,
    scroll_region,
    swipe,
    tap,
)
from .adb import Adb, AdbError
from .analyze import audit_snapshot
from .ads import classify_screen, find_dismiss_targets
from .cache import clear_last_snapshot, cache_dir, load_last_snapshot, save_last_snapshot
from .events import (
    EventWatcher,
    FeedbackSession,
    events_from_records,
    format_feedback,
    meaningful_events,
)
from .companion import (
    CompanionClient,
    CompanionError,
    agent_status,
    disable_agent,
    install_agent,
    uninstall_agent,
)
from .device import (
    SnapshotError,
    capture_snapshot,
    get_device_info,
    get_foreground,
    screen_size,
)
from .model import Snapshot
from .ocr import OcrError
from .ui import (
    diff_snapshots,
    find_matches,
    format_diff,
    format_node,
    format_snapshot,
)


def _add_snapshot_opts(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--ocr",
        choices=["auto", "always", "never"],
        default="auto",
        help="OCR fallback mode (default: auto when a11y labels are missing)",
    )
    parser.add_argument("--ocr-lang", default="chi_sim+eng", help="tesseract languages")
    parser.add_argument("--ocr-psm", type=int, default=3, help="tesseract page segmentation mode")


def _add_selector_opts(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("query", nargs="?", help="text/desc/id/class substring (exact wins)")
    parser.add_argument("--text", help="match text field")
    parser.add_argument("--desc", help="match content-description")
    parser.add_argument("--id", dest="resource_id", help="match resource-id (full or suffix)")
    parser.add_argument("--class", dest="class_name", help="match view class")


def _capture(
    args: argparse.Namespace,
    adb: Adb,
    *,
    ocr: str | None = None,
    screenshot: bytes | None = None,
) -> Snapshot:
    return capture_snapshot(
        adb,
        ocr_mode=ocr or getattr(args, "ocr", "auto"),
        ocr_lang=getattr(args, "ocr_lang", "chi_sim+eng"),
        ocr_psm=getattr(args, "ocr_psm", 3),
        screenshot=screenshot,
    )


def _verify_after_action(args: argparse.Namespace, adb: Adb) -> None:
    snap_args = argparse.Namespace(
        ocr=getattr(args, "ocr", "auto"),
        ocr_lang=getattr(args, "ocr_lang", "chi_sim+eng"),
        ocr_psm=getattr(args, "ocr_psm", 3),
        json=False,
        full_text=False,
        no_bounds=False,
        dp=False,
        diff=True,
    )
    cmd_snapshot(snap_args, adb)


def _do_action(
    args: argparse.Namespace,
    adb: Adb,
    action,
    result_text: str,
) -> int:
    watch_ms = int(getattr(args, "watch_ms", 0) or 0)
    session = FeedbackSession(adb, watch_ms)
    session.begin()
    try:
        action()
    except Exception:
        session.abort()
        raise
    events = session.finish()
    print(result_text)
    if watch_ms > 0:
        if not session.available:
            print("feedback: event watcher unavailable")
        else:
            print(format_feedback(events))
    if (
        session.before_package
        and session.after_package
        and session.before_package != session.after_package
    ):
        print(
            "ALERT: foreground app changed: "
            f"{session.before_package} -> {session.after_package} "
            "(possible ad/auto-jump)"
        )
    if getattr(args, "verify", False):
        _verify_after_action(args, adb)
    return 0


def _print_snapshot_text(
    snapshot: Snapshot,
    *,
    full_text: bool = False,
    include_bounds: bool = True,
    show_dp: bool = False,
) -> None:
    print(
        format_snapshot(
            snapshot,
            full_text=full_text,
            include_bounds=include_bounds,
            show_dp=show_dp,
        )
    )


def cmd_state(args: argparse.Namespace, adb: Adb) -> int:
    info = get_device_info(adb)
    if args.json:
        print(json.dumps(asdict(info), ensure_ascii=False, indent=2))
    else:
        print(info.to_text())
    return 0


def cmd_snapshot(args: argparse.Namespace, adb: Adb) -> int:
    previous = load_last_snapshot(adb.serial)
    snapshot = _capture(args, adb)
    insight = classify_screen(snapshot)
    save_last_snapshot(snapshot)
    changed = (
        previous is not None
        and bool(previous.package)
        and bool(snapshot.package)
        and previous.package != snapshot.package
    )
    if args.json:
        payload = snapshot.to_dict()
        payload["insight"] = insight.to_dict()
        if changed:
            payload["foreground_changed"] = {
                "from": previous.package,
                "to": snapshot.package,
            }
        if args.diff and previous is not None:
            payload["diff"] = diff_snapshots(previous, snapshot)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    lines = format_snapshot(
        snapshot,
        full_text=args.full_text,
        include_bounds=not args.no_bounds,
        show_dp=bool(getattr(args, "dp", False)),
    ).splitlines()
    if lines:
        print(lines[0])
    print(insight.to_text())
    if changed:
        print(
            "warning: foreground app changed since last snapshot: "
            f"{previous.package} -> {snapshot.package} "
            "(possible ad/auto-jump; current screen shown above)"
        )
    if len(lines) > 1:
        print("\n".join(lines[1:]))
    if args.diff:
        if previous is None:
            print("diff: no previous snapshot cached")
        else:
            print(format_diff(diff_snapshots(previous, snapshot)))
    return 0


def cmd_find(args: argparse.Namespace, adb: Adb) -> int:
    has_selector = any(
        v is not None
        for v in (args.query, args.text, args.desc, args.resource_id, args.class_name)
    )
    if not has_selector:
        raise SelectionError(
            "provide a query or at least one of --text/--desc/--id/--class"
        )
    snapshot = _capture(args, adb)
    matches = find_matches(
        snapshot,
        query=args.query,
        text=args.text,
        desc=args.desc,
        resource_id=args.resource_id,
        class_name=args.class_name,
    )
    if not matches and args.ocr != "never":
        snapshot = _capture(args, adb, ocr="always")
        matches = find_matches(
            snapshot,
            query=args.query,
            text=args.text,
            desc=args.desc,
            resource_id=args.resource_id,
            class_name=args.class_name,
        )
    if args.json:
        print(
            json.dumps(
                [n.to_dict() for n in matches],
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        header = (
            f"matches={len(matches)} · "
            f"{snapshot.package}/{snapshot.activity} · "
            f"{snapshot.screen_width}x{snapshot.screen_height}"
        )
        print(header)
        density = snapshot.density_dpi if getattr(args, "dp", False) else 0
        for node in matches:
            print(format_node(node, full_text=args.full_text, density_dpi=density))
    return 0 if matches else 1


def cmd_audit(args: argparse.Namespace, adb: Adb) -> int:
    png = adb.screencap()
    snapshot = _capture(args, adb, screenshot=png)
    report = audit_snapshot(
        snapshot,
        png,
        min_touch_dp=args.min_touch_dp,
        min_contrast=args.min_contrast,
        large_text_contrast=args.large_text_contrast,
    )
    insight = classify_screen(snapshot)
    if args.json:
        payload = report.to_dict()
        payload["insight"] = insight.to_dict()
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(report.to_text())
        if insight.kind != "app":
            print(insight.to_text())
    return 0


def cmd_tap(args: argparse.Namespace, adb: Adb) -> int:
    pre_snapshot = None
    resolved_node = None
    if args.x is not None or args.y is not None:
        if args.x is None or args.y is None:
            raise SelectionError("--x and --y must be used together")
        cx, cy = args.x, args.y
        result_text = f"tapped center=({cx},{cy})"
    elif args.ref:
        node = resolve_ref(adb, args.ref)
        resolved_node = node
        cx, cy = node.bounds.center
        result_text = f"tapped {format_node(node)}"
    else:
        has_selector = any(
            v is not None
            for v in (args.query, args.text, args.desc, args.resource_id, args.class_name)
        )
        if not has_selector:
            raise SelectionError("specify a query, --ref, or --x/--y")
        node, pre_snapshot = resolve_node(
            adb,
            query=args.query,
            text=args.text,
            desc=args.desc,
            resource_id=args.resource_id,
            class_name=args.class_name,
            index=args.index,
            ocr_mode=args.ocr,
            ocr_lang=args.ocr_lang,
        )
        resolved_node = node
        cx, cy = node.bounds.center
        result_text = f"tapped {format_node(node)}"
    if args.verify and pre_snapshot is not None:
        save_last_snapshot(pre_snapshot)
    return _do_action(
        args,
        adb,
        lambda: tap(
            adb,
            cx,
            cy,
            long=args.long,
            settle_ms=args.settle_ms,
            node=resolved_node,
        ),
        result_text,
    )


def cmd_input(args: argparse.Namespace, adb: Adb) -> int:
    if args.text is None and not args.enter:
        raise ValueError("provide text or --enter")
    if args.text is not None:
        text = args.text
        enter = args.enter
        return _do_action(
            args,
            adb,
            lambda: input_text(adb, text, enter=enter),
            f"input: {text!r}{' + enter' if enter else ''}",
        )
    return _do_action(args, adb, lambda: press_key(adb, "enter"), "key: enter")


def cmd_key(args: argparse.Namespace, adb: Adb) -> int:
    key = args.key
    return _do_action(
        args,
        adb,
        lambda: press_key(adb, key),
        f"key: {key}",
    )


def cmd_events(args: argparse.Namespace, adb: Adb) -> int:
    wait_ms = int(max(0.1, args.seconds) * 1000)
    raw_events = None
    companion = getattr(adb, "companion", None)
    if companion is not None:
        try:
            cursor = companion.peek_cursor()
            raw_events = events_from_records(
                companion.events_since(cursor, wait_ms)
            )
        except Exception:  # noqa: BLE001 - fall back to uiautomator events
            raw_events = None
    if raw_events is None:
        watcher = EventWatcher(adb)
        if not watcher.start():
            watcher.stop()
            raise RuntimeError("unable to start Android event watcher")
        watcher.clear()
        time.sleep(max(0.1, args.seconds))
        raw_events = watcher.stop()
    events = meaningful_events(raw_events)
    if args.grep:
        needle = args.grep.casefold()
        events = [
            e
            for e in events
            if needle
            in (
                f"{e.label} {e.desc} {e.class_name} {e.package} {e.event_type}"
            ).casefold()
        ]
    if args.json:
        print(json.dumps([e.to_dict() for e in events], ensure_ascii=False, indent=2))
        return 0
    if not events:
        print("events: none")
        return 0
    print(f"events: {len(events)}")
    for event in events[:30]:
        detail = event.label or event.class_name or "(no text)"
        short_class = event.class_name.rsplit(".", 1)[-1] if event.class_name else ""
        suffix = f" ({short_class})" if short_class and short_class != "null" else ""
        print(
            f"  [{event.category}] {json.dumps(detail, ensure_ascii=False)}{suffix}"
        )
    return 0


def cmd_skip(args: argparse.Namespace, adb: Adb) -> int:
    snapshot = _capture(args, adb)
    insight = classify_screen(snapshot)
    targets = find_dismiss_targets(snapshot, insight)
    if not targets and getattr(args, "ocr", "auto") != "never":
        snapshot = _capture(args, adb, ocr="always")
        insight = classify_screen(snapshot)
        targets = find_dismiss_targets(snapshot, insight)
    if not targets:
        print(
            f"no ad/skip control found (screen insight: {insight.kind}, "
            f"score={insight.score})"
        )
        return 1
    target = targets[0]
    cx, cy = target.bounds.center
    result_text = f"skipped {format_node(target)}"
    return _do_action(
        args,
        adb,
        lambda: tap(adb, cx, cy, long=False, settle_ms=0, node=target),
        result_text,
    )


def cmd_scroll(args: argparse.Namespace, adb: Adb) -> int:
    has_selector = any(
        v is not None
        for v in (
            args.query,
            args.text,
            args.desc,
            args.resource_id,
            args.class_name,
            args.ref,
        )
    )
    if args.ref:
        node = resolve_ref(adb, args.ref)
        bounds = (
            node.bounds.left,
            node.bounds.top,
            node.bounds.right,
            node.bounds.bottom,
        )
        label = format_node(node)
    elif has_selector:
        node, _ = resolve_node(
            adb,
            query=args.query,
            text=args.text,
            desc=args.desc,
            resource_id=args.resource_id,
            class_name=args.class_name,
            index=args.index,
            ocr_mode=args.ocr,
            ocr_lang=args.ocr_lang,
        )
        bounds = (
            node.bounds.left,
            node.bounds.top,
            node.bounds.right,
            node.bounds.bottom,
        )
        label = format_node(node)
    else:
        width, height = screen_size(adb)
        bounds = (0, 0, width, height)
        label = f"screen {width}x{height}"
    coords = scroll_region(
        adb,
        args.direction,
        bounds,
        fraction=args.fraction,
        duration_ms=args.duration_ms,
    )
    print(f"scrolled {args.direction} on {label} swipe={coords}")
    return 0


def cmd_swipe(args: argparse.Namespace, adb: Adb) -> int:
    swipe(adb, args.x1, args.y1, args.x2, args.y2, duration_ms=args.duration_ms)
    print(f"swiped ({args.x1},{args.y1})->({args.x2},{args.y2})")
    return 0


def cmd_wait(args: argparse.Namespace, adb: Adb) -> int:
    has_selector = any(
        v is not None
        for v in (args.query, args.text, args.desc, args.resource_id, args.class_name)
    )
    if not has_selector:
        raise SelectionError(
            "provide a query or at least one of --text/--desc/--id/--class"
        )
    start = time.monotonic()
    deadline = start + args.timeout_ms / 1000.0
    last_snapshot: Snapshot | None = None
    while True:
        snapshot = _capture(args, adb)
        last_snapshot = snapshot
        matches = find_matches(
            snapshot,
            query=args.query,
            text=args.text,
            desc=args.desc,
            resource_id=args.resource_id,
            class_name=args.class_name,
        )
        if matches and not args.gone:
            elapsed = (time.monotonic() - start) * 1000
            print(f"matched after {elapsed:.0f}ms: {format_node(matches[0])}")
            return 0
        if not matches and args.gone:
            elapsed = (time.monotonic() - start) * 1000
            print(f"gone after {elapsed:.0f}ms")
            return 0
        now = time.monotonic()
        if now >= deadline:
            state = "still present" if matches else "not found"
            elapsed = (now - start) * 1000
            screen = ""
            if last_snapshot is not None:
                screen = (
                    f" on {last_snapshot.package}/{last_snapshot.activity}"
                    f" ({len(last_snapshot.nodes)} nodes)"
                )
            print(
                f"wait timed out after {elapsed:.0f}ms: target {state}{screen}",
                file=os.sys.stderr,
            )
            return 1
        time.sleep(max(0.05, args.interval_ms / 1000.0))


def cmd_logs(args: argparse.Namespace, adb: Adb) -> int:
    if args.clear:
        clear_app_logs(adb)
        print("logs cleared")
        return 0
    if args.crash:
        command = f"logcat -b crash -d -v threadtime -t {args.lines}"
    else:
        package = args.package
        if not package:
            package, _ = get_foreground(adb)
        pid = ""
        if package:
            try:
                pid = adb.shell_text(f"pidof {package}").strip()
            except AdbError:
                pid = ""
        level = args.level.upper()
        level_spec = shlex.quote(f"*:{level}")
        if pid and " " not in pid:
            command = (
                f"logcat -d -v threadtime -t {args.lines} --pid={pid} "
                f"{level_spec}"
            )
        elif package:
            command = (
                f"logcat -d -v threadtime -t {args.lines} {level_spec} "
                f"| grep -i {shlex.quote(package)}"
            )
        else:
            command = f"logcat -d -v threadtime -t {args.lines} {level_spec}"
    try:
        output = adb.shell_text(command)
    except AdbError:
        # `--pid` is unavailable on some old Android versions.
        command = f"logcat -d -v threadtime -t {args.lines}"
        output = adb.shell_text(command)
    lines = output.splitlines()
    if args.grep:
        needle = args.grep.lower()
        lines = [line for line in lines if needle in line.lower()]
    if args.lines > 0:
        lines = lines[-args.lines :]
    print("\n".join(lines) if lines else "(no matching log lines)")
    return 0


def cmd_launch(args: argparse.Namespace, adb: Adb) -> int:
    if args.deeplink:
        open_deeplink(adb, args.deeplink)
        clear_last_snapshot(adb.serial)
        print(f"opened deeplink: {args.deeplink}")
        return 0
    package = args.package
    if not package:
        package, _ = get_foreground(adb)
    if not package:
        raise ValueError("provide a package name or --deeplink URI")
    component = launch_app(adb, package)
    clear_last_snapshot(adb.serial)
    print(f"launched {component}")
    return 0


def cmd_stop(args: argparse.Namespace, adb: Adb) -> int:
    package = args.package
    if not package:
        package, _ = get_foreground(adb)
    if not package:
        raise ValueError("provide a package name")
    adb.shell(f"am force-stop {package}")
    clear_last_snapshot(adb.serial)
    print(f"stopped {package}")
    return 0


def _annotate_screenshot(png: bytes, snapshot: Snapshot) -> bytes:
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as exc:
        raise RuntimeError(
            "annotated screenshots require Pillow (`pip install pillow`)"
        ) from exc
    image = Image.open(io.BytesIO(png)).convert("RGB")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default()
    for node in snapshot.nodes:
        b = node.bounds
        if node.source == "ocr":
            color = (255, 140, 0)
        elif node.clickable or node.editable:
            color = (0, 160, 255)
        else:
            color = (40, 200, 90)
        draw.rectangle([b.left, b.top, b.right, b.bottom], outline=color, width=3)
        tag = node.ref
        text_box = draw.textbbox((0, 0), tag, font=font)
        tw = text_box[2] - text_box[0]
        th = text_box[3] - text_box[1]
        tx = min(max(0, b.left), max(0, image.width - tw - 4))
        ty = min(max(0, b.top - th - 4), max(0, image.height - th - 4))
        draw.rectangle([tx, ty, tx + tw + 4, ty + th + 4], fill=color)
        draw.text((tx + 2, ty + 2), tag, fill=(0, 0, 0), font=font)
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def cmd_screenshot(args: argparse.Namespace, adb: Adb) -> int:
    output_path = Path(args.output) if args.output else None
    if output_path is None:
        folder = cache_dir() / "screenshots"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        output_path = folder / f"{adb.serial}-{stamp}.png"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    png = adb.screencap()
    output_path.write_bytes(png)
    print(f"screenshot: {output_path}")
    if args.annotate:
        snapshot = _capture(args, adb)
        annotated_path = output_path.with_name(
            output_path.stem + ".annotated.png"
        )
        annotated_path.write_bytes(_annotate_screenshot(png, snapshot))
        print(f"annotated: {annotated_path}")
        print(
            f"boxes: {len(snapshot.nodes)} · "
            f"{snapshot.package}/{snapshot.activity} · "
            f"{snapshot.screen_width}x{snapshot.screen_height}"
        )
    return 0


def cmd_doctor(args: argparse.Namespace, adb: Adb) -> int:
    problems = 0
    print(f"droidsight {__version__}")
    if shutil.which(adb.adb_path) or Path(adb.adb_path).exists():
        print(f"adb: {adb.adb_path} ok")
    else:
        print(f"adb: {adb.adb_path} NOT FOUND")
        problems += 1
    try:
        devices = adb.list_devices()
        print(f"devices: {len(devices)}")
        for serial, state, model in devices:
            print(f"  {serial} {state} {model}".rstrip())
    except AdbError as exc:
        print(f"devices: error: {exc}")
        problems += 1
    if getattr(adb, "companion", None) is not None:
        print("agent: connected (fast accessibility snapshot/actions/events)")
    else:
        print(
            "agent: not connected (optional; run `droidsight agent install`; "
            "fallback uses uiautomator/input)"
        )
    if shutil.which("tesseract"):
        print("tesseract: ok")
    else:
        print("tesseract: not installed (OCR fallback disabled)")
    try:
        import PIL  # type: ignore

        print(f"pillow: ok ({PIL.__version__})")
    except ImportError:
        print("pillow: not installed (annotated screenshots disabled)")
    return 1 if problems else 0


def cmd_agent(args: argparse.Namespace, adb: Adb) -> int:
    action = args.agent_action
    if action == "install":
        install_agent(adb)
        status = agent_status(adb)
        print(
            f"agent installed: {status['package']} · "
            f"enabled={status['enabled']} · connected={status['connected']}"
        )
        if status["connected"]:
            print("fast accessibility engine is ready")
        else:
            print(
                "installed, but the accessibility service is not connected yet; "
                "check Settings → Accessibility → droidsight UI agent"
            )
        return 0
    if action == "disable":
        disable_agent(adb)
        print("agent accessibility service disabled")
        return 0
    if action == "uninstall":
        uninstall_agent(adb)
        print("agent uninstalled")
        return 0
    status = agent_status(adb)
    print(
        f"package: {status['package']}\n"
        f"installed: {'yes' if status['installed'] else 'no'}\n"
        f"enabled: {'yes' if status['enabled'] else 'no'}\n"
        f"connected: {'yes' if status['connected'] else 'no'}\n"
        f"apk: {status['apk']}"
    )
    return 0


def _attach_companion(adb: Adb, mode: str):
    if mode == "adb":
        return None
    client = None
    try:
        client = CompanionClient.try_connect(adb)
    except AdbError:
        client = None
    if client is not None:
        adb.companion = client
        return client
    if mode == "agent":
        raise CompanionError(
            "on-device agent is not reachable. Run `droidsight agent status` "
            "or `droidsight agent install` first."
        )
    return None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="droidsight",
        description=(
            "Text-first Android UI inspection and control for agents. "
            "Combines accessibility trees, OCR fallback, deterministic selectors, "
            "wait/diff and logs."
        ),
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("-s", "--serial", help="device serial (or ANDROID_SERIAL)")
    parser.add_argument(
        "--engine",
        choices=["auto", "adb", "agent"],
        default=os.environ.get("DROIDSIGHT_ENGINE", "auto"),
        help="UI engine: auto prefers the on-device accessibility agent when "
        "connected, adb forces uiautomator/input (default: auto)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("state", help="show foreground app, activity and device info")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_state)

    p = sub.add_parser("snapshot", help="dump current UI as a compact text tree")
    _add_snapshot_opts(p)
    p.add_argument("--json", action="store_true", help="emit JSON")
    p.add_argument("--full-text", action="store_true", help="do not truncate long text")
    p.add_argument("--no-bounds", action="store_true", help="omit bounds column")
    p.add_argument("--diff", action="store_true", help="show semantic diff vs previous snapshot")
    p.add_argument("--dp", action="store_true", help="append element size in dp")
    p.set_defaults(func=cmd_snapshot)

    p = sub.add_parser("find", help="find matching elements without tapping")
    _add_snapshot_opts(p)
    _add_selector_opts(p)
    p.add_argument("--json", action="store_true")
    p.add_argument("--full-text", action="store_true")
    p.add_argument("--dp", action="store_true", help="append element size in dp")
    p.set_defaults(func=cmd_find)

    p = sub.add_parser(
        "audit",
        help="layout/design heuristic audit (touch targets, overlap, contrast, margins)",
    )
    _add_snapshot_opts(p)
    p.add_argument("--json", action="store_true")
    p.add_argument("--min-touch-dp", type=float, default=48.0)
    p.add_argument("--min-contrast", type=float, default=4.5)
    p.add_argument("--large-contrast", dest="large_text_contrast", type=float, default=3.0)
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser("tap", help="tap an element or coordinates")
    _add_snapshot_opts(p)
    _add_selector_opts(p)
    p.add_argument("--ref", help="element ref from last snapshot (e.g. e12)")
    p.add_argument("--index", type=int, help="0-based match index when ambiguous")
    p.add_argument("--x", type=int)
    p.add_argument("--y", type=int)
    p.add_argument("--long", action="store_true", help="long press")
    p.add_argument("--settle-ms", type=int, default=250)
    p.add_argument(
        "--watch-ms",
        type=int,
        default=1500,
        help="capture transient toasts/events after action (0 disables)",
    )
    p.add_argument(
        "--verify",
        action="store_true",
        help="capture snapshot and show semantic diff after action",
    )
    p.set_defaults(func=cmd_tap)

    p = sub.add_parser("input", help="type ASCII text into focused field")
    p.add_argument("text", nargs="?")
    p.add_argument("--enter", action="store_true", help="press enter after text")
    _add_snapshot_opts(p)
    p.add_argument("--watch-ms", type=int, default=1500)
    p.add_argument("--verify", action="store_true")
    p.set_defaults(func=cmd_input)

    p = sub.add_parser("key", help="send an Android key event")
    p.add_argument("key", help="name (back/home/enter/...) or numeric keycode")
    _add_snapshot_opts(p)
    p.add_argument("--watch-ms", type=int, default=1500)
    p.add_argument("--verify", action="store_true")
    p.set_defaults(func=cmd_key)

    p = sub.add_parser(
        "events",
        help="listen for accessibility events (transient toasts, window/text changes)",
    )
    p.add_argument("--seconds", type=float, default=3.0)
    p.add_argument("--grep", help="filter output by substring")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_events)

    p = sub.add_parser(
        "skip",
        help="detect an ad/splash skip or close control and tap it",
    )
    _add_snapshot_opts(p)
    p.add_argument("--watch-ms", type=int, default=1200)
    p.add_argument("--verify", action="store_true")
    p.set_defaults(func=cmd_skip)

    p = sub.add_parser("scroll", help="swipe to scroll a screen or element")
    p.add_argument("direction", choices=["up", "down", "left", "right"])
    _add_snapshot_opts(p)
    _add_selector_opts(p)
    p.add_argument("--ref", help="element ref from last snapshot")
    p.add_argument("--index", type=int)
    p.add_argument("--fraction", type=float, default=0.65)
    p.add_argument("--duration-ms", type=int, default=300)
    p.set_defaults(func=cmd_scroll)

    p = sub.add_parser("swipe", help="raw coordinate swipe")
    p.add_argument("x1", type=int)
    p.add_argument("y1", type=int)
    p.add_argument("x2", type=int)
    p.add_argument("y2", type=int)
    p.add_argument("--duration-ms", type=int, default=300)
    p.set_defaults(func=cmd_swipe)

    p = sub.add_parser("wait", help="wait until an element appears or disappears")
    _add_snapshot_opts(p)
    _add_selector_opts(p)
    p.add_argument("--gone", action="store_true", help="wait for absence")
    p.add_argument("--timeout-ms", type=int, default=10000)
    p.add_argument("--interval-ms", type=int, default=500)
    p.set_defaults(func=cmd_wait)

    p = sub.add_parser("logs", help="read current app logcat or crash buffer")
    p.add_argument("--lines", type=int, default=80)
    p.add_argument("--level", default="V", help="logcat level V/D/I/W/E/F")
    p.add_argument("--grep", help="filter lines by substring (case-insensitive)")
    p.add_argument("--package", help="package to filter (default: foreground app)")
    p.add_argument("--crash", action="store_true", help="read crash buffer")
    p.add_argument("--clear", action="store_true", help="clear logcat and exit")
    p.set_defaults(func=cmd_logs)

    p = sub.add_parser("launch", help="launch app or open a deeplink")
    p.add_argument("package", nargs="?")
    p.add_argument("--deeplink", help="open an http/content/action URI")
    p.set_defaults(func=cmd_launch)

    p = sub.add_parser("stop", help="force-stop an app")
    p.add_argument("package", nargs="?")
    p.set_defaults(func=cmd_stop)

    p = sub.add_parser("screenshot", help="save PNG screenshot (optional annotated boxes)")
    _add_snapshot_opts(p)
    p.add_argument("-o", "--output", help="output PNG path")
    p.add_argument("--annotate", action="store_true", help="draw node boxes and refs")
    p.set_defaults(func=cmd_screenshot)

    p = sub.add_parser("doctor", help="check adb, device, OCR and Pillow availability")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser(
        "agent",
        help="install/status/disable/uninstall the fast on-device accessibility agent",
    )
    p.add_argument(
        "agent_action",
        choices=["install", "status", "disable", "uninstall"],
        nargs="?",
        default="status",
    )
    p.set_defaults(func=cmd_agent)

    p = sub.add_parser("mcp", help="run MCP stdio server")
    p.set_defaults(func=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    adb = Adb(serial=args.serial)
    client = None
    try:
        if args.command != "agent":
            client = _attach_companion(adb, args.engine)
        if args.command == "mcp":
            from .mcp import serve_mcp

            serve_mcp(adb)
            return 0
        return args.func(args, adb)
    except (
        AdbError,
        CompanionError,
        SnapshotError,
        SelectionError,
        OcrError,
        ValueError,
        RuntimeError,
    ) as exc:
        if os.environ.get("DROIDSIGHT_DEBUG"):
            raise
        print(f"error: {exc}", file=os.sys.stderr)
        return 1
    finally:
        if client is not None:
            client.close()
