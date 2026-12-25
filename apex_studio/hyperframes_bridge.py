"""Bridge between Python project manifests and the local HyperFrames CLI.

Stages a self-contained copy of ``hyperframes/compositions/shorts_overlay/``
inside ``work/<project_id>/hyperframes_overlay/`` with injected JSON data and
renders a transparent VP9 WebM overlay for FFmpeg compositing.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import shlex
import shutil
import subprocess
from typing import Optional

from .config import PipelineConfig
from .models import ShortProject


@dataclass
class OverlayRenderResult:
    """Outputs produced by the HyperFrames overlay render step."""

    composition_path: Path
    overlay_webm_path: Path
    duration_s: float


def _template_path(config: PipelineConfig) -> Path:
    return config.hyperframes_dir / "compositions" / "shorts_overlay" / "index.html"


def _vendor_gsap_path(config: PipelineConfig) -> Path:
    return config.hyperframes_dir / "node_modules" / "gsap" / "dist" / "gsap.min.js"


def _escape_script_json(payload: dict[str, object]) -> str:
    """Serialize JSON safely for embedding inside an inline HTML ``<script>`` tag."""
    return json.dumps(payload, indent=2).replace("</", "<\\/")


def build_overlay_payload(
    project: ShortProject,
    duration_s: float,
    fps: int,
) -> dict[str, object]:
    """Convert ``ShortProject.overlays`` into the JS config consumed by HyperFrames."""
    overlays = []
    for cue in project.overlays:
        overlays.append(
            {
                "kind": cue.kind,
                "start": round(cue.start, 3),
                "duration": round(cue.duration, 3),
                "title": cue.title,
                "subtitle": cue.subtitle,
                "badge": cue.badge,
                "value": cue.value,
                "accent": cue.accent,
                "bars": [
                    {
                        "label": b.label,
                        "value": b.value,
                        "max_value": b.max_value,
                        "unit": b.unit,
                        "accent": b.accent,
                    }
                    for b in cue.bars
                ],
            }
        )
    return {
        "project_title": project.title,
        "duration": round(max(0.5, duration_s), 3),
        "fps": int(fps),
        "overlays": overlays,
    }


def stage_overlay_composition(
    project: ShortProject,
    config: PipelineConfig,
    staging_dir: Path,
    duration_s: float,
    fps: Optional[int] = None,
    require_vendor_gsap: bool = True,
) -> Path:
    """Create a self-contained HyperFrames HTML composition with injected overlay data."""
    template_file = _template_path(config)
    if not template_file.is_file():
        raise FileNotFoundError(f"HyperFrames overlay template not found: {template_file}")

    target_fps = fps or project.fps or config.fps
    staging_dir.mkdir(parents=True, exist_ok=True)
    vendor_dir = staging_dir / "vendor"
    vendor_dir.mkdir(parents=True, exist_ok=True)

    gsap_src = _vendor_gsap_path(config)
    gsap_dst = vendor_dir / "gsap.min.js"
    if gsap_src.is_file():
        shutil.copy2(gsap_src, gsap_dst)
    elif require_vendor_gsap:
        raise RuntimeError(
            "Local gsap.min.js not found. Run `cd hyperframes && npm install` "
            "so HyperFrames renders offline without CDN scripts."
        )

    payload = build_overlay_payload(project=project, duration_s=duration_s, fps=target_fps)
    data_js = f"window.__APEX_OVERLAY_DATA__ = {_escape_script_json(payload)};\n"
    (staging_dir / "overlay_data.js").write_text(data_js, encoding="utf-8")

    html = template_file.read_text(encoding="utf-8")
    # Rewire template relative paths to self-contained staged files.
    html = html.replace(
        'src="../../node_modules/gsap/dist/gsap.min.js"',
        'src="vendor/gsap.min.js"',
    )
    html = html.replace(
        "window.__APEX_OVERLAY_DATA__ = window.__APEX_OVERLAY_DATA__ || null;",
        "</script>\n    <script src=\"overlay_data.js\"></script>\n    <script>",
    )

    out_html = staging_dir / "index.html"
    out_html.write_text(html, encoding="utf-8")
    return out_html


def build_hyperframes_render_command(
    config: PipelineConfig,
    composition_html: Path,
    output_webm: Path,
    fps: int,
    quality: Optional[str] = None,
    workers: Optional[int] = None,
) -> list[str]:
    """Build the local HyperFrames CLI command for transparent WebM rendering."""
    base_cmd = shlex.split(config.hyperframes_cmd)
    if not base_cmd:
        raise ValueError("APEX_HYPERFRAMES_CMD cannot be empty.")
    return [
        *base_cmd,
        "render",
        "--composition",
        str(composition_html),
        "--format",
        "webm",
        "--fps",
        str(fps),
        "--quality",
        quality or config.hyperframes_quality,
        "--workers",
        str(max(1, workers if workers is not None else config.hyperframes_workers)),
        "--output",
        str(output_webm),
    ]


def render_overlays(
    project: ShortProject,
    config: PipelineConfig,
    output_dir: Path,
    duration_s: float,
    fps: Optional[int] = None,
    quality: Optional[str] = None,
    run_lint: bool = True,
) -> OverlayRenderResult:
    """Stage and render the project's animated overlays to a transparent VP9 WebM."""
    target_fps = fps or project.fps or config.fps
    staging_dir = output_dir / "hyperframes_overlay"
    composition_html = stage_overlay_composition(
        project=project,
        config=config,
        staging_dir=staging_dir,
        duration_s=duration_s,
        fps=target_fps,
        require_vendor_gsap=True,
    )

    base_cmd = shlex.split(config.hyperframes_cmd)
    if shutil.which(base_cmd[0]) is None:
        raise RuntimeError(
            f"HyperFrames CLI executable {base_cmd[0]!r} not found. "
            "Install Node.js 22.19+ and run `cd hyperframes && npm install`, "
            "or pass --skip-overlays for an FFmpeg-only draft."
        )

    if run_lint:
        lint_cmd = [*base_cmd, "lint", "--composition", str(composition_html)]
        subprocess.run(lint_cmd, cwd=str(staging_dir), check=True)

    output_webm = output_dir / "overlays.webm"
    render_cmd = build_hyperframes_render_command(
        config=config,
        composition_html=composition_html,
        output_webm=output_webm,
        fps=target_fps,
        quality=quality,
        workers=config.hyperframes_workers,
    )
    subprocess.run(render_cmd, cwd=str(staging_dir), check=True)

    return OverlayRenderResult(
        composition_path=composition_html,
        overlay_webm_path=output_webm,
        duration_s=duration_s,
    )
