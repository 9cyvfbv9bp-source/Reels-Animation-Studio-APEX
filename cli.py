#!/usr/bin/env python3
"""Thin CLI entry point for the Apex Rigs YouTube Shorts pipeline.

All heavy logic lives inside ``apex_studio/`` so a desktop or web GUI can
import and call the exact same functions directly.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys
from typing import Optional

from apex_studio.analyzer import analyze_reference_dir, format_analysis_table, update_style_md
from apex_studio.captions import generate_captions
from apex_studio.composer import compose_short, resolve_media_path
from apex_studio.config import VALID_PRIVACY_STATUSES, load_config
from apex_studio.doctor import checks_to_dicts, format_doctor_report, run_doctor
from apex_studio.hyperframes_bridge import render_overlays
from apex_studio.models import YouTubeMeta, load_project
from apex_studio.pipeline import build_short, resolve_target_duration
from apex_studio.voiceover import prepare_voiceover, probe_audio_duration
from apex_studio.youtube_uploader import upload_short


def _progress(stage: str, message: str) -> None:
    print(f"[{stage}] {message}")


def _cmd_doctor(args: argparse.Namespace) -> int:
    cfg = load_config()
    checks = run_doctor(cfg)
    if args.json:
        print(json.dumps(checks_to_dicts(checks), indent=2))
    else:
        print(format_doctor_report(checks))
    missing_required = any((not c.ok and c.required) for c in checks)
    return 1 if missing_required else 0


def _cmd_analyze(args: argparse.Namespace) -> int:
    cfg = load_config()
    ref_dir = Path(args.dir) if args.dir else cfg.style_ref_dir
    analyses = analyze_reference_dir(
        cfg,
        reference_dir=ref_dir,
        scene_threshold=args.threshold,
    )
    if args.update_style_md:
        update_style_md(cfg.style_guide_path, analyses)
        print(f"Updated {cfg.style_guide_path}")
    if args.json:
        print(json.dumps([a.to_dict() for a in analyses], indent=2))
    else:
        if not analyses:
            print(f"No reference clips found in {ref_dir}.")
        print(format_analysis_table(analyses))
    return 0


def _cmd_voice(args: argparse.Namespace) -> int:
    cfg = load_config()
    script_text = args.script or ""
    out_dir = Path(args.out_dir) if args.out_dir else cfg.work_dir / "voice_cli"
    recorded = Path(args.voiceover) if args.voiceover else None
    if args.spec:
        spec_path = Path(args.spec)
        project = load_project(spec_path)
        if not script_text:
            script_text = project.script
        if not args.out_dir:
            out_dir = cfg.work_dir / project.project_id
        if recorded is None and project.voiceover_path:
            recorded = resolve_media_path(
                project.voiceover_path, cfg, base_dir=spec_path.parent
            )
    result = prepare_voiceover(
        config=cfg,
        output_dir=out_dir,
        script=script_text,
        recorded_path=recorded,
        voice_override=args.voice,
        rate_override=args.rate,
        normalize=not args.no_normalize,
        trim_silence=not args.no_trim,
    )
    print(json.dumps({**asdict(result), "audio_path": str(result.audio_path), "raw_path": str(result.raw_path)}, indent=2))
    return 0


def _cmd_captions(args: argparse.Namespace) -> int:
    cfg = load_config()
    out_dir = Path(args.out_dir) if args.out_dir else cfg.work_dir / "captions_cli"
    res = generate_captions(
        audio_path=Path(args.audio),
        config=cfg,
        output_dir=out_dir,
        stem=args.stem,
        force_refresh=args.force_refresh,
    )
    print(
        json.dumps(
            {
                "srt_path": str(res.srt_path),
                "ass_path": str(res.ass_path),
                "cache_path": str(res.cache_path),
                "cue_count": res.cue_count,
                "cache_hit": res.cache_hit,
            },
            indent=2,
        )
    )
    return 0


def _cmd_overlays(args: argparse.Namespace) -> int:
    cfg = load_config()
    spec_path = Path(args.spec)
    project = load_project(spec_path)
    out_dir = Path(args.out_dir) if args.out_dir else cfg.work_dir / project.project_id
    duration_s = args.duration or resolve_target_duration(project, voiceover_duration=None)
    res = render_overlays(
        project=project,
        config=cfg,
        output_dir=out_dir,
        duration_s=duration_s,
        quality=args.quality,
        run_lint=not args.no_lint,
    )
    print(
        json.dumps(
            {
                "composition_path": str(res.composition_path),
                "overlay_webm_path": str(res.overlay_webm_path),
                "duration_s": res.duration_s,
            },
            indent=2,
        )
    )
    return 0


def _cmd_compose(args: argparse.Namespace) -> int:
    cfg = load_config()
    spec_path = Path(args.spec)
    project = load_project(spec_path)
    work_dir = cfg.work_dir / project.project_id
    vo_path = Path(args.voiceover) if args.voiceover else None
    vo_dur = probe_audio_duration(vo_path, cfg.ffprobe_bin) if vo_path is not None else None
    duration_s = args.duration or resolve_target_duration(project, voiceover_duration=vo_dur)
    res = compose_short(
        project=project,
        config=cfg,
        work_dir=work_dir,
        duration_s=duration_s,
        output_mp4=Path(args.output) if args.output else None,
        voiceover_audio=vo_path,
        overlay_webm=Path(args.overlay) if args.overlay else None,
        ass_path=Path(args.ass) if args.ass else None,
        music_path=Path(args.music) if args.music else None,
        spec_dir=spec_path.parent,
    )
    print(
        json.dumps(
            {
                "output_mp4": str(res.output_mp4),
                "duration_s": res.duration_s,
                "width": res.width,
                "height": res.height,
                "fps": res.fps,
                "used_real_footage": res.used_real_footage,
            },
            indent=2,
        )
    )
    return 0


def _cmd_build(args: argparse.Namespace) -> int:
    cfg = load_config()
    artifacts = build_short(
        spec_path=Path(args.spec),
        config=cfg,
        voiceover_override=Path(args.voiceover) if args.voiceover else None,
        output_mp4=Path(args.output) if args.output else None,
        skip_overlays=args.skip_overlays,
        skip_captions=args.skip_captions,
        skip_voiceover=args.skip_voiceover,
        force_refresh_captions=args.force_refresh_captions,
        progress_callback=_progress,
    )
    for warning in artifacts.warnings:
        print(f"[warning] {warning}", file=sys.stderr)
    print(f"Done: {artifacts.output_mp4} ({artifacts.duration_s:.2f}s)")
    return 0


def _cmd_upload(args: argparse.Namespace) -> int:
    cfg = load_config()
    meta: Optional[YouTubeMeta] = None
    if args.spec:
        project = load_project(Path(args.spec))
        meta = project.youtube
    if meta is None:
        if not args.title:
            raise ValueError("Provide --spec with a youtube section or pass --title.")
        meta = YouTubeMeta(
            title=args.title,
            description=args.description or "",
            tags=[t.strip() for t in (args.tags or "").split(",") if t.strip()],
            category_id=args.category_id or cfg.youtube.default_category_id,
        )
    else:
        if args.title:
            meta.title = args.title
        if args.description is not None:
            meta.description = args.description
        if args.tags is not None:
            meta.tags = [t.strip() for t in args.tags.split(",") if t.strip()]
        if args.category_id:
            meta.category_id = args.category_id

    made_for_kids = True if args.made_for_kids else (False if args.not_made_for_kids else None)
    result = upload_short(
        video_path=Path(args.video),
        meta=meta,
        config=cfg,
        privacy_override=args.privacy,
        made_for_kids_override=made_for_kids,
        dry_run=args.dry_run,
    )
    print(json.dumps(result.to_dict(), indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="apex-cli",
        description="Apex Rigs personal YouTube Shorts automation pipeline.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_doc = sub.add_parser("doctor", help="Check installed tools, Python/Node deps, and OAuth hygiene.")
    p_doc.add_argument("--json", action="store_true", help="Output checks as JSON.")
    p_doc.set_defaults(func=_cmd_doctor)

    p_an = sub.add_parser("analyze", help="Analyze reference Shorts in style_reference/.")
    p_an.add_argument("--dir", help="Override reference clip directory.")
    p_an.add_argument("--threshold", type=float, default=12.0, help="FFmpeg scdet threshold.")
    p_an.add_argument("--update-style-md", action="store_true", help="Write metrics into style.md.")
    p_an.add_argument("--json", action="store_true", help="Output results as JSON.")
    p_an.set_defaults(func=_cmd_analyze)

    p_vo = sub.add_parser("voice", help="Generate Edge TTS voiceover or normalize a real recording.")
    p_vo.add_argument("--spec", help="Project manifest JSON (optional).")
    p_vo.add_argument("--script", help="Narration text for Edge TTS.")
    p_vo.add_argument("--voiceover", help="Path to real recorded audio (bypasses Edge TTS).")
    p_vo.add_argument("--voice", help="Override Edge TTS voice name.")
    p_vo.add_argument("--rate", help="Override Edge TTS speech rate (e.g. +8%%).")
    p_vo.add_argument("--out-dir", help="Output directory for generated audio.")
    p_vo.add_argument("--no-normalize", action="store_true", help="Skip FFmpeg loudness normalization.")
    p_vo.add_argument("--no-trim", action="store_true", help="Skip silence trimming.")
    p_vo.set_defaults(func=_cmd_voice)

    p_cap = sub.add_parser("captions", help="Generate cached Whisper captions (.srt + .ass).")
    p_cap.add_argument("--audio", required=True, help="Voiceover audio file.")
    p_cap.add_argument("--out-dir", help="Output directory for caption files.")
    p_cap.add_argument("--stem", default="captions", help="Base filename without extension.")
    p_cap.add_argument("--force-refresh", action="store_true", help="Ignore transcript cache.")
    p_cap.set_defaults(func=_cmd_captions)

    p_ov = sub.add_parser("overlays", help="Render transparent VP9 WebM overlays via HyperFrames.")
    p_ov.add_argument("--spec", required=True, help="Project manifest JSON.")
    p_ov.add_argument("--duration", type=float, help="Override overlay duration in seconds.")
    p_ov.add_argument("--out-dir", help="Output directory.")
    p_ov.add_argument("--quality", choices=("draft", "looks", "delivery"), help="Render quality.")
    p_ov.add_argument("--no-lint", action="store_true", help="Skip hyperframes lint before render.")
    p_ov.set_defaults(func=_cmd_overlays)

    p_co = sub.add_parser("compose", help="Composite clips, overlay WebM, captions, and audio into 9:16 MP4.")
    p_co.add_argument("--spec", required=True, help="Project manifest JSON.")
    p_co.add_argument("--duration", type=float, help="Final video duration in seconds.")
    p_co.add_argument("--voiceover", help="Voiceover audio path.")
    p_co.add_argument("--overlay", help="Transparent WebM overlay path.")
    p_co.add_argument("--ass", help="ASS caption file path.")
    p_co.add_argument("--music", help="Optional background music track.")
    p_co.add_argument("--output", help="Output MP4 path.")
    p_co.set_defaults(func=_cmd_compose)

    p_bu = sub.add_parser("build", help="Run full build: voice -> captions -> overlays -> compose.")
    p_bu.add_argument("--spec", required=True, help="Project manifest JSON.")
    p_bu.add_argument("--voiceover", help="Use real recorded voiceover instead of Edge TTS.")
    p_bu.add_argument("--output", help="Override output MP4 path.")
    p_bu.add_argument("--skip-overlays", action="store_true", help="Skip HyperFrames render.")
    p_bu.add_argument("--skip-captions", action="store_true", help="Skip Whisper captions.")
    p_bu.add_argument("--skip-voiceover", action="store_true", help="Skip voiceover step.")
    p_bu.add_argument("--force-refresh-captions", action="store_true", help="Ignore Whisper cache.")
    p_bu.set_defaults(func=_cmd_build)

    p_up = sub.add_parser(
        "upload",
        help="Upload a Short to your authorized YouTube channel (defaults to private).",
    )
    p_up.add_argument("--video", required=True, help="Path to rendered MP4.")
    p_up.add_argument("--spec", help="Project manifest JSON containing youtube metadata.")
    p_up.add_argument("--title", help="Override YouTube title (max 100 chars).")
    p_up.add_argument("--description", help="Override YouTube description.")
    p_up.add_argument("--tags", help="Comma-separated YouTube tags.")
    p_up.add_argument("--category-id", help="YouTube category ID (default: 28).")
    p_up.add_argument("--privacy", choices=VALID_PRIVACY_STATUSES, help="Override privacy status.")
    kids_group = p_up.add_mutually_exclusive_group()
    kids_group.add_argument("--made-for-kids", action="store_true", help="Mark video made for kids.")
    kids_group.add_argument("--not-made-for-kids", action="store_true", help="Mark not made for kids.")
    p_up.add_argument("--dry-run", action="store_true", help="Validate & print upload plan without uploading.")
    p_up.set_defaults(func=_cmd_upload)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except Exception as exc:  # pragma: no cover - clean CLI boundary
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
