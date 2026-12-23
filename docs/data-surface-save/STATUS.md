# Data surfaces handoff · 2026-12-23

Implemented in Aura’s native Markdown renderer.

## Where to resume

- AuraKit/SurfaceData.swift owns fenced chart parsing, sorting, projection and text export. Each chart has one category column and one to six numeric series. Existing chart, bar and graph fences all render grouped bars. Use unquoted comma or tab separators. Invalid input stays visible as code.
- AuraKit/SurfaceSnapshot.swift lays out labeled bars or a bounded table preview and serializes SVG. A table image shows how many rows and columns fit. Full CSV and JSON exports use all matching rows and visible columns in display order. Search examines all columns. Selection is independent.
- AuraUI/MarkdownView.swift routes the blocks. AuraUI/DataSurface.swift owns the shared session, lazy table, Swift Charts interactions and native secondary window. Click headers in priority order. Further clicks reverse then remove each sort. Double-click a cell for full text. Bracketed numeric lists with three or more values show a trend. Common status words receive badges.
- AuraUI/SurfaceActions.swift renders PNG, handles local copy and save, and presents the macOS share picker. Caption text accompanies the image separately. A share target may accept only one of the two. The copy button remains available in the composer.
- Paths above are relative to app/Sources. Test files are app/Tests/AuraKitTests/DataSurfaceTests.swift and app/Tests/AuraUITests/DataSurfaceIntegrationTests.swift.

## Evidence

Full Swift suite passed with swift test --package-path app (147 UI tests and 484 kit tests, 631 total). git diff --check passed.

Nine focused tests passed with swift test --package-path app --filter DataSurface. These cover a 10,000-row projection, export ordering and escaping, chart limits, streaming changes, clipboard fallback with a private pasteboard, PNG sizes, SVG escaping, layout bounds, narrow rendering and real window close/reopen. The previews directory contains synthetic table and chart samples at chat width and three PNG export presets. Regenerate by setting AURA_SNAPSHOT_DIR when running the focused tests.

The initial shared-tree verification stopped at an out-of-date source mirror. The clean-clone shipping workflow refreshes that mirror and runs the full gate before pushing.

## Manual acceptance still open

Use the examples in SAMPLE.md in an Aura reply. Verify keyboard navigation, sticky scrolling, narrow and wide light/dark layouts, and save-panel cancel and overwrite handling. Check a real sharing target only with permission to send. Verify that the share target accepts the caption and image together. No live social post is required.
