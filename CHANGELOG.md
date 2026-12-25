# Changelog

## 0.1.0

- Initial release: text-first `snapshot`/`find`/`tap`/`input`/`key`/`scroll`/
  `swipe`/`wait`/`logs`/`launch`/`stop`/`screenshot`/`state` commands.
- Accessibility tree pruning with stable refs and optional tesseract OCR
  fallback for WebView/canvas surfaces.
- Semantic snapshot diff, wait loops, annotated screenshot fallback, and a
  stdlib-only MCP stdio server.
- Bundled on-device accessibility agent (`droidsight agent install`): tiny
  Android 8+ APK with no network permissions exposing a loopback socket for
  fast accessibility snapshots/actions, direct `ACTION_CLICK`, `ACTION_SET_TEXT`
  Unicode input, gesture tap/swipe fallback, and an on-device ring buffer of
  transient toast/window/text/announcement events. `droidsight` auto-selects it
  when connected and falls back to pure adb/uiautomator otherwise
  (`--engine auto|adb|agent`).
- `audit` layout/design heuristic report: dp sizes, touch targets below 48dp,
  partial overlaps, clipping, estimated text contrast from screenshot pixels,
  dominant palette and common left edges. `snapshot`/`find --dp` show dp sizes.
- Action feedback: `tap`/`input`/`key` run a background `uiautomator events`
  watcher before acting, reporting transient toasts, window changes and text
  changes (e.g. a login error that vanishes before the next screenshot).
  Added `--watch-ms`, `--verify` post-action snapshot diff, and an `events`
  command/MCP tool.
- Target resolution collapses identical-bounds accessibility duplicates and
  prefers interactive nodes when a label is exposed on wrapper and child.
- Icon-heavy UI enrichment: merge near-identical clickable wrappers with
  labeled children, propagate descendant labels to unlabeled interactive
  containers, expose tooltip/hint/state/error semantics from the accessibility
  agent, derive readable hints from camelCase resource ids (searchable and
  displayed as `inferred=...`), and drop generic unlabeled icon children.
- Ad/splash detection and auto-jump awareness: screen insights classify
  skip/countdown/ad-keyword/SDK-id patterns as `ad`/`splash_ad`; new `skip`
  command (MCP `android_skip_ad`) dismisses controls; snapshots warn when the
  foreground package changed since the last snapshot; action feedback alerts
  when events land in another package; explicit launch/stop resets the snapshot
  baseline.

