"""HTML-based bonus scoring rules for logo detection."""

from urllib.parse import urlparse

from PIL import Image

from logohunter.rules.utils import (
    context_tokens,
    has_logo_context,
    has_strong_logo_context,
)


def logo_in_filename(
    img: Image.Image,
    width: int,
    height: int,
    url: str,
    alt_text: str,
    css_classes: str,
    element_id: str,
    parent_classes: list[str],
    **kwargs,
) -> bool:
    """Award bonus for 'logo' keyword in filename"""
    filename = urlparse(url).path.lower()
    return "logo" in filename


def logo_in_alt_text(
    img: Image.Image,
    width: int,
    height: int,
    url: str,
    alt_text: str,
    css_classes: str,
    element_id: str,
    parent_classes: list[str],
    **kwargs,
) -> bool:
    """Award bonus for 'logo' keyword in alt text"""
    return alt_text and "logo" in alt_text.lower()


def logo_in_css_classes(
    img: Image.Image,
    width: int,
    height: int,
    url: str,
    alt_text: str,
    css_classes: str,
    element_id: str,
    parent_classes: list[str],
    **kwargs,
) -> bool:
    """Award bonus for 'logo' keyword in CSS classes"""
    return css_classes and "logo" in css_classes.lower()


def logo_in_element_id(
    img: Image.Image,
    width: int,
    height: int,
    url: str,
    alt_text: str,
    css_classes: str,
    element_id: str,
    parent_classes: list[str],
    **kwargs,
) -> bool:
    """Award bonus for 'logo' keyword in element ID"""
    return element_id and "logo" in element_id.lower()


def brand_keywords(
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
    """Award bonus for brand-related keywords in attributes"""
    keywords = ["brand", "icon", "header-logo", "site-logo", "company-logo"]
    matches = 0

    # Check filename
    filename = urlparse(url).path.lower()
    for keyword in keywords:
        if keyword in filename:
            matches += 1
            break

    # Check alt text
    if alt_text:
        alt_lower = alt_text.lower()
        for keyword in keywords:
            if keyword in alt_lower:
                matches += 1
                break

    # Check CSS classes
    if css_classes:
        classes_lower = css_classes.lower()
        for keyword in keywords:
            if keyword in classes_lower:
                matches += 1
                break

    # Check element ID
    if element_id:
        id_lower = element_id.lower()
        for keyword in keywords:
            if keyword in id_lower:
                matches += 1
                break

    return matches


def parent_logo_context(
    img: Image.Image,
    width: int,
    height: int,
    url: str,
    alt_text: str,
    css_classes: str,
    element_id: str,
    parent_classes: list[str],
    **kwargs,
) -> bool:
    """Award bonus for logo-related classes in parent elements"""
    return has_logo_context(parent_classes, kwargs.get("parent_ids", []))


def header_proximity(
    img: Image.Image,
    width: int,
    height: int,
    url: str,
    alt_text: str,
    css_classes: str,
    element_id: str,
    parent_classes: list[str],
    **kwargs,
) -> float:
    """Award bonus for images in header or navigation context"""
    parent_tags = kwargs.get("parent_tags", []) or []
    parent_ids = kwargs.get("parent_ids", []) or []

    if "header" in parent_tags:
        return 1.0
    if "nav" in parent_tags:
        return 0.67

    tokens = context_tokens(parent_classes, parent_ids)
    if tokens & {"header", "masthead"}:
        return 0.67
    if tokens & {"nav", "navigation", "navbar"}:
        return 0.33

    return 0


def strong_site_logo_context(
    img: Image.Image,
    width: int,
    height: int,
    url: str,
    alt_text: str,
    css_classes: str,
    element_id: str,
    parent_classes: list[str],
    **kwargs,
) -> bool:
    """Award strong bonus for exact site-logo or brand container tokens"""
    return has_strong_logo_context(parent_classes, kwargs.get("parent_ids", []))


def home_link_context(
    img: Image.Image,
    width: int,
    height: int,
    url: str,
    alt_text: str,
    css_classes: str,
    element_id: str,
    parent_classes: list[str],
    **kwargs,
) -> bool:
    """Award bonus for logo candidates inside a home link"""
    return bool(kwargs.get("home_link", False))
