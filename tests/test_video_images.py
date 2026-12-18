"""Tests for image composition, video planning and the full local render."""

from __future__ import annotations

import unittest.mock as mock
from pathlib import Path

import pytest
from PIL import Image

from productvid import images, video
from tests.fixtures import png_bytes


def _make_image(path: Path, size=(1200, 800), white_bg: bool = False) -> Path:
    img = Image.new("RGB", size, (245, 245, 245) if white_bg else (70, 110, 160))
    img.save(path, "JPEG", quality=90)
    return path


def test_white_background_detection(tmp_path):
    white = _make_image(tmp_path / "w.jpg", white_bg=True)
    colored = _make_image(tmp_path / "c.jpg", white_bg=False)
    assert images.is_white_background(images.open_image(white))
    assert not images.is_white_background(images.open_image(colored))


def test_fit_text_never_truncates_when_shrinking_helps(tmp_path):
    repo_root = Path(__file__).resolve().parent.parent
    from PIL import ImageDraw

    d = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    text = "Anker Soundcore 2 Portable Bluetooth Speaker"
    font, lines = images.fit_text(d, text, "bold", 80, 900, 2, repo_root)
    assert "".join(lines).replace(" ", "") == text.replace(" ", "")
    assert all(d.textlength(line, font=font) <= 900 for line in lines)


def test_compose_slide_produces_correct_size(tmp_path):
    repo_root = Path(__file__).resolve().parent.parent
    src = _make_image(tmp_path / "a.jpg", white_bg=True)
    slide = images.compose_slide(
        src, 1280, 720, repo_root,
        title="Test Product", feature="Great battery life", price="$9.99",
        rating=4.5, review_count=1000, slide_no=1, slide_total=3,
    )
    assert slide.size == (1280, 720)


def test_compose_intro_and_outro_sizes(tmp_path):
    repo_root = Path(__file__).resolve().parent.parent
    src = _make_image(tmp_path / "a.jpg", white_bg=True)
    intro = images.compose_intro(src, 1080, 1920, repo_root, title="Test", rank=2, rating=4.2, review_count=50, price="$5")
    outro = images.compose_outro(src, 1080, 1920, repo_root, title="Test", link_text="amazon.com/dp/B0X", price="$5")
    assert intro.size == (1080, 1920)
    assert outro.size == (1080, 1920)


def test_video_plan_total_duration_accounts_for_transitions():
    specs = [video.SlideSpec(Path("a.jpg"), 3.0), video.SlideSpec(Path("b.jpg"), 3.0)]
    plan = video.VideoPlan(slides=specs, fps=30, width=1920, height=1080, transition_seconds=0.5)
    assert plan.total_duration == pytest.approx(5.5)


def test_zoompan_expressions_contain_expected_terms():
    z, x, y = video._zoompan_expr("zoom_in", 100, 3840, 2160)
    assert "min(1+" in z and "zoom" not in z or z.startswith("min(")
    z2, x2, y2 = video._zoompan_expr("pan_left", 100, 3840, 2160)
    assert "1-on" in x2
    z3, x3, y3 = video._zoompan_expr("zoom_out", 100, 3840, 2160)
    assert "max(zoom-" in z3


def test_build_video_single_slide_without_music(tmp_path):
    """Fast real ffmpeg render with a tiny 1-second 480x270 video."""
    src = _make_image(tmp_path / "a.jpg", size=(480, 270), white_bg=False)
    out = tmp_path / "out.mp4"
    plan = video.VideoPlan(
        slides=[video.SlideSpec(src, 1.0)],
        fps=24,
        width=480,
        height=270,
        transition_seconds=0.3,
        music_path=None,
        work_dir=tmp_path / "render",
        output_path=out,
    )
    result = video.build_video(plan)
    assert result.exists() and result.stat().st_size > 1000
    duration = video.probe_duration(video.find_ffmpeg(), result)
    assert 0.7 <= duration <= 1.6


def test_probe_duration_returns_zero_for_missing_file(tmp_path):
    assert video.probe_duration(video.find_ffmpeg(), tmp_path / "nope.mp4") == 0.0


def test_slide_layers_base_and_overlay(tmp_path):
    repo_root = Path(__file__).resolve().parent.parent
    src = _make_image(tmp_path / "a.jpg", white_bg=True)
    base = images.compose_slide(src, 1280, 720, repo_root, title="Test", feature="Great battery", price="$9.99", rating=4.5, review_count=10, layer="base")
    overlay = images.compose_slide(src, 1280, 720, repo_root, title="Test", feature="Great battery", price="$9.99", rating=4.5, review_count=10, layer="overlay")
    assert base.size == (1280, 720) and base.mode == "RGB"
    assert overlay.size == (1280, 720) and overlay.mode == "RGBA"
    # Overlay is transparent except the scrim + text/UI bands.
    alpha = overlay.getchannel("A")
    opaque_ratio = sum(1 for v in alpha.getdata() if v > 10) / (overlay.width * overlay.height)
    assert opaque_ratio < 0.45
    assert alpha.getpixel((5, 5)) < 40  # top-left corner stays clear


def test_intro_outro_overlay_modes(tmp_path):
    repo_root = Path(__file__).resolve().parent.parent
    src = _make_image(tmp_path / "a.jpg", white_bg=True)
    intro_ov = images.compose_intro(src, 1280, 720, repo_root, title="Test", rank=1, layer="overlay")
    outro_ov = images.compose_outro(src, 1280, 720, repo_root, title="Test", link_text="amazon.com/dp/B0X", layer="overlay")
    assert intro_ov.mode == "RGBA" and outro_ov.mode == "RGBA"
    assert images.compose_intro(src, 1280, 720, repo_root, title="Test", layer="base").mode == "RGB"


def test_segment_with_overlay_renders(tmp_path):
    """Ken Burns base + static overlay composite via ffmpeg."""
    base = _make_image(tmp_path / "base.jpg", size=(480, 270), white_bg=False)
    overlay = Image.new("RGBA", (480, 270), (0, 0, 0, 0))
    d = __import__("PIL.ImageDraw", fromlist=["ImageDraw"]).Draw(overlay)
    d.rectangle([10, 10, 120, 50], fill=(255, 153, 0, 255))
    overlay_path = tmp_path / "ov.png"
    overlay.save(overlay_path)
    spec = video.SlideSpec(base, 1.0, overlay_path=overlay_path)
    out = tmp_path / "seg.mp4"
    video.make_segment(video.find_ffmpeg(), spec, 24, 480, 270, out)
    assert out.exists() and out.stat().st_size > 1000
