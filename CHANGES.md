# Changelog

## 0.4.0 — 2026-12-06

### Breaking
- Renamed the candidate metadata model to `LogoCandidate` without a compatibility alias for the former `Icon` name.

### Fixed
- Removed library-level root logging configuration. Applications now fully control logging handlers and levels.
- Custom loggers passed to `get_customer_logo()` are task-local through async context propagation instead of temporary mutation of the module-global logger.

## 0.3.1 — 2026-12-05

### Fixed
- Use Selectolax's Lexbor parser for compatibility with Selectolax 1.0 and later.
- Include the `logohunt` CLI module in the wheel so the installed command runs.

## 0.3.0 — 2026-12-04

### Breaking
- `get_customer_logo()` now returns `LogoResult | None` instead of `bytes | None`. This API break is intentional. Use `result.content` where raw bytes were previously used.

### Added
- `LogoResult` exposes processed content, output format, media type, source type, source URL or inline state, final dimensions, original dimensions, score, and the selected candidate.
- SVG dimensions are extracted from serialized SVG markup when attributes or `viewBox` are available.
- Regression tests for SVG and raster result metadata.

### Changed
- Raster result metadata distinguishes resized output dimensions from original source dimensions.
- `LogoResult` is exported from the top-level `logohunter` package.

## 0.2.0 — 2026-12-04

### Added
- Inline SVG logo discovery in logo and branding containers.
- Candidate metadata for source type, source context, ancestor tags/IDs, home-link context, inline SVG content, and content hashes.
- Candidate-based fetching through `fetch_best_candidate()`.
- Regression tests for inline SVG extraction, deduplication, scoring, and HTTP error visibility.

### Changed
- Inline SVGs are serialized with standalone namespaces, dimensions from attributes or `viewBox`, and absolute resource references.
- Scoring now uses source priors and stronger semantic context for site logos, home links, headers, and BEM-style class names.
- Wide wordmarks in strong logo containers are no longer rejected only because of aspect ratio.
- Single-color SVGs receive a smaller tie-break penalty instead of a large exclusion penalty.
- Homepage resolution now follows redirects before resolving relative URLs and fallback locations.
- Browser request headers were modernized.
- HTTP discovery errors are exposed through `LogoHunter.last_error` and shown by the CLI.

## 0.1.2 — 2026-06-05

### Changed
- Fixed project metadata URLs to point to `github.com/koodaamo/logohunter`.
- Expanded Python version classifier to include 3.14.
- Added `Operating System :: OS Independent` and `Typing :: Typed` classifiers.
- Updated `uv_build` backend constraint to `<12`.
- Added full MIT license text to LICENSE file.
- Updated author metadata.

## 0.1.1 — 2025-10-17

### Added
- Top-level imports for a nicer API. You can now:
  ```python
  from logohunter import LogoHunter, Icon, get_scoring_engine
  ```

### Changed
- Updated internal imports and rule module paths from `logo_hunter` to `logohunter`.
- README refreshed to reflect the new import path and current CLI/library behavior.

### Fixed
- Ensured scoring rule modules load correctly via adjusted module paths.


## 0.1.0 — 2025-10-17
- Initial async library and CLI
- Modular rule-based scoring engine
- Rich CLI for candidate inspection and saving
