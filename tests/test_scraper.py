"""Tests for the Amazon HTML parsers and URL helpers."""

from __future__ import annotations

import pytest

from productvid import scraper
from tests.fixtures import bestsellers_html, product_html


def test_parse_bestsellers_returns_ordered_unique_entries():
    entries = scraper.parse_bestsellers(bestsellers_html())
    asins = [e.asin for e in entries]
    assert asins == ["B01ABCDE01", "B02ABCDE01", "B03ABCDE01"]
    first = entries[0]
    assert first.rank == 1
    assert first.price == "$121.99"
    assert first.rating == pytest.approx(4.1)
    assert first.review_count == 1213
    assert first.title == "Product 1 wireless earbuds"  # falls back to img alt
    assert first.url == "https://www.amazon.com/dp/B01ABCDE01"


def test_parse_product_page_extracts_everything():
    p = scraper.parse_product_page(product_html(), "B0XYZ12345", "amazon.com", 1600)
    assert p.title == "Widget Pro Wireless Earbuds"
    assert p.brand == "Widget"
    assert p.price == "$59.99"
    assert p.rating == pytest.approx(4.6)
    assert p.review_count == 1200
    assert len(p.features) == 2  # "Short" bullet dropped
    assert p.features[0].startswith("Active noise cancelling")
    # All unique product images, upgraded to 1600px, sprites excluded
    assert p.image_urls
    assert all("._AC_SX1600_." in u or "._SL1500_." in u for u in p.image_urls)
    assert any("main" in u for u in p.image_urls)
    assert any("aplus1" in u for u in p.image_urls)
    assert not any("sprite" in u for u in p.image_urls)


def test_normalize_image_url_resizes():
    url = "https://m.media-amazon.com/images/I/abc._AC_SX300_.jpg"
    assert scraper.normalize_image_url(url, 1600).endswith("._AC_SX1600_.jpg")
    assert scraper.normalize_image_url(url, 0).endswith("/abc.jpg")
    # protocol-relative URLs are made absolute; width 0 strips the size modifier
    assert scraper.normalize_image_url("//m.media-amazon.com/images/I/abc._SL75_.jpg") == (
        "https://m.media-amazon.com/images/I/abc.jpg"
    )
    assert scraper.normalize_image_url("//m.media-amazon.com/images/I/abc._SL75_.jpg", 800) == (
        "https://m.media-amazon.com/images/I/abc._AC_SX800_.jpg"
    )


def test_dedupe_images_ignores_size_variants():
    urls = [
        "https://m.media-amazon.com/images/I/abc._AC_SX300_.jpg",
        "https://m.media-amazon.com/images/I/abc._AC_SX1600_.jpg",
        "https://m.media-amazon.com/images/I/def._AC_SX300_.jpg",
    ]
    assert len(scraper.dedupe_images(urls)) == 2


def test_blocked_detection():
    assert scraper.is_blocked_page("<html>Enter the characters you see below</html>")
    assert scraper.is_blocked_page('<form action="/errors/validateCaptcha"></form>')
    assert not scraper.is_blocked_page("<html><body>Best Sellers</body></html>")


def test_extract_asin():
    assert scraper.extract_asin_from_url("https://www.amazon.com/Some-Product/dp/B0ABCDEFGH/ref=xyz") == "B0ABCDEFGH"
    assert scraper.extract_asin_from_url("https://www.amazon.com/gp/product/B098765432") == "B098765432"
    assert scraper.extract_asin_from_url("https://www.amazon.com/") is None


def test_parse_price():
    assert scraper.parse_offer_price("$1,299.99") == 1299.99
    assert scraper.parse_offer_price("no price") is None


def test_bestsellers_url_strips_scheme():
    sc = scraper.AmazonScraper(marketplace="https://www.amazon.co.uk/")
    assert sc.bestsellers_url("electronics") == "https://www.amazon.co.uk/gp/bestsellers/electronics/"
