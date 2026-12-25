# Changelog

## 0.1.0

- Initial release: text-first `snapshot`/`find`/`tap`/`input`/`key`/`scroll`/
  `swipe`/`wait`/`logs`/`launch`/`stop`/`screenshot`/`state` commands.
- Accessibility tree pruning with stable refs and optional tesseract OCR
  fallback for WebView/canvas surfaces.
- Semantic snapshot diff, wait loops, annotated screenshot fallback, and a
  stdlib-only MCP stdio server.
- `audit` layout/design heuristic report: dp sizes, touch targets below 48dp,
  partial overlaps, clipping, estimated text contrast from screenshot pixels,
  dominant palette and common left edges. `snapshot`/`find --dp` show dp sizes.
