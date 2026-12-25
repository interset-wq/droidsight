# droidsight

Text-first Android UI inspection and control for AI agents.

Most Android agents currently work from `adb` screenshots. Vision models often
miss small controls, wrong hit targets and scroll feedback bugs, and pixel
coordinates are fragile. `droidsight` turns the live device into compact,
deterministic text instead:

- accessibility tree (`uiautomator`) as a numbered, selector-friendly list;
- optional **OCR fallback** when an app exposes little or no accessibility text
  (WebViews, canvas/game surfaces, custom-drawn UI) — no app SDK required;
- deterministic actions by text/desc/id/class/ref instead of guessed pixels;
- `wait` for appear/disappear, semantic `diff` between snapshots, per-app
  compact logs, and annotated screenshots as a last-resort visual fallback;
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
- optional: `tesseract` with `chi_sim+eng` language data for OCR fallback
- optional: `Pillow` for annotated screenshots

```bash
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

# 4. Wait for the result instead of sleeping
droidsight wait --text 'Welcome' --timeout-ms 8000

# 5. Verify what changed on screen
droidsight snapshot --diff

# 6. On failure, compact foreground-app logs / crash buffer
droidsight logs --lines 60 --level W
droidsight logs --crash --lines 40
```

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

The stdio server exposes `android_state`, `android_snapshot`, `android_find`,
`android_tap`, `android_input`, `android_key`, `android_scroll`, `android_wait`,
`android_logs`, `android_launch` and `android_stop`. It has no Python
dependencies; only the standard library is used.

## Commands

| Command | Purpose |
| --- | --- |
| `state [--json]` | Foreground package/activity, screen size, IME visibility, device info |
| `snapshot [--diff] [--json] [--ocr auto\|always\|never] [--full-text]` | Compact text UI tree with refs |
| `find [QUERY] [--text\|--desc\|--id\|--class] [--json]` | Search elements without tapping |
| `tap [QUERY] [selectors] [--ref eN] [--index N] [--x X --y Y] [--long]` | Tap/resolved target |
| `input TEXT [--enter]` | Type printable ASCII into focused field |
| `key back\|home\|enter\|...` | Send Android key event |
| `scroll up\|down\|left\|right [selectors\|--ref] [--fraction F]` | Scroll screen or element |
| `swipe x1 y1 x2 y2 [--duration-ms N]` | Raw swipe |
| `wait [selectors] [--gone] [--timeout-ms N]` | Poll until target appears/disappears |
| `logs [--lines N] [--level W] [--grep TEXT] [--crash] [--clear]` | Foreground app logcat |
| `launch [PACKAGE] [--deeplink URI]` | Launch app or open a URI |
| `stop [PACKAGE]` | Force-stop app |
| `screenshot [-o FILE] [--annotate]` | Raw or annotated screenshot fallback |
| `doctor` | Check adb, device, tesseract and Pillow |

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

- `adb input text` is reliable for printable ASCII; non-ASCII text needs an
  IME helper (e.g. ADBKeyboard) or clipboard bridge.
- OCR merges text lines; it cannot recover individual clickable controls if the
  app exposes no accessibility tree at all. Coordinates/ref-less taps remain
  available for those cases.
- iOS / WebView DOM inspection and network/DB instrumentation are out of scope
  for the black-box tool; those can be separate adapters/providers.
- Future ideas: UIAutomator2/atx-agent provider, accessibility-service
  companion APK for full tree without uiautomator restart, screenshot grid/crop
  helpers, deterministic scenario recorder, and an optional local intent hint.

## Development

```bash
python3 -m unittest discover -s tests -v
python3 -m py_compile droidsight/*.py
```
