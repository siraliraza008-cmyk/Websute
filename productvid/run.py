"""Orchestrator: pick a bestseller -> build video -> upload to YouTube."""

from __future__ import annotations

import json
import logging
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import affiliate, copywriter, images, music, scraper, state, video
from .config import get, resolve_path
from .models import BestsellerEntry, Product
from .youtube import UploadResult, YouTubeClient, upload_copy

log = logging.getLogger(__name__)


@dataclass
class RunResult:
    asin: str
    title: str
    video_path: Path
    thumbnail_path: Path | None = None
    copy: dict[str, Any] = field(default_factory=dict)
    upload: dict[str, Any] | None = None
    product: dict[str, Any] = field(default_factory=dict)
    downloaded_images: list[str] = field(default_factory=list)
    music: str | None = None
    upload_skipped_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "asin": self.asin,
            "title": self.title,
            "video_path": str(self.video_path),
            "thumbnail_path": str(self.thumbnail_path) if self.thumbnail_path else None,
            "copy": self.copy,
            "upload": self.upload,
            "product": self.product,
            "downloaded_images": self.downloaded_images,
            "music": self.music,
            "upload_skipped_reason": self.upload_skipped_reason,
        }


def _build_scraper(cfg: dict[str, Any]) -> scraper.AmazonScraper:
    return scraper.AmazonScraper(
        marketplace=get(cfg, "amazon", "marketplace", default="amazon.com"),
        user_agents=get(cfg, "scraper", "user_agents"),
        accept_language=get(cfg, "scraper", "accept_language", default="en-US,en;q=0.9"),
        timeout=float(get(cfg, "amazon", "request_timeout_seconds", default=25)),
        max_retries=int(get(cfg, "amazon", "max_retries", default=2)),
        delay_seconds=float(get(cfg, "amazon", "request_delay_seconds", default=2.5)),
        proxy=get(cfg, "amazon", "proxy"),
        image_max_width=int(get(cfg, "scraper", "image_max_width", default=1600)),
        max_images_per_listing=int(get(cfg, "scraper", "max_images_per_amazon_listing", default=8)),
    )


