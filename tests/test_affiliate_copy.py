"""Tests for affiliate links and YouTube metadata generation."""

from __future__ import annotations

import re

import pytest

from productvid import affiliate, copywriter
from tests.fixtures import sample_product

DISCLOSURE = "As an Amazon Associate I earn from qualifying purchases."


def test_valid_tags():
    assert affiliate.is_valid_tag("mydeals-20")
    assert affiliate.is_valid_tag("shop-uk-21")
    assert not affiliate.is_valid_tag("")
    assert not affiliate.is_valid_tag("YOUR-TAG-20")
    assert not affiliate.is_valid_tag("nonsense")


def test_build_affiliate_link_contains_tag_and_asin():
    link = affiliate.build_affiliate_link("B0TEST12345", "mydeals-20", "amazon.com")
    assert link == "https://www.amazon.com/dp/B0TEST12345/?tag=mydeals-20&linkCode=ll1&language=en_US"


def test_build_affiliate_link_marketplace_and_trailing_slash():
    link = affiliate.build_affiliate_link("B0TEST12345", "mydeals-20", "https://www.amazon.co.uk/")
    assert link.startswith("https://www.amazon.co.uk/dp/B0TEST12345/?tag=mydeals-20")


def test_build_affiliate_link_without_tag():
    assert affiliate.build_affiliate_link("B0TEST12345", "", "amazon.com") == "https://www.amazon.com/dp/B0TEST12345/"


def test_display_link():
    assert affiliate.display_link("B0TEST12345", "amazon.com") == "amazon.com/dp/B0TEST12345"
    assert affiliate.display_link("B0TEST12345", "amazon.de") == "amazon.de/dp/B0TEST12345"


def test_clean_title_limits():
    long = "X " * 120
    t = copywriter.clean_title(long)
    assert len(t) <= 100
    assert t.endswith("…")


def test_clean_title_removes_pipes():
    assert "|" not in copywriter.clean_title("Speaker | Bluetooth | Waterproof")


def test_description_contains_link_disclosure_and_features():
    p = sample_product()
    link = affiliate.build_affiliate_link(p.asin, "mydeals-20")
    desc = copywriter.build_description(p, link, DISCLOSURE, hashtags="#amazon #tech")
    assert link in desc
    assert DISCLOSURE in desc
    assert "Active noise cancelling" in desc
    assert "Amazon Best Seller rank: #3" in desc
    assert "Rating: 4.6 / 5" in desc
    assert "#amazon #tech" in desc
    assert len(desc) < copywriter.DESCRIPTION_LIMIT


def test_description_respects_limit_on_huge_input():
    p = sample_product()
    p.features = ["A" * 2000] * 5
    desc = copywriter.build_description(p, "https://www.amazon.com/dp/B0TEST12345", DISCLOSURE)
    assert len(desc) <= copywriter.DESCRIPTION_LIMIT


def test_tags_within_budget_and_limits():
    p = sample_product()
    tags = copywriter.build_tags(p, max_tags=12)
    assert 1 <= len(tags) <= 12
    assert sum(len(t) + 1 for t in tags) <= copywriter.TAG_TOTAL_LIMIT
    assert all(len(t) <= 60 for t in tags)
    assert "amazon best seller" in tags


def test_make_copy_full():
    p = sample_product()
    link = affiliate.build_affiliate_link(p.asin, "mydeals-20")
    copy = copywriter.make_copy(p, link, disclosure=DISCLOSURE, hashtags="#amazonfinds")
    assert link in copy.description
    assert link in copy.first_comment
    assert copy.hashtags == ["#amazonfinds"]
    assert len(copy.title) <= 100
    # Title is the product name only — no URL stuffed in (links aren't clickable in titles)
    assert "http" not in copy.title


def test_music_credit_is_appended():
    p = sample_product()
    desc = copywriter.build_description(p, "https://x.test", DISCLOSURE, music_credit="DURU CC0")
    assert "DURU CC0" in desc and "CC0 1.0" in desc


def test_display_title_shortens_keyword_stuffed_name():
    name = "Anker Soundcore 2 Portable Bluetooth Speaker with 12W Stereo Sound, 24-Hour Playtime, IPX7 Waterproof and More"
    from productvid.images import display_title

    short = display_title(name)
    assert short == "Anker Soundcore 2 Portable Bluetooth Speaker"
    assert len(short) <= 68


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Short name", "Short name"),
        ("A B C", "A B C"),
    ],
)
def test_display_title_passthrough(raw, expected):
    from productvid.images import display_title

    assert display_title(raw) == expected


def test_short_feature_trims_at_colon():
    from productvid.images import short_feature

    f = "Unbelievable sound: 12W of pure audio power with enhanced bass from dual neodymium stereo drivers"
    assert short_feature(f, 40) == "Unbelievable sound"
    assert re.search(r"\s{2,}", short_feature("a   b")) is None


def test_clean_title_keeps_hyphenated_words():
    t = copywriter.clean_title("Speaker, 24-Hour Playtime, IPX7 Waterproof")
    assert "24-Hour" in t
    assert "24 - Hour" not in t
