"""Amazon Best Sellers scraper.

This module intentionally:

* fetches politely (delays, retries, realistic headers, optional proxy),
* parses defensively (Amazon markup changes often — multiple selector
  strategies with sensible fallbacks),
* never bypasses CAPTCHAs or login walls. If Amazon serves a bot check, the
  pipeline raises ``BlockedError`` and the run fails loudly instead of
  hammering the site.

Be aware: scraping is against Amazon's Conditions of Use and the best
long-term integration is the Product Advertising API (PA-API). This module
exists because you asked for it, and it is built to be polite and
configurable.
"""

from __future__ import annotations

import logging
import random
import re
import time
from dataclasses import dataclass
from typing import Any, Iterable
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from .affiliate import build_product_url, clean_host
from .models import BestsellerEntry, Product

log = logging.getLogger(__name__)

ASIN_RE = re.compile(r"/(?:dp|gp/product|gp/slredirect)/([A-Z0-9]{10})(?:[/?]|$)")
ASIN_URL_RE = re.compile(r"/dp/([A-Z0-9]{10})")
IMAGE_HOST_RE = re.compile(r"^https?://(?:m\.media-amazon\.com|images-[a-z0-9\-]+\.ssl-images-amazon\.com|images\.amazon\.com)/images/I/", re.I)
IMAGE_SIZE_RE = re.compile(r"\._[A-Za-z0-9_,]+_\.(jpg|jpeg|png|webp)$", re.I)

BLOCK_MARKERS = (
    "enter the characters you see below",
    "sorry, we just need to make sure you're not a robot",
    "captcha",
    "automated access to amazon data",
    "/errors/validatecaptcha",
)

# Visible rating count like "4.6 out of 5 stars" + "15,025 ratings".
RATING_RE = re.compile(r"([0-9]+(?:[.,][0-9]+)?)\s*out\s+of\s+5\s+stars", re.I)
REVIEWS_RE = re.compile(r"([0-9][0-9,\.]*)\s+(?:global\s+)?ratings?", re.I)


class ScraperError(RuntimeError):
    """Base error for scraping failures."""


class BlockedError(ScraperError):
    """Amazon served a bot challenge / CAPTCHA page."""


@dataclass
class HttpFetcher:
    """Small polite HTTP helper with retries and rotating headers."""

    user_agents: list[str]
    accept_language: str = "en-US,en;q=0.9"
    timeout: float = 25.0
    max_retries: int = 2
    delay_seconds: float = 2.5
    proxy: str | None = None
    session: requests.Session | None = None

    def __post_init__(self) -> None:
        self._session = self.session or requests.Session()
        self._last_request_ts = 0.0

    def rng(self) -> random.Random:
        return random

    def _wait(self) -> None:
        elapsed = time.monotonic() - self._last_request_ts
        if self._last_request_ts and elapsed < self.delay_seconds:
            time.sleep(self.delay_seconds - elapsed)

    def _headers(self, referer: str | None = None) -> dict[str, str]:
        ua = random.choice(self.user_agents) if self.user_agents else "Mozilla/5.0"
        headers = {
            "User-Agent": ua,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": self.accept_language,
            "Accept-Encoding": "gzip, deflate, br",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
            "Upgrade-Insecure-Requests": "1",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "same-origin" if referer else "none",
            "Sec-Fetch-User": "?1",
        }
        if referer:
            headers["Referer"] = referer
        return headers

    def get_text(self, url: str, referer: str | None = None) -> str:
        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            self._wait()
            try:
                proxies = {"http": self.proxy, "https": self.proxy} if self.proxy else None
                resp = self._session.get(
                    url,
                    headers=self._headers(referer),
                    timeout=self.timeout,
                    proxies=proxies,
                    allow_redirects=True,
                )
                self._last_request_ts = time.monotonic()
                text = resp.text
                if is_blocked_page(text, resp.status_code):
                    raise BlockedError(
                        f"Amazon served a bot check / CAPTCHA for {url} "
                        f"(HTTP {resp.status_code}). Try again later, use a different "
                        f"network/proxy, or switch to the Product Advertising API."
                    )
                if resp.status_code >= 500:
                    raise ScraperError(f"Server error {resp.status_code} for {url}")
                if resp.status_code >= 400:
                    raise ScraperError(f"HTTP {resp.status_code} for {url}")
                return text
            except BlockedError:
                raise
            except Exception as exc:  # noqa: BLE001 - narrow at boundary
                last_exc = exc
                if attempt < self.max_retries:
                    backoff = (attempt + 1) * 2.0 + random.random()
                    log.warning("Fetch failed (%s); retrying in %.1fs: %s", exc, backoff, url)
                    time.sleep(backoff)
        raise ScraperError(f"Failed to fetch {url}: {last_exc}") from last_exc

    def get_bytes(self, url: str, referer: str | None = None) -> bytes:
        resp = self._session.get(
            url,
            headers={
                "User-Agent": random.choice(self.user_agents) if self.user_agents else "Mozilla/5.0",
                "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
                "Accept-Language": self.accept_language,
                "Referer": referer or "https://www.amazon.com/",
            },
            timeout=self.timeout,
            proxies={"http": self.proxy, "https": self.proxy} if self.proxy else None,
        )
        resp.raise_for_status()
        return resp.content


