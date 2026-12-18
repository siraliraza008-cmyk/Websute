"""Tests for the published DB, config loader and music selection."""

from __future__ import annotations

from pathlib import Path

import pytest

from productvid import config as config_mod
from productvid import music, state


def test_published_db_roundtrip(tmp_path):
    db = state.PublishedDB(tmp_path / "published.json")
    assert not db.is_published("B0X")
    db.record(asin="B0X", title="Widget", video_id="VID1", category="electronics")
    db2 = state.PublishedDB(tmp_path / "published.json")
    assert db2.is_published("B0X")
    assert db2.published_asins() == {"B0X"}
    item = db2._data["published"][0]
    assert item["url"] == "https://youtu.be/VID1"
    assert item["published_at"].endswith("+00:00")


def test_published_db_survives_corrupt_file(tmp_path):
    p = tmp_path / "published.json"
    p.write_text("not json", encoding="utf-8")
    db = state.PublishedDB(p)
    assert db.published_asins() == set()


def test_load_config_merges_defaults_and_env(tmp_path, monkeypatch):
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text("amazon:\n  category: kitchen\n", encoding="utf-8")
    monkeypatch.setenv("AMAZON_AFFILIATE_TAG", "envtag-20")
    cfg = config_mod.load_config(cfg_file)
    assert cfg["amazon"]["category"] == "kitchen"
    assert cfg["amazon"]["affiliate_tag"] == "envtag-20"
    # keys from example defaults still present
    assert cfg["video"]["fps"] == 30
    assert cfg["youtube"]["category_id"] == "28"


def test_resolve_path_relative_to_repo(tmp_path):
    cfg = {"_repo_root": str(tmp_path)}
    assert config_mod.resolve_path(cfg, "assets/music") == tmp_path / "assets/music"
    assert config_mod.resolve_path(cfg, "/abs/path") == Path("/abs/path")


def test_pick_track_from_dir(tmp_path):
    d = tmp_path / "music"
    d.mkdir()
    (d / "a.mp3").write_bytes(b"1")
    (d / "b.mp3").write_bytes(b"2")
    (d / "notes.txt").write_text("ignore me")
    t = music.pick_track(d, seed=1)
    assert t is not None and t.path.suffix == ".mp3"
    assert "DURU" in t.credit


def test_pick_track_explicit(tmp_path):
    f = tmp_path / "custom.mp3"
    f.write_bytes(b"1")
    t = music.pick_track(tmp_path / "empty", explicit=str(f))
    assert t is not None and t.path == f


def test_pick_track_empty_dir(tmp_path):
    assert music.pick_track(tmp_path / "nothing") is None


def test_credits_json_used(tmp_path):
    d = tmp_path / "music"
    d.mkdir()
    (d / "track.mp3").write_bytes(b"1")
    (d / "credits.json").write_text('{"track.mp3": "Me — My Song (CC0)"}', encoding="utf-8")
    t = music.pick_track(d)
    assert t is not None and t.credit == "Me — My Song (CC0)"
