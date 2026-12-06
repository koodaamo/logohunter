# LogoHunter 🎯

An async Python library and CLI for discovering and processing high-quality customer logos from websites.

> **Breaking changes:** in 0.4.0, the candidate metadata type `Icon` was renamed to `LogoCandidate` without a compatibility alias. In 0.3.0, `get_customer_logo()` started returning a structured `LogoResult` object instead of raw bytes. See the API reference and migration notes below.

- Library: programmatic API to find, score, fetch, and describe the best logo for a domain
- CLI: quick, pretty terminal tool to inspect candidates and save the best logo


## Features

- Async discovery with httpx and selectolax (fast, non-blocking)
- Multi-source discovery:
  - Inline SVG logos in logo/branding containers
  - Web App Manifest icons
  - Apple Touch icons
  - Standard favicon declarations (including SVG)
  - Open Graph / social tags
  - Heuristics for logo images in the DOM (classes/ids/alt)
  - Common fallback paths
- Rule-based scoring engine (modular bonuses/penalties under `src/logohunter/rules`)
- Structured results with content, media type, dimensions, source, score, and candidate metadata
- Image validation and basic processing with Pillow (LANCZOS resizing)
- Rich-powered CLI for inspecting candidates and scores


## Requirements

- Python 3.12+
- Dependencies (installed automatically): httpx, selectolax, Pillow, rich


## Installation

```bash
pip install logohunter
```

After installation, the CLI command `logohunt` is available. For development from source:

```bash
git clone <repository-url>
cd logohunter
pip install -e .
```

You can also run the CLI with uv:

```bash
uv run logohunt github.com
```


## Quick Start (Library)

```python
import asyncio
from pathlib import Path

from logohunter import LogoHunter

async def main():
    hunter = LogoHunter()

    result = await hunter.get_customer_logo(
        "github.com",
        output_format="PNG",
        resize_to=(128, 128),
    )

    if result:
        extension = "svg" if result.format == "SVG" else result.format.lower()
        output_path = Path(f"github_logo.{extension}")
        output_path.write_bytes(result.content)

        print(f"Saved {output_path}")
        print(f"Media type: {result.media_type}")
        print(f"Dimensions: {result.width}x{result.height}")
        print(f"Source: {result.url or 'inline SVG'}")
    else:
        print("No logo found")

asyncio.run(main())
```

`resize_to` applies to raster images. SVG content remains vector data and is not rasterized. If you specifically need SVG rasterization, install a converter (for example, `cairosvg`) and perform that step yourself.


## Quick Start (CLI)

Inspect candidates, see scores, and optionally save the best one.

```bash
# Basic usage
logohunt github.com

# Save best logo to current directory (logo.png/svg)
logohunt github.com --save

# Save to a directory and show all scoring details
logohunt github.com --save logos/ --all-scores

# Verbose mode will also show exceptions if they occur
logohunt github.com --verbose
```

Example CLI output (truncated):

```
LogoHunt • Analyzing example.com

📊 Found 3 logo candidates
#1 • Score: 400 • SVG (200×24)
inline SVG • 3813 bytes
#2 • Score: 280 • SVG (309×70)
inline SVG • 3158 bytes
#3 • Score: 100 • PNG
https://example.com/favicon.png
...
✅ Successfully fetched logo
💾 Saved to: /path/to/logos/logo.svg
```


## Discovery Strategy

LogoHunter collects potential logo icons from multiple sources:

1. Inline SVG logos in containers with classes/ids like `site-logo`, `logo`, `brand`, `header-logo`, and `navbar-brand`
2. Web App Manifest (`<link rel="manifest" href="...">` → `icons` array)
3. Apple Touch icons (`<link rel="apple-touch-icon" ...>`, including precomposed)
4. Standard favicon declarations (`<link rel="icon" ...>`, SVG preferred when available)
5. Social/preview images (`og:image`, `twitter:image`) with penalties applied via scoring
6. Heuristics for DOM images that look like logos
   - Looks for `img` elements in logo-related containers
   - Also considers `alt`, `class`, `id`, and filename keywords containing `logo`
7. Common fallback paths like `/favicon.svg`, `/logo.svg`, `/favicon.ico`, etc.

Inline SVG candidates are serialized directly from the DOM. Width and height are read from attributes or `viewBox`. Relative `href` references inside the SVG are converted to absolute URLs. Identical inline SVGs are de-duplicated by content hash.

All discovered candidates are de-duplicated and then scored. Candidates keep source metadata so inline logos, favicons, manifest icons, social images, and fallback images can receive different priors.


## Scoring System (Rule-based)

Scoring is modular and data-driven:

- Rules live under `src/logohunter/rules/` and are grouped by category (e.g., `html`, `dimensions`).
- Each category has `bonuses.txt` and `penalties.txt` that define weights, and Python functions that implement the checks.
- The engine loads all rules and computes a cumulative score with per-rule breakdowns.

Examples of current rules and weights (abbreviated):

- HTML bonuses (`rules/html/bonuses.txt`):
  - +160 strong_site_logo_context, +100 logo_in_filename, +100 logo_in_css_classes, +100 logo_in_element_id
  - +80 header_proximity, +80 parent_logo_context, +80 home_link_context, +50 brand_keywords
