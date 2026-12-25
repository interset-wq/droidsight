# droidsight

Text-first Android UI inspection and control for AI agents.

Most Android agents currently work from `adb` screenshots. Vision models often
miss small controls, wrong hit targets and scroll feedback bugs, and pixel
coordinates are fragile. `droidsight` turns the live device into compact,
deterministic text instead — with an optional tiny on-device accessibility
agent that makes snapshots/actions **~10x faster** and captures transient
toasts reliably:

- accessibility tree (`uiautomator`) as a numbered, selector-friendly list;
- optional **OCR fallback** when an app exposes little or no accessibility text
  (WebViews, canvas/game surfaces, custom-drawn UI) — no app SDK required;
- deterministic actions by text/desc/id/class/ref instead of guessed pixels;
- **action feedback**: `tap`/`input`/`key` start an accessibility event watcher
  before acting, so transient toasts/snackbars (e.g. "Login failed" that vanish
  in <1s) and window/text changes are captured and printed after the action;
- `wait` for appear/disappear, semantic `diff` between snapshots, per-app
  compact logs, and annotated screenshots as a last-resort visual fallback;
- a layout/design `audit` that turns the current screen into dp sizes,
  touch-target checks, overlap/clipping warnings, estimated contrast and a
  dominant color palette — the black-box closest thing to a Chrome-style
  computed-layout review for native, Compose, Flutter and WebView screens;
- a stdlib-only CLI **and** built-in MCP stdio server.

It works on any installed app over plain `adb`, without root, without adding a
debug dependency to the app, and without needing the app source code.

## Relationship to DroidXRay

DroidXRay is great for in-process inspection (OkHttp mocking, Room/SQLite,
MMKV/DataStore, Compose internals) when you can ship its debug SDK. `droidsight`
is complementary and **black-box**:

| | DroidXRay | droidsight |
| --- | --- | --- |
| App changes | debug AAR + noop release stub | none |
| Works on any app | no | yes (`adb` only) |
| UI understanding | live screen + View/Compose tree | compact text tree + OCR fallback |
| Actions | external automation alongside it | built-in tap/input/scroll/wait/diff |
| Vision-model dependency | optional screenshot dashboard | minimal (text-first) |
| Transport | HTTP workbench + MCP | CLI + MCP |

Use `droidsight` to drive/verify UI and inspect any app; use DroidXRay when you
need network mocks or database internals in an app you own.

## Quick start

Requirements:

- Python 3.9+, `adb` on `PATH` (or `ADB=/path/to/adb`)
- optional (recommended): the bundled Android 8+ accessibility agent (~35KB,
  no runtime permissions, no internet permission) for fast snapshots, direct
  accessibility clicks, Unicode input, gestures and buffered toast events
- optional: `tesseract` with `chi_sim+eng` language data for OCR fallback
- optional: `Pillow` for annotated screenshots and pixel-based contrast/palette audit

```bash
# One-time setup per device: installs the bundled APK and enables its
# accessibility service, then verifies the loopback bridge.
python3 -m droidsight agent install

python3 -m droidsight doctor
python3 -m droidsight state
python3 -m droidsight snapshot
```

Install as a command:

```bash
pip install -e .
droidsight snapshot
```

Select a device with `ANDROID_SERIAL=...` or `droidsight -s SERIAL ...`.

## Typical agent loop

```text
snapshot ──▶ pick selector ──▶ tap/input/scroll ──▶ wait ──▶ snapshot --diff
                                                         └── logs on failure
```

```bash
# 1. Compact text tree with refs e1, e2, ...
droidsight snapshot

# 2. Find without acting
droidsight find 'Login'

# 3. Act by selector, OCR fallback happens automatically if needed
droidsight tap 'Login'
droidsight input 'alice@example.com' --enter
droidsight tap --ref e12
droidsight scroll down --ref e3 --fraction 0.7

# 4. Act and immediately see transient feedback (toast/window/text events),
#    plus optional post-action snapshot diff in one command
droidsight tap 'Submit'                  # watches ~1.5s of accessibility events
droidsight tap 'Login' --verify          # + snapshot & semantic diff after tap
droidsight input 'alice@example.com' --enter --watch-ms 3000

# 5. Wait for the result instead of sleeping, or inspect events manually
droidsight wait --text 'Welcome' --timeout-ms 8000
droidsight events --seconds 3

# 6. Verify what changed on screen
droidsight snapshot --diff

# 7. Design/layout feedback loop (dp box metrics, contrast, palette, targets)
droidsight audit
droidsight audit --json
droidsight snapshot --dp

# 8. On failure, compact foreground-app logs / crash buffer
droidsight logs --lines 60 --level W
droidsight logs --crash --lines 40
```