def is_blocked_page(html: str, status_code: int = 200) -> bool:
    if status_code in (429, 503) and "amazon" in html.lower():
        # Amazon's 503 page is almost always the robot check.
        if any(marker in html.lower() for marker in BLOCK_MARKERS):
            return True
    low = html.lower()
    if "/errors/validatecaptcha" in low:
        return True
    if "enter the characters you see below" in low:
        return True
    if "sorry, we just need to make sure you're not a robot" in low:
        return True
    return False


def parse_price(text: str | None) -> str | None:
    if not text:
        return None
    cleaned = re.sub(r"\s+", " ", text).strip()
    return cleaned or None


def _parse_rating(card: Any) -> tuple[float | None, int | None]:
    rating: float | None = None
    reviews: int | None = None
    parts: Iterable[str] = []
    label_el = card.select_one("[aria-label*='out of 5 stars'], i.a-icon-star-small span, i.a-icon-star span")
    if label_el:
        parts = [label_el.get("aria-label", ""), label_el.get_text(" ", strip=True)]
    blob = " | ".join(p for p in parts if p)
    m = RATING_RE.search(blob)
    if m:
        rating = float(m.group(1).replace(",", "."))
    if rating is None:
        m2 = RATING_RE.search(card.get_text(" ", strip=True))
        if m2:
            rating = float(m2.group(1).replace(",", "."))
    rev_el = card.select_one("a[href*='product-reviews'] span, span.a-size-small, span.a-color-secondary")
    rev_texts = [rev_el.get_text(" ", strip=True)] if rev_el else []
    rev_texts.append(card.get_text(" ", strip=True))
    for txt in rev_texts:
        m3 = REVIEWS_RE.search(txt)
        if m3:
            digits = re.sub(r"[^0-9]", "", m3.group(1))
            if digits:
                reviews = int(digits)
                break
    return rating, reviews


