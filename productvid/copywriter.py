"""YouTube metadata generation: title, description, tags, pinned comment."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .models import Product

# YouTube limits
TITLE_LIMIT = 100
DESCRIPTION_LIMIT = 5000
TAG_TOTAL_LIMIT = 500
COMMENT_LIMIT = 10000

STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "for", "with", "to", "in", "on", "by",
    "from", "at", "is", "are", "was", "were", "be", "it", "this", "that", "your",
    "you", "our", "my", "as", "into", "up", "out", "includes", "including",
    "pack", "set", "piece", "pcs", "count",
}


@dataclass
class YouTubeCopy:
    title: str
    description: str
    tags: list[str] = field(default_factory=list)
    first_comment: str | None = None
    hashtags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "title": self.title,
            "description": self.description,
            "tags": self.tags,
            "first_comment": self.first_comment,
            "hashtags": self.hashtags,
        }


def clean_title(raw: str, limit: int = TITLE_LIMIT) -> str:
    """Make a product title YouTube-safe and within the character limit."""
    t = re.sub(r"\s+", " ", raw or "").strip()
    # Remove characters that are noisy or could be read as spammy symbols.
    t = t.replace("|", " - ").replace("—", "-").replace("–", "-")
    t = re.sub(r"[<>]", "", t)
    # Normalise " - " separators without breaking hyphenated words like 24-Hour
    t = re.sub(r"\s+-\s+", " - ", t)
    t = re.sub(r"\s*;\s*", " - ", t)
    t = re.sub(r"\s+", " ", t).strip(" -")
    if len(t) <= limit:
        return t
    cut = t[: limit - 1].rstrip()
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" -,") + "…"


def keywords_from_title(title: str, limit: int = 12) -> list[str]:
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", title.lower())
    seen: set[str] = set()
    kws: list[str] = []
    for w in words:
        if len(w) < 3 or w in STOPWORDS or w in seen:
            continue
        seen.add(w)
        kws.append(w)
        if len(kws) >= limit:
            break
    return kws


def build_tags(product: Product, max_tags: int = 12) -> list[str]:
    """Combine brand, product keywords, and category tags under YouTube's 500-char cap."""
    candidates: list[str] = []
    if product.brand:
        candidates.append(product.brand.lower())
    candidates.append(product.title.lower())
    candidates += keywords_from_title(product.title, limit=8)
    if product.category:
        candidates.append(product.category.lower().replace("-", " "))
    candidates += ["amazon best seller", "amazon finds", "amazon product", "product review", "best buy", "unboxing"]
    if product.asin:
        candidates.append(f"asin {product.asin.lower()}")

    seen: set[str] = set()
    tags: list[str] = []
    total = 0
    for tag in candidates:
        tag = tag.strip().lower()
        if not tag or tag in seen:
            continue
        if len(tag) > 60:
            continue
        if total + len(tag) + 1 > TAG_TOTAL_LIMIT:
            break
        seen.add(tag)
        tags.append(tag)
        total += len(tag) + 1
        if len(tags) >= max_tags:
            break
    return tags


def build_description(
    product: Product,
    affiliate_link: str,
    disclosure: str,
    *,
    hashtags: str = "",
    music_credit: str | None = None,
) -> str:
    lines: list[str] = []

    # Hook + product name
    lines.append(f"🔥 {product.title}")
    lines.append("")

    # Quick facts
    facts: list[str] = []
    if product.rank:
        facts.append(f"Amazon Best Seller rank: #{product.rank}")
    if product.rating:
        facts.append(f"Rating: {product.rating:.1f} / 5")
    if product.review_count:
        facts.append(f"{product.review_count:,} ratings")
    if product.price:
        facts.append(f"Price: {product.price}")
    if facts:
        lines.append("⭐ " + "  |  ".join(facts))
        lines.append("")

    # Feature bullets
    if product.features:
        lines.append("Key features:")
        for feat in product.features[:5]:
            feat = re.sub(r"\s+", " ", feat).strip()
            if len(feat) > 220:
                feat = feat[:217].rstrip() + "…"
            lines.append(f"• {feat}")
        lines.append("")

    # CTA with the affiliate link
    lines.append("🛒 CHECK PRICE & BUY HERE:")
    lines.append(affiliate_link)
    lines.append("")
    lines.append("💬 Found this helpful? Drop a comment below and subscribe for more hand-picked Amazon finds.")
    lines.append("")
    lines.append("—")
    lines.append(disclosure)

    if music_credit:
        lines.append("")
        lines.append(f"🎵 Music: {music_credit} — CC0 1.0, royalty-free")

    if hashtags:
        lines.append("")
        lines.append(hashtags)

    desc = "\n".join(lines).strip()
    if len(desc) > DESCRIPTION_LIMIT:
        # Trim feature bullets and footer if ever needed.
        desc = desc[: DESCRIPTION_LIMIT - 1].rstrip() + "…"
    return desc


def build_first_comment(
    product: Product,
    affiliate_link: str,
    disclosure: str,
    template: str | None = None,
) -> str:
    tmpl = template or (
        "🛒 {title}\n"
        "👉 {affiliate_link}\n"
        "{disclosure}"
    )
    text = tmpl.format(
        title=product.title,
        affiliate_link=affiliate_link,
        disclosure=disclosure,
        price=product.price or "",
        asin=product.asin,
    ).strip()
    return text[:COMMENT_LIMIT]


def make_copy(
    product: Product,
    affiliate_link: str,
    *,
    disclosure: str,
    hashtags: str = "",
    max_tags: int = 12,
    comment_template: str | None = None,
    include_link_in_comment: bool = True,
    music_credit: str | None = None,
) -> YouTubeCopy:
    title = clean_title(product.title)
    description = build_description(
        product, affiliate_link, disclosure, hashtags=hashtags, music_credit=music_credit
    )
    tags = build_tags(product, max_tags=max_tags)
    comment = (
        build_first_comment(product, affiliate_link, disclosure, comment_template)
        if include_link_in_comment
        else None
    )
    hashtag_list = re.findall(r"#\w+", hashtags or "")
    return YouTubeCopy(
        title=title,
        description=description,
        tags=tags,
        first_comment=comment,
        hashtags=hashtag_list,
    )
