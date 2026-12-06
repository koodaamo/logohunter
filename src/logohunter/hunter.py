import contextvars
import hashlib
import json
import logging
import re
from io import BytesIO
from typing import NamedTuple
from urllib.parse import urljoin, urlparse

import httpx
from PIL import Image
from selectolax.lexbor import LexborHTMLParser as HTMLParser
from selectolax.lexbor import LexborNode as Node

from .rules.utils import has_strong_logo_context
from .scoring import get_scoring_engine

# Library logger. Consumers configure handlers and levels in their application.
logger = logging.getLogger(__name__)
_active_logger: contextvars.ContextVar[logging.Logger] = contextvars.ContextVar(
    "logohunter_active_logger", default=logger
)


def _log() -> logging.Logger:
    """Return the task-local logger for the current operation."""
    return _active_logger.get()


class LogoCandidate(NamedTuple):
    """Metadata for one discovered logo candidate."""

    url: str = ""
    width: int = 0
    height: int = 0
    format: str = ""
    alt_text: str = ""
    css_classes: str = ""
    element_id: str = ""
    parent_classes: list[str] = []
    score: int = 0
    rule_details: list = []
    source_type: str = "unknown"
    source_context: str = ""
    inline_svg: str = ""
    parent_ids: list[str] = []
    parent_tags: list[str] = []
    parent_title: str = ""
    parent_rel: str = ""
    home_link: bool = False
    content_hash: str = ""


class LogoResult(NamedTuple):
    """Processed logo content and metadata about the selected candidate."""

    content: bytes
    format: str
    media_type: str
    source_type: str
    url: str | None
    inline: bool
    width: int
    height: int
    original_width: int
    original_height: int
    score: int
    candidate: LogoCandidate


class ElementContext(NamedTuple):
    """HTML context inherited from an element's ancestors."""

    parent_classes: list[str]
    parent_ids: list[str]
    parent_tags: list[str]
    parent_title: str
    parent_rel: str
    home_link: bool