def parse_bestsellers(html: str, marketplace: str = "amazon.com") -> list[BestsellerEntry]:
    """Parse an Amazon Best Sellers page into ordered entries.

    Handles both layouts Amazon has shipped:
      * `div#gridItemRoot` cards with `a[href*='/dp/']`,
      * legacy `li.zg-item-immersion` items,
    and de-duplicates by ASIN while preserving rank order.
    """
    soup = BeautifulSoup(html, "html.parser")
    entries: dict[str, BestsellerEntry] = {}

    # Collect candidate cards in document order.
    cards = soup.select("#gridItemRoot, li.zg-item-immersion, [data-client-recs-list-id] > div")
    if not cards:
        cards = soup.select(".zg-grid-general-faceout")

    for idx, card in enumerate(cards, start=1):
        link = card.select_one("a[href*='/dp/'], a[href*='/gp/product/']")
        if not link:
            continue
        href = link.get("href", "")
        m = ASIN_RE.search(href) or ASIN_URL_RE.search(href)
        if not m:
            continue
        asin = m.group(1)

        # Title: the product link's text, falling back to an image alt.
        title = link.get_text(" ", strip=True)
        if not title or len(title) < 3:
            img = card.select_one("img[alt]")
            title = img.get("alt", "") if img else ""
        title = re.sub(r"\s+", " ", title).strip()
        if not title:
            continue

        rank = idx
        rank_el = card.select_one(
            "span.zg-bdg-text, span.zg-badge-text, .zg-bdg-text, .zg-badge-text, .a-badge-text"
        )
        if rank_el:
            m_rank = re.search(r"(\d+)", rank_el.get_text(strip=True))
            if m_rank:
                rank = int(m_rank.group(1))

        price = None
        price_el = card.select_one(
            "span._cDEzb_p13n-sc-price_3mJ9Z, span.a-price span.a-offscreen, span.p13n-sc-price, span.a-color-price"
        )
        if price_el:
            price = parse_price(price_el.get_text(" ", strip=True))

        rating, reviews = _parse_rating(card)

        if asin in entries:
            continue
        entries[asin] = BestsellerEntry(
            rank=rank,
            asin=asin,
            title=title,
            url=build_product_url(asin, marketplace),
            price=price,
            rating=rating,
            review_count=reviews,
        )

    return list(entries.values())


def extract_asin_from_url(url: str) -> str | None:
    m = ASIN_RE.search(url) or ASIN_URL_RE.search(url)
    return m.group(1) if m else None


def normalize_image_url(url: str, max_width: int = 0) -> str:
    """Upgrade an Amazon product image URL to a usable resolution.

    Amazon serves multiple sizes from one base URL by changing the modifier
    segment (e.g. ``._AC_SX300_.jpg`` -> ``._AC_SX1600_.jpg``).
    """
    if not url:
        return url
    # Make protocol-relative URLs absolute.
    if url.startswith("//"):
        url = "https:" + url
    if not IMAGE_HOST_RE.match(url):
        return url
    if not max_width:
        # Strip size modifiers to get the original upload.
        return IMAGE_SIZE_RE.sub(r".\1", url)
    return IMAGE_SIZE_RE.sub(f"._AC_SX{max_width}_.\\1", url)


def dedupe_images(urls: Iterable[str]) -> list[str]:
    """Keep unique images by base name (ignoring size modifiers)."""
    seen: set[str] = set()
    out: list[str] = []
    for url in urls:
        if not url:
            continue
        key_m = IMAGE_SIZE_RE.sub(r".\1", url)
        key = key_m.split("/")[-1].lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(url)
    return out


def _extract_json_ld_images(soup: BeautifulSoup) -> list[str]:
    urls: list[str] = []
    for tag in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = tag.string or tag.get_text()
        if not raw:
            continue
        # Avoid a hard json dependency on malformed blocks: regex all image URLs.
        for m in re.finditer(r'"image"\s*:\s*"([^"]+)"', raw):
            urls.append(m.group(1))
                # handle arrays of images
        for m in re.finditer(r'"image"\s*:\s*\[(.*?)\]', raw, flags=re.S):
            for inner in re.findall(r'"([^"]+)"', m.group(1)):
                urls.append(inner)
    return urls