### Layout/design audit

`droidsight audit` is meant to give an agent a compact, app-agnostic perception
of how the screen is actually laid out, even when the UI is rendered by native
Views, Compose, Flutter or a custom canvas:

```text
screen: com.example.app/.MainActivity · 1080x2388px (360x796dp @ 480dpi, 3.00x)
elements: 25 · interactive=2 · text=21
palette: #ffffff 82% · #f6f8fa 6% · #252a30 5% · #eef1f1 4%
left_edges_dp: 43dp×6 · 30dp×4 · 16dp×2
issues: 2
  [warn] touch-target [e24] View 'Title' 61x8dp (min 48dp)
  [warn] contrast [e5] 'Muted hint' contrast ~3.1:1 (fg #979ea5 on bg #ffffff, need 4.5:1)
```

Heuristics are deliberately conservative:

- touch targets use Android's 48dp guideline;
- contrast skips crops whose background is busy/gradient (less than 45% one
  color), so estimates are not reported on photos/illustrations;
- overlap ignores ancestor/descendant containment;
- values marked `~` are estimates from quantized screenshot pixels, not
  framework style introspection.

### Snapshot output

```text
screen: com.example.app/.MainActivity · 1080x2388 · rot=0 · nodes=6
a11y:
  [e1] Button text="Login" center=(540,1710) bounds=[120,1650,960,1770] click
  [e2] EditText text="Email" id=email center=(540,520) bounds=[120,460,960,580] click edit
ocr:
  [e3] OCR text="说明" center=(540,345) bounds=[48,288,1032,402] conf=91
```

- `center=(x,y)` is used by `tap`/`scroll`; `bounds=[l,t,r,b]`.
- `ref` (`e12`) refers to the cached last `snapshot`; harmless if stale,
  selectors are always safer on changing screens.
- Exact matches win over case-insensitive substring matches. Ambiguous matches
  fail with the candidate list and `--index N` hint instead of guessing.
- Long text is truncated to 180 chars unless `--full-text` is passed.

### Fast accessibility agent (recommended)

Without the agent, `droidsight` works using `adb shell uiautomator dump` (~2s
per snapshot) and `input` commands. After `droidsight agent install` it
automatically switches (`--engine auto`) to the bundled accessibility service:

- **fast snapshots**: persistent `AccessibilityService` tree over a loopback
  `localabstract:droidsight` socket forwarded by `adb` (~0.3s CLI including adb
  forward/startup vs ~2.8s with uiautomator); same nodes for native, Compose,
  Flutter, WebView
- **reliable actions**: tries `ACTION_CLICK` / `ACTION_LONG_CLICK` on the
  matched accessibility node first, falls back to `dispatchGesture` at its
  center; scrolling/swipes use accessibility gestures
- **Unicode input**: `input` uses `ACTION_SET_TEXT` on the focused editable
  node (works for Chinese, emoji, etc., unlike `adb input text`)
- **buffered events**: the service keeps a ring buffer of window/toast/text/
  announcement events, so `tap --watch-ms` returns events that happened after
  the tap even if the toast vanished before the request finished
- **no network permissions**: the APK only opens a Linux abstract local socket;
  all traffic stays inside the `adb forward` tunnel. Disable/uninstall with
  `droidsight agent disable` / `droidsight agent uninstall`.

If the agent is unavailable, every command transparently falls back to the
pure-adb engine. Force either path with `--engine adb` / `--engine agent`
(global option, or `DROIDSIGHT_ENGINE=...`), and check status with
`droidsight agent status`.

```
$ python3 -m droidsight snapshot
screen: com.example.app/.MainActivity · 1080x2388 · 480dpi · rot=0 · nodes=24
...
```

### Ads, splash screens and automatic app jumps

Domestic apps often show a splash/full-screen ad or silently jump to another
app/store. Every snapshot now classifies the screen heuristically:

