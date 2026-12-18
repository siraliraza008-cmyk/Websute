"""Published-product tracking so we never upload the same ASIN twice."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


class PublishedDB:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._data: dict[str, Any] = {"published": []}
        self._load()

    def _load(self) -> None:
        if self.path.exists():
            try:
                self._data = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(self._data, dict) or "published" not in self._data:
                    self._data = {"published": []}
            except Exception as exc:  # noqa: BLE001
                log.warning("Could not parse published DB (%s); starting fresh", exc)
                self._data = {"published": []}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def is_published(self, asin: str) -> bool:
        return any(item.get("asin") == asin for item in self._data.get("published", []))

    def published_asins(self) -> set[str]:
        return {item.get("asin") for item in self._data.get("published", []) if item.get("asin")}

    def record(
        self,
        *,
        asin: str,
        title: str,
        video_id: str,
        url: str = "",
        category: str = "",
    ) -> None:
        self._data.setdefault("published", []).append(
            {
                "asin": asin,
                "title": title,
                "video_id": video_id,
                "url": url or (f"https://youtu.be/{video_id}" if video_id else ""),
                "category": category,
                "published_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        self.save()
