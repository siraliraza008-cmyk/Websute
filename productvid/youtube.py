"""YouTube Data API v3 client: OAuth, resumable upload, first comment.

Notes from the API docs (verified Dec 2026):

* ``videos.insert`` needs the ``youtube.upload`` scope.
* ``commentThreads.insert`` (first top-level comment) needs
  ``youtube.force-ssl``.
* There is **no** API method to pin a comment — pinning is a YouTube Studio
  action. ``post_first_comment`` returns the comment id and logs a reminder.
* ``status.containsSyntheticMedia`` discloses realistic altered/synthetic
  content; ``paidProductPlacementDetails.hasPaidProductPlacement`` declares
  paid promotion (affiliate links should set it true).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]


class YouTubeError(RuntimeError):
    pass


class YouTubeNotConfigured(YouTubeError):
    pass


@dataclass
class UploadResult:
    video_id: str
    url: str
    title: str
    privacy_status: str
    comment_id: str | None = None
    pinned: bool = False


def _require_google_libs():
    try:
        from google.auth.transport.requests import Request  # noqa: F401
        from google.oauth2.credentials import Credentials  # noqa: F401
        from google_auth_oauthlib.flow import InstalledAppFlow  # noqa: F401
        from googleapiclient.discovery import build  # noqa: F401
        from googleapiclient.http import MediaFileUpload  # noqa: F401
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise YouTubeError(
            "YouTube upload dependencies are missing. Install them with:\n"
            "  pip install google-api-python-client google-auth-oauthlib google-auth-httplib2"
        ) from exc


class YouTubeClient:
    def __init__(self, client_secret_file: Path, token_file: Path, service: Any | None = None) -> None:
        self.client_secret_file = Path(client_secret_file)
        self.token_file = Path(token_file)
        self._service = service

    # ---------------- auth ----------------

    def _load_credentials(self):
        _require_google_libs()
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow

        creds = None
        if self.token_file.exists():
            try:
                creds = Credentials.from_authorized_user_file(str(self.token_file), SCOPES)
            except Exception as exc:  # noqa: BLE001
                log.warning("Could not read token file (%s); re-authorizing", exc)
                creds = None
        if creds and creds.valid:
            return creds
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                self._save_credentials(creds)
                return creds
            except Exception as exc:  # noqa: BLE001
                log.warning("Token refresh failed (%s); re-authorizing", exc)
        if not self.client_secret_file.exists():
            raise YouTubeNotConfigured(
                f"OAuth client secret not found at {self.client_secret_file}.\n"
                "Create an OAuth 'Desktop app' client in Google Cloud Console, enable "
                "the YouTube Data API v3, and download the JSON there (see README)."
            )
        # Headless-safe: works interactively via browser or on a server with
        # `--no-browser` printing the URL (see `authorize` command).
        flow = InstalledAppFlow.from_client_secrets_file(str(self.client_secret_file), SCOPES)
        creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
        self._save_credentials(creds)
        return creds

    def _save_credentials(self, creds: Any) -> None:
        self.token_file.parent.mkdir(parents=True, exist_ok=True)
        self.token_file.write_text(creds.to_json(), encoding="utf-8")
        try:
            self.token_file.chmod(0o600)
        except OSError:
            pass

    def service(self) -> Any:
        if self._service is not None:
            return self._service
        _require_google_libs()
        from googleapiclient.discovery import build

        creds = self._load_credentials()
        self._service = build("youtube", "v3", credentials=creds, cache_discovery=False)
        return self._service

    def authorize(self) -> None:
        """Run the OAuth flow and cache the token."""
        self._service = None
        self._load_credentials()
        self.service()

    # ---------------- upload ----------------

    def upload_video(
        self,
        video_path: Path,
        *,
        title: str,
        description: str,
        tags: list[str] | None = None,
        category_id: str = "28",
        privacy_status: str = "private",
        publish_at: str = "",
        made_for_kids: bool = False,
        synthetic_media: bool = False,
        paid_product_placement: bool = True,
        notify_subscribers: bool = True,
        playlist_id: str = "",
        thumbnail_path: Path | None = None,
        progress_callback: Any | None = None,
    ) -> str:
        _require_google_libs()
        from googleapiclient.errors import HttpError
        from googleapiclient.http import MediaFileUpload

        if not video_path.exists():
            raise YouTubeError(f"Video file not found: {video_path}")

        body: dict[str, Any] = {
            "snippet": {
                "title": title[:100],
                "description": description[:5000],
                "tags": tags or [],
                "categoryId": str(category_id),
            },
            "status": {
                "privacyStatus": privacy_status,
                "selfDeclaredMadeForKids": bool(made_for_kids),
                "containsSyntheticMedia": bool(synthetic_media),
            },
            "paidProductPlacementDetails": {
                "hasPaidProductPlacement": bool(paid_product_placement),
            },
        }
        if publish_at:
            if privacy_status != "private":
                raise YouTubeError("publish_at requires privacy_status=private")
            body["status"]["publishAt"] = publish_at

        media = MediaFileUpload(str(video_path), chunksize=8 * 1024 * 1024, resumable=True, mimetype="video/mp4")
        request = self.service().videos().insert(
            part="snippet,status,paidProductPlacementDetails",
            body=body,
            media_body=media,
            notifySubscribers=bool(notify_subscribers),
        )

        response = None
        retries = 0
        while response is None:
            try:
                status, response = request.next_chunk()
                if status and progress_callback:
                    progress_callback(status.progress())
                elif status:
                    log.info("Upload progress: %.0f%%", status.progress() * 100)
            except HttpError as exc:
                if exc.resp.status in (500, 502, 503, 504) and retries < 5:
                    retries += 1
                    log.warning("Transient upload error %s; retrying chunk (%d/5)", exc.resp.status, retries)
                    continue
                raise

        video_id = response.get("id") if isinstance(response, dict) else None
        if not video_id:
            raise YouTubeError(f"Upload succeeded but no video id returned: {response!r}")
        log.info("Uploaded video: https://youtu.be/%s", video_id)

        if playlist_id:
            try:
                self.add_to_playlist(video_id, playlist_id)
            except Exception as exc:  # noqa: BLE001 - non-fatal
                log.warning("Could not add video to playlist %s: %s", playlist_id, exc)

        if thumbnail_path and thumbnail_path.exists():
            try:
                self.set_thumbnail(video_id, thumbnail_path)
            except Exception as exc:  # noqa: BLE001 - non-fatal
                log.warning("Could not set custom thumbnail: %s", exc)

        return video_id

    def set_thumbnail(self, video_id: str, thumbnail_path: Path) -> None:
        _require_google_libs()
        from googleapiclient.http import MediaFileUpload

        media = MediaFileUpload(str(thumbnail_path), mimetype="image/jpeg")
        self.service().thumbnails().set(videoId=video_id, media_body=media).execute()

    def add_to_playlist(self, video_id: str, playlist_id: str) -> None:
        self.service().playlistItems().insert(
            part="snippet",
            body={"snippet": {"playlistId": playlist_id, "resourceId": {"kind": "youtube#video", "videoId": video_id}}},
        ).execute()

    def post_first_comment(self, video_id: str, text: str) -> str | None:
        """Post a top-level comment. Returns the comment id.

        Note: the YouTube Data API has no pin method. Pin the comment from
        YouTube Studio once the video is public.
        """
        if not text:
            return None
        try:
            resp = (
                self.service()
                .commentThreads()
                .insert(
                    part="snippet",
                    body={
                        "snippet": {
                            "videoId": video_id,
                            "topLevelComment": {"snippet": {"textOriginal": text[:10000]}},
                        }
                    },
                )
                .execute()
            )
        except Exception as exc:  # noqa: BLE001 - comment failure is non-fatal
            log.warning("Could not post first comment: %s", exc)
            return None
        comment_id = resp.get("id")
        log.info(
            "Posted first comment %s — pin it manually in YouTube Studio "
            "(pinning is not supported by the Data API).",
            comment_id,
        )
        return comment_id


def upload_copy(
    client: YouTubeClient,
    video_path: Path,
    copy: Any,
    *,
    category_id: str = "28",
    privacy_status: str = "private",
    publish_at: str = "",
    made_for_kids: bool = False,
    synthetic_media: bool = False,
    paid_product_placement: bool = True,
    notify_subscribers: bool = True,
    playlist_id: str = "",
    thumbnail_path: Path | None = None,
) -> UploadResult:
    video_id = client.upload_video(
        video_path,
        title=copy.title,
        description=copy.description,
        tags=copy.tags,
        category_id=category_id,
        privacy_status=privacy_status,
        publish_at=publish_at,
        made_for_kids=made_for_kids,
        synthetic_media=synthetic_media,
        paid_product_placement=paid_product_placement,
        notify_subscribers=notify_subscribers,
        playlist_id=playlist_id,
        thumbnail_path=thumbnail_path,
    )
    comment_id = None
    if getattr(copy, "first_comment", None):
        comment_id = client.post_first_comment(video_id, copy.first_comment)
    return UploadResult(
        video_id=video_id,
        url=f"https://youtu.be/{video_id}",
        title=copy.title,
        privacy_status=privacy_status,
        comment_id=comment_id,
    )