def _extract_color_images(soup: BeautifulSoup) -> list[str]:
    urls: list[str] = []
    # Main product image and thumbnail gallery.
    for img in soup.select(
        "#landingImage, #imgBlkFront, #main-image-container img, #altImages img, "
        "img[data-old-hires], img[data-a-dynamic-image]"
    ):
        old = img.get("data-old-hires")
        if old:
            urls.append(old)
        for attr in ("src", "data-src"):
            val = img.get(attr)
            if val and "sprite" not in val and "transparent-pixel" not in val:
                urls.append(val)
        dyn = img.get("data-a-dynamic-image")
        if dyn:
            # JSON like {"https://...jpg": [500, 500], ...}
            for m in re.finditer(r'"(https?:\\?/\\?/[^"]+?\.(?:jpg|jpeg|png|webp))"', dyn):
                urls.append(m.group(1).replace("\\/", "/"))
    # Script-embedded colorImages map (classic and current layouts).
    for script in soup.find_all("script"):
        text = script.string or ""
        if "colorImages" in text or "imageGalleryData" in text:
            for m in re.finditer(
                r'"(https?://[^"\\]+?\.(?:jpg|jpeg|png|webp))"', text
            ):
                urls.append(m.group(1))
    return urls


def _extract_aplus_or_misc_images(soup: BeautifulSoup) -> list[str]:
    urls = []
    for img in soup.select("#aplus img, #productDescription img, #detailBullets_feature_div img"):
        for attr in ("data-src", "src"):
            if img.get(attr):
                urls.append(img.get(attr))
    return urls


def parse_product_page(html: str, asin: str, marketplace: str = "amazon.com", max_width: int = 1600) -> Product:
    """Parse an Amazon product detail page into a Product."""
    soup = BeautifulSoup(html, "html.parser")

    title_el = soup.select_one("#productTitle, span#productTitle, h1#title")
    title = title_el.get_text(" ", strip=True) if title_el else ""
    if not title:
        og = soup.select_one("meta[property='og:title']")
        title = og.get("content", "") if og else ""
    title = re.sub(r"\s+", " ", title).strip()

    brand = None
    brand_el = soup.select_one("#bylineInfo, a#bylineInfo")
    if brand_el:
        brand = brand_el.get_text(" ", strip=True)
        brand = re.sub(r"^(Visit the |Brand: |by\s+)", "", brand)
        brand = re.sub(r"\s+Store$", "", brand).strip()

    features: list[str] = []
    feature_el = soup.select("#feature-bullets li span.a-list-item, #featurebullets_feature_div li span")
    seen_f: set[str] = set()
    for item in feature_el:
        txt = re.sub(r"\s+", " ", item.get_text(" ", strip=True)).strip()
        if txt and txt not in seen_f and len(txt) > 8:
            seen_f.add(txt)
            features.append(txt)
        if len(features) >= 6:
            break

    price = None
    for sel in (
        "span#priceblock_ourprice",
        "span#priceblock_dealprice",
        "span.a-price span.a-offscreen",
        "#corePrice_feature_div span.a-offscreen",
        "#corePriceDisplay_desktop_feature_div span.a-offscreen",
        "span.apexPriceToPay span.a-offscreen",
    ):
        el = soup.select_one(sel)
        if el and el.get_text(strip=True):
            price = parse_price(el.get_text(" ", strip=True))
            if price:
                break

    rating = None
    review_count = None
    rating_el = soup.select_one("#acrPopover, span[data-hook='rating-out-of-text']")
    if rating_el:
        m = RATING_RE.search(rating_el.get("title", "") or rating_el.get_text(" ", strip=True))
        if m:
            rating = float(m.group(1).replace(",", "."))
    count_el = soup.select_one("#acrCustomerReviewText, span[data-hook='total-review-count']")
    if count_el:
        m = REVIEWS_RE.search(count_el.get_text(" ", strip=True))
        if m:
            digits = re.sub(r"[^0-9]", "", m.group(1))
            if digits:
                review_count = int(digits)

    image_urls: list[str] = []
    image_urls += _extract_color_images(soup)
    image_urls += _extract_json_ld_images(soup)
    image_urls += _extract_aplus_or_misc_images(soup)
    image_urls = [normalize_image_url(u, max_width) for u in dedupe_images(image_urls)]

    badge = None
    badge_el = soup.select_one("#zeitgeistBadge_feature_div .badge-wrapper, span.best-seller-badge, .sbg-badge")
    if badge_el:
        badge = re.sub(r"\s+", " ", badge_el.get_text(" ", strip=True)).strip() or None
    is_bs = bool(badge) or "best seller" in html.lower() and "#1 best seller" in html.lower()

    return Product(
        asin=asin,
        title=title,
        url=build_product_url(asin, marketplace),
        price=price,
        rating=rating,
        review_count=review_count,
        brand=brand,
        features=features[:5],
        image_urls=image_urls,
        bestseller_badge=badge,
        is_amazon_bestseller=is_bs,
    )


