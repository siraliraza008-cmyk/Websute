"""Amazon Associates link building and validation."""

from __future__ import annotations

import re

PLACEHOLDER_TAGS = {"", "YOUR-TAG-20", "YOURTAG-20", "changeme", "your-tag-20"}

# Amazon Associates tags are store-name + locale suffix, e.g. "widgets-20"
# (US), "widgets-21" (UK), "widgets-22" (DE).
TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9\-_.]{1,48}-[0-9]{2}$")


def is_valid_tag(tag: str | None) -> bool:
    return bool(tag) and tag not in PLACEHOLDER_TAGS and bool(TAG_RE.match(tag))


def clean_host(marketplace: str = "amazon.com") -> str:
    """Normalise a marketplace string to a bare host like 'amazon.co.uk'."""
    host = (marketplace or "amazon.com").strip().lower()
    for prefix in ("https://", "http://"):
        if host.startswith(prefix):
            host = host[len(prefix):]
    host = host.strip("/")
    if host.startswith("www."):
        host = host[4:]
    return host or "amazon.com"


def build_affiliate_link(asin: str, tag: str, marketplace: str = "amazon.com") -> str:
    """Canonical, tagged product URL.

    Uses the short /dp/ASIN form, which redirects to the product page and
    carries the Associates tag for attribution. `linkCode=ll1` is the
    standard text-link code Associates reports understand.
    """
    if not asin:
        raise ValueError("ASIN is required to build an affiliate link")
    host = clean_host(marketplace)
    tag = (tag or "").strip()
    if tag:
        return f"https://www.{host}/dp/{asin}/?tag={tag}&linkCode=ll1&language=en_US"
    return f"https://www.{host}/dp/{asin}/"


def build_product_url(asin: str, marketplace: str = "amazon.com") -> str:
    return f"https://www.{clean_host(marketplace)}/dp/{asin}"


def display_link(asin: str, marketplace: str = "amazon.com") -> str:
    """Short human-friendly link shown on-screen in the video."""
    return f"amazon.{clean_host(marketplace).split('.')[-1]}/dp/{asin}"