def _download_images(
    scraper_obj: scraper.AmazonScraper,
    product: Product,
    dest_dir: Path,
    min_needed: int,
) -> list[Path]:
    """Download product images, validating each is a usable image."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    downloaded: list[Path] = []
    for i, url in enumerate(product.image_urls):
        if len(downloaded) >= 8:
            break
        ext = ".jpg"
        try:
            path = scraper_obj.download_image(url, dest_dir / f"image_{i:02d}{ext}", referer=product.source_url or product.url)
        except Exception as exc:  # noqa: BLE001
            log.debug("Skipping image %d (%s): %s", i, url, exc)
            continue
        try:
            im = images.open_image(path)
        except Exception as exc:  # noqa: BLE001
            log.debug("Skipping unreadable image %s: %s", path, exc)
            path.unlink(missing_ok=True)
            continue
        if min(im.size) < 240:
            log.debug("Skipping tiny image %s (%s)", path, im.size)
            path.unlink(missing_ok=True)
            continue
        downloaded.append(path)
    if len(downloaded) < min_needed:
        log.warning("Only %d usable images (need %d)", len(downloaded), min_needed)
    return downloaded


def _select_candidate(
    cfg: dict[str, Any],
    entries: list[BestsellerEntry],
    published: state.PublishedDB,
) -> list[BestsellerEntry]:
    scan_n = int(get(cfg, "amazon", "scan_top_n", default=12))
    skip_published = bool(get(cfg, "amazon", "skip_published", default=True))
    out = entries[:scan_n]
    if skip_published:
        out = [e for e in out if not published.is_published(e.asin)]
    return out


def _fonts(cfg: dict[str, Any]) -> dict[str, str]:
    overrides = {}
    for kind, key in (
        ("bold", "font_bold"),
        ("extrabold", "font_extrabold"),
        ("semibold", "font_semibold"),
        ("medium", "font_regular"),
        ("regular", "font_regular"),
    ):
        val = get(cfg, "video", key)
        if val:
            overrides[kind] = str(resolve_path(cfg, val))
    return overrides


def build_slides(
    cfg: dict[str, Any],
    product: Product,
    image_paths: list[Path],
    run_dir: Path,
    music_track: music.MusicTrack | None,
) -> tuple[Path, Path, Path]:
    """Compose slide layers, render the final video. Returns (video, thumb, slides_dir)."""
    width = int(get(cfg, "video", "width", default=1920))
    height = int(get(cfg, "video", "height", default=1080))
    fps = int(get(cfg, "video", "fps", default=30))
    per_image = float(get(cfg, "video", "seconds_per_image", default=3.8))
    transition = float(get(cfg, "video", "transition_seconds", default=0.45))
    intro_s = float(get(cfg, "video", "intro_seconds", default=2.8))
    outro_s = float(get(cfg, "video", "outro_seconds", default=3.6))
    repo_root = Path(cfg.get("_repo_root", "."))
    fonts = _fonts(cfg)

    slides_dir = run_dir / "slides"
    slides_dir.mkdir(parents=True, exist_ok=True)

    link_text = affiliate.display_link(product.asin, get(cfg, "amazon", "marketplace", default="amazon.com"))
    features = [f for f in product.features if f]
    badge = "AMAZON BEST SELLER"

    specs: list[video.SlideSpec] = []
    motions = ["zoom_in", "zoom_out", "pan_left", "pan_right", "zoom_in_tl"]

    def _write_pair(stem: str, base_img: "images.Image.Image", overlay_img: "images.Image.Image") -> None:
        images.save_jpeg(base_img, slides_dir / f"{stem}_base.jpg")
        overlay_img.save(slides_dir / f"{stem}_overlay.png", "PNG", optimize=True)

    # --- Intro ---------------------------------------------------------------
    intro_base = images.compose_intro(
        image_paths[0], width, height, repo_root,
        title=product.title, rank=product.rank, rating=product.rating,
        review_count=product.review_count, price=product.price, fonts=fonts, layer="base",
    )
    intro_overlay = images.compose_intro(
        image_paths[0], width, height, repo_root,
        title=product.title, rank=product.rank, rating=product.rating,
        review_count=product.review_count, price=product.price, fonts=fonts, layer="overlay",
    )
    _write_pair("slide_000_intro", intro_base, intro_overlay)
    specs.append(
        video.SlideSpec(
            image_path=slides_dir / "slide_000_intro_base.jpg",
            overlay_path=slides_dir / "slide_000_intro_overlay.png",
            duration=intro_s, kind="intro", motion="zoom_out",
        )
    )

    # --- Product slides ------------------------------------------------------
    mids = image_paths[1:] if len(image_paths) > 1 else image_paths
    for i, img_path in enumerate(mids):
        feature = features[i % len(features)] if features else None
        common = dict(
            src_path=img_path, width=width, height=height, repo_root=repo_root,
            index=i + 1, title=product.title, feature=feature, price=product.price,
            rating=product.rating, review_count=product.review_count, badge=badge,
            fonts=fonts, show_title=False, slide_no=i + 1, slide_total=len(mids),
        )
        base_img = images.compose_slide(layer="base", **common)
        overlay_img = images.compose_slide(layer="overlay", **common)
        stem = f"slide_{i + 1:03d}"
        _write_pair(stem, base_img, overlay_img)
        specs.append(
            video.SlideSpec(
                image_path=slides_dir / f"{stem}_base.jpg",
                overlay_path=slides_dir / f"{stem}_overlay.png",
                duration=per_image, kind="slide", motion=motions[i % len(motions)],
            )
        )

    # --- Outro ---------------------------------------------------------------
    outro_base = images.compose_outro(
        image_paths[0], width, height, repo_root, title=product.title,
        link_text=link_text, price=product.price, fonts=fonts, layer="base",
    )
    outro_overlay = images.compose_outro(
        image_paths[0], width, height, repo_root, title=product.title,
        link_text=link_text, price=product.price, fonts=fonts, layer="overlay",
    )
    outro_stem = f"slide_{len(specs):03d}_outro"
    _write_pair(outro_stem, outro_base, outro_overlay)
    specs.append(
        video.SlideSpec(
            image_path=slides_dir / f"{outro_stem}_base.jpg",
            overlay_path=slides_dir / f"{outro_stem}_overlay.png",
            duration=outro_s, kind="outro", motion="zoom_in",
        )
    )

    # --- Render --------------------------------------------------------------
    out_video = run_dir / f"{product.asin}.mp4"
    plan = video.VideoPlan(
        slides=specs,
        fps=fps,
        width=width,
        height=height,
        transition_seconds=transition,
        music_path=music_track.path if music_track else None,
        music_volume=float(get(cfg, "video", "music_volume", default=0.55)),
        fade_in_seconds=float(get(cfg, "video", "fade_in_seconds", default=1.5)),
        fade_out_seconds=float(get(cfg, "video", "fade_out_seconds", default=2.5)),
        target_lufs=float(get(cfg, "video", "target_lufs", default=-14.0)),
        work_dir=run_dir / "render",
        output_path=out_video,
    )
    video.build_video(plan)

    # A flattened intro frame makes a clean, high-contrast thumbnail.
    thumb_src = images.Image.alpha_composite(
        intro_base.convert("RGBA"), intro_overlay
    ).convert("RGB")
    thumb_path = run_dir / f"{product.asin}_thumb.jpg"
    images.make_youtube_thumbnail(thumb_src, thumb_path)
    return out_video, thumb_path, slides_dir


def prepare_product(
    cfg: dict[str, Any],
    *,
    asin: str | None = None,
    category: str | None = None,
    allow_published: bool = False,
) -> tuple[Product, list[Path], Path, state.PublishedDB]:
    """Scrape a product (specific ASIN or next unpublished bestseller) and download its images."""
    sc = _build_scraper(cfg)
    published = state.PublishedDB(resolve_path(cfg, get(cfg, "pipeline", "published_db", default="data/published.json")))
    cat = category or get(cfg, "amazon", "category", default="electronics")
    work_dir = resolve_path(cfg, get(cfg, "pipeline", "work_dir", default="work"))
    min_images = int(get(cfg, "amazon", "min_images", default=3))

    product: Product | None = None
    entry: BestsellerEntry | None = None
    if asin:
        log.info("Using explicit ASIN %s", asin)
        product = sc.fetch_product(asin)
    else:
        entries = sc.fetch_bestsellers(cat)
        candidates = entries[: int(get(cfg, "amazon", "scan_top_n", default=12))]
        if not allow_published and bool(get(cfg, "amazon", "skip_published", default=True)):
            candidates = [e for e in candidates if not published.is_published(e.asin)]
        last_err: Exception | None = None
        for candidate in candidates:
            log.info("Trying bestseller #%d — %s (%s)", candidate.rank, candidate.title[:70], candidate.asin)
            try:
                prod = sc.fetch_product(candidate.asin, entry=candidate)
            except Exception as exc:  # noqa: BLE001 - try next candidate
                log.warning("Failed to fetch %s: %s — trying next", candidate.asin, exc)
                last_err = exc
                continue
            if len(prod.image_urls) < min_images:
                log.warning("Only %d images for %s — trying next", len(prod.image_urls), candidate.asin)
                continue
            product, entry = prod, candidate
            break
        if product is None:
            raise scraper.ScraperError(
                f"No usable bestseller candidate found in {cat} (last error: {last_err})"
            )

    assert product is not None
    product.category = cat
    if entry:
        product.rank = product.rank or entry.rank
    product.affiliate_link = affiliate.build_affiliate_link(
        product.asin,
        get(cfg, "amazon", "affiliate_tag", default=""),
        get(cfg, "amazon", "marketplace", default="amazon.com"),
    )

    run_dir = work_dir / product.asin
    if run_dir.exists():
        shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)

    image_paths = _download_images(sc, product, run_dir / "images", min_images)
    if len(image_paths) < max(2, min_images):
        raise scraper.ScraperError(
            f"Could not download enough product images for {product.asin} "
            f"({len(image_paths)} usable, need {min_images})"
        )
    product.local_images = [str(p) for p in image_paths]
    return product, image_paths, run_dir, published


def run_from_sample(
    cfg: dict[str, Any],
    sample_dir: Path,
    *,
    upload: bool = True,
    dry_run: bool = False,
    music_file: str | None = None,
) -> RunResult:
    """Build a video from a local sample folder (no scraping needed).

    The folder must contain ``product.json`` and the image files it lists.
    Useful for demos, testing and offline work.
    """
    sample_dir = Path(sample_dir)
    meta_path = sample_dir / "product.json"
    if not meta_path.exists():
        raise FileNotFoundError(f"product.json not found in {sample_dir}")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    product = Product(
        asin=meta.get("asin", sample_dir.name),
        title=meta.get("title", sample_dir.name),
        url=meta.get("url", ""),
        category=meta.get("category", ""),
        rank=meta.get("rank"),
        price=meta.get("price"),
        rating=meta.get("rating"),
        review_count=meta.get("review_count"),
        brand=meta.get("brand"),
        features=meta.get("features", []),
        bestseller_badge=meta.get("bestseller_badge") or "Amazon Best Seller",
        is_amazon_bestseller=bool(meta.get("is_amazon_bestseller", True)),
        source_url=meta.get("url", ""),
    )
    image_names = meta.get("image_files", [])
    image_paths = [sample_dir / name for name in image_names if (sample_dir / name).exists()]
    if not image_paths:
        # Fall back to any images in the folder.
        image_paths = sorted(
            p for p in sample_dir.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")
        )
    if not image_paths:
        raise FileNotFoundError(f"No images found in {sample_dir}")
    product.affiliate_link = affiliate.build_affiliate_link(
        product.asin,
        get(cfg, "amazon", "affiliate_tag", default=""),
        get(cfg, "amazon", "marketplace", default="amazon.com"),
    )
    run_dir = resolve_path(cfg, get(cfg, "pipeline", "work_dir", default="work")) / product.asin
    if run_dir.exists():
        shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)

    published = state.PublishedDB(resolve_path(cfg, get(cfg, "pipeline", "published_db", default="data/published.json")))
    return _finish_run(cfg, product, image_paths, run_dir, published, upload=upload, dry_run=dry_run, music_file=music_file)


def run_pipeline(
    cfg: dict[str, Any],
    *,
    asin: str | None = None,
    category: str | None = None,
    upload: bool = True,
    dry_run: bool = False,
    allow_published: bool = False,
    music_file: str | None = None,
) -> RunResult:
    """Full run: scrape -> slides -> video -> copy -> upload."""
    log.info("=" * 70)
    log.info("ProductVid run starting (asin=%s, category=%s, upload=%s)", asin, category, upload)
    log.info("=" * 70)

    tag = get(cfg, "amazon", "affiliate_tag", default="")
    if not affiliate.is_valid_tag(tag):
        raise affiliate_error(tag)

    product, image_paths, run_dir, published = prepare_product(
        cfg, asin=asin, category=category, allow_published=allow_published
    )
    return _finish_run(cfg, product, image_paths, run_dir, published, upload=upload, dry_run=dry_run, music_file=music_file)


def _finish_run(
    cfg: dict[str, Any],
    product: Product,
    image_paths: list[Path],
    run_dir: Path,
    published: state.PublishedDB,
    *,
    upload: bool,
    dry_run: bool,
    music_file: str | None,
) -> RunResult:
    """Shared tail: music -> video -> copy -> upload -> output folder."""
    log.info("Selected: %s — %s (%d images)", product.asin, product.title[:80], len(image_paths))

    shop = music.pick_track(resolve_path(cfg, "assets/music"), explicit=music_file)
    if shop:
        log.info("Music bed: %s (%s)", shop.path.name, shop.credit)

    video_path, thumb_path, _ = build_slides(cfg, product, image_paths, run_dir, shop)

    copy = copywriter.make_copy(
        product,
        product.affiliate_link,
        disclosure=get(cfg, "copy", "affiliate_disclosure", default="As an Amazon Associate I earn from qualifying purchases."),
        hashtags=get(cfg, "copy", "hashtags", default=""),
        max_tags=int(get(cfg, "copy", "max_tags", default=12)),
        comment_template=get(cfg, "copy", "first_comment_template"),
        include_link_in_comment=bool(get(cfg, "copy", "include_link_in_comment", default=True)),
        music_credit=shop.credit if shop else None,
    )

    result = RunResult(
        asin=product.asin,
        title=copy.title,
        video_path=video_path,
        thumbnail_path=thumb_path if bool(get(cfg, "youtube", "custom_thumbnail", default=True)) else None,
        copy=copy.to_dict(),
        product=product.to_dict(),
        downloaded_images=[str(p) for p in image_paths],
        music=shop.path.name if shop else None,
    )

    if dry_run or not upload:
        result.upload_skipped_reason = "dry-run" if dry_run else "upload disabled"
        log.info("Skipping upload (%s). Video at: %s", result.upload_skipped_reason, video_path)
    else:
        client = YouTubeClient(
            resolve_path(cfg, get(cfg, "youtube", "client_secret_file", default="secrets/client_secret.json")),
            resolve_path(cfg, get(cfg, "youtube", "token_file", default="secrets/token.json")),
        )
        upload_result: UploadResult = upload_copy(
            client,
            video_path,
            copy,
            category_id=str(get(cfg, "youtube", "category_id", default="28")),
            privacy_status=str(get(cfg, "youtube", "privacy_status", default="private")),
            publish_at=str(get(cfg, "youtube", "publish_at") or ""),
            made_for_kids=bool(get(cfg, "youtube", "made_for_kids", default=False)),
            synthetic_media=bool(get(cfg, "youtube", "synthetic_media", default=False)),
            paid_product_placement=bool(get(cfg, "youtube", "paid_product_placement", default=True)),
            notify_subscribers=bool(get(cfg, "youtube", "notify_subscribers", default=True)),
            playlist_id=str(get(cfg, "youtube", "playlist_id") or ""),
            thumbnail_path=result.thumbnail_path,
        )
        result.upload = {
            "video_id": upload_result.video_id,
            "url": upload_result.url,
            "privacy_status": upload_result.privacy_status,
            "comment_id": upload_result.comment_id,
            "pinned": upload_result.pinned,
        }
        published.record(
            asin=product.asin,
            title=copy.title,
            video_id=upload_result.video_id,
            url=upload_result.url,
            category=product.category,
        )
        log.info("Published: %s", upload_result.url)

    # Copy final video + metadata into the output folder for convenience.
    out_dir = resolve_path(cfg, get(cfg, "pipeline", "output_dir", default="output")) / product.asin
    out_dir.mkdir(parents=True, exist_ok=True)
    final_video = out_dir / video_path.name
    shutil.copy2(video_path, final_video)
    if result.thumbnail_path and result.thumbnail_path.exists():
        shutil.copy2(result.thumbnail_path, out_dir / result.thumbnail_path.name)
    (out_dir / "result.json").write_text(json.dumps(result.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "description.txt").write_text(copy.description, encoding="utf-8")
    result.video_path = final_video

    log.info("Run complete. Output folder: %s", out_dir)
    return result


class AffiliateConfigError(RuntimeError):
    pass


def affiliate_error(tag: str) -> Exception:
    return AffiliateConfigError(
        f"Your Amazon affiliate tag looks invalid or is still the placeholder: {tag!r}. "
        "Set a real Associates tag (like 'myshop-20') in config/config.yaml under "
        "amazon.affiliate_tag, or export AMAZON_AFFILIATE_TAG."
    )
