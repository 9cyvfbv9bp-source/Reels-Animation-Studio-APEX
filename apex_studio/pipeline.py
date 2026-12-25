"""End-to-end Shorts build orchestrator (GUI-ready via optional progress callback)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .captions import CaptionArtifacts, generate_captions
from .composer import ComposeResult, compose_short, resolve_media_path
from .config import PipelineConfig
from .hyperframes_bridge import OverlayRenderResult, render_overlays
from .models import ShortProject, load_project
from .voiceover import VoiceoverResult, prepare_voiceover


ProgressCallback = Callable[[str, str], None]


@dataclass
class BuildArtifacts:
    """Structured result returned by ``build_short`` for CLI or GUI callers."""

    project_id: str
    work_dir: Path
    output_mp4: Path
    duration_s: float
    voiceover: Optional[VoiceoverResult]
    captions: Optional[CaptionArtifacts]
    overlays: Optional[OverlayRenderResult]
    compose: ComposeResult
    warnings: list[str]


def _emit(callback: Optional[ProgressCallback], stage: str, message: str) -> None:
    if callback is not None:
        callback(stage, message)


def resolve_target_duration(
    project: ShortProject,
    voiceover_duration: Optional[float],
) -> float:
    """Determine final Short duration from voiceover, manifest target, overlays, or clips."""
    if project.target_duration is not None and project.target_duration > 0:
        return round(project.target_duration, 3)
    if voiceover_duration is not None and voiceover_duration > 0:
        return round(voiceover_duration + 0.15, 3)
    clip_total = project.total_clip_duration()
    overlay_end = max((c.start + c.duration for c in project.overlays), default=0.0)
    return round(max(clip_total, overlay_end, 5.0), 3)


def build_short(
    spec_path: Path,
    config: PipelineConfig,
    voiceover_override: Optional[Path] = None,
    output_mp4: Optional[Path] = None,
    skip_overlays: bool = False,
    skip_captions: bool = False,
    skip_voiceover: bool = False,
    force_refresh_captions: bool = False,
    progress_callback: Optional[ProgressCallback] = None,
) -> BuildArtifacts:
    """Run voiceover → Whisper captions → HyperFrames overlays → FFmpeg compose."""
    project = load_project(spec_path)
    project_work_dir = config.work_dir / project.project_id
    project_work_dir.mkdir(parents=True, exist_ok=True)
    warnings: list[str] = []

    if not project.clips:
        warnings.append(
            "No clips defined in manifest — rendering dark fallback canvas. "
            "Blend real hardware photos/clips from raw_videos/ before publishing."
        )

    voiceover_res: Optional[VoiceoverResult] = None
    vo_override = voiceover_override
    if vo_override is None and project.voiceover_path:
        vo_override = resolve_media_path(project.voiceover_path, config, base_dir=spec_path.parent)

    if not skip_voiceover and (vo_override is not None or project.script.strip()):
        _emit(progress_callback, "voiceover", "Preparing voiceover audio...")
        voiceover_res = prepare_voiceover(
            config=config,
            output_dir=project_work_dir,
            script=project.script,
            recorded_path=vo_override,
        )
    elif not skip_voiceover:
        warnings.append("No script or --voiceover provided; building without voiceover track.")

    duration_s = resolve_target_duration(
        project,
        voiceover_duration=voiceover_res.duration_s if voiceover_res else None,
    )
    if duration_s > 60.0:
        warnings.append(
            f"Target duration is {duration_s:.1f}s (>60s). Trim pacing per style.md for classic Shorts retention."
        )

    caption_res: Optional[CaptionArtifacts] = None
    if not skip_captions and voiceover_res is not None:
        _emit(progress_callback, "captions", "Generating cached Whisper captions...")
        caption_res = generate_captions(
            audio_path=voiceover_res.audio_path,
            config=config,
            output_dir=project_work_dir,
            stem=project.output_stem(),
            width=project.width or config.width,
            height=project.height or config.height,
            force_refresh=force_refresh_captions,
        )
        if caption_res.cache_hit:
            _emit(progress_callback, "captions", "Loaded transcript from local cache.")

    overlay_res: Optional[OverlayRenderResult] = None
    if not skip_overlays and project.overlays:
        _emit(progress_callback, "overlays", "Rendering transparent HyperFrames overlays...")
        overlay_res = render_overlays(
            project=project,
            config=config,
            output_dir=project_work_dir,
            duration_s=duration_s,
            fps=project.fps or config.fps,
        )

    _emit(progress_callback, "compose", "Compositing 9:16 MP4 via FFmpeg...")
    compose_res = compose_short(
        project=project,
        config=config,
        work_dir=project_work_dir,
        duration_s=duration_s,
        output_mp4=output_mp4,
        voiceover_audio=voiceover_res.audio_path if voiceover_res else None,
        overlay_webm=overlay_res.overlay_webm_path if overlay_res else None,
        ass_path=caption_res.ass_path if caption_res else None,
        spec_dir=spec_path.parent,
    )

    _emit(progress_callback, "done", f"Exported {compose_res.output_mp4}")
    return BuildArtifacts(
        project_id=project.project_id,
        work_dir=project_work_dir,
        output_mp4=compose_res.output_mp4,
        duration_s=compose_res.duration_s,
        voiceover=voiceover_res,
        captions=caption_res,
        overlays=overlay_res,
        compose=compose_res,
        warnings=warnings,
    )
