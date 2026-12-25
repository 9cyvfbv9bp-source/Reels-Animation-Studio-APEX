"""Voiceover preparation: Edge TTS synthesis or recorded audio normalization.

When ``voiceover_path`` is supplied (via manifest or ``--voiceover``), no
network call is made. Edge TTS is only invoked explicitly when real audio is
not provided and ``TTS_PROVIDER=edge-tts``.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
import shutil
import subprocess
from typing import Optional

from .config import PipelineConfig


@dataclass
class VoiceoverResult:
    """Result returned by voiceover generation/normalization."""

    audio_path: Path
    source: str  # "recorded" | "edge-tts"
    duration_s: Optional[float]
    raw_path: Path


def probe_audio_duration(audio_path: Path, ffprobe_bin: str = "ffprobe") -> Optional[float]:
    """Return audio duration in seconds via ``ffprobe``, or ``None`` if unavailable."""
    if shutil.which(ffprobe_bin) is None or not audio_path.is_file():
        return None
    cmd = [
        ffprobe_bin,
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(audio_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return None
    raw = (proc.stdout or "").strip()
    try:
        return round(float(raw), 3)
    except ValueError:
        return None


def build_voice_normalize_command(
    input_path: Path,
    output_path: Path,
    ffmpeg_bin: str = "ffmpeg",
    target_lufs: float = -14.0,
    true_peak_db: float = -1.5,
    trim_silence: bool = True,
) -> list[str]:
    """Build the FFmpeg command to trim pauses and normalize voiceover audio."""
    filters: list[str] = ["highpass=f=80"]
    if trim_silence:
        # Trim dead air at start and shorten long internal pauses (>0.32s) for Shorts pacing.
        filters.append(
            "silenceremove="
            "start_periods=1:start_silence=0.05:start_threshold=-42dB:"
            "stop_periods=-1:stop_duration=0.32:stop_threshold=-42dB"
        )
    filters.append("acompressor=threshold=-20dB:ratio=3:attack=8:release=120:makeup=2")
    filters.append(f"loudnorm=I={target_lufs}:TP={true_peak_db}:LRA=7")

    return [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(input_path),
        "-af",
        ",".join(filters),
        "-ar",
        "48000",
        "-ac",
        "2",
        "-c:a",
        "pcm_s16le",
        str(output_path),
    ]


async def _synthesize_edge_tts_async(
    text: str,
    output_path: Path,
    voice: str,
    rate: str,
    pitch: str,
) -> Path:
    try:
        import edge_tts  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "edge-tts is not installed. Run `pip install -r requirements.txt` "
            "or pass --voiceover /path/to/recording.wav to use real audio."
        ) from exc

    output_path.parent.mkdir(parents=True, exist_ok=True)
    communicator = edge_tts.Communicate(text=text, voice=voice, rate=rate, pitch=pitch)
    await communicator.save(str(output_path))
    return output_path


def synthesize_edge_tts(
    text: str,
    output_path: Path,
    voice: str,
    rate: str = "+8%",
    pitch: str = "+0Hz",
) -> Path:
    """Synthesize spoken narration locally to MP3 using Microsoft Edge TTS."""
    cleaned = text.strip()
    if not cleaned:
        raise ValueError("Script text is empty; cannot synthesize voiceover.")
    coro = _synthesize_edge_tts_async(
        text=cleaned,
        output_path=output_path,
        voice=voice,
        rate=rate,
        pitch=pitch,
    )
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    # GUI or async callers may already own an event loop on this thread.
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def prepare_voiceover(
    config: PipelineConfig,
    output_dir: Path,
    script: str = "",
    recorded_path: Optional[Path] = None,
    voice_override: Optional[str] = None,
    rate_override: Optional[str] = None,
    normalize: bool = True,
    trim_silence: bool = True,
) -> VoiceoverResult:
    """Return a clean voiceover track from either a real recording or Edge TTS."""
    output_dir.mkdir(parents=True, exist_ok=True)

    if recorded_path is not None:
        resolved = recorded_path.expanduser()
        if not resolved.is_file():
            raise FileNotFoundError(f"Recorded voiceover not found: {resolved}")
        raw_path = resolved
        source = "recorded"
    else:
        if config.tts_provider == "none":
            raise ValueError(
                "TTS_PROVIDER is 'none' and no --voiceover file was supplied. "
                "Provide a recorded audio file or set TTS_PROVIDER=edge-tts."
            )
        if config.tts_provider != "edge-tts":
            raise ValueError(
                f"Unsupported TTS_PROVIDER={config.tts_provider!r}; expected 'edge-tts' or 'none'."
            )
        raw_path = output_dir / "voiceover_raw.mp3"
        synthesize_edge_tts(
            text=script,
            output_path=raw_path,
            voice=voice_override or config.edge_tts_voice,
            rate=rate_override or config.edge_tts_rate,
            pitch=config.edge_tts_pitch,
        )
        source = "edge-tts"

    final_path = raw_path
    if normalize and shutil.which(config.ffmpeg_bin) is not None:
        normalized_wav = output_dir / "voiceover_norm.wav"
        tmp_wav = output_dir / ".voiceover_norm.tmp.wav"
        cmd = build_voice_normalize_command(
            input_path=raw_path,
            output_path=tmp_wav,
            ffmpeg_bin=config.ffmpeg_bin,
            target_lufs=config.target_lufs,
            true_peak_db=config.true_peak_db,
            trim_silence=trim_silence,
        )
        try:
            subprocess.run(cmd, check=True)
            tmp_wav.replace(normalized_wav)
        except Exception:
            if tmp_wav.exists():
                tmp_wav.unlink()
            raise
        final_path = normalized_wav
    elif normalize and shutil.which(config.ffmpeg_bin) is None:
        raise RuntimeError(
            "ffmpeg is required to normalize/trim voiceover audio. "
            "Install ffmpeg or pass normalize=False."
        )

    return VoiceoverResult(
        audio_path=final_path,
        source=source,
        duration_s=probe_audio_duration(final_path, config.ffprobe_bin),
        raw_path=raw_path,
    )
