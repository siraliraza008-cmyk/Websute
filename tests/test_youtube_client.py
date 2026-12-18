"""Tests for the YouTube client using an in-memory fake service."""

from __future__ import annotations

from pathlib import Path

import pytest

from productvid import youtube


class FakeRequest:
    def __init__(self, result):
        self.result = result
        self.kwargs = None

    def execute(self):
        return self.result


class FakeVideos:
    def __init__(self, outer):
        self.outer = outer

    def insert(self, **kwargs):
        self.outer.calls.append(("videos.insert", kwargs))
        return FakeUploader({"id": "VID123"})


class FakeUploader:
    def __init__(self, result):
        self.result = result
        self.chunks = 0

    def next_chunk(self):
        self.chunks += 1
        if self.chunks == 1:
            return (type("S", (), {"progress": lambda self: 0.5})(), None)
        return (None, self.result)


class FakePlaylistItems:
    def insert(self, **kwargs):
        return FakeRequest({"id": "PLI1"})


class FakeThumbnails:
    def set(self, **kwargs):
        return FakeRequest({"items": []})


class FakeCommentThreads:
    def __init__(self, outer):
        self.outer = outer

    def insert(self, **kwargs):
        self.outer.calls.append(("commentThreads.insert", kwargs))
        return FakeRequest({"id": "COMMENT1"})


class FakeService:
    def __init__(self):
        self.calls = []
        self._videos = FakeVideos(self)
        self._comments = FakeCommentThreads(self)
        self._playlist = FakePlaylistItems()
        self._thumbs = FakeThumbnails()

    def videos(self):
        return self._videos

    def commentThreads(self):
        return self._comments

    def playlistItems(self):
        return self._playlist

    def thumbnails(self):
        return self._thumbs


class FakeCopy:
    title = "Acme Earbuds"
    description = "desc with link"
    tags = ["a", "b"]
    first_comment = "Buy here: https://www.amazon.com/dp/B0X"


def test_upload_sends_correct_body_and_returns_id(tmp_path):
    video_file = tmp_path / "v.mp4"
    video_file.write_bytes(b"0" * 1024)
    svc = FakeService()
    client = youtube.YouTubeClient(tmp_path / "cs.json", tmp_path / "tok.json", service=svc)
    vid = client.upload_video(
        video_file,
        title="Acme Earbuds",
        description="desc",
        tags=["a"],
        category_id="28",
        privacy_status="private",
        synthetic_media=False,
        paid_product_placement=True,
    )
    assert vid == "VID123"
    name, kwargs = svc.calls[0]
    assert name == "videos.insert"
    assert kwargs["part"] == "snippet,status,paidProductPlacementDetails"
    body = kwargs["body"]
    assert body["snippet"]["title"] == "Acme Earbuds"
    assert body["snippet"]["description"] == "desc"
    assert body["snippet"]["categoryId"] == "28"
    assert body["status"]["privacyStatus"] == "private"
    assert body["status"]["selfDeclaredMadeForKids"] is False
    assert body["status"]["containsSyntheticMedia"] is False
    assert body["paidProductPlacementDetails"]["hasPaidProductPlacement"] is True
    assert kwargs["notifySubscribers"] is True


def test_upload_with_publish_at_requires_private(tmp_path):
    f = tmp_path / "v.mp4"
    f.write_bytes(b"0")
    client = youtube.YouTubeClient(tmp_path / "cs.json", tmp_path / "tok.json", service=FakeService())
    with pytest.raises(youtube.YouTubeError):
        client.upload_video(f, title="t", description="d", privacy_status="public", publish_at="2026-12-20T15:00:00Z")


def test_upload_synthetic_and_scheduling(tmp_path):
    f = tmp_path / "v.mp4"
    f.write_bytes(b"0")
    svc = FakeService()
    client = youtube.YouTubeClient(tmp_path / "cs.json", tmp_path / "tok.json", service=svc)
    client.upload_video(
        f, title="t", description="d", privacy_status="private",
        publish_at="2026-12-20T15:00:00Z", synthetic_media=True, made_for_kids=True,
    )
    body = svc.calls[0][1]["body"]
    assert body["status"]["publishAt"] == "2026-12-20T15:00:00Z"
    assert body["status"]["containsSyntheticMedia"] is True
    assert body["status"]["selfDeclaredMadeForKids"] is True


def test_upload_missing_file_raises(tmp_path):
    client = youtube.YouTubeClient(tmp_path / "cs.json", tmp_path / "tok.json", service=FakeService())
    with pytest.raises(youtube.YouTubeError):
        client.upload_video(tmp_path / "nope.mp4", title="t", description="d")


def test_post_first_comment(tmp_path):
    svc = FakeService()
    client = youtube.YouTubeClient(tmp_path / "cs.json", tmp_path / "tok.json", service=svc)
    cid = client.post_first_comment("VID123", "Hello")
    assert cid == "COMMENT1"
    name, kwargs = svc.calls[0]
    assert name == "commentThreads.insert"
    body = kwargs["body"]
    assert body["snippet"]["videoId"] == "VID123"
    assert body["snippet"]["topLevelComment"]["snippet"]["textOriginal"] == "Hello"


def test_upload_copy_runs_comment(tmp_path):
    f = tmp_path / "v.mp4"
    f.write_bytes(b"0")
    svc = FakeService()
    client = youtube.YouTubeClient(tmp_path / "cs.json", tmp_path / "tok.json", service=svc)
    from types import SimpleNamespace

    copy = SimpleNamespace(title="T", description="D", tags=["x"], first_comment="link")
    res = youtube.upload_copy(client, f, copy, thumbnail_path=None)
    assert res.video_id == "VID123"
    assert res.url == "https://youtu.be/VID123"
    assert res.comment_id == "COMMENT1"
    assert res.pinned is False


def test_missing_client_secret_raises_config_error(tmp_path):
    client = youtube.YouTubeClient(tmp_path / "missing.json", tmp_path / "tok.json")
    with pytest.raises(youtube.YouTubeNotConfigured):
        client._load_credentials()
