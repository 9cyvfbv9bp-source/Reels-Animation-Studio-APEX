"""Environment and configuration loading for the Apex Rigs pipeline.

Never hardcode secrets or tokens in this module. OAuth credentials are loaded
exclusively from environment variables or external file paths outside the repo.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
from typing import Mapping, Optional

try:
    from dotenv import dotenv_values  # type: ignore
except ImportError:  # pragma: no cover - stdlib fallback when python-dotenv is absent
    dotenv_values = None  # type: ignore


REPO_ROOT = Path(__file__).resolve().parent.parent

# Single minimal OAuth scope permitted by PRIVACY.md and TERMS.md.
YOUTUBE_UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
ALLOWED_YOUTUBE_SCOPES = (YOUTUBE_UPLOAD_SCOPE,)
VALID_PRIVACY_STATUSES = ("private", "unlisted", "public")


def _parse_dotenv_fallback(env_path: Path) -> dict[str, str]:
    """Minimal ``.env`` parser used if ``python-dotenv`` is not installed."""
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        elif " #" in val:
            val = val.split(" #", 1)[0].rstrip()
        if key:
            values[key] = val
    return values


def load_env_map(env_file: Optional[Path] = None, environ: Optional[Mapping[str, str]] = None) -> dict[str, str]:
    """Merge ``.env`` file values underneath active environment variables."""
    target_env = env_file if env_file is not None else REPO_ROOT / ".env"
    merged: dict[str, str] = {}

    if target_env.is_file():
        if dotenv_values is not None:
            parsed = dotenv_values(target_env)
            for key, val in parsed.items():
                if key and val is not None:
                    merged[key] = str(val)
        else:
            merged.update(_parse_dotenv_fallback(target_env))

    active_env = environ if environ is not None else os.environ
    for key, val in active_env.items():
        merged[key] = val
    return merged


def _as_bool(value: Optional[str], default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _as_int(value: Optional[str], default: int) -> int:
    if value is None or value.strip() == "":
        return default
    return int(value.strip())


def _as_float(value: Optional[str], default: float) -> float:
    if value is None or value.strip() == "":
        return default
    return float(value.strip())


def _resolve_repo_path(raw: str, repo_root: Path) -> Path:
    expanded = Path(raw).expanduser()
    if expanded.is_absolute():
        return expanded
    return (repo_root / expanded).resolve()


def _resolve_optional_path(raw: Optional[str]) -> Optional[Path]:
    if not raw or not raw.strip():
        return None
    return Path(raw.strip()).expanduser()


@dataclass(frozen=True)
class YouTubeConfig:
    """Configuration for personal YouTube Data API v3 uploads."""

    client_secret_path: Optional[Path] = None
    token_path: Optional[Path] = None
    client_secret_json: Optional[str] = field(default=None, repr=False)
    token_json: Optional[str] = field(default=None, repr=False)
    client_id: Optional[str] = field(default=None, repr=False)
    client_secret: Optional[str] = field(default=None, repr=False)
    refresh_token: Optional[str] = field(default=None, repr=False)
    default_privacy: str = "private"
    default_category_id: str = "28"
    made_for_kids: bool = False
    oauth_port: int = 0
    scopes: tuple[str, ...] = ALLOWED_YOUTUBE_SCOPES

    def has_credential_source(self) -> bool:
        """Return True if at least one OAuth credential source is configured."""
        return any(
            (
                self.client_secret_path is not None,
                self.token_path is not None,
                bool(self.client_secret_json),
                bool(self.token_json),
                bool(self.client_id and self.client_secret and self.refresh_token),
            )
        )


@dataclass(frozen=True)
class PipelineConfig:
    """Typed configuration for local rendering, captioning, TTS, and uploads."""

    repo_root: Path
    raw_videos_dir: Path
    export_dir: Path
    work_dir: Path
    style_ref_dir: Path
    style_guide_path: Path

    width: int = 1080
    height: int = 1920
    fps: int = 30
    crf: int = 19
    video_preset: str = "medium"
    ffmpeg_bin: str = "ffmpeg"
    ffprobe_bin: str = "ffprobe"

    hyperframes_cmd: str = "npx --yes hyperframes"
    hyperframes_quality: str = "looks"
    hyperframes_workers: int = 1
    hyperframes_dir: Path = field(default_factory=lambda: REPO_ROOT / "hyperframes")

    whisper_backend: str = "faster-whisper"
    whisper_model: str = "tiny"
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"
    whisper_language: str = "en"
    whisper_cache_dir: Path = field(default_factory=lambda: REPO_ROOT / "work" / "transcript_cache")

    tts_provider: str = "edge-tts"
    edge_tts_voice: str = "en-US-AndrewNeural"
    edge_tts_rate: str = "+8%"
    edge_tts_pitch: str = "+0Hz"

    target_lufs: float = -14.0
    true_peak_db: float = -1.5
    music_volume: float = 0.14
    sfx_volume: float = 0.35

    youtube: YouTubeConfig = field(default_factory=YouTubeConfig)


def load_config(
    env_file: Optional[Path] = None,
    environ: Optional[Mapping[str, str]] = None,
    repo_root: Optional[Path] = None,
) -> PipelineConfig:
    """Load a ``PipelineConfig`` from ``.env`` and process environment variables."""
    root = (repo_root or REPO_ROOT).resolve()
    env = load_env_map(env_file=env_file or (root / ".env"), environ=environ)

    privacy = (env.get("YOUTUBE_DEFAULT_PRIVACY") or "private").strip().lower()
    if privacy not in VALID_PRIVACY_STATUSES:
        raise ValueError(
            f"Invalid YOUTUBE_DEFAULT_PRIVACY={privacy!r}; expected one of {VALID_PRIVACY_STATUSES}"
        )

    youtube = YouTubeConfig(
        client_secret_path=_resolve_optional_path(env.get("YOUTUBE_CLIENT_SECRET_PATH")),
        token_path=_resolve_optional_path(env.get("YOUTUBE_TOKEN_PATH")),
        client_secret_json=env.get("YOUTUBE_CLIENT_SECRET_JSON") or None,
        token_json=env.get("YOUTUBE_TOKEN_JSON") or None,
        client_id=env.get("YOUTUBE_CLIENT_ID") or None,
        client_secret=env.get("YOUTUBE_CLIENT_SECRET") or None,
        refresh_token=env.get("YOUTUBE_REFRESH_TOKEN") or None,
        default_privacy=privacy,
        default_category_id=(env.get("YOUTUBE_DEFAULT_CATEGORY_ID") or "28").strip(),
        made_for_kids=_as_bool(env.get("YOUTUBE_MADE_FOR_KIDS"), False),
        oauth_port=_as_int(env.get("YOUTUBE_OAUTH_PORT"), 0),
        scopes=ALLOWED_YOUTUBE_SCOPES,
    )

    hyperframes_dir_raw = env.get("APEX_HYPERFRAMES_DIR")
    hyperframes_dir = (
        _resolve_repo_path(hyperframes_dir_raw, root)
        if hyperframes_dir_raw
        else (root / "hyperframes").resolve()
    )

    width = _as_int(env.get("APEX_WIDTH"), 1080)
    height = _as_int(env.get("APEX_HEIGHT"), 1920)
    fps = _as_int(env.get("APEX_FPS"), 30)
    crf = _as_int(env.get("APEX_CRF"), 19)
    music_volume = _as_float(env.get("APEX_MUSIC_VOLUME"), 0.14)
    sfx_volume = _as_float(env.get("APEX_SFX_VOLUME"), 0.35)
    if width <= 0 or width % 2 != 0:
        raise ValueError(f"APEX_WIDTH must be a positive even integer; got {width}.")
    if height <= 0 or height % 2 != 0:
        raise ValueError(f"APEX_HEIGHT must be a positive even integer; got {height}.")
    if fps <= 0:
        raise ValueError(f"APEX_FPS must be > 0; got {fps}.")
    if not (0 <= crf <= 51):
        raise ValueError(f"APEX_CRF must be between 0 and 51; got {crf}.")
    if not (0.0 <= music_volume <= 2.0):
        raise ValueError(f"APEX_MUSIC_VOLUME must be between 0.0 and 2.0; got {music_volume}.")
    if not (0.0 <= sfx_volume <= 2.0):
        raise ValueError(f"APEX_SFX_VOLUME must be between 0.0 and 2.0; got {sfx_volume}.")

    return PipelineConfig(
        repo_root=root,
        raw_videos_dir=_resolve_repo_path(env.get("APEX_RAW_VIDEOS_DIR", "raw_videos"), root),
        export_dir=_resolve_repo_path(env.get("APEX_EXPORT_DIR", "export"), root),
        work_dir=_resolve_repo_path(env.get("APEX_WORK_DIR", "work"), root),
        style_ref_dir=_resolve_repo_path(env.get("APEX_STYLE_REF_DIR", "style_reference"), root),
        style_guide_path=_resolve_repo_path(env.get("APEX_STYLE_GUIDE", "style.md"), root),
        width=width,
        height=height,
        fps=fps,
        crf=crf,
        video_preset=(env.get("APEX_VIDEO_PRESET") or "medium").strip(),
        ffmpeg_bin=(env.get("FFMPEG_BIN") or "ffmpeg").strip(),
        ffprobe_bin=(env.get("FFPROBE_BIN") or "ffprobe").strip(),
        hyperframes_cmd=(env.get("APEX_HYPERFRAMES_CMD") or "npx --yes hyperframes").strip(),
        hyperframes_quality=(env.get("APEX_HYPERFRAMES_QUALITY") or "looks").strip(),
        hyperframes_workers=max(1, _as_int(env.get("APEX_HYPERFRAMES_WORKERS"), 1)),
        hyperframes_dir=hyperframes_dir,
        whisper_backend=(env.get("WHISPER_BACKEND") or "faster-whisper").strip().lower(),
        whisper_model=(env.get("WHISPER_MODEL") or "tiny").strip(),
        whisper_device=(env.get("WHISPER_DEVICE") or "cpu").strip(),
        whisper_compute_type=(env.get("WHISPER_COMPUTE_TYPE") or "int8").strip(),
        whisper_language=(env.get("WHISPER_LANGUAGE") or "en").strip(),
        whisper_cache_dir=_resolve_repo_path(
            env.get("WHISPER_CACHE_DIR", "work/transcript_cache"), root
        ),
        tts_provider=(env.get("TTS_PROVIDER") or "edge-tts").strip().lower(),
        edge_tts_voice=(env.get("EDGE_TTS_VOICE") or "en-US-AndrewNeural").strip(),
        edge_tts_rate=(env.get("EDGE_TTS_RATE") or "+8%").strip(),
        edge_tts_pitch=(env.get("EDGE_TTS_PITCH") or "+0Hz").strip(),
        target_lufs=_as_float(env.get("APEX_TARGET_LUFS"), -14.0),
        true_peak_db=_as_float(env.get("APEX_TRUE_PEAK_DB"), -1.5),
        music_volume=music_volume,
        sfx_volume=sfx_volume,
        youtube=youtube,
    )
