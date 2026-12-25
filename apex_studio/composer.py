"""FFmpeg 9:16 video composer for Apex Rigs YouTube Shorts.

Normalizes mixed real footage/photos from ``raw_videos/``, composites
transparent VP9 WebM HyperFrames overlays, burns safe-zone ``.ass`` captions,
mixes voiceover + ducked music, and exports H.264/AAC MP4 at ``-14 LUFS``.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import shutil
import subprocess
from typing import Optional

from .config import PipelineConfig
from .models import MediaClip, ShortProject


@dataclass
class ComposeResult:
    """Output summary from final FFmpeg composition."""

    output_mp4: Path
    duration_s: float
    width: int
    height: int
    fps: int
    used_real_footage: bool


def escape_ffmpeg_filter_path(path: Path) -> str:
    """Escape a filesystem path for use inside an FFmpeg filter argument (e.g. ``ass=``)."""
    raw = str(path.resolve()).replace("\\", "/")
    raw = raw.replace(":", "\\:")
    raw = raw.replace("'", "\\'")
    return raw


def resolve_media_path(raw_path: str, config: PipelineConfig, base_dir: Optional[Path] = None) -> Path:
    """Resolve clip/audio paths relative to CWD, spec dir, repo root, or ``raw_videos/``."""
    candidate = Path(raw_path).expanduser()
    if candidate.is_absolute():
        return candidate
    search_bases = [config.repo_root, config.raw_videos_dir]
    if base_dir is not None:
        search_bases.insert(0, base_dir)
    for base in search_bases:
        resolved = (base / candidate).resolve()
        if resolved.exists():
            return resolved
    return (config.raw_videos_dir / candidate).resolve()


def _probe_dimensions(media_path: Path, ffprobe_bin: str) -> tuple[int, int]:
    if shutil.which(ffprobe_bin) is None or not media_path.is_file():
        return (1080, 1920)
    cmd = [
        ffprobe_bin,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height",
        "-of",
        "json",
        str(media_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return (1080, 1920)
    try:
        data = json.loads(proc.stdout)
        streams = data.get("streams", [])
        if streams:
            return (int(streams[0].get("width", 1080)), int(streams[0].get("height", 1920)))
    except (ValueError, KeyError, IndexError):
        pass
    return (1080, 1920)


def resolve_fit_mode(clip: MediaClip, media_path: Path, ffprobe_bin: str) -> str:
    """Pick ``cover`` for portrait/square sources and ``blur_card`` for landscape."""
    if clip.fit != "auto":
        return clip.fit
    w, h = _probe_dimensions(media_path, ffprobe_bin)
    return "blur_card" if w > h else "cover"


def build_clip_render_command(
    clip: MediaClip,
    media_path: Path,
    output_segment: Path,
    width: int,
    height: int,
    fps: int,
    ffmpeg_bin: str = "ffmpeg",
    fit_mode: str = "cover",
) -> list[str]:
    """Build an FFmpeg command normalizing one video clip or still photo into 9:16."""
    kind = clip.resolved_kind()
    cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error"]

    if kind == "image":
        total_frames = max(1, int(round(clip.duration * fps)))
        # Subtle Ken Burns motion prevents static frames (>3s rule in style.md).
        z_delta = round(clip.zoom_end - clip.zoom_start, 4)
        step = z_delta / max(1, total_frames)
        if fit_mode == "blur_card":
            fg_w = max(2, width - 60)
            vf = (
                f"split=2[bg][fg];"
                f"[bg]scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},gblur=sigma=24,eq=brightness=-0.18[bg2];"
                f"[fg]scale={fg_w}:-2:force_original_aspect_ratio=decrease,"
                f"zoompan=z='min(max({clip.zoom_start}+on*{step},1.0),1.25)':"
                f"d={total_frames}:s={fg_w}x{int(round(fg_w * 9 / 16))}:fps={fps}[fg2];"
                f"[bg2][fg2]overlay=(W-w)/2:(H-h)/2-120,setsar=1,format=yuv420p"
            )
        else:
            vf = (
                f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},"
                f"zoompan=z='min(max({clip.zoom_start}+on*{step},1.0),1.25)':"
                f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                f"d={total_frames}:s={width}x{height}:fps={fps},"
                f"setsar=1,format=yuv420p"
            )
        cmd.extend(["-loop", "1", "-t", f"{clip.duration:.3f}", "-i", str(media_path)])
    else:
        if fit_mode == "blur_card":
            fg_w = max(2, width - 60)
            vf = (
                f"split=2[bg][fg];"
                f"[bg]scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},gblur=sigma=24,eq=brightness=-0.18[bg2];"
                f"[fg]scale={fg_w}:-2:force_original_aspect_ratio=decrease[fg2];"
                f"[bg2][fg2]overlay=(W-w)/2:(H-h)/2-120,fps={fps},setsar=1,format=yuv420p"
            )
        else:
            vf = (
                f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},fps={fps},setsar=1,format=yuv420p"
            )
        if clip.start > 0:
            cmd.extend(["-ss", f"{clip.start:.3f}"])
        cmd.extend(["-t", f"{clip.duration:.3f}", "-i", str(media_path)])

    if fit_mode == "blur_card":
        cmd.extend(["-filter_complex", vf])
    else:
        cmd.extend(["-vf", vf])

    cmd.extend(
        [
            "-an",
            "-r",
            str(fps),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            str(output_segment),
        ]
    )
    return cmd


def build_final_compose_command(
    base_video: Path,
    output_mp4: Path,
    duration_s: float,
    config: PipelineConfig,
    voiceover_audio: Optional[Path] = None,
    overlay_webm: Optional[Path] = None,
    ass_path: Optional[Path] = None,
    music_path: Optional[Path] = None,
    music_volume: Optional[float] = None,
) -> list[str]:
    """Assemble the final FFmpeg command combining base video, alpha overlay, captions, and audio."""
    cmd = [config.ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error"]
    input_idx = 0

    cmd.extend(["-i", str(base_video)])
    base_idx = input_idx
    input_idx += 1

    overlay_idx: Optional[int] = None
    if overlay_webm is not None:
        # Must explicitly select libvpx-vp9 before -i so FFmpeg preserves VP9 alpha channel.
        cmd.extend(["-c:v", "libvpx-vp9", "-i", str(overlay_webm)])
        overlay_idx = input_idx
        input_idx += 1

    voice_idx: Optional[int] = None
    if voiceover_audio is not None:
        cmd.extend(["-i", str(voiceover_audio)])
        voice_idx = input_idx
        input_idx += 1

    music_idx: Optional[int] = None
    if music_path is not None:
        cmd.extend(["-stream_loop", "-1", "-i", str(music_path)])
        music_idx = input_idx
        input_idx += 1

    filter_parts: list[str] = []
    v_label = f"[{base_idx}:v]"

    if overlay_idx is not None:
        filter_parts.append(f"{v_label}[{overlay_idx}:v]overlay=0:0:format=auto:shortest=0[v_ov]")
        v_label = "[v_ov]"

    if ass_path is not None:
        escaped_ass = escape_ffmpeg_filter_path(ass_path)
        filter_parts.append(f"{v_label}ass='{escaped_ass}'[v_cap]")
        v_label = "[v_cap]"

    filter_parts.append(f"{v_label}format=yuv420p[v_out]")

    effective_music_vol = config.music_volume if music_volume is None else music_volume
    fade_start = max(0.0, duration_s - 0.45)

    a_label: Optional[str] = None
    if voice_idx is not None and music_idx is not None:
        filter_parts.append(f"[{voice_idx}:a]aresample=48000[a_vo]")
        filter_parts.append(
            f"[{music_idx}:a]aresample=48000,volume={effective_music_vol:.3f},"
            f"afade=t=out:st={fade_start:.3f}:d=0.45[a_bg]"
        )
        filter_parts.append(
            "[a_vo][a_bg]amix=inputs=2:duration=first:dropout_transition=2:normalize=0,"
            f"loudnorm=I={config.target_lufs}:TP={config.true_peak_db}:LRA=11[a_out]"
        )
        a_label = "[a_out]"
    elif voice_idx is not None:
        filter_parts.append(
            f"[{voice_idx}:a]aresample=48000,"
            f"loudnorm=I={config.target_lufs}:TP={config.true_peak_db}:LRA=11[a_out]"
        )
        a_label = "[a_out]"
    elif music_idx is not None:
        filter_parts.append(
            f"[{music_idx}:a]aresample=48000,volume={effective_music_vol:.3f},"
            f"afade=t=out:st={fade_start:.3f}:d=0.45,"
            f"loudnorm=I={config.target_lufs}:TP={config.true_peak_db}:LRA=11[a_out]"
        )
        a_label = "[a_out]"

    cmd.extend(["-filter_complex", ";".join(filter_parts)])
    cmd.extend(["-map", "[v_out]"])
    if a_label is not None:
        cmd.extend(["-map", a_label, "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"])
    else:
        cmd.extend(["-an"])

    cmd.extend(
        [
            "-t",
            f"{duration_s:.3f}",
            "-c:v",
            "libx264",
            "-preset",
            config.video_preset,
            "-crf",
            str(config.crf),
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(output_mp4),
        ]
    )
    return cmd


def _build_base_track(
    project: ShortProject,
    config: PipelineConfig,
    work_dir: Path,
    duration_s: float,
    width: int,
    height: int,
    fps: int,
    spec_dir: Optional[Path] = None,
) -> tuple[Path, bool]:
    """Normalize and concatenate ``raw_videos/`` clips (or create a dark canvas fallback)."""
    segments_dir = work_dir / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)

    if not project.clips:
        fallback = segments_dir / "base_dark.mp4"
        cmd = [
            config.ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c=#0b0e14:s={width}x{height}:r={fps}:d={duration_s:.3f}",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            str(fallback),
        ]
        subprocess.run(cmd, check=True)
        return fallback, False

    segment_files: list[Path] = []
    for idx, clip in enumerate(project.clips):
        media_path = resolve_media_path(clip.path, config, base_dir=spec_dir)
        if not media_path.is_file():
            raise FileNotFoundError(
                f"Clip file not found: {clip.path} (resolved to {media_path}). "
                "Place real phone clips/photos in raw_videos/."
            )
        fit_mode = resolve_fit_mode(clip, media_path, config.ffprobe_bin)
        seg_path = segments_dir / f"seg_{idx:03d}.mp4"
        cmd = build_clip_render_command(
            clip=clip,
            media_path=media_path,
            output_segment=seg_path,
            width=width,
            height=height,
            fps=fps,
            ffmpeg_bin=config.ffmpeg_bin,
            fit_mode=fit_mode,
        )
        subprocess.run(cmd, check=True)
        segment_files.append(seg_path)

    concat_list = segments_dir / "concat.txt"
    concat_lines = [f"file '{str(p.resolve()).replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'" for p in segment_files]
    concat_list.write_text("\n".join(concat_lines) + "\n", encoding="utf-8")

    joined = work_dir / "base_concat.mp4"
    cmd_concat = [
        config.ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_list),
        "-c",
        "copy",
        str(joined),
    ]
    subprocess.run(cmd_concat, check=True)

    # Loop base clip stream cleanly if voiceover is longer than raw clip total.
    total_clips = project.total_clip_duration()
    if total_clips + 0.05 < duration_s:
        extended = work_dir / "base_extended.mp4"
        cmd_ext = [
            config.ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-stream_loop",
            "-1",
            "-i",
            str(joined),
            "-t",
            f"{duration_s:.3f}",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            str(extended),
        ]
        subprocess.run(cmd_ext, check=True)
        return extended, True

    return joined, True


def compose_short(
    project: ShortProject,
    config: PipelineConfig,
    work_dir: Path,
    duration_s: float,
    output_mp4: Optional[Path] = None,
    voiceover_audio: Optional[Path] = None,
    overlay_webm: Optional[Path] = None,
    ass_path: Optional[Path] = None,
    music_path: Optional[Path] = None,
    spec_dir: Optional[Path] = None,
) -> ComposeResult:
    """Render the final 9:16 Short MP4 to ``export/``."""
    if shutil.which(config.ffmpeg_bin) is None:
        raise RuntimeError(
            "ffmpeg is not installed or not on PATH. "
            "Run `python3 cli.py doctor` for installation instructions."
        )

    width = project.width or config.width
    height = project.height or config.height
    fps = project.fps or config.fps
    target_mp4 = output_mp4 or (config.export_dir / f"{project.output_stem()}.mp4")
    target_mp4.parent.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    base_video, used_real = _build_base_track(
        project=project,
        config=config,
        work_dir=work_dir,
        duration_s=duration_s,
        width=width,
        height=height,
        fps=fps,
        spec_dir=spec_dir,
    )

    resolved_music: Optional[Path] = None
    music_raw = str(music_path) if music_path is not None else project.music_path
    if music_raw:
        candidate = resolve_media_path(music_raw, config, base_dir=spec_dir)
        if not candidate.is_file():
            raise FileNotFoundError(f"Music file not found: {candidate}")
        resolved_music = candidate

    cmd = build_final_compose_command(
        base_video=base_video,
        output_mp4=target_mp4,
        duration_s=duration_s,
        config=config,
        voiceover_audio=voiceover_audio,
        overlay_webm=overlay_webm,
        ass_path=ass_path,
        music_path=resolved_music,
        music_volume=project.music_volume,
    )
    subprocess.run(cmd, check=True)

    return ComposeResult(
        output_mp4=target_mp4,
        duration_s=round(duration_s, 3),
        width=width,
        height=height,
        fps=fps,
        used_real_footage=used_real,
    )
