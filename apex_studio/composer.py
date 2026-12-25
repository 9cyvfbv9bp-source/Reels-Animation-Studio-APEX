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
    """Escape a filesystem path for an unquoted FFmpeg filter option (e.g. ``ass=``).

    FFmpeg parses filtergraphs in two stages (graph syntax then option syntax),
    so special characters like ``:``, ``'``, ``,``, ``[``, ``]``, ``;`` and
    spaces must be escaped so apostrophes/brackets do not break ``libass``.
    """
    raw = str(path.resolve()).replace("\\", "/")
    raw = raw.replace(":", "\\\\:")
    raw = raw.replace("'", "\\\\\\'")
    for ch in (",", "[", "]", ";"):
        raw = raw.replace(ch, f"\\{ch}")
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


def _probe_media_info(media_path: Path, ffprobe_bin: str) -> tuple[int, int, bool]:
    """Return ``(width, height, has_audio)`` via ``ffprobe`` with safe fallbacks."""
    if shutil.which(ffprobe_bin) is None or not media_path.is_file():
        return (1080, 1920, False)
    cmd = [
        ffprobe_bin,
        "-v",
        "error",
        "-show_entries",
        "stream=codec_type,width,height",
        "-of",
        "json",
        str(media_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return (1080, 1920, False)
    try:
        data = json.loads(proc.stdout)
        streams = data.get("streams", [])
        video = next((s for s in streams if s.get("codec_type") == "video"), None)
        has_audio = any(s.get("codec_type") == "audio" for s in streams)
        if video is not None:
            return (int(video.get("width", 1080)), int(video.get("height", 1920)), has_audio)
        return (1080, 1920, has_audio)
    except (ValueError, KeyError, IndexError, TypeError):
        return (1080, 1920, False)


def _probe_dimensions(media_path: Path, ffprobe_bin: str) -> tuple[int, int]:
    w, h, _ = _probe_media_info(media_path, ffprobe_bin)
    return (w, h)


def _even_dim(value: float) -> int:
    return max(2, int(round(value / 2.0)) * 2)


def _fit_box_even(
    src_w: int,
    src_h: int,
    max_w: int,
    max_h: int,
) -> tuple[int, int]:
    """Fit ``(src_w, src_h)`` inside ``(max_w, max_h)`` preserving aspect ratio with even dimensions."""
    if src_w <= 0 or src_h <= 0:
        src_w, src_h = 16, 9
    scale = min(max_w / src_w, max_h / src_h)
    return (_even_dim(src_w * scale), _even_dim(src_h * scale))


def resolve_fit_mode(
    clip: MediaClip,
    media_path: Path,
    ffprobe_bin: str,
    src_size: Optional[tuple[int, int]] = None,
) -> str:
    """Pick ``cover`` for portrait/square sources and ``blur_card`` for landscape."""
    if clip.fit != "auto":
        return clip.fit
    w, h = src_size if src_size is not None else _probe_dimensions(media_path, ffprobe_bin)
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
    src_size: Optional[tuple[int, int]] = None,
    has_audio: bool = False,
    emit_silent_audio: bool = False,
) -> list[str]:
    """Build an FFmpeg command normalizing one video clip or still photo into 9:16."""
    kind = clip.resolved_kind()
    cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error"]
    max_fg_w = max(2, width - 60)
    max_fg_h = _even_dim(height * 0.46)
    y_offset = int(round(height * 0.0625))  # 120px at 1920px height keeps card in hero zone.

    if kind == "image":
        total_frames = max(1, int(round(clip.duration * fps)))
        # Subtle Ken Burns motion prevents static frames (>3s rule in style.md).
        # Do NOT pass -loop 1 with zoompan=d=N, otherwise FFmpeg emits N frames per input frame.
        z_delta = round(clip.zoom_end - clip.zoom_start, 4)
        step = z_delta / max(1, total_frames - 1)
        z_max = round(max(1.5, clip.zoom_start, clip.zoom_end), 3)
        z_expr = f"min(max({clip.zoom_start}+on*{step:.6f},1.0),{z_max})"
        if fit_mode == "blur_card":
            fg_w, fg_h = _fit_box_even(
                src_size[0] if src_size else 16,
                src_size[1] if src_size else 9,
                max_fg_w,
                max_fg_h,
            )
            vf = (
                f"[0:v]split=2[bg][fg];"
                f"[bg]scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},gblur=sigma=24,eq=brightness=-0.18,"
                f"loop=loop={total_frames - 1}:size=1:start=0,setpts=N/({fps}*TB)[bg2];"
                f"[fg]scale={fg_w}:{fg_h}:force_original_aspect_ratio=increase,"
                f"crop={fg_w}:{fg_h},"
                f"zoompan=z='{z_expr}':"
                f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                f"d={total_frames}:s={fg_w}x{fg_h}:fps={fps}[fg2];"
                f"[bg2][fg2]overlay=(W-w)/2:(H-h)/2-{y_offset},setsar=1,format=yuv420p[v_out]"
            )
        else:
            vf = (
                f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},"
                f"zoompan=z='{z_expr}':"
                f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                f"d={total_frames}:s={width}x{height}:fps={fps},"
                f"setsar=1,format=yuv420p"
            )
        cmd.extend(["-i", str(media_path)])
    else:
        if fit_mode == "blur_card":
            vf = (
                f"[0:v]split=2[bg][fg];"
                f"[bg]scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},gblur=sigma=24,eq=brightness=-0.18[bg2];"
                f"[fg]scale={max_fg_w}:{max_fg_h}:force_original_aspect_ratio=decrease[fg2];"
                f"[bg2][fg2]overlay=(W-w)/2:(H-h)/2-{y_offset},fps={fps},setsar=1,format=yuv420p[v_out]"
            )
        else:
            vf = (
                f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},fps={fps},setsar=1,format=yuv420p"
            )
        if clip.start > 0:
            cmd.extend(["-ss", f"{clip.start:.3f}"])
        cmd.extend(["-t", f"{clip.duration:.3f}", "-i", str(media_path)])

    use_real_clip_audio = kind == "video" and has_audio and clip.volume > 0.0
    need_audio_stream = use_real_clip_audio or emit_silent_audio
    if emit_silent_audio and not use_real_clip_audio:
        cmd.extend(
            [
                "-f",
                "lavfi",
                "-t",
                f"{clip.duration:.3f}",
                "-i",
                "anullsrc=r=48000:cl=stereo",
            ]
        )

    if fit_mode == "blur_card" or need_audio_stream:
        graph_parts: list[str] = []
        if fit_mode == "blur_card":
            graph_parts.append(vf)
        else:
            graph_parts.append(f"[0:v]{vf}[v_out]")
        if use_real_clip_audio:
            graph_parts.append(
                f"[0:a]aresample=48000,aformat=channel_layouts=stereo,"
                f"volume={clip.volume:.3f},apad=whole_dur={clip.duration:.3f},"
                f"atrim=0:{clip.duration:.3f},asetpts=PTS-STARTPTS[a_out]"
            )
        elif emit_silent_audio:
            graph_parts.append(
                f"[1:a]aresample=48000,aformat=channel_layouts=stereo,"
                f"atrim=0:{clip.duration:.3f},asetpts=PTS-STARTPTS[a_out]"
            )
        cmd.extend(["-filter_complex", ";".join(graph_parts), "-map", "[v_out]"])
        if need_audio_stream:
            cmd.extend(["-map", "[a_out]", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"])
        else:
            cmd.extend(["-an"])
    else:
        cmd.extend(["-vf", vf, "-an"])

    cmd.extend(
        [
            "-t",
            f"{clip.duration:.3f}",
            "-r",
            str(fps),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            "-video_track_timescale",
            "90000",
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
    include_base_audio: bool = False,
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
        filter_parts.append(f"{v_label}ass={escaped_ass}[v_cap]")
        v_label = "[v_cap]"

    filter_parts.append(f"{v_label}format=yuv420p[v_out]")

    effective_music_vol = config.music_volume if music_volume is None else music_volume
    fade_start = max(0.0, duration_s - 0.45)

    audio_branches: list[str] = []
    if include_base_audio:
        filter_parts.append(
            f"[{base_idx}:a]aresample=48000,aformat=channel_layouts=stereo,"
            f"apad=whole_dur={duration_s:.3f},atrim=0:{duration_s:.3f},asetpts=PTS-STARTPTS[a_base]"
        )
        audio_branches.append("[a_base]")

    if voice_idx is not None:
        filter_parts.append(
            f"[{voice_idx}:a]aresample=48000,aformat=channel_layouts=stereo,"
            f"apad=whole_dur={duration_s:.3f},atrim=0:{duration_s:.3f},asetpts=PTS-STARTPTS[a_vo]"
        )
        audio_branches.append("[a_vo]")

    if music_idx is not None:
        filter_parts.append(
            f"[{music_idx}:a]aresample=48000,aformat=channel_layouts=stereo,"
            f"volume={effective_music_vol:.3f},"
            f"atrim=0:{duration_s:.3f},asetpts=PTS-STARTPTS,"
            f"afade=t=out:st={fade_start:.3f}:d=0.45[a_bg]"
        )
        audio_branches.append("[a_bg]")

    a_label: Optional[str] = None
    if len(audio_branches) > 1:
        filter_parts.append(
            f"{''.join(audio_branches)}amix=inputs={len(audio_branches)}:duration=longest:"
            f"dropout_transition=2:normalize=0,"
            f"atrim=0:{duration_s:.3f},asetpts=PTS-STARTPTS,"
            f"loudnorm=I={config.target_lufs}:TP={config.true_peak_db}:LRA=11[a_out]"
        )
        a_label = "[a_out]"
    elif len(audio_branches) == 1:
        filter_parts.append(
            f"{audio_branches[0]}"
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
) -> tuple[Path, bool, bool]:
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
            "-video_track_timescale",
            "90000",
            "-pix_fmt",
            "yuv420p",
            str(fallback),
        ]
        subprocess.run(cmd, check=True)
        return fallback, False, False

    resolved_clips: list[tuple[MediaClip, Path, tuple[int, int], bool]] = []
    for clip in project.clips:
        media_path = resolve_media_path(clip.path, config, base_dir=spec_dir)
        if not media_path.is_file():
            raise FileNotFoundError(
                f"Clip file not found: {clip.path} (resolved to {media_path}). "
                "Place real phone clips/photos in raw_videos/."
            )
        w, h, has_audio = _probe_media_info(media_path, config.ffprobe_bin)
        resolved_clips.append((clip, media_path, (w, h), has_audio))

    include_base_audio = any(
        clip.resolved_kind() == "video" and clip.volume > 0.0 and has_audio
        for clip, _, _, has_audio in resolved_clips
    )

    segment_files: list[Path] = []
    for idx, (clip, media_path, src_size, has_audio) in enumerate(resolved_clips):
        fit_mode = resolve_fit_mode(clip, media_path, config.ffprobe_bin, src_size=src_size)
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
            src_size=src_size,
            has_audio=has_audio,
            emit_silent_audio=include_base_audio,
        )
        subprocess.run(cmd, check=True)
        segment_files.append(seg_path)

    concat_list = segments_dir / "concat.txt"
    concat_lines = [
        f"file '{str(p.resolve()).replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'"
        for p in segment_files
    ]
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
            "-video_track_timescale",
            "90000",
            "-pix_fmt",
            "yuv420p",
        ]
        if include_base_audio:
            cmd_ext.extend(["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"])
        else:
            cmd_ext.append("-an")
        cmd_ext.append(str(extended))
        subprocess.run(cmd_ext, check=True)
        return extended, True, include_base_audio

    return joined, True, include_base_audio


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

    base_video, used_real, include_base_audio = _build_base_track(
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
        include_base_audio=include_base_audio,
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
