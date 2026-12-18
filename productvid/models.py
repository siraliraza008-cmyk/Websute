"""Data models shared across the pipeline."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class BestsellerEntry:
    """A row on an Amazon Best Sellers page."""

    rank: int
    asin: str
    title: str
    url: str
    price: str | None = None
    rating: float | None = None
    review_count: int | None = None


@dataclass
class Product:
    """A fully resolved product ready for video + upload."""

    asin: str
    title: str
    url: str
    category: str = ""
    rank: int | None = None
    price: str | None = None
    rating: float | None = None
    review_count: int | None = None
    brand: str | None = None
    features: list[str] = field(default_factory=list)
    image_urls: list[str] = field(default_factory=list)
    local_images: list[str] = field(default_factory=list)
    affiliate_link: str = ""
    bestseller_badge: str | None = None
    is_amazon_bestseller: bool = False
    source_url: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Product":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})
