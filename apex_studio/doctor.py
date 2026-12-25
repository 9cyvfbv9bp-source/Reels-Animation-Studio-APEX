"""Environment health check for humans and coding agents (secret-safe)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import importlib.util
from pathlib import Path
import re
import shutil
import subprocess
from typing import Optional

from .config import PipelineConfig
from .hyperframes_bridge import resolve_hyperframes_command
from .youtube_uploader import describe_credential_source


MIN_NODE_VERSION = (22, 19, 0)
_SEMVER_RE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")


@dataclass
class CheckItem:
    """Single dependency or configuration status entry."""

    name: str
    ok: bool
    required: bool
    detail: str
    install_hint: str = ""


def _binary_version(binary: str, args: tuple[str, ...]) -> Optional[str]:
    path = shutil.which(binary)
    if path is None:
        return None
    try:
        proc = subprocess.run([path, *args], capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return path
    first = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip().splitlines()
    return first[0][:80] if first else path


def _parse_semver(text: str) -> Optional[tuple[int, int, int]]:
    match = _SEMVER_RE.search(text or "")
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def _probe_ffmpeg_capabilities(ffmpeg_bin: str) -> tuple[bool, list[str]]:
    """Verify FFmpeg includes required encoders and filters for Shorts compositing."""
    missing: list[str] = []
    path = shutil.which(ffmpeg_bin)
    if path is None:
        return False, ["ffmpeg missing"]
    try:
        enc_proc = subprocess.run(
            [path, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        flt_proc = subprocess.run(
            [path, "-hide_banner", "-filters"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False, ["capability check timed out"]

    encoders = (enc_proc.stdout or "") + "\n" + (enc_proc.stderr or "")
    filters = (flt_proc.stdout or "") + "\n" + (flt_proc.stderr or "")
    for enc in ("libx264", "libvpx-vp9", "aac"):
        if not re.search(rf"\b{re.escape(enc)}\b", encoders):
            missing.append(f"encoder:{enc}")
    for flt in ("ass", "loudnorm", "scdet", "zoompan"):
        if not re.search(rf"\b{re.escape(flt)}\b", filters):
            missing.append(f"filter:{flt}")
    return len(missing) == 0, missing


def _has_module(module_name: str) -> bool:
    return importlib.util.find_spec(module_name) is not None


def run_doctor(config: PipelineConfig) -> list[CheckItem]:
    """Inspect binaries, Python packages, HyperFrames local deps, and safe OAuth config."""
    checks: list[CheckItem] = []

    ffmpeg_ver = _binary_version(config.ffmpeg_bin, ("-version",))
    checks.append(
        CheckItem(
            name="ffmpeg",
            ok=ffmpeg_ver is not None,
            required=True,
            detail=ffmpeg_ver or "not found on PATH",
            install_hint="Ubuntu: sudo apt-get install -y ffmpeg | macOS: brew install ffmpeg | Windows: winget install Gyan.FFmpeg",
        )
    )

    if ffmpeg_ver is not None:
        caps_ok, missing_caps = _probe_ffmpeg_capabilities(config.ffmpeg_bin)
        checks.append(
            CheckItem(
                name="ffmpeg-capabilities",
                ok=caps_ok,
                required=True,
                detail="libx264, libvpx-vp9, aac, ass, loudnorm, scdet, zoompan"
                if caps_ok
                else f"missing: {', '.join(missing_caps)}",
                install_hint="Install a full FFmpeg build compiled with libx264, libvpx-vp9, and libass.",
            )
        )

    ffprobe_ver = _binary_version(config.ffprobe_bin, ("-version",))
    checks.append(
        CheckItem(
            name="ffprobe",
            ok=ffprobe_ver is not None,
            required=True,
            detail=ffprobe_ver or "not found on PATH",
            install_hint="Installed alongside ffmpeg.",
        )
    )

    node_ver = _binary_version("node", ("--version",))
    parsed_node = _parse_semver(node_ver or "")
    node_ok = parsed_node is not None and parsed_node >= MIN_NODE_VERSION
    checks.append(
        CheckItem(
            name="node",
            ok=node_ok,
            required=True,
            detail=(
                f"{node_ver} (requires >= {'.'.join(map(str, MIN_NODE_VERSION))})"
                if node_ver and not node_ok
                else (node_ver or "not found on PATH")
            ),
            install_hint="Install Node.js 22.19+ (required by hyperframes CLI).",
        )
    )

    hf_local_bin = (config.hyperframes_dir / "node_modules" / ".bin" / "hyperframes").resolve()
    try:
        resolved_hf_cmd = resolve_hyperframes_command(config)
        hf_head = resolved_hf_cmd[0]
    except ValueError:
        resolved_hf_cmd = []
        hf_head = ""

    is_npx_fallback = bool(hf_head) and (hf_head == "npx" or hf_head.endswith("/npx"))
    if hf_local_bin.is_file():
        hf_ok = True
        hf_detail = f"local bin present ({hf_local_bin.name})"
    elif hf_head and not is_npx_fallback and (
        shutil.which(hf_head) is not None
        or (("/" in hf_head or "\\" in hf_head) and Path(hf_head).is_file())
    ):
        hf_ok = True
        hf_detail = f"command executable: {hf_head}"
    elif is_npx_fallback and shutil.which(hf_head) is not None:
        hf_ok = False
        hf_detail = "npx found, but local hyperframes package is not installed"
    else:
        hf_ok = False
        hf_detail = "missing"

    checks.append(
        CheckItem(
            name="hyperframes-cli",
            ok=hf_ok,
            required=False,
            detail=hf_detail,
            install_hint="cd hyperframes && npm install",
        )
    )

    gsap_local = config.hyperframes_dir / "node_modules" / "gsap" / "dist" / "gsap.min.js"
    checks.append(
        CheckItem(
            name="hyperframes-gsap",
            ok=gsap_local.is_file(),
            required=False,
            detail="vendored locally" if gsap_local.is_file() else "not installed",
            install_hint="cd hyperframes && npm install",
        )
    )

    py_packages = (
        ("python-dotenv", "dotenv", False),
        ("edge-tts", "edge_tts", False),
        ("faster-whisper", "faster_whisper", False),
        ("openai-whisper (optional fallback)", "whisper", False),
        ("google-api-python-client", "googleapiclient", False),
        ("google-auth-oauthlib", "google_auth_oauthlib", False),
    )
    for pkg_label, mod_name, req in py_packages:
        ok = _has_module(mod_name)
        checks.append(
            CheckItem(
                name=pkg_label,
                ok=ok,
                required=req,
                detail="installed" if ok else "not installed",
                install_hint="pip install -r requirements.txt",
            )
        )

    env_exists = (config.repo_root / ".env").is_file()
    checks.append(
        CheckItem(
            name=".env",
            ok=env_exists,
            required=False,
            detail="present (gitignored)" if env_exists else "not created (using defaults)",
            install_hint="cp .env.example .env",
        )
    )

    try:
        cred_source = describe_credential_source(config.youtube, config.repo_root)
        cred_ok = cred_source != "unconfigured"
        checks.append(
            CheckItem(
                name="youtube-oauth",
                ok=cred_ok,
                required=False,
                detail=f"{cred_source} | default privacy={config.youtube.default_privacy}",
                install_hint=(
                    "Set YOUTUBE_CLIENT_SECRET_PATH & YOUTUBE_TOKEN_PATH outside this repo "
                    "in .env (see README.md)."
                ),
            )
        )
    except ValueError as exc:
        checks.append(
            CheckItem(
                name="youtube-oauth",
                ok=False,
                required=False,
                detail=f"UNSAFE CONFIG: {exc}",
                install_hint="Move OAuth JSON files outside this repository (e.g. ~/.config/apex-rigs/).",
            )
        )

    return checks


def format_doctor_report(checks: list[CheckItem]) -> str:
    """Format health checks cleanly for terminal output."""
    lines = ["Apex Rigs Environment Check (secret-safe):"]
    for item in checks:
        tag = "OK  " if item.ok else ("MISS" if item.required else "WARN")
        lines.append(f"  [{tag}] {item.name}: {item.detail}")
        if not item.ok and item.install_hint:
            lines.append(f"         -> {item.install_hint}")
    return "\n".join(lines)


def checks_to_dicts(checks: list[CheckItem]) -> list[dict[str, object]]:
    return [asdict(item) for item in checks]