```text
screen: com.example.app/com.example.app.SplashActivity · ...
insight: SPLASH_AD (high, score=10) · skip-control:[e3] '跳过 3' · countdown:[e3] '跳过 3' · ad-keywords=广告 · skip=e3
```

- detects skip/close-ad wording (`跳过`, `关闭广告`, `Skip`), countdowns,
  ad keywords (`广告`, `立即下载`, `查看详情`, sponsored/install wording) and
  known ad SDK ids/classes (`SplashAd`, `AdView`, `TTAd`, `Gdt`, `Pangle`, ...)
- `droidsight skip` (MCP: `android_skip_ad`) finds the skip/close control and
  taps it, then reports events and any foreground app change
- snapshots compare the previous cached snapshot package and print
  `warning: foreground app changed since last snapshot: com.a -> com.b` when an
  app auto-jumps between commands
- `tap`/`input`/`key` action feedback prints
  `ALERT: foreground app changed: ... (possible ad/auto-jump)` whenever action
  events land in a different package
- explicit `droidsight launch` / `stop` clears the snapshot baseline so the
  warning is reserved for unexpected switches

### Action feedback and transient messages
### Action feedback and transient messages
### Action feedback and transient messages

A common failure mode is submitting a form, seeing no change, and assuming the
tap missed — while a validation toast appeared and disappeared before the next
screenshot. `droidsight` keeps an event watcher active around actions (the
agent buffers events on-device; pure-adb mode runs `adb shell uiautomator
events`), so short-lived messages are still reported:

```text
tapped [e12] Button text="Login" center=(540,1710) bounds=[120,1650,960,1770] click
feedback: 2 event(s)
  [window] "Login" (LoginActivity)
  [toast] "Login failed: invalid token" (Toast)
```

- `--watch-ms` controls the post-action capture window (default 1500ms;
  `0` disables it). Use a longer window for slow network submissions.
- With the accessibility agent, toast detection still works if the toast came
  and went while the HTTP action was in flight, because events are ring-buffered
  on device.
- `--verify` additionally captures a fresh snapshot after the action and prints
  `snapshot --diff` against the cached pre-action screen.
- `events --seconds N [--grep TEXT]` listens manually for transient toasts,
  window changes and text/content changes.
- Target resolution prefers interactive nodes when a label exists on both a
  wrapper and its clickable child, and collapses duplicate nodes with identical
  bounds so `tap` does not fail on fake ambiguity.

### Icon-heavy apps

Many modern apps replace text with icons and use thin semantic wrappers. On
snapshot enrichment `droidsight`:

- merges near-identical clickable wrappers with a labeled child (`menuAvatar`
  + child description "个人档案" → one clickable node with both);
- propagates a descendant label to an unlabeled clickable container (a tab
  whose text is a child `TextView`);
- reads `tooltipText`, `hintText`, `stateDescription` and `error` from
  accessibility nodes when available;
- derives a readable `inferred="..."` hint from camelCase/snake_case resource
  ids (e.g. `overflowTab` → `"overflow tab"`, `tabPracticeHub` →
  `"tab practice hub"`), which also participates in `find`/`tap` queries;
- drops generic unlabeled `icon`/background children inside labeled controls.

This was exercised against Duolingo, Discord, Telegram and WeChat. On Duolingo
it reduced the live screen from 58 noisy nodes to 35 meaningful nodes while
labeling previously anonymous icon buttons.

### OCR fallback
### OCR fallback
### OCR fallback

`--ocr auto` (default) runs tesseract when the accessibility tree has almost
no labels, or when a `WebView` exposes very little text. Use:

```bash
droidsight snapshot --ocr always --ocr-lang chi_sim+eng
droidsight tap '说明'          # falls back to OCR if a11y has no match
```

Set `DROIDSIGHT_OCR_LANG` or `--ocr-lang` to match installed tesseract language
packs. OCR is slower (~1s) than a11y parsing; prefer `--ocr never` when the app
has good semantics.

### MCP server

```bash
claude mcp add droidsight -- python3 -m droidsight mcp
```

or in `mcp.json`:

```json
{
  "mcpServers": {
    "droidsight": {
      "command": "python3",
      "args": ["-m", "droidsight", "mcp"]
    }
  }
}
```

