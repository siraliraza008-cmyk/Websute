"""Royalty-free music selection."""

from __future__ import annotations

import logging
import random
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

DEFAULT_CREDIT = "DURU CC0 BGM"


@dataclass
class MusicTrack:
    path: Path
    credit: str


def _load_credits(music_dir: Path) -> dict[str, str]:
    """Optional credits.json mapping filename -> credit string."""
    import json

    credits_file = music_dir / "credits.json"
    if not credits_file.exists():
        return {}
    try:
        data = json.loads(credits_file.read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in data.items()}
    except Exception as exc:  # noqa: BLE001
        log.warning("Could not parse %s: %s", credits_file, exc)
        return {}


def list_tracks(music_dir: Path) -> list[Path]:
    if not music_dir.exists():
        return []
    exts = {".mp3", ".m4a", ".wav", ".ogg", ".flac", ".opus", ".aac"}
    return sorted(p for p in music_dir.iterdir() if p.is_file() and p.suffix.lower() in exts)


def pick_track(music_dir: Path, explicit: str | None = None, seed: int | None = None) -> MusicTrack | None:
    """Pick a track from the assets/music folder (or an explicit path)."""
    credits = _load_credits(music_dir)
    if explicit:
        p = Path(explicit)
        if not p.exists():
            log.warning("Configured music file does not exist: %s", p)
            return None
        return MusicTrack(path=p, credit=credits.get(p.name, DEFAULT_CREDIT))
    tracks = list_tracks(music_dir)
    if not tracks:
        log.warning("No royalty-free music found in %s", music_dir)
        return None
    rng = random.Random(seed)
    chosen = rng.choice(tracks)
    return MusicTrack(path=chosen, credit=credits.get(chosen.name, DEFAULT_CREDIT))
