"""Reference clip analyzer for ``style_reference/``.

Uses local ``ffprobe`` and ``ffmpeg`` only (no network calls) to measure
duration, framing, scene-cut cadence, and integrated loudness (LUFS).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
import shutil
import subprocess
from typing import Optional

from .config import PipelineConfig
from .models import VIDEO_EXTENSIONS


_SCENE_TIME_RE = re.compile(r"lavfi\.scd\.time:\s*([0-9.]+)")
_LUFS_RE = re.compile(r'"input_i"\s*:\s*"(-?[0-9.]+|-inf)"')
_LOG_HEADING = "## 8. Measured Reference Analysis Log"


@dataclass
class ClipAnalysis:
    """Measured technical and pacing stats for a single reference clip."""

    filename: str
    duration_s: float
    width: int
    height: int
    fps: float
    has_audio: bool
    scene_cuts: int
    avg_shot_length_s: Optional[float]
    integrated_lufs: Optional[float]
    aspect_label: str
    notes: str = ""

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def _parse_fps(rate_str: str) -> float:
    if not rate_str or rate_str == "0/0":
        return 0.0
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        den_f = float(den)
        return round(float(num) / den_f, 2) if den_f else 0.0
    return round(float(rate_str), 2)


def _aspect_label(width: int, height: int) -> str:
    if width <= 0 or height <= 0:
        return "unknown"
    ratio = width / height
    if abs(ratio - (9 / 16)) < 0.06:
        return "9:16"
    if abs(ratio - (16 / 9)) < 0.08:
        return "16:9"
    if abs(ratio - 1.0) < 0.06:
        return "1:1"
    return f"{width}x{height}"


def _probe_clip(clip_path: Path, ffprobe_bin: str) -> dict[str, object]:
    cmd = [
        ffprobe_bin,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(clip_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return json.loads(proc.stdout)


def _detect_scene_cuts(clip_path: Path, ffmpeg_bin: str, threshold: float = 12.0) -> int:
    cmd = [
        ffmpeg_bin,
        "-hide_banner",
        "-i",
        str(clip_path),
        "-vf",
        f"scdet=threshold={threshold}:sc_pass=1",
        "-an",
        "-f",
        "null",
        "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    output = (proc.stderr or "") + "\n" + (proc.stdout or "")
    return len(_SCENE_TIME_RE.findall(output))


def _measure_loudness(clip_path: Path, ffmpeg_bin: str) -> Optional[float]:
    cmd = [
        ffmpeg_bin,
        "-hide_banner",
        "-i",
        str(clip_path),
        "-af",
        "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json",
        "-vn",
        "-f",
        "null",
        "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    match = _LUFS_RE.search(proc.stderr or "")
    if not match or match.group(1) == "-inf":
        return None
    return round(float(match.group(1)), 1)


def analyze_clip(
    clip_path: Path,
    ffmpeg_bin: str = "ffmpeg",
    ffprobe_bin: str = "ffprobe",
    scene_threshold: float = 12.0,
) -> ClipAnalysis:
    """Inspect a single video file with ``ffprobe`` and ``ffmpeg``."""
    info = _probe_clip(clip_path, ffprobe_bin)
    streams = info.get("streams", [])
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if video_stream is None:
        raise ValueError(f"No video stream found in {clip_path}")

    width = int(video_stream.get("width", 0))
    height = int(video_stream.get("height", 0))
    fps = _parse_fps(str(video_stream.get("r_frame_rate", "0/0")))
    duration = float(info.get("format", {}).get("duration") or video_stream.get("duration") or 0.0)
    cuts = _detect_scene_cuts(clip_path, ffmpeg_bin, threshold=scene_threshold)
    avg_shot = round(duration / max(1, cuts + 1), 2) if duration > 0 else None
    lufs = _measure_loudness(clip_path, ffmpeg_bin) if audio_stream is not None else None
    label = _aspect_label(width, height)
    note = "Vertical ready" if label == "9:16" else f"Non-9:16 ({label}) — reframe on import"

    return ClipAnalysis(
        filename=clip_path.name,
        duration_s=round(duration, 2),
        width=width,
        height=height,
        fps=fps,
        has_audio=audio_stream is not None,
        scene_cuts=cuts,
        avg_shot_length_s=avg_shot,
        integrated_lufs=lufs,
        aspect_label=label,
        notes=note,
    )


def analyze_reference_dir(
    config: PipelineConfig,
    reference_dir: Optional[Path] = None,
    scene_threshold: float = 12.0,
) -> list[ClipAnalysis]:
    """Analyze every video clip inside ``style_reference/``."""
    target_dir = reference_dir or config.style_ref_dir
    if not target_dir.is_dir():
        return []

    clips = sorted(
        p for p in target_dir.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS
    )
    if not clips:
        return []

    if shutil.which(config.ffprobe_bin) is None or shutil.which(config.ffmpeg_bin) is None:
        raise RuntimeError(
            "ffmpeg and ffprobe are required to analyze reference clips. "
            "Run `python3 cli.py doctor` for install commands."
        )

    return [
        analyze_clip(
            clip_path=clip,
            ffmpeg_bin=config.ffmpeg_bin,
            ffprobe_bin=config.ffprobe_bin,
            scene_threshold=scene_threshold,
        )
        for clip in clips
    ]


def format_analysis_table(analyses: list[ClipAnalysis]) -> str:
    """Render measured reference metrics as a Markdown table for ``style.md``."""
    header = (
        "| Clip | Duration (s) | Resolution / FPS | Est. Avg Shot Length (s) | Loudness (LUFS) | Notes |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
    )
    if not analyses:
        return header + "| *(none yet — `style_reference/` empty)* | — | — | — | — | Using v1 Apex Rigs baseline above |\n"

    rows = []
    for item in analyses:
        shot = f"{item.avg_shot_length_s:.2f}" if item.avg_shot_length_s is not None else "—"
        lufs = f"{item.integrated_lufs:.1f}" if item.integrated_lufs is not None else "—"
        res = f"{item.width}×{item.height} @ {item.fps:g} fps ({item.aspect_label})"
        rows.append(
            f"| `{item.filename}` | {item.duration_s:.2f} | {res} | {shot} ({item.scene_cuts} cuts) | {lufs} | {item.notes} |"
        )
    return header + "\n".join(rows) + "\n"


def update_style_md(style_md_path: Path, analyses: list[ClipAnalysis]) -> Path:
    """Replace the table inside Section 8 of ``style.md`` with fresh measurements."""
    if not style_md_path.is_file():
        raise FileNotFoundError(f"Style guide not found: {style_md_path}")

    content = style_md_path.read_text(encoding="utf-8")
    table = format_analysis_table(analyses)
    section_block = (
        f"{_LOG_HEADING}\n\n"
        "Drop reference Shorts into `style_reference/` and run the analyzer (`python3 cli.py analyze --update-style-md`) to populate real measurements here:\n\n"
        f"{table}"
    )

    idx = content.find(_LOG_HEADING)
    if idx == -1:
        updated = content.rstrip() + "\n\n---\n\n" + section_block
    else:
        after_heading = idx + len(_LOG_HEADING)
        next_h2 = content.find("\n## ", after_heading)
        if next_h2 == -1:
            updated = content[:idx].rstrip() + "\n\n" + section_block
        else:
            trailing = content[next_h2 + 1 :]
            updated = content[:idx].rstrip() + "\n\n" + section_block.rstrip() + "\n\n" + trailing

    style_md_path.write_text(updated, encoding="utf-8")
    return style_md_path
