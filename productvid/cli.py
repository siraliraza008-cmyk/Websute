"""Command-line interface for ProductVid."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .config import ConfigError, load_config, resolve_path
from .run import AffiliateConfigError, run_pipeline
from .scraper import BlockedError, ScraperError
from .youtube import YouTubeClient, YouTubeError


def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s  %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    if args.category:
        cfg.setdefault("amazon", {})["category"] = args.category
    if args.privacy:
        cfg.setdefault("youtube", {})["privacy_status"] = args.privacy
    if args.horizontal:
        cfg.setdefault("video", {}).update({"orientation": "horizontal", "width": 1920, "height": 1080})
    if args.vertical:
        cfg.setdefault("video", {}).update({"orientation": "vertical", "width": 1080, "height": 1920})
    if args.publish_at:
        cfg.setdefault("youtube", {})["publish_at"] = args.publish_at

    result = run_pipeline(
        cfg,
        asin=args.asin,
        category=args.category,
        upload=not args.no_upload,
        dry_run=args.dry_run,
        allow_published=args.allow_published,
        music_file=args.music,
    )
    print("\n=== RESULT ===")
    print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    if result.upload:
        print(f"\nYouTube: {result.upload['url']}")
        if result.upload.get("comment_id"):
            print("First comment posted — pin it manually in YouTube Studio (API cannot pin).")
    return 0



def cmd_sample(args: argparse.Namespace) -> int:
    """Build a video from a local sample folder (no scraping)."""
    from .config import resolve_path
    from .run import run_from_sample

    cfg = load_config(args.config)
    if args.privacy:
        cfg.setdefault("youtube", {})["privacy_status"] = args.privacy
    if args.publish_at:
        cfg.setdefault("youtube", {})["publish_at"] = args.publish_at
    sample_dir = resolve_path(cfg, args.dir) if not Path(args.dir).is_absolute() else Path(args.dir)
    result = run_from_sample(
        cfg,
        sample_dir,
        upload=not args.no_upload,
        dry_run=args.dry_run,
        music_file=args.music,
    )
    print("\n=== RESULT ===")
    print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    if result.upload:
        print(f"\nYouTube: {result.upload['url']}")
    return 0


def cmd_scrape(args: argparse.Namespace) -> int:
    """Inspect the bestsellers list without building a video."""
    from .run import _build_scraper

    cfg = load_config(args.config)
    sc = _build_scraper(cfg)
    entries = sc.fetch_bestsellers(args.category or cfg["amazon"]["category"])
    for e in entries[: args.top]:
        print(f"#{e.rank:>2}  {e.asin}  {e.price or '—':>10}  ⭐{e.rating or '—'}  {e.title[:90]}")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    """Build the video locally, never upload."""
    args.dry_run = True
    args.no_upload = True
    return cmd_run(args)


def cmd_upload(args: argparse.Namespace) -> int:
    """Upload an already-built video using its result.json metadata."""
    cfg = load_config(args.config)
    out_dir = Path(args.file).parent
    result_file = out_dir / "result.json"
    video_path = Path(args.file)
    if not video_path.exists():
        print(f"Video not found: {video_path}", file=sys.stderr)
        return 1
    copy_data: dict[str, Any] = {}
    if result_file.exists():
        copy_data = json.loads(result_file.read_text(encoding="utf-8")).get("copy", {})
    if not copy_data:
        print("No result.json metadata found next to the video.", file=sys.stderr)
        return 1

    from .copywriter import YouTubeCopy

    copy = YouTubeCopy(
        title=copy_data.get("title", video_path.stem),
        description=copy_data.get("description", ""),
        tags=copy_data.get("tags", []),
        first_comment=copy_data.get("first_comment"),
    )
    client = YouTubeClient(
        resolve_path(cfg, cfg["youtube"]["client_secret_file"]),
        resolve_path(cfg, cfg["youtube"]["token_file"]),
    )
    from .youtube import upload_copy

    thumb = out_dir / f"{video_path.stem}_thumb.jpg"
    res = upload_copy(
        client,
        video_path,
        copy,
        category_id=str(cfg["youtube"].get("category_id", "28")),
        privacy_status=str(cfg["youtube"].get("privacy_status", "private")),
        publish_at=str(cfg["youtube"].get("publish_at") or ""),
        made_for_kids=bool(cfg["youtube"].get("made_for_kids", False)),
        synthetic_media=bool(cfg["youtube"].get("synthetic_media", False)),
        paid_product_placement=bool(cfg["youtube"].get("paid_product_placement", True)),
        notify_subscribers=bool(cfg["youtube"].get("notify_subscribers", True)),
        playlist_id=str(cfg["youtube"].get("playlist_id") or ""),
        thumbnail_path=thumb if thumb.exists() else None,
    )
    print(json.dumps(res.__dict__, indent=2))
    return 0


def cmd_auth(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    client = YouTubeClient(
        resolve_path(cfg, cfg["youtube"]["client_secret_file"]),
        resolve_path(cfg, cfg["youtube"]["token_file"]),
    )
    client.authorize()
    print(f"Authorization complete. Token cached at {cfg['youtube']['token_file']}")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    """Validate configuration and environment before a real run."""
    from . import affiliate

    problems: list[str] = []
    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"[FAIL] {exc}")
        return 1

    tag = cfg.get("amazon", {}).get("affiliate_tag", "")
    if affiliate.is_valid_tag(tag):
        print(f"[ OK ] affiliate tag: {tag}")
    else:
        problems.append(
            f"affiliate_tag is missing/placeholder ({tag!r}). Set amazon.affiliate_tag in config/config.yaml."
        )

    secret = resolve_path(cfg, cfg["youtube"]["client_secret_file"])
    if secret.exists():
        print(f"[ OK ] client secret: {secret}")
    else:
        problems.append(f"YouTube client secret not found: {secret} (run `productvid auth` after setup).")

    token = resolve_path(cfg, cfg["youtube"]["token_file"])
    if token.exists():
        print(f"[ OK ] cached token: {token}")
    else:
        print(f"[WARN] no cached token yet ({token}) — run `productvid auth` once.")

    from .video import find_ffmpeg

    try:
        ff = find_ffmpeg()
        print(f"[ OK ] ffmpeg: {ff}")
    except Exception as exc:  # noqa: BLE001
        problems.append(str(exc))

    music_dir = resolve_path(cfg, "assets/music")
    tracks = sorted(music_dir.glob("*.mp3")) if music_dir.exists() else []
    if tracks:
        print(f"[ OK ] music: {len(tracks)} track(s) in {music_dir}")
    else:
        problems.append(f"No royalty-free music found in {music_dir}")

    font = resolve_path(cfg, cfg["video"].get("font_bold", "assets/fonts/Poppins-Bold.ttf"))
    if font.exists():
        print(f"[ OK ] font: {font}")
    else:
        print(f"[WARN] font missing ({font}) — system fallback will be used.")

    for p in problems:
        print(f"[FAIL] {p}")
    if problems:
        print(f"\n{len(problems)} problem(s) found.")
        return 1
    print("\nConfiguration looks good.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="productvid",
        description="Pick an Amazon bestseller, build a product video from its images, upload to YouTube.",
    )
    p.add_argument("--version", action="version", version=f"productvid {__version__}")
    p.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    p.add_argument("--config", default=None, help="path to config YAML (default: config/config.yaml)")
    sub = p.add_subparsers(dest="command", required=True)

    # run
    r = sub.add_parser("run", help="full pipeline: scrape -> build video -> upload")
    r.add_argument("--asin", help="specific Amazon ASIN to use instead of picking a bestseller")
    r.add_argument("--category", help="Amazon Best Sellers category node (e.g. electronics, home-garden)")
    r.add_argument("--no-upload", action="store_true", help="build the video but do not upload")
    r.add_argument("--dry-run", action="store_true", help="alias for --no-upload (build locally)")
    r.add_argument("--allow-published", action="store_true", help="ignore published DB when picking")
    r.add_argument("--music", help="explicit path to a royalty-free music file")
    r.add_argument("--privacy", choices=["private", "unlisted", "public"], help="override youtube.privacy_status")
    r.add_argument("--publish-at", help="ISO-8601 schedule time (requires privacy=private)")
    r.add_argument("--horizontal", action="store_true", help="force 1920x1080")
    r.add_argument("--vertical", action="store_true", help="force 1080x1920 (Shorts)")
    r.set_defaults(func=cmd_run)

    # build (local only)
    b = sub.add_parser("build", help="build the video locally without uploading")
    b.add_argument("--asin", help="specific Amazon ASIN")
    b.add_argument("--category", help="Amazon Best Sellers category node")
    b.add_argument("--allow-published", action="store_true")
    b.add_argument("--music", help="explicit royalty-free music file")
    b.add_argument("--horizontal", action="store_true")
    b.add_argument("--vertical", action="store_true")
    b.add_argument("--privacy", choices=["private", "unlisted", "public"])
    b.add_argument("--publish-at")
    b.set_defaults(func=cmd_build)

    # sample (local folder)
    sm = sub.add_parser("sample", help="build a video from a local sample folder (no scraping)")
    sm.add_argument("--dir", default="samples/anker-soundcore-2", help="sample folder containing product.json")
    sm.add_argument("--no-upload", action="store_true", help="build only, no upload")
    sm.add_argument("--dry-run", action="store_true", help="same as --no-upload")
    sm.add_argument("--music", help="explicit royalty-free music file")
    sm.add_argument("--privacy", choices=["private", "unlisted", "public"])
    sm.add_argument("--publish-at")
    sm.set_defaults(func=cmd_sample)

    # scrape (inspect list)
    s = sub.add_parser("scrape", help="list the current bestsellers (no video)")
    s.add_argument("--category", help="category node")
    s.add_argument("--top", type=int, default=10, help="how many rows to print")
    s.set_defaults(func=cmd_scrape)

    # upload existing
    u = sub.add_parser("upload", help="upload an already-built video using its result.json")
    u.add_argument("file", help="path to the mp4 (e.g. output/B0XXXXXX/B0XXXXXX.mp4)")
    u.set_defaults(func=cmd_upload)

    # auth
    a = sub.add_parser("auth", help="run the YouTube OAuth flow once and cache the token")
    a.set_defaults(func=cmd_auth)

    # check
    c = sub.add_parser("check", help="validate config, fonts, music, ffmpeg, credentials")
    c.set_defaults(func=cmd_check)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _setup_logging(getattr(args, "verbose", False))
    try:
        return args.func(args)
    except AffiliateConfigError as exc:
        print(f"\n[CONFIG ERROR] {exc}", file=sys.stderr)
        return 2
    except BlockedError as exc:
        print(f"\n[BLOCKED] {exc}", file=sys.stderr)
        return 3
    except YouTubeError as exc:
        print(f"\n[YOUTUBE ERROR] {exc}", file=sys.stderr)
        return 4
    except (ScraperError, ConfigError) as exc:
        print(f"\n[ERROR] {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
