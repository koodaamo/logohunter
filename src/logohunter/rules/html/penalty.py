"""HTML-based penalty scoring rules for logo detection."""

import re
from urllib.parse import urlparse

from PIL import Image

from logohunter.rules.utils import attribute_tokens, context_tokens


def social_media_context(
    img: Image.Image,
    width: int,
    height: int,
    url: str,
    alt_text: str,
    css_classes: str,
    element_id: str,
    parent_classes: list[str],
    **kwargs,
) -> int:
    """Apply penalty for social media preview images"""
    if kwargs.get("source_type") == "social":
        return True

    social_keywords = ["og:image", "twitter:image", "social", "share", "preview"]

    # Check if this looks like a social media image
    filename = urlparse(url).path.lower()

    # Check filename for social indicators
    for keyword in social_keywords:
        if keyword in filename:
            return True

    # Check alt text
    if alt_text:
        alt_lower = alt_text.lower()
        for keyword in social_keywords:
            if keyword in alt_lower:
                return True

    # Check CSS classes
    if css_classes:
        classes_lower = css_classes.lower()
        for keyword in social_keywords:
            if keyword in classes_lower:
                return True

    return False


def generic_image_names(
    img: Image.Image,
    width: int,
    height: int,
    url: str,
    alt_text: str,
    css_classes: str,
    element_id: str,
    parent_classes: list[str],
    **kwargs,
) -> int:
    """Apply penalty for generic image filenames"""
    generic_names = [
        "pic",
        "photo",
        "picture",
        "default",
        "placeholder",
    ]

    filename = urlparse(url).path.lower()

    for generic in generic_names:
        if generic in filename:
            return True

    return False


def deep_dom_nesting(
    img: Image.Image,
    width: int,
    height: int,
    url: str,
    alt_text: str,
    css_classes: str,
    element_id: str,
    parent_classes: list[str],
    **kwargs,
) -> int:
    """Apply penalty for images deeply nested in DOM"""
    parent_tags = kwargs.get("parent_tags", []) or []
    depth = len(parent_tags) if parent_tags else 0

    if depth > 15:
        return 1.0  # Very deeply nested
    elif depth > 12:
        return 0.5  # Quite deep
    elif depth > 10:
        return 0.25  # Moderately deep

    return False


def content_area_context(
    img: Image.Image,
    width: int,
    height: int,
    url: str,
    alt_text: str,
    css_classes: str,
    element_id: str,
    parent_classes: list[str],
    **kwargs,
) -> int:
    """Apply penalty for images in content areas"""
    parent_tags = kwargs.get("parent_tags", []) or []
    if "article" in parent_tags or "main" in parent_tags:
        return True

    content_tokens = {"content", "article", "post", "blog", "text"}
    tokens = context_tokens(parent_classes, kwargs.get("parent_ids", []))
    return bool(tokens & content_tokens)


def advertisement_context(
    img: Image.Image,
    width: int,
    height: int,
    url: str,
    alt_text: str,
    css_classes: str,
    element_id: str,
    parent_classes: list[str],
    **kwargs,
) -> int:
    """Apply penalty for advertisement-related images"""
    ad_patterns = [
        "advertisement",
        "banner",
        "promo",
        "sponsor",
        "affiliate",
        "campaign",
    ]

    # Check filename
    filename = urlparse(url).path.lower()
    for pattern in ad_patterns:
        if pattern in filename:
            return True

    # Check alt text
    if alt_text:
        alt_lower = alt_text.lower()
        for pattern in ad_patterns:
            if pattern in alt_lower:
                return True

    # Check CSS classes and parent classes
    class_tokens = attribute_tokens([css_classes])
    parent_tokens = context_tokens(parent_classes, kwargs.get("parent_ids", []))
    all_tokens = class_tokens | parent_tokens

    for token in all_tokens:
        for pattern in ad_patterns:
            if (
                token == pattern
                or token.startswith(f"{pattern}-")
                or token.endswith(f"-{pattern}")
            ):
                return True

    return False


def single_color_svg(
    img: Image.Image,
    width: int,
    height: int,
    url: str,
    alt_text: str,
    css_classes: str,
    element_id: str,
    parent_classes: list[str],
    **kwargs,
) -> int:
    """Apply penalty for SVG images that only use a single color (especially white/black)"""
    svg_content = kwargs.get("svg_content", "")
    if not svg_content:
        return False

    # Extract all color values from the SVG
    color_patterns = [
        r"fill\s*:\s*([^;}\s]+)",  # CSS fill: color
        r'fill\s*=\s*"([^"]+)"',  # attribute fill="color"
        r"stroke\s*:\s*([^;}\s]+)",  # CSS stroke: color
        r'stroke\s*=\s*"([^"]+)"',  # attribute stroke="color"
        r"color\s*:\s*([^;}\s]+)",  # CSS color: value
        r"stop-color\s*:\s*([^;}\s]+)",  # gradient stop-color
    ]

    colors = set()

    for pattern in color_patterns:
        matches = re.findall(pattern, svg_content, re.IGNORECASE)
        for match in matches:
            color = match.strip().lower()
            # Skip 'none' and 'transparent'
            if color not in ["none", "transparent", "inherit", "currentcolor"]:
                colors.add(color)

    # Convert common color names and hex values to normalized form
    normalized_colors = set()
    for color in colors:
        if color == "#fff" or color == "#ffffff" or color == "white":
            normalized_colors.add("white")
        elif color == "#000" or color == "#000000" or color == "black":
            normalized_colors.add("black")
        elif color.startswith("#"):
            normalized_colors.add(color)
        else:
            normalized_colors.add(color)

    # Only penalize single-color SVGs that are white or black
    if len(normalized_colors) <= 1:
        if "white" in normalized_colors or "#fff" in colors or "#ffffff" in colors:
            return 1.0  # Penalty for white-only
        elif "black" in normalized_colors or "#000" in colors or "#000000" in colors:
            return 1.0  # Penalty for black-only

    return False
