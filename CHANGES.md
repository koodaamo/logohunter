# Changelog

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
