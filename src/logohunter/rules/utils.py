"""Shared helpers for HTML context scoring rules."""

import re
from collections.abc import Iterable

LOGO_TOKEN_PATTERN = re.compile(r"(?:^|[-_])(?:logo|brand)(?:$|[-_])")

LOGO_TOKEN_PATTERNS = {
    "logo",
    "brand",
    "site-logo",
    "header-logo",
    "company-logo",
    "navbar-brand",
    "brand-logo",
    "logo-img",
    "brand-img",
    "site-brand",
}


def attribute_tokens(values: Iterable[str | None]) -> set[str]:
    """Split HTML class and ID attributes into whitespace-separated tokens."""
    tokens = set()
    for value in values:
        if not value:
            continue
        for token in re.split(r"\s+", str(value).lower()):
            token = token.strip(".,:;#[]()")
            if token:
                tokens.add(token)
    return tokens


def context_tokens(
    parent_classes: list[str], parent_ids: list[str] | None = None
) -> set[str]:
    """Return class and ID tokens for ancestor elements."""
    return attribute_tokens([*parent_classes, *(parent_ids or [])])


def has_strong_logo_context(
    parent_classes: list[str], parent_ids: list[str] | None = None
) -> bool:
    """Check for high-confidence logo or brand tokens, including BEM naming."""
    tokens = context_tokens(parent_classes, parent_ids)
    if tokens & LOGO_TOKEN_PATTERNS:
        return True

    return any(LOGO_TOKEN_PATTERN.search(token) for token in tokens)


def has_logo_context(
    parent_classes: list[str], parent_ids: list[str] | None = None
) -> bool:
    """Check for exact or compound logo/brand tokens."""
    if has_strong_logo_context(parent_classes, parent_ids):
        return True

    tokens = context_tokens(parent_classes, parent_ids)
    return any("logo" in token or "brand" in token for token in tokens)