The stdio server exposes `android_state`, `android_snapshot`, `android_find`, `android_audit`,
`android_skip_ad`, `android_tap`, `android_input`, `android_key`, `android_scroll`, `android_wait`,
`android_logs`, `android_launch` and `android_stop`. It has no Python
dependencies; only the standard library is used.

## Commands

| Command | Purpose |
| --- | --- |
| `state [--json]` | Foreground package/activity, screen size, IME visibility, device info |
| `snapshot [--diff] [--json] [--ocr auto\|always\|never] [--full-text] [--dp]` | Compact text UI tree with refs |
| `find [QUERY] [--text\|--desc\|--id\|--class] [--json] [--dp]` | Search elements without tapping |
| `audit [--json] [--min-touch-dp N] [--min-contrast N]` | Layout/design heuristic audit with dp metrics |
| `tap [QUERY] [selectors] [--ref eN] [--index N] [--x X --y Y] [--long] [--watch-ms N] [--verify]` | Tap resolved target + transient event feedback |
| `input TEXT [--enter] [--watch-ms N] [--verify]` | Type printable ASCII into focused field |
| `key back\|home\|enter\|...` [--watch-ms N] [--verify] | Send Android key event |
| `events [--seconds N] [--grep TEXT] [--json]` | Listen for transient accessibility events |
| `skip [--watch-ms N] [--verify]` | Detect and dismiss ad/splash skip or close control |
| `scroll up\|down\|left\|right [selectors\|--ref] [--fraction F]` | Scroll screen or element |
| `swipe x1 y1 x2 y2 [--duration-ms N]` | Raw swipe |
| `wait [selectors] [--gone] [--timeout-ms N]` | Poll until target appears/disappears |
| `logs [--lines N] [--level W] [--grep TEXT] [--crash] [--clear]` | Foreground app logcat |
| `launch [PACKAGE] [--deeplink URI]` | Launch app or open a URI |
| `stop [PACKAGE]` | Force-stop app |
| `screenshot [-o FILE] [--annotate]` | Raw or annotated screenshot fallback |
| `agent install\|status\|disable\|uninstall` | Manage the optional on-device accessibility agent |
| `doctor` | Check adb, device, agent, tesseract and Pillow |

Selectors: positional `QUERY` searches text/desc/id/class, plus explicit
`--text`, `--desc`, `--id`, `--class`. `--ref eN` resolves from the last cached
snapshot. Snapshots are cached at `~/.cache/droidsight` (override with
`DROIDSIGHT_CACHE_DIR`).

## Design notes

- **No guessing coordinates**: element bounds/center come from the current
  accessibility tree or OCR; ambiguous selectors return candidates.
- **Feedback loops fail loudly**: `wait` has a timeout, and `--diff` shows
  semantic additions/removals/moves so agents can verify outcomes.
- **Text first, image last**: annotated screenshots draw node boxes + refs for
  hard visual bugs, but normal flows should use snapshot text.
- **Read-only by default**: inspection commands do not alter app data; mutating
  commands are explicit (`tap`, `input`, `scroll`, `launch`, `stop`).
- **No app SDK / root / network** required.

## Limitations and roadmap

- Without the accessibility agent, `adb input text` is reliable only for
  printable ASCII; the agent's `ACTION_SET_TEXT` path supports Unicode.
- `uiautomator dump` takes ~2s per call without the agent; with the agent,
  snapshots are fast (~0.3s including CLI forwarding).
- OCR merges text lines; it cannot recover individual clickable controls if the
  app exposes no accessibility tree at all. Coordinates/ref-less taps remain
  available for those cases.
- iOS / WebView DOM inspection and network/DB instrumentation are out of scope
  for the black-box tool; those can be separate adapters/providers.
- Future ideas: UIAutomator2/atx-agent provider, accessibility-service
  companion APK for full tree without uiautomator restart, screenshot grid/crop
  helpers, deterministic scenario recorder, opt-in Flutter VM-service style
  inspection, and an optional local intent hint.

## Development

```bash
python3 -m unittest discover -s tests -v
python3 -m py_compile droidsight/*.py
```

Rebuild the bundled accessibility agent APK (requires Android SDK + JDK 17):

```bash
cd android && ./gradlew :agent:assembleDebug --offline
cp agent/build/outputs/apk/debug/agent-debug.apk ../droidsight/bin/droidsight-agent.apk
```

The Android source lives in [`android/agent`](android/agent).