- HTML penalties (`rules/html/penalties.txt`):
  - -200 social_media_context, -150 generic_image_names, -100 deep_dom_nesting
  - -75 advertisement_context, -60 content_area_context, -40 single_color_svg
- Dimension rules (`rules/dimensions/*.txt`):
  - +60 apple_touch_icon_sizes
  - -300 social_media_dimensions, -200 banner_dimensions, -150 very_small_images
  - -80 extremely_wide_aspect_ratio, -50 small_images, -20 odd_dimensions

The CLI can show a detailed rule breakdown for the top candidates (`--all-scores`).

### Color analysis

Color analysis is currently limited. SVG markup is checked for white-only and black-only artwork, which receives a small tie-break penalty. LogoHunter does not currently analyze raster color palettes, contrast, polarity, dark-mode variants, or dominant colors.


## API Reference

Instantiate the hunter and use its async methods.

- `await hunter.get_customer_logo(domain, output_format="PNG", resize_to=None, logger=None) -> LogoResult | None`
  - Discovers, fetches, validates, processes, and describes the best logo.
  - **Breaking change in 0.3.0:** this method intentionally returns `LogoResult`, not raw bytes.
  - For raster input, `content` is encoded in `output_format` and resized when `resize_to` is provided.
  - For SVG input, `content` is UTF-8 SVG bytes. SVGs are not rasterized and `resize_to` has no effect.

`LogoResult` fields:

- `content`: processed logo bytes
- `format`: output format such as `PNG`, `JPEG`, or `SVG`
- `media_type`: output media type such as `image/png` or `image/svg+xml`
- `source_type`: discovery source such as `inline-svg`, `favicon`, `manifest`, `apple-touch`, `social`, or `dom-img`
- `url`: remote source URL, or `None` for inline SVG
- `inline`: whether the logo came from inline SVG markup
- `width` and `height`: final output dimensions when known
- `original_width` and `original_height`: selected source dimensions when known
- `score`: selected candidate score
- `candidate`: the complete selected `LogoCandidate` object, including scoring details and inline SVG markup when present


Migration from 0.3.x:

```python
# Before
from logohunter import Icon

# After
from logohunter import LogoCandidate
```

Migration from 0.2.x:

```python
# Before
logo_bytes = await hunter.get_customer_logo(domain)

# After
result = await hunter.get_customer_logo(domain)
if result:
    logo_bytes = result.content
```

- `await hunter.find_logo_urls(domain) -> list[str]`
  - Returns a list of remote candidate logo URLs sorted by score (best first).
  - Inline SVG candidates have no URL and are not included. Use `find_logo_candidates()` for complete results.

- `await hunter.find_logo_candidates(domain) -> list[LogoCandidate]`
  - Returns full candidate objects with scoring details, source metadata, and inline SVG content when present.

- `await hunter.fetch_best_candidate(candidates) -> PIL.Image.Image | str | None`
  - Fetches and validates the best workable candidate.
  - Uses embedded SVG content directly for inline SVG candidates.

- `await hunter.fetch_best_logo(urls) -> PIL.Image.Image | str | None`
  - Legacy URL-based fetching method. Prefer `fetch_best_candidate()` for new code.
  - Returns a PIL Image for raster formats, or an SVG string for vector logos.

- `LogoHunter.process_image(image, output_format="PNG", resize_to=None) -> bytes`
  - Static method. For PIL images, resizes and encodes to the requested format.
  - For SVG strings, returns the SVG content as UTF‑8 bytes (no rasterization).


## Logging

- The library logs summary information at INFO and detailed steps at DEBUG.
- The library does not configure root logging. Your application controls handlers and levels.
- You can pass a custom logger to `get_customer_logo(..., logger=my_logger)`. The logger is task-local for that async operation and is safe for concurrent operations.

Example:

```python
import logging
from logohunter import LogoHunter

logger = logging.getLogger("my_app")
logger.setLevel(logging.INFO)

hunter = LogoHunter()
result = await hunter.get_customer_logo("github.com", logger=logger)
```


## Contributing

- Issues and PRs are welcome.
- The scoring system is designed to be extensible — contributions to rules are appreciated.
- Run tests with pytest (see `pyproject.toml` for dev dependencies).


## License

MIT License - see LICENSE file for details.


## Changelog

See [CHANGES.md](CHANGES.md) for the complete release history. Current highlights:

### 0.4.0
- **Intentional breaking API change:** candidate metadata type `Icon` was renamed to `LogoCandidate` without a compatibility alias
- Library logging no longer configures root logging or mutates global logger state
- Concurrent operations can safely use separate custom loggers

### 0.3.0
- **Intentional breaking API change:** `get_customer_logo()` now returns `LogoResult` instead of raw bytes
- Results expose format, media type, dimensions, source, score, and selected candidate metadata
- SVG dimensions are extracted from serialized markup when available

### 0.2.0
- Inline SVG logo discovery and candidate-based fetching
- Semantic scoring for logo containers, home links, headers, and BEM-style class names
- Redirect-aware URL resolution and improved HTTP error reporting