class LogoHunter:
    """Async logo hunting class using httpx and selectolax."""

    # Discovery selectors in priority order with context
    LOGO_SELECTORS: list[tuple[str, str, str, int]] = [
        # (selector, attribute, context, base_score)
        ('link[rel="manifest"]', "href", "manifest", 200),
        ('link[rel="apple-touch-icon"]', "href", "apple-touch", 150),
        ('link[rel="apple-touch-icon-precomposed"]', "href", "apple-touch", 150),
        ('link[rel="icon"][type="image/svg+xml"]', "href", "favicon", 100),
        ('link[rel="icon"]', "href", "favicon", 100),
        ('link[rel="shortcut icon"]', "href", "favicon", 100),
        ('meta[property="og:image"]', "content", "social", 50),
        ('meta[name="og:image"]', "content", "social", 50),
        ('meta[name="twitter:image"]', "content", "social", 50),
        ('meta[name="msapplication-TileImage"]', "content", "favicon", 100),
    ]

    # Common fallback locations
    FALLBACK_LOCATIONS: list[str] = [
        "/favicon.svg",
        "/logo.svg",
        "/icon.svg",
        "/favicon-512x512.png",
        "/apple-touch-icon.png",
        "/apple-touch-icon-precomposed.png",
        "/favicon.ico",
    ]

    # Regex for extracting dimensions from filenames
    SIZE_REGEX: re.Pattern[str] = re.compile(
        r"(?P<width>\d{2,4})x(?P<height>\d{2,4})", flags=re.IGNORECASE
    )

    # Default headers modeled on a current browser
    DEFAULT_HEADERS: dict[str, str] = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) "
            "Version/18.1 Safari/605.1.15"
        ),
        "Accept": (
            "text/html,application/xhtml+xml,application/xml;q=0.9,"
            "image/avif,image/webp,image/png,image/svg+xml,*/*;q=0.8"
        ),
        "Accept-Language": "en-US,en;q=0.9",
        "Upgrade-Insecure-Requests": "1",
    }

    INLINE_SVG_CONTEXT_PATTERNS: list[str] = [
        "header-logo",
        "site-logo",
        "company-logo",
        "navbar-brand",
        "logo-img",
        "brand-img",
        "site-icon",
        "brand",
        "logo",
    ]

    FORMAT_MEDIA_TYPES: dict[str, str] = {
        "SVG": "image/svg+xml",
        "PNG": "image/png",
        "JPEG": "image/jpeg",
        "WEBP": "image/webp",
        "GIF": "image/gif",
        "ICO": "image/x-icon",
    }

    def __init__(self) -> None:
        self.last_error: str | None = None

    @staticmethod
    def _parse_svg_length(value: str | None) -> int:
        """Parse a numeric SVG length in pixels."""
        if not value:
            return 0
        match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)(?:px)?\s*", value)
        return int(float(match.group(1))) if match else 0

    @staticmethod
    def _extract_svg_content_dimensions(svg_content: str) -> tuple[int, int]:
        """Extract width and height from SVG markup using attributes or viewBox."""
        svg_match = re.search(r"<svg\b(?P<attrs>[^>]*)>", svg_content, re.IGNORECASE)
        if not svg_match:
            return 0, 0

        attrs = svg_match.group("attrs")

        def attribute(name: str) -> str:
            match = re.search(
                rf"\b{name}\s*=\s*([\"'])(.*?)\1", attrs, re.IGNORECASE | re.DOTALL
            )
            return match.group(2).strip() if match else ""

        width = LogoHunter._parse_svg_length(attribute("width"))
        height = LogoHunter._parse_svg_length(attribute("height"))

        viewbox = attribute("viewBox")
        if viewbox and (not width or not height):
            parts = re.split(r"[\s,]+", viewbox.strip())
            if len(parts) == 4:
                try:
                    viewbox_width = int(float(parts[2]))
                    viewbox_height = int(float(parts[3]))
                    width = width or viewbox_width
                    height = height or viewbox_height
                except (TypeError, ValueError):
                    pass

        return width, height

    @staticmethod
    def _normalized_output_format(output_format: str) -> str:
        """Return the normalized output format name."""
        normalized = output_format.upper()
        return "JPEG" if normalized == "JPG" else normalized

    @staticmethod
    def _media_type_for_format(format_name: str) -> str:
        """Return the media type for a normalized logo format."""
        return LogoHunter.FORMAT_MEDIA_TYPES.get(
            format_name, "application/octet-stream"
        )

    @staticmethod
    def _scoring_kwargs(
        icon: LogoCandidate,
        img: Image.Image | None,
        width: int,
        height: int,
        svg_content: str,
    ) -> dict:
        """Build the complete scoring context for a candidate."""
        return {
            "img": img,
            "width": width,
            "height": height,
            "url": icon.url,
            "alt_text": icon.alt_text,
            "css_classes": icon.css_classes,
            "element_id": icon.element_id,
            "parent_classes": icon.parent_classes,
            "svg_content": svg_content,
            "parent_ids": icon.parent_ids,
            "parent_tags": icon.parent_tags,
            "parent_title": icon.parent_title,
            "parent_rel": icon.parent_rel,
            "home_link": icon.home_link,
            "source_type": icon.source_type,
            "source_context": icon.source_context,
        }

    async def _calculate_score_with_rules(
        self, icon: LogoCandidate, client: httpx.AsyncClient
    ) -> tuple[int, list]:
        """Calculate score using rule-based scoring system."""
        try:
            svg_content = ""
            img = None
            actual_width = icon.width
            actual_height = icon.height

            if icon.inline_svg:
                svg_content = icon.inline_svg
            else:
                # Load the image to get actual dimensions
                response = await client.get(icon.url, headers=self.DEFAULT_HEADERS)
                response.raise_for_status()
                img_data = response.content

                content_type = response.headers.get("Content-Type", "")
                if "svg" in content_type:
                    # For SVG, store content and read dimensions from the markup
                    svg_content = img_data.decode("utf-8")
                    svg_width, svg_height = LogoHunter._extract_svg_content_dimensions(
                        svg_content
                    )
                    actual_width = icon.width or svg_width or 100
                    actual_height = icon.height or svg_height or 100
                else:
                    # For raster images, load with PIL
                    img = Image.open(BytesIO(img_data))
                    actual_width, actual_height = img.size

            # Use actual dimensions from image, fallback to HTML attributes
            width = actual_width if actual_width else icon.width
            height = actual_height if actual_height else icon.height

            scoring_engine = get_scoring_engine()
            score, rule_details = scoring_engine.calculate_score(
                **self._scoring_kwargs(icon, img, width, height, svg_content)
            )

            label = icon.url or "inline SVG"
            _log().debug(
                f"Scored icon {label}: {score} points from {len(rule_details)} rules"
            )
            return score, rule_details

        except Exception as e:
            label = icon.url or "inline SVG"
            _log().debug(f"Error scoring icon {label}: {e}")
            # Fallback to basic scoring without image loading
            scoring_engine = get_scoring_engine()
            score, rule_details = scoring_engine.calculate_score(
                **self._scoring_kwargs(
                    icon, None, icon.width, icon.height, icon.inline_svg
                )
            )
            return score, rule_details

    @staticmethod
    def _get_parent_context(element: Node) -> ElementContext:
        """Extract semantic context from all parent elements up to document root."""
        parent_classes = []
        parent_ids = []
        parent_tags = []
        parent_title = ""
        parent_rel = ""
        home_link = False
        current = element.parent

        while current is not None:
            attributes = getattr(current, "attributes", {}) or {}
            tag = (getattr(current, "tag", "") or "").lower()

            if tag:
                parent_tags.append(tag)

            class_attr = attributes.get("class", "")
            if class_attr:
                parent_classes.append(class_attr)

            id_attr = attributes.get("id", "")
            if id_attr:
                parent_ids.append(id_attr)

            title_attr = attributes.get("title", "") or attributes.get("aria-label", "")
            if title_attr and not parent_title:
                parent_title = title_attr

            rel_attr = attributes.get("rel", "")
            if rel_attr and not parent_rel:
                parent_rel = rel_attr

            if tag == "a":
                href = attributes.get("href", "").strip()
                rel_tokens = set(rel_attr.lower().split())
                if "home" in rel_tokens or href == "/":
                    home_link = True

            current = current.parent

        return ElementContext(
            parent_classes,
            parent_ids,
            parent_tags,
            parent_title,
            parent_rel,
            home_link,
        )

    @staticmethod
    def _get_parent_classes(element: Node) -> list[str]:
        """Extract class names from all parent elements up to document root."""
        return LogoHunter._get_parent_context(element).parent_classes

    @staticmethod
    async def _check_manifest(
        domain: str, client: httpx.AsyncClient, manifest_url: str
    ) -> list[LogoCandidate]:
        """Parse Web App Manifest for icons."""
        icons = []

        try:
            response = await client.get(manifest_url)
            response.raise_for_status()
            manifest = json.loads(response.text)

            manifest_icons = manifest.get("icons", [])
            for icon_info in manifest_icons:
                src = icon_info.get("src", "")
                if not src:
                    continue

                # Convert relative URLs to absolute
                if src.startswith("//"):
                    src = f"https:{src}"
                elif not src.startswith("http"):
                    src = urljoin(manifest_url, src)

                # Get dimensions
                sizes = icon_info.get("sizes", "")
                width = height = 0

                if sizes and sizes.lower() != "any":
                    size_parts = sizes.split("x")
                    if len(size_parts) == 2:
                        try:
                            width = int(size_parts[0])
                            height = int(size_parts[1])
                        except ValueError:
                            pass

                # Get format from src
                parsed_url = urlparse(src)
                format_ext = (
                    parsed_url.path.split(".")[-1].lower()
                    if "." in parsed_url.path
                    else ""
                )

                # Check purpose (prioritize "any" or "maskable")
                purpose = icon_info.get("purpose", "any")
                base_score = 220 if purpose in ["any", "maskable"] else 200

                icon = LogoCandidate(
                    src,
                    width,
                    height,
                    format_ext,
                    score=base_score,
                    source_type="manifest",
                    source_context="manifest",
                )
                icons.append(icon)

        except Exception as e:
            _log().debug(f"Failed to parse manifest {manifest_url}: {e}")

        return icons

    @staticmethod
    async def _get_fallback_icons(
        domain: str, client: httpx.AsyncClient, base_url: str | None = None
    ) -> list[LogoCandidate]:
        """Check common fallback locations for icons."""
        icons = []
        base_url = base_url or f"https://{domain}"

        for path in LogoHunter.FALLBACK_LOCATIONS:
            try:
                url = urljoin(base_url, path)
                response = await client.head(url, follow_redirects=True)

                if response.status_code == 200:
                    # Extract format from path
                    format_ext = path.split(".")[-1].lower() if "." in path else ""

                    # Try to extract dimensions from filename
                    width = height = 0
                    match = LogoHunter.SIZE_REGEX.search(path)
                    if match:
                        try:
                            width = int(match.group("width"))
                            height = int(match.group("height"))
                        except ValueError:
                            pass

                    # Default sizes for known patterns
                    if "apple-touch-icon" in path and width == 0:
                        width = height = 180

                    icon = LogoCandidate(
                        str(response.url),
                        width,
                        height,
                        format_ext,
                        score=25,
                        source_type="fallback",
                        source_context=path,
                    )
                    icons.append(icon)

            except Exception as e:
                url = urljoin(base_url, path)
                _log().debug(f"Fallback check failed for {url}: {e}")

        return icons

    @staticmethod
    def _extract_dimensions(element: Node) -> tuple[int, int]:
        """Extract width and height from element attributes or filename."""
        # Try to get dimensions from sizes attribute
        sizes = element.attributes.get("sizes", "")
        if sizes and sizes.lower() != "any":
            size_list = sizes.split(" ")

            # Sort by area (width * height) to get largest first
            def size_key(size_str):
                match = re.split(r"[x×]", size_str)
                if len(match) == 2:
                    try:
                        w = int("".join(c for c in match[0] if c.isdigit()))
                        h = int("".join(c for c in match[1] if c.isdigit()))
                        return w * h
                    except ValueError:
                        return 0
                return 0

            size_list.sort(key=size_key, reverse=True)
            if size_list:
                match = re.split(r"[x×]", size_list[0])
                if len(match) == 2:
                    try:
                        width = int("".join(c for c in match[0] if c.isdigit()))
                        height = int("".join(c for c in match[1] if c.isdigit()))
                        return width, height
                    except ValueError:
                        pass

        # Try to extract from href/content filename
        href = element.attributes.get("href", "") or element.attributes.get(
            "content", ""
        )
        if href:
            match = LogoHunter.SIZE_REGEX.search(href)
            if match:
                try:
                    width = int(match.group("width"))
                    height = int(match.group("height"))
                    return width, height
                except ValueError:
                    pass

        return 0, 0

    @staticmethod
    def _parse_svg_dimension(value: str | None) -> int:
        """Parse an SVG length value into pixels when possible."""
        if not value or "%" in value:
            return 0

        match = re.match(r"^\s*(\d+(?:\.\d+)?)(?:px)?\s*$", value)
        if not match:
            return 0

        return int(round(float(match.group(1))))

    @staticmethod
    def _extract_svg_dimensions(element: Node) -> tuple[int, int]:
        """Extract SVG dimensions from width, height, or viewBox attributes."""
        width = LogoHunter._parse_svg_dimension(element.attributes.get("width"))
        height = LogoHunter._parse_svg_dimension(element.attributes.get("height"))

        if width and height:
            return width, height

        viewbox = element.attributes.get("viewBox", "") or element.attributes.get(
            "viewbox", ""
        )
        parts = re.split(r"[\s,]+", viewbox.strip())
        if len(parts) == 4:
            try:
                viewbox_width = int(round(float(parts[2])))
                viewbox_height = int(round(float(parts[3])))
                width = width or viewbox_width
                height = height or viewbox_height
            except ValueError:
                pass

        return width, height

    @staticmethod
    def _normalize_inline_svg(svg: Node, base_url: str) -> str:
        """Serialize an inline SVG and prepare it for standalone use."""
        content = (svg.html or "").strip()
        if not content.startswith("<svg"):
            return ""

        def absolutize_reference(match: re.Match[str]) -> str:
            attribute = match.group(1)
            quote = match.group(2)
            value = match.group(3)
            if value.startswith(("#", "data:", "http://", "https://")):
                return match.group(0)
            if value.startswith("//"):
                absolute_url = f"https:{value}"
            else:
                absolute_url = urljoin(base_url, value)
            return f"{attribute}={quote}{absolute_url}{quote}"

        content = re.sub(
            r"\b((?:xlink:)?href)\s*=\s*([\"'])([^\"']+)\2",
            absolutize_reference,
            content,
            flags=re.IGNORECASE,
        )

        opening_tag = re.match(r"(?is)^<svg\b([^>]*)>", content)
        if not opening_tag:
            return ""

        attributes = opening_tag.group(1)
        insertions = []
        if not re.search(r"\bxmlns\s*=", attributes, flags=re.IGNORECASE):
            insertions.append('xmlns="http://www.w3.org/2000/svg"')
        if "xlink:" in content and not re.search(
            r"\bxmlns:xlink\s*=", attributes, flags=re.IGNORECASE
        ):
            insertions.append('xmlns:xlink="http://www.w3.org/1999/xlink"')

        if insertions:
            content = re.sub(
                r"(?is)^<svg\b",
                "<svg " + " ".join(insertions),
                content,
                count=1,
            )

        return content

    @staticmethod
    def _hash_svg_content(content: str) -> str:
        """Create a stable deduplication hash for SVG markup."""
        normalized = re.sub(r"\s+", " ", content).strip()
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    @staticmethod
    def _create_inline_svg_icon(
        svg: Node, base_url: str, source_context: str
    ) -> LogoCandidate | None:
        """Create a candidate from an inline SVG element."""
        content = LogoHunter._normalize_inline_svg(svg, base_url)
        if not content:
            return None

        width, height = LogoHunter._extract_svg_dimensions(svg)
        context = LogoHunter._get_parent_context(svg)

        svg_title = ""
        title_element = svg.css_first("title")
        if title_element is not None:
            svg_title = (title_element.text() or "").strip()

        alt_text = (
            svg.attributes.get("aria-label", "")
            or svg.attributes.get("title", "")
            or svg_title
            or context.parent_title
        )

        return LogoCandidate(
            "",
            width,
            height,
            "svg",
            alt_text,
            svg.attributes.get("class", ""),
            svg.attributes.get("id", ""),
            context.parent_classes,
            source_type="inline-svg",
            source_context=source_context,
            inline_svg=content,
            parent_ids=context.parent_ids,
            parent_tags=context.parent_tags,
            parent_title=context.parent_title,
            parent_rel=context.parent_rel,
            home_link=context.home_link,
            content_hash=LogoHunter._hash_svg_content(content),
        )

    @staticmethod
    def _find_inline_svgs_by_context(
        tree: HTMLParser, base_url: str
    ) -> list[LogoCandidate]:
        """Find inline SVG elements in logo-like containers."""
        icons = []
        seen_hashes = set()

        def add_svg(svg: Node, source_context: str) -> None:
            icon = LogoHunter._create_inline_svg_icon(svg, base_url, source_context)
            if icon is None or icon.content_hash in seen_hashes:
                return
            seen_hashes.add(icon.content_hash)
            icons.append(icon)

        try:
            for pattern in LogoHunter.INLINE_SVG_CONTEXT_PATTERNS:
                elements = tree.css(f'[class*="{pattern}"]') + tree.css(
                    f'[id*="{pattern}"]'
                )

                for element in elements:
                    if element.tag == "svg":
                        add_svg(element, pattern)
                    else:
                        for svg in element.css("svg"):
                            add_svg(svg, pattern)

            for svg in tree.css("svg"):
                icon = LogoHunter._create_inline_svg_icon(svg, base_url, "svg-keyword")
                if icon is None or icon.content_hash in seen_hashes:
                    continue

                searchable_text = " ".join(
                    [
                        icon.css_classes,
                        icon.element_id,
                        icon.alt_text,
                        " ".join(icon.parent_classes),
                        " ".join(icon.parent_ids),
                    ]
                ).lower()
                if "logo" in searchable_text or "brand" in searchable_text:
                    seen_hashes.add(icon.content_hash)
                    icons.append(icon)

        except Exception as e:
            _log().debug(f"Error in inline SVG search: {e}")

        return icons

    @staticmethod
    async def _find_icons_from_html(
        domain: str,
        html_content: str,
        client: httpx.AsyncClient,
        base_url: str | None = None,
    ) -> list[LogoCandidate]:
        """Parse HTML and extract icon/logo candidates."""
        icons = []
        base_url = base_url or f"https://{domain}"

        try:
            tree = HTMLParser(html_content)

            # Check for manifest first
            manifest_links = tree.css('link[rel="manifest"]')
            for manifest_link in manifest_links:
                href = manifest_link.attributes.get("href", "")
                if href:
                    if href.startswith("//"):
                        manifest_url = f"https:{href}"
                    elif not href.startswith("http"):
                        manifest_url = urljoin(base_url, href)
                    else:
                        manifest_url = href

                    manifest_icons = await LogoHunter._check_manifest(
                        domain, client, manifest_url
                    )
                    icons.extend(manifest_icons)

            # Process other selectors
            for selector, attr, context, base_score in LogoHunter.LOGO_SELECTORS:
                if context == "manifest":  # Already handled above
                    continue

                elements = tree.css(selector)
                for element in elements:
                    href_value = element.attributes.get(attr, "")
                    if href_value is None:
                        continue
                    href = href_value.strip()

                    if not href or href.startswith("data:"):
                        continue

                    # Convert relative URLs to absolute
                    if href.startswith("//"):
                        href = f"https:{href}"
                    elif not href.startswith("http"):
                        href = urljoin(base_url, href)

                    # Extract dimensions
                    width, height = LogoHunter._extract_dimensions(element)

                    # Extract format from URL
                    parsed_url = urlparse(href)
                    format_ext = (
                        parsed_url.path.split(".")[-1].lower()
                        if "." in parsed_url.path
                        else ""
                    )

                    icon = LogoCandidate(
                        href,
                        width,
                        height,
                        format_ext,
                        score=base_score,
                        source_type=context,
                        source_context=context,
                    )
                    icons.append(icon)
                    _log().debug(f"Found {context} icon: {href} ({width}x{height})")

            # Search for logo/icon images by class and ID patterns
            logo_icons = LogoHunter._find_logo_images_by_class_id(tree, base_url)
            icons.extend(logo_icons)

            # Search for inline SVG logos
            inline_svg_icons = LogoHunter._find_inline_svgs_by_context(tree, base_url)
            icons.extend(inline_svg_icons)

        except Exception as e:
            _log().error(f"HTML parsing failed for {domain}: {e}")

        return icons

    @staticmethod
    def _create_dom_image_icon(
        img: Node, base_url: str, source_context: str
    ) -> LogoCandidate | None:
        """Create a candidate from a DOM image element."""
        src = img.attributes.get("src", "")
        if not src or src.startswith("data:"):
            return None

        # Convert relative URLs to absolute
        if src.startswith("//"):
            src = f"https:{src}"
        elif not src.startswith("http"):
            src = urljoin(base_url, src)

        context = LogoHunter._get_parent_context(img)
        alt_text = img.attributes.get("alt", "") or context.parent_title
        css_classes = img.attributes.get("class", "")
        element_id = img.attributes.get("id", "")

        width = height = 0
        try:
            if img.attributes.get("width"):
                width = int(float(img.attributes.get("width", "0").replace("px", "")))
            if img.attributes.get("height"):
                height = int(float(img.attributes.get("height", "0").replace("px", "")))
        except (ValueError, TypeError):
            pass

        parsed_url = urlparse(src)
        path_parts = parsed_url.path.split(".")
        format_ext = ""
        if len(path_parts) > 1:
            format_ext = path_parts[-1].lower()
        elif "svg" in src.lower():
            format_ext = "svg"
        else:
            for fmt in ["png", "jpg", "jpeg", "webp", "gif"]:
                if fmt in src.lower():
                    format_ext = fmt
                    break

        return LogoCandidate(
            src,
            width,
            height,
            format_ext,
            alt_text,
            css_classes,
            element_id,
            context.parent_classes,
            source_type="dom-img",
            source_context=source_context,
            parent_ids=context.parent_ids,
            parent_tags=context.parent_tags,
            parent_title=context.parent_title,
            parent_rel=context.parent_rel,
            home_link=context.home_link,
        )

    @staticmethod
    def _find_logo_images_by_class_id(
        tree: HTMLParser, base_url: str
    ) -> list[LogoCandidate]:
        """Find logo images by searching for elements with logo/icon class/ID patterns."""
        icons = []
        found_data = (
            {}
        )  # Track URLs with their context to allow better context assignment

        # Logo/icon class and ID patterns for img element detection
        logo_patterns = [
            "logo",
            "icon",
            "brand",
            "header-logo",
            "site-logo",
            "company-logo",
            "navbar-brand",
            "logo-img",
            "brand-img",
            "site-icon",
        ]

        try:
            # Search for elements with logo-related class or ID attributes
            for pattern in logo_patterns:
                # Search by class
                elements_by_class = tree.css(f'[class*="{pattern}"]')
                # Search by ID
                elements_by_id = tree.css(f'[id*="{pattern}"]')

                all_elements = elements_by_class + elements_by_id

                for element in all_elements:
                    # Look for img tags within this element (including itself)
                    img_elements = []

                    # Check if the element itself is an img
                    if element.tag == "img":
                        img_elements.append(element)
                    else:
                        # Search for img tags within this element
                        img_elements.extend(element.css("img"))

                    for img in img_elements:
                        icon = LogoHunter._create_dom_image_icon(
                            img, base_url, "logo-container"
                        )
                        if icon is not None:
                            icons.append(icon)

            # Also search for all img elements that have "logo" in their attributes
            logo_keyword_icons = LogoHunter._find_logo_images_by_keyword(
                tree, base_url, found_data
            )
            icons.extend(logo_keyword_icons)

        except Exception as e:
            _log().debug(f"Error in logo class/ID search: {e}")

        return icons

    @staticmethod
    def _find_logo_images_by_keyword(
        tree: HTMLParser, base_url: str, found_data: dict
    ) -> list[LogoCandidate]:
        """Find img elements that have 'logo' keyword in filename, class, id, or alt attributes."""
        icons = []

        try:
            for img in tree.css("img"):
                icon = LogoHunter._create_dom_image_icon(img, base_url, "logo-keyword")
                if icon is None:
                    continue

                logo_sources = []
                if "logo" in icon.url.lower():
                    logo_sources.append("filename")
                if icon.css_classes and "logo" in icon.css_classes.lower():
                    logo_sources.append("class")
                if icon.element_id and "logo" in icon.element_id.lower():
                    logo_sources.append("id")
                if icon.alt_text and "logo" in icon.alt_text.lower():
                    logo_sources.append("alt")

                if logo_sources:
                    icons.append(icon)
                    _log().debug(
                        f"Found logo-keyword icon: {icon.url} "
                        f"({icon.width}x{icon.height}) via {', '.join(logo_sources)}"
                    )

        except Exception as e:
            _log().debug(f"Error in logo keyword search: {e}")

        return icons

    def _validate_icon(self, icon: LogoCandidate, image: Image.Image) -> bool:
        """Validate if the icon is suitable as a logo."""
        try:
            width, height = image.size
            _log().debug(f"Validating {icon.url}: {width}x{height}")

            # Check aspect ratio; strong logo containers often use wide wordmarks
            if width > 0 and height > 0:
                aspect_ratio = max(width, height) / min(width, height)
                strong_logo_context = has_strong_logo_context(
                    icon.parent_classes, icon.parent_ids
                )
                max_aspect_ratio = 10.0 if strong_logo_context else 2.0
                if aspect_ratio > max_aspect_ratio:
                    label = icon.url or "inline SVG"
                    _log().debug(
                        f"Rejecting {label} - bad aspect ratio: "
                        f"{aspect_ratio} (>{max_aspect_ratio})"
                    )
                    return False

            # Check minimum size
            if max(width, height) < 16:
                _log().debug(f"Rejecting {icon.url} - too small: {width}x{height}")
                return False

            # Check file size for different formats
            if icon.format.lower() == "svg":
                # SVG files should be reasonable size
                _log().debug(f"Accepting SVG {icon.url}: {width}x{height}")
                return True  # We can't check size without downloading

            # For raster images, check reasonable size limits
            if width * height > 2048 * 2048:  # Very large images
                _log().debug(f"Rejecting {icon.url} - too large: {width}x{height}")
                return False

            _log().debug(f"Accepting {icon.url}: {width}x{height}")
            return True

        except Exception as e:
            _log().debug(f"Validation failed for {icon.url}: {e}")
            return False

    @staticmethod
    def _candidate_key(icon: LogoCandidate) -> str:
        """Return the deduplication key for a candidate."""
        if icon.url:
            return f"url:{icon.url}"
        if icon.content_hash:
            return f"inline:{icon.content_hash}"
        if icon.inline_svg:
            return f"inline:{LogoHunter._hash_svg_content(icon.inline_svg)}"
        return f"unknown:{id(icon)}"

    async def _score_icons(
        self, icons: list[LogoCandidate], client: httpx.AsyncClient
    ) -> list[LogoCandidate]:
        """Score candidates while preserving their full metadata."""
        scored_icons = []
        for icon in icons:
            rule_score, rule_details = await self._calculate_score_with_rules(
                icon, client
            )
            combined_details = []
            if icon.score:
                combined_details.append(
                    (f"source/{icon.source_type}: source priority", icon.score)
                )
            combined_details.extend(rule_details)
            scored_icons.append(
                icon._replace(
                    score=icon.score + rule_score,
                    rule_details=combined_details,
                )
            )
        return scored_icons

    async def _discover_logo_candidates(self, domain: str) -> list[LogoCandidate]:
        """Discover, deduplicate, and score all logo candidates."""
        self.last_error = None
        all_icons = []
        fallback_base_url = f"https://{domain}"

        async with httpx.AsyncClient(
            headers=LogoHunter.DEFAULT_HEADERS, timeout=30.0, follow_redirects=True
        ) as client:
            url = f"https://{domain}"
            try:
                response = await client.get(url)
                response.raise_for_status()

                response_url = str(response.url)
                if response_url.startswith(("http://", "https://")):
                    fallback_base_url = response_url
                    html_base_url = response_url
                else:
                    html_base_url = url

                html_icons = await self._find_icons_from_html(
                    domain, response.text, client, base_url=html_base_url
                )
                all_icons.extend(html_icons)

            except Exception as e:
                self.last_error = f"Failed to fetch {url}: {e}"
                _log().error(self.last_error)

            # Check fallback locations
            fallback_icons = await self._get_fallback_icons(
                domain, client, base_url=fallback_base_url
            )
            all_icons.extend(fallback_icons)

            unique_icons = {}
            for icon in all_icons:
                key = self._candidate_key(icon)
                if key not in unique_icons:
                    unique_icons[key] = icon

            scored_icons = await self._score_icons(list(unique_icons.values()), client)

        sorted_icons = sorted(scored_icons, key=lambda i: i.score, reverse=True)

        _log().info(f"Found {len(sorted_icons)} potential logos for {domain}:")
        for i, icon in enumerate(sorted_icons, 1):
            label = icon.url or "inline SVG"
            _log().info(f"  {i}. {label} (score: {icon.score})")

        return sorted_icons

    async def find_logo_urls(self, domain: str) -> list[str]:
        """Fetch remote logo URLs using async HTTP requests and HTML parsing.

        Inline SVG candidates cannot be represented as URLs. Use
        find_logo_candidates() when complete candidate metadata is needed.
        """
        candidates = await self._discover_logo_candidates(domain)
        return [icon.url for icon in candidates if icon.url]

    async def find_logo_candidates(self, domain: str) -> list[LogoCandidate]:
        """Fetch logo candidates with full LogoCandidate objects including scoring details."""
        return await self._discover_logo_candidates(domain)

    @staticmethod
    async def _fetch_remote_logo(
        client: httpx.AsyncClient, logo_url: str
    ) -> Image.Image | str | None:
        """Fetch and decode a remote logo URL."""
        try:
            _log().debug(f"Fetching logo from {logo_url}")
            response = await client.get(logo_url)
            response.raise_for_status()

            content_type = response.headers.get("Content-Type", "")
            valid_types = [
                "image/png",
                "image/svg+xml",
                "image/webp",
                "image/x-icon",
                "image/jpeg",
                "image/jpg",
                "image/gif",
            ]

            if not any(t in content_type for t in valid_types):
                _log().debug(
                    f"Skipping {logo_url} - unsupported content type: {content_type}"
                )
                return None

            if "svg" in content_type:
                _log().debug(f"Found SVG logo: {logo_url}")
                return response.content.decode("utf-8")

            image = Image.open(BytesIO(response.content))
            _log().debug(f"Successfully loaded image: {logo_url} ({image.size})")
            return image

        except Exception as e:
            _log().error(f"Failed to fetch logo from {logo_url}: {e}")
            return None

    async def _fetch_best_candidate_with_metadata(
        self, candidates: list[LogoCandidate]
    ) -> tuple[Image.Image | str, LogoCandidate] | None:
        """Fetch the best candidate and return both content and candidate metadata."""
        if not candidates:
            return None

        async with httpx.AsyncClient(
            headers=LogoHunter.DEFAULT_HEADERS, timeout=30.0, follow_redirects=True
        ) as client:
            for i, candidate in enumerate(candidates):
                label = candidate.url or "inline SVG"
                _log().debug(f"Trying candidate #{i + 1}: {label}")

                if candidate.inline_svg:
                    if "<svg" in candidate.inline_svg:
                        _log().info(f"Selected inline SVG logo (candidate #{i + 1})")
                        return candidate.inline_svg, candidate
                    _log().debug(f"Candidate #{i + 1} has invalid inline SVG")
                    continue

                if not candidate.url:
                    continue

                result = await self._fetch_remote_logo(client, candidate.url)
                if result is not None:
                    if isinstance(result, Image.Image) and not self._validate_icon(
                        candidate, result
                    ):
                        _log().debug(f"Candidate #{i + 1} failed image validation")
                        continue
                    _log().info(f"Selected logo: {candidate.url} (candidate #{i + 1})")
                    return result, candidate

                _log().debug(f"Candidate #{i + 1} failed validation")

            _log().warning("No suitable logo found after validation")
            return None

    async def fetch_best_candidate(
        self, candidates: list[LogoCandidate]
    ) -> Image.Image | str | None:
        """Fetch the best candidate, using embedded SVG content when present."""
        selection = await self._fetch_best_candidate_with_metadata(candidates)
        return selection[0] if selection else None

    async def fetch_best_logo(self, logo_urls: list[str]) -> Image.Image | str | None:
        """Fetch the best quality remote logo image.

        This method is retained for URL-based callers. New code should use
        fetch_best_candidate() so inline SVG candidates are supported.
        """
        if not logo_urls:
            return None

        async with httpx.AsyncClient(
            headers=LogoHunter.DEFAULT_HEADERS, timeout=30.0, follow_redirects=True
        ) as client:
            for i, url in enumerate(logo_urls):
                _log().debug(f"Trying candidate #{i + 1}: {url}")
                result = await self._fetch_remote_logo(client, url)
                if result is not None:
                    if isinstance(result, Image.Image) and not self._validate_icon(
                        LogoCandidate(url=url), result
                    ):
                        _log().debug(f"Candidate #{i + 1} failed image validation")
                        continue
                    _log().info(f"Selected logo: {url} (candidate #{i + 1})")
                    return result
                _log().debug(f"Candidate #{i + 1} failed validation")

            _log().warning("No suitable logo found after validation")
            return None

    @staticmethod
    def process_image(
        image: Image.Image | str,
        output_format: str = "PNG",
        resize_to: tuple[int, int] | None = None,
    ) -> bytes:
        """Process and optionally resize image, return as bytes in specified format.
        For SVG strings, returns the SVG content as bytes."""
        # Handle SVG string content
        if isinstance(image, str):
            # For SVG, just return the string as UTF-8 bytes
            return image.encode("utf-8")

        # Handle PIL Image objects
        # Resize if requested
        if resize_to:
            image = image.resize(resize_to, Image.Resampling.LANCZOS)

        # Save to byte buffer
        byte_arr = BytesIO()

        # Handle different output formats
        save_format = LogoHunter._normalized_output_format(output_format)

        # Convert RGBA to RGB for JPEG format
        if save_format == "JPEG" and image.mode in ("RGBA", "P"):
            background = Image.new("RGB", image.size, (255, 255, 255))
            if image.mode == "P":
                image = image.convert("RGBA")
            background.paste(
                image, mask=image.split()[-1] if image.mode == "RGBA" else None
            )
            image = background

        image.save(byte_arr, format=save_format)
        return byte_arr.getvalue()

    async def get_customer_logo(
        self,
        customer_name_or_domain: str,
        output_format: str = "PNG",
        resize_to: tuple[int, int] | None = None,
        logger: logging.Logger | None = None,
    ) -> LogoResult | None:
        """Retrieve, process, and describe the customer's selected logo.

        The returned content is processed bytes. Its metadata describes the output
        format, media type, final dimensions, original dimensions, and selected
        candidate. SVG content is returned as SVG bytes without rasterization.
        """
        # Use the provided logger for this async operation without mutating
        # process-global logging state. Context variables are task-local, so
        # concurrent operations can safely use different loggers.
        log = logger or _active_logger.get()
        logger_token = _active_logger.set(log)

        try:
            candidates = await self.find_logo_candidates(customer_name_or_domain)

            if not candidates:
                log.debug("No logo candidates found")
                return None

            selection = await self._fetch_best_candidate_with_metadata(candidates)

            if not selection:
                log.debug("No suitable logo found")
                return None

            best_logo, candidate = selection
            content = LogoHunter.process_image(
                best_logo, output_format=output_format, resize_to=resize_to
            )

            if isinstance(best_logo, str):
                svg_width, svg_height = LogoHunter._extract_svg_content_dimensions(
                    best_logo
                )
                width = svg_width or candidate.width
                height = svg_height or candidate.height
                original_width = width
                original_height = height
                output_format_name = "SVG"
            else:
                original_width, original_height = best_logo.size
                if resize_to:
                    width, height = resize_to
                else:
                    width, height = best_logo.size
                output_format_name = LogoHunter._normalized_output_format(output_format)

            return LogoResult(
                content=content,
                format=output_format_name,
                media_type=LogoHunter._media_type_for_format(output_format_name),
                source_type=candidate.source_type,
                url=candidate.url or None,
                inline=bool(candidate.inline_svg),
                width=width,
                height=height,
                original_width=original_width,
                original_height=original_height,
                score=candidate.score,
                candidate=candidate,
            )
        finally:
            _active_logger.reset(logger_token)
