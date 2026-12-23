# Aura data surfaces · 2026-12-23

## Scope and interfaces

Upgrade Markdown replies in the macOS SwiftUI app. Route tables and chart, graph and bar fences through DataSurface and SurfaceActions. Preserve attributed cells, plain transcript copying, malformed fence fallback and local-only bounded parsing. No server, model, deployment or skill changes. There is no web renderer here. Use macOS sharing services in place of Web Share and a shared main-actor model in place of BroadcastChannel. A future web port should feature-detect navigator.share with files and use BroadcastChannel with per-surface IDs and cleanup on unload.

## Ordered work and acceptance

1. AuraKit data model and pure exports. Project source row identities through search, ordered stable numeric/text sorts and visible columns. Keep selection separate from export scope. Accept multiple numeric series, finite values, unique categories, 40 rows and 16 KiB maximum. Preserve graph fence compatibility.
   Check: parse valid and malformed inputs. Compare TSV, Markdown, CSV and JSON with visible rows and columns, including quoting and duplicate headers.
2. AuraUI MarkdownView and DataSurface. Use opaque high-contrast backgrounds and tabular figures for metrics, axes and cells. Reserve final viewport height with skeletons during loading. Collapse controls on narrow widths. Provide hover details, series isolation, range zoom and reset. Support searchable virtualized tables with pinned headers, multi-column sort priorities, column toggles, selection, inline sparklines and status badges.
   Check: scroll thousands of rows, resize and check both appearances, clear search, reset ranges and verify keyboard access.
3. Pure snapshot layout and SurfaceActions. Copy TSV or Markdown with row and column toast. Save filtered/sorted CSV or JSON. Copy high-DPI chart PNG with optional summary. Save 2x or 3x PNG and vector SVG. Share either surface from a composer with 16:9, 4:5 and 1:1 preview, optional Aura watermark and metadata footer, editable caption, system share and copy-image fallback. Clearly indicate any preview truncation. Never post automatically.
   Check: verify frame bounds, escaping, image pixel sizes, clipboard success and fallback, caption and optional decorations.
4. Dedicated native window per surface with shared filters, selection, ranges and series. Persist bounds, raise existing window on repeat, clean up on close and re-dock.
   Check: edit in both views, close from either, reopen and verify state and bounds.
5. Run swift test --package-path app --filter DataSurface, full Swift tests, git diff --check and repository verification where available. Record results and remaining manual checks in STATUS.md.

## Recovery

Resume from STATUS.md and git status. Keep unrelated containment changes intact. Roll back by restoring only the MarkdownView integration and removing the new surface implementation and tests. Stop if export would require executing supplied code or sending data without a user action.
