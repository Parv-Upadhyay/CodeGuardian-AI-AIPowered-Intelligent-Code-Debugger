# Changelog

## [1.1.12] - 2026-11-29

### Fixed
- Run a fresh saved-content scan on every save and keep per-file results current.
- Show scan progress, stale and failed results, partial AI findings, and completed save-scan counts consistently.
- Support HTTPS backend health checks and analysis requests.

## [1.1.11] - 2026-11-27

### Fixed
- Moved the sidebar client to a separately compiled TypeScript webview script and fixed validation-state rendering.
- Replaced CSP-blocked inline handlers with delegated actions and exercised panel controls across fix states.
- Limited scanning to supported real source files and merged overlapping duplicate static/deep findings.
- Changed Fix All to preview, confirm, recheck, and apply one verified issue at a time with skipped-item reporting.

## [1.1.10] - 2026-11-27

### Fixed
- Fixed a duplicate JavaScript declaration that prevented the sidebar webview from loading.
- Added nonce-based webview CSP and visible/logged runtime script error reporting.
- Static analysis now runs automatically when files are opened, saved, and switched to; deep scans on save still follow `deepScanOnSave`.

## [1.1.9] - 2026-11-27

### Fixed
- Sidebar restores scan results for the active code file after opening or reloading and keeps results isolated when switching files or moving focus to other panels.
- Removed the unmeasured time-saved tile.

## [1.1.8] - 2026-11-27

### Changed
- User-facing fix status now describes generated-test results as evidence for review, not a correctness guarantee.
- Every single-fix and Fix All application opens a diff preview and asks for confirmation.
- Scan results report issue count, static and deep scan state, and provider/model details.
- Removed unmeasured time-saved and code-health figures.
- Setup requires the separate Python/FastAPI backend API version 1.1.3; the Marketplace package does not include a Python runtime or backend.
- When Gemini is selected, source context, issue details, proposed changes, and generated tests needed for the requested task are sent to Gemini.
- Analysis covers Python, JavaScript, TypeScript, JSX, TSX, Java, C, C++, Go, Rust, and C#. Other languages, framework-specific analysis, and complete compiler/type-checker coverage are unsupported.
- Findings can be false alarms. Generated tests can miss bugs; review the diff and run project tests before relying on a change.

### Packaging
- Excluded tests, evaluation artifacts, diagnostics, environment files, and Python caches from the VSIX.
- Extension name and publisher are unchanged.

## [1.1.6] - 2026-11-27

### Changed
- Shortened CodeLens actions and limited each source line to one Fix/Explain pair.
- Added wrapped per-issue panel actions with repair progress and validation status.
- Made issue actions available through Quick Fix and selected-issue Command Palette commands.
- Kept repair details in the panel and shortened repetitive notifications.

## [1.1.2] - 2026-11-26

### Changed
- `codeguardian.backendUrl` defaults to the configured CodePilotGuardian AI backend service.

## [1.1.0] - 2026-11-03

### Added
- Learning and technical assistance modes, inline suggestions, keyboard shortcuts, and a theme-aware sidebar panel.
- Code explanations, repair suggestions, test generation, diagnostics, feedback storage, and team/session summaries.

## [1.0.0] - 2026-10-01

### Added
- Static analysis, AI-assisted explanations and repair suggestions, diff preview, regression-test generation, diagnostics, feedback storage, and a validation sandbox.