def _product_url(asin: str, marketplace: str = "amazon.com") -> str:
    return f"https://www.{clean_host(marketplace)}/dp/{asin}"


class AmazonScraper:
    """High-level scraper using HttpFetcher."""

    def __init__(
        self,
        marketplace: str = "amazon.com",
        user_agents: list[str] | None = None,
        accept_language: str = "en-US,en;q=0.9",
        timeout: float = 25.0,
        max_retries: int = 2,
        delay_seconds: float = 2.5,
        proxy: str | None = None,
        image_max_width: int = 1600,
        max_images_per_listing: int = 8,
    ) -> None:
        self.marketplace = marketplace
        self.image_max_width = image_max_width
        self.max_images_per_listing = max_images_per_listing
        self.fetcher = HttpFetcher(
            user_agents=user_agents or ["Mozilla/5.0"],
            accept_language=accept_language,
            timeout=timeout,
            max_retries=max_retries,
            delay_seconds=delay_seconds,
            proxy=proxy,
        )

    def bestsellers_url(self, category: str) -> str:
        if category.startswith("http"):
            return category
        return f"https://www.{clean_host(self.marketplace)}/gp/bestsellers/{category}/"

    def fetch_bestsellers(self, category: str) -> list[BestsellerEntry]:
        url = self.bestsellers_url(category)
        log.info("Fetching best sellers: %s", url)
        html = self.fetcher.get_text(url)
        entries = parse_bestsellers(html, self.marketplace)
        log.info("Parsed %d bestseller entries", len(entries))
        if not entries:
            raise ScraperError(
                f"No products parsed from {url}. Amazon may have changed its markup or "
                f"served an unexpected page. Re-run with --debug-html to inspect."
            )
        return entries

    def fetch_product(self, asin: str, entry: BestsellerEntry | None = None) -> Product:
        url = _product_url(asin, self.marketplace)
        log.info("Fetching product: %s", url)
        html = self.fetcher.get_text(url, referer=self.bestsellers_url(""))
        product = parse_product_page(html, asin, self.marketplace, self.image_max_width)
        product.source_url = url
        if entry:
            product.rank = entry.rank
            product.price = product.price or entry.price
            product.rating = product.rating or entry.rating
            product.review_count = product.review_count or entry.review_count
            if not product.title:
                product.title = entry.title
        product.image_urls = product.image_urls[: self.max_images_per_listing]
        return product

    def download_image(self, url: str, dest_path: Any, referer: str = "https://www.amazon.com/") -> Any:
        from pathlib import Path

        path = Path(dest_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = self.fetcher.get_bytes(url, referer=referer)
        # Validate it is a real image before writing.
        from PIL import Image
        from io import BytesIO

        with Image.open(BytesIO(data)) as img:
            img.verify()
        path.write_bytes(data)
        return path


def parse_offer_price(text: str | None) -> float | None:
    """Parse a price string like '$129.99' into a float."""
    if not text:
        return None
    m = re.search(r"([0-9][0-9,\.]*)", text.replace(" ", ""))
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def marketplace_from_url(url: str) -> str:
    host = urlparse(url).netloc
    return host or "amazon.com"
