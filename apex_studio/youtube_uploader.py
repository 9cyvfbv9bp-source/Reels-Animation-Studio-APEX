"""Personal YouTube Data API v3 uploader for Apex Rigs Shorts.

Compliance guardrails (governed by TERMS.md and PRIVACY.md):
- Requests ONLY the minimal ``https://www.googleapis.com/auth/youtube.upload`` scope.
- Reads OAuth credentials exclusively from environment variables or external file
  paths located OUTSIDE this repository.
- Never hardcodes, logs, or prints secrets, tokens, or credential JSON payloads.
- Defaults uploads to ``private`` unless explicitly overridden by the operator.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
from typing import Any, Optional

from .config import (
    ALLOWED_YOUTUBE_SCOPES,
    PipelineConfig,
    VALID_PRIVACY_STATUSES,
    YOUTUBE_UPLOAD_SCOPE,
    YouTubeConfig,
)
from .models import YouTubeMeta


YOUTUBE_TOS_URL = "https://www.youtube.com/t/terms"
GOOGLE_REVOKE_URL = "https://myaccount.google.com/permissions"
TOKEN_URI = "https://oauth2.googleapis.com/token"


@dataclass
class UploadRequestPlan:
    """Validated upload metadata safe to log or inspect in ``--dry-run`` mode."""

    video_path: str
    title: str
    description: str
    tags: list[str]
    category_id: str
    privacy_status: str
    made_for_kids: bool
    scopes: list[str]
    credential_source: str
    tos_notice: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class UploadResult:
    """Structured result returned after dry-run or live YouTube upload."""

    dry_run: bool
    video_id: Optional[str]
    watch_url: Optional[str]
    privacy_status: str
    plan: UploadRequestPlan

    def to_dict(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "video_id": self.video_id,
            "watch_url": self.watch_url,
            "privacy_status": self.privacy_status,
            "plan": self.plan.to_dict(),
        }


def is_path_inside_repo(path: Path, repo_root: Path) -> bool:
    """Return True if ``path`` resolves inside ``repo_root``."""
    try:
        path.expanduser().resolve().relative_to(repo_root.resolve())
        return True
    except ValueError:
        return False


def ensure_external_credential_path(path: Path, repo_root: Path, label: str) -> Path:
    """Refuse OAuth credential/token files stored inside the git repository."""
    resolved = path.expanduser().resolve()
    if is_path_inside_repo(resolved, repo_root):
        raise ValueError(
            f"{label} points inside the repository ({resolved}). "
            "Per AGENTS.md and PRIVACY.md, store OAuth JSON files outside this repo "
            "(for example, ~/.config/apex-rigs/)."
        )
    return resolved


def validate_scopes(scopes: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    """Enforce the minimal ``youtube.upload`` OAuth scope."""
    normalized = tuple(scopes)
    if normalized != ALLOWED_YOUTUBE_SCOPES:
        raise ValueError(
            f"Disallowed OAuth scopes {normalized!r}. "
            f"Only {YOUTUBE_UPLOAD_SCOPE!r} is permitted by PRIVACY.md."
        )
    return normalized


def describe_credential_source(yt_cfg: YouTubeConfig, repo_root: Path) -> str:
    """Return a secret-free description of the configured OAuth source.

    Validates all configured credential file paths even when env-based tokens
    take precedence, so stray in-repo secret paths are still flagged.
    """
    if yt_cfg.token_path is not None:
        ensure_external_credential_path(yt_cfg.token_path, repo_root, "YOUTUBE_TOKEN_PATH")
    if yt_cfg.client_secret_path is not None:
        ensure_external_credential_path(
            yt_cfg.client_secret_path, repo_root, "YOUTUBE_CLIENT_SECRET_PATH"
        )

    if yt_cfg.token_json:
        return "env:YOUTUBE_TOKEN_JSON"
    if yt_cfg.client_id and yt_cfg.client_secret and yt_cfg.refresh_token:
        return "env:YOUTUBE_CLIENT_ID+SECRET+REFRESH_TOKEN"
    if yt_cfg.token_path is not None:
        return "file:YOUTUBE_TOKEN_PATH (external)"
    if yt_cfg.client_secret_json:
        return "env:YOUTUBE_CLIENT_SECRET_JSON (interactive OAuth required)"
    if yt_cfg.client_secret_path is not None:
        return "file:YOUTUBE_CLIENT_SECRET_PATH (external)"
    return "unconfigured"


def validate_token_info_scopes(info: dict[str, Any]) -> None:
    """Reject authorized-user tokens carrying broader scopes than ``youtube.upload``."""
    raw_scopes = info.get("scopes")
    if raw_scopes is None:
        return
    if isinstance(raw_scopes, str):
        token_scopes = tuple(s for s in raw_scopes.split() if s)
    elif isinstance(raw_scopes, (list, tuple)):
        token_scopes = tuple(str(s) for s in raw_scopes if str(s).strip())
    else:
        raise ValueError("Invalid 'scopes' field in OAuth token JSON.")
    validate_scopes(token_scopes)


def build_upload_plan(
    video_path: Path,
    meta: YouTubeMeta,
    config: PipelineConfig,
    privacy_override: Optional[str] = None,
    made_for_kids_override: Optional[bool] = None,
) -> UploadRequestPlan:
    """Validate upload inputs and construct a safe, secret-free upload plan."""
    meta.validate()
    validate_scopes(config.youtube.scopes)

    if not video_path.is_file():
        raise FileNotFoundError(f"Video file not found: {video_path}")

    privacy = (
        privacy_override
        or meta.privacy_status
        or config.youtube.default_privacy
        or "private"
    ).strip().lower()
    if privacy not in VALID_PRIVACY_STATUSES:
        raise ValueError(
            f"Invalid privacy status {privacy!r}; expected one of {VALID_PRIVACY_STATUSES}."
        )

    made_for_kids = (
        made_for_kids_override
        if made_for_kids_override is not None
        else (meta.made_for_kids if meta.made_for_kids is not None else config.youtube.made_for_kids)
    )

    cred_desc = describe_credential_source(config.youtube, config.repo_root)
    return UploadRequestPlan(
        video_path=str(video_path.resolve()),
        title=meta.title.strip(),
        description=meta.description,
        tags=[t.strip() for t in meta.tags if t.strip()],
        category_id=(meta.category_id or config.youtube.default_category_id).strip(),
        privacy_status=privacy,
        made_for_kids=bool(made_for_kids),
        scopes=list(ALLOWED_YOUTUBE_SCOPES),
        credential_source=cred_desc,
        tos_notice=(
            f"Personal authorized-channel use only (TERMS.md / PRIVACY.md). "
            f"Subject to YouTube Terms of Service: {YOUTUBE_TOS_URL}. "
            f"Revoke access anytime: {GOOGLE_REVOKE_URL}."
        ),
    )


def _save_token_securely(token_path: Path, creds: Any, repo_root: Path) -> None:
    safe_path = ensure_external_credential_path(token_path, repo_root, "YOUTUBE_TOKEN_PATH")
    safe_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = safe_path.parent / f".{safe_path.name}.tmp.{os.getpid()}"
    payload = creds.to_json().encode("utf-8")
    try:
        fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            # Windows / non-POSIX filesystems ignore chmod bits safely.
            pass
        os.replace(tmp_path, safe_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def load_credentials(yt_cfg: YouTubeConfig, repo_root: Path) -> Any:
    """Load or refresh Google OAuth 2.0 credentials strictly with ``youtube.upload``."""
    scopes = list(validate_scopes(yt_cfg.scopes))

    try:
        from google.auth.transport.requests import Request  # type: ignore
        from google.oauth2.credentials import Credentials  # type: ignore
        from google_auth_oauthlib.flow import InstalledAppFlow  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "Google API client libraries are not installed. "
            "Run `pip install -r requirements.txt`."
        ) from exc

    creds: Any = None
    token_path: Optional[Path] = None
    if yt_cfg.token_path is not None:
        token_path = ensure_external_credential_path(
            yt_cfg.token_path, repo_root, "YOUTUBE_TOKEN_PATH"
        )

    # 1. Env-injected authorized-user JSON (ideal for headless runners).
    if yt_cfg.token_json:
        info = json.loads(yt_cfg.token_json)
        validate_token_info_scopes(info)
        creds = Credentials.from_authorized_user_info(info, scopes=scopes)
    # 2. Env-injected client_id + client_secret + refresh_token.
    elif yt_cfg.client_id and yt_cfg.client_secret and yt_cfg.refresh_token:
        creds = Credentials(
            token=None,
            refresh_token=yt_cfg.refresh_token,
            token_uri=TOKEN_URI,
            client_id=yt_cfg.client_id,
            client_secret=yt_cfg.client_secret,
            scopes=scopes,
        )
    # 3. External token file outside the repository.
    elif token_path is not None and token_path.is_file():
        info = json.loads(token_path.read_text(encoding="utf-8"))
        validate_token_info_scopes(info)
        creds = Credentials.from_authorized_user_info(info, scopes=scopes)

    if creds is not None and not creds.valid and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        if token_path is not None:
            _save_token_securely(token_path, creds, repo_root)

    if creds is not None and creds.valid:
        return creds

    # 4. Interactive local OAuth loopback flow using external client secret.
    if yt_cfg.client_secret_json:
        client_config = json.loads(yt_cfg.client_secret_json)
        flow = InstalledAppFlow.from_client_config(client_config, scopes=scopes)
        creds = flow.run_local_server(port=yt_cfg.oauth_port, open_browser=True)
    elif yt_cfg.client_secret_path is not None:
        secret_path = ensure_external_credential_path(
            yt_cfg.client_secret_path, repo_root, "YOUTUBE_CLIENT_SECRET_PATH"
        )
        if not secret_path.is_file():
            raise FileNotFoundError(
                f"YOUTUBE_CLIENT_SECRET_PATH does not exist: {secret_path}"
            )
        flow = InstalledAppFlow.from_client_secrets_file(str(secret_path), scopes=scopes)
        creds = flow.run_local_server(port=yt_cfg.oauth_port, open_browser=True)
    else:
        raise RuntimeError(
            "No YouTube OAuth credentials configured. Set external YOUTUBE_CLIENT_SECRET_PATH "
            "(and YOUTUBE_TOKEN_PATH), or inject YOUTUBE_TOKEN_JSON / refresh-token env vars. "
            "Never store credentials inside this repository."
        )

    if token_path is not None:
        _save_token_securely(token_path, creds, repo_root)
    return creds


def upload_short(
    video_path: Path,
    meta: YouTubeMeta,
    config: PipelineConfig,
    privacy_override: Optional[str] = None,
    made_for_kids_override: Optional[bool] = None,
    dry_run: bool = False,
) -> UploadResult:
    """Upload a vertical Short to the operator's authorized YouTube channel."""
    plan = build_upload_plan(
        video_path=video_path,
        meta=meta,
        config=config,
        privacy_override=privacy_override,
        made_for_kids_override=made_for_kids_override,
    )

    if dry_run:
        return UploadResult(
            dry_run=True,
            video_id=None,
            watch_url=None,
            privacy_status=plan.privacy_status,
            plan=plan,
        )

    try:
        from googleapiclient.discovery import build  # type: ignore
        from googleapiclient.http import MediaFileUpload  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "google-api-python-client is not installed. Run `pip install -r requirements.txt`."
        ) from exc

    creds = load_credentials(config.youtube, config.repo_root)
    youtube = build("youtube", "v3", credentials=creds, cache_discovery=False)

    body = {
        "snippet": {
            "title": plan.title,
            "description": plan.description,
            "tags": plan.tags,
            "categoryId": plan.category_id,
        },
        "status": {
            "privacyStatus": plan.privacy_status,
            "selfDeclaredMadeForKids": plan.made_for_kids,
        },
    }

    media = MediaFileUpload(
        plan.video_path,
        mimetype="video/mp4",
        chunksize=8 * 1024 * 1024,
        resumable=True,
    )

    request = youtube.videos().insert(
        part="snippet,status",
        body=body,
        media_body=media,
    )

    response: Optional[dict[str, Any]] = None
    while response is None:
        _, response = request.next_chunk()

    video_id = response.get("id")
    watch_url = f"https://youtube.com/shorts/{video_id}" if video_id else None

    return UploadResult(
        dry_run=False,
        video_id=video_id,
        watch_url=watch_url,
        privacy_status=plan.privacy_status,
        plan=plan,
    )
