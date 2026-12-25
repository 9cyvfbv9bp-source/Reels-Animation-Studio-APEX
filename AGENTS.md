# AGENTS.md — Agent Operating & Setup Guide

Welcome. Read this file first before modifying, installing, building, or running anything in `Reels-Animation-Studio-APEX`.

This repository is the **personal YouTube Shorts automation pipeline** for the **Apex Rigs** channel (PC hardware bundles, upgrade tips, and quick comparisons). It is governed by [TERMS.md](TERMS.md) and [PRIVACY.md](PRIVACY.md).

---

## 1. Non-Negotiable Compliance & Safety Rules

Follow [PRIVACY.md](PRIVACY.md) and [TERMS.md](TERMS.md) at all times:

1. **Personal-Use Scope Only:** This tool is strictly for uploading and managing videos on authorized YouTube channels owned by the operator. Do **not** convert it into a multi-tenant public upload service, credential broker, or scraping tool.
2. **Minimal OAuth Scope:** Only request `https://www.googleapis.com/auth/youtube.upload`. Do **not** add broader scopes (e.g., `youtube.force-ssl`, Gmail, Drive) unless the operator explicitly requests them and updates `PRIVACY.md`.
3. **Zero Telemetry / External Data Sharing:** Do **not** send user data, scripts, videos, transcripts, or OAuth tokens to any external analytics, logging, or third-party server. The only outbound API calls permitted by this repo are:
   - YouTube Data API v3 (`youtube.upload`) for explicit uploads
   - Edge TTS synthesis (only when `--voiceover` is not provided and `TTS_PROVIDER=edge-tts`)
   - One-time model/package downloads when the operator installs dependencies (`faster-whisper`, `pip`, `npm`)
4. **Never Hardcode or Commit Secrets:**
   - Never commit `.env`, `client_secret*.json`, `token*.json`, `credentials*.json`, or service accounts.
   - Store OAuth JSON files **outside** the repository and pass paths via `YOUTUBE_CLIENT_SECRET_PATH` / `YOUTUBE_TOKEN_PATH`, or inject env vars at runtime (`YOUTUBE_CLIENT_SECRET_JSON`, `YOUTUBE_TOKEN_JSON`, or `YOUTUBE_CLIENT_ID`/`YOUTUBE_CLIENT_SECRET`/`YOUTUBE_REFRESH_TOKEN`).
   - Never print tokens, secrets, or credential file contents to stdout, logs, commit messages, or PR descriptions.
5. **YouTube Terms of Service (`https://www.youtube.com/t/terms`):**
   - Uploads must default to `private` (`YOUTUBE_DEFAULT_PRIVACY=private`).
   - Require explicit operator intent (`--upload` + `--privacy public` if publishing publicly). Never bypass YouTube quota limits, bot checks, or API policies.
6. **Public-Repo Hygiene & Real Hardware Footage:**
   - Never commit `raw_videos/`, `export/`, temp frames, `.mp3`/`.wav`/`.srt`/`.ass`, cached transcripts, or reference clips inside `style_reference/`.
   - Prefer **hybrid visuals**: blend real hardware photos/clips from `raw_videos/` with HyperFrames animated overlays rather than shipping 100% synthetic gradient slides.

---

## 2. What to Install (System, Python, Node)

Run `python3 cli.py doctor` first to see exactly what is missing on the current machine.

### A. System Dependencies
- **Python 3.10+** (tested on Python 3.12)
- **Node.js 22.19+** and `npm` (required by `@hyperframes/cli`)
- **FFmpeg & FFprobe** (with `libx264`, `aac`, `libvpx-vp9`, and `libass` / `ass` filter support for caption burning)
  - Ubuntu / Debian: `sudo apt-get update && sudo apt-get install -y ffmpeg`
  - macOS (Homebrew): `brew install ffmpeg`
  - Windows: `winget install Gyan.FFmpeg`

### B. Python Dependencies
```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
```
Core packages installed via `requirements.txt`:
- `python-dotenv` — loads `.env` config safely
- `edge-tts` — optional free TTS voiceover (skipped when using `--voiceover` real recordings)
- `faster-whisper` — low-RAM local Whisper captioning (`tiny`/`base` `int8` CPU default)
- `google-api-python-client`, `google-auth`, `google-auth-oauthlib`, `google-auth-httplib2` — YouTube Data API v3 upload

> **Optional fallback:** If `faster-whisper` cannot install on a given platform, install `openai-whisper` and set `WHISPER_BACKEND=openai-whisper` in `.env`.
> **Low-RAM tip:** Keep `WHISPER_MODEL=tiny` (or `base`), `WHISPER_COMPUTE_TYPE=int8`, and `APEX_HYPERFRAMES_WORKERS=1`.

### C. Node.js / HyperFrames Dependencies
```bash
cd hyperframes
npm install
cd ..
```
This installs `@hyperframes/cli` and local `gsap` so renders do **not** depend on external CDNs.
On Linux headless servers, Chromium dependencies may also be required by Playwright/Puppeteer (HyperFrames prints exact missing system libs if any; run `npx --prefix hyperframes playwright install-deps chromium` only if needed).

---

## 3. Environment Setup

```bash
cp .env.example .env
```
Then edit `.env` locally (it is gitignored):
- Set `YOUTUBE_CLIENT_SECRET_PATH` and `YOUTUBE_TOKEN_PATH` to paths **outside** this repository (e.g., `~/.config/apex-rigs/client_secret.json` and `~/.config/apex-rigs/token.json`).
- Keep `YOUTUBE_DEFAULT_PRIVACY=private` until you manually verify a rendered Short.
- Optionally adjust `EDGE_TTS_VOICE`, `WHISPER_MODEL`, `APEX_HYPERFRAMES_CMD` (set to `hyperframes/node_modules/.bin/hyperframes` after `npm install` to avoid `npx` overhead).

---

## 4. Standard Workflow (What to Do in General)

1. **Check environment:**
   ```bash
   python3 cli.py doctor
   ```
2. **Analyze reference clips (optional, when clips exist in `style_reference/`):**
   ```bash
   python3 cli.py analyze --update-style-md
   ```
   Follow [style.md](style.md) for pacing, 9:16 safe zones (`1080×1920`), caption styling, transitions, and `-14 LUFS` audio targets.
3. **Prepare a project manifest (JSON):**
   Copy [examples/sample_bundle.json](examples/sample_bundle.json) into `work/my_short.json` (gitignored).
   - Reference real phone clips/photos placed in `raw_videos/` (gitignored).
   - Define `script` (for Edge TTS) OR supply `--voiceover /path/to/real_vo.wav`.
   - Define HyperFrames `overlays` (hook banner, spec pills, FPS bars, bundle total, CTA chip).
   - Set YouTube metadata (`title`, `description`, `tags`, `category_id`).
4. **Render the Short:**
   - Full build (Edge TTS → Whisper captions with cache → HyperFrames WebM alpha overlay → FFmpeg 9:16 MP4):
     ```bash
     python3 cli.py build --spec work/my_short.json
     ```
   - With a real recorded voiceover (bypasses Edge TTS):
     ```bash
     python3 cli.py build --spec work/my_short.json --voiceover raw_videos/my_vo.wav
     ```
   - Fast draft / FFmpeg-only (skip HyperFrames if testing pacing/captions quickly):
     ```bash
     python3 cli.py build --spec work/my_short.json --skip-overlays
     ```
5. **Inspect output locally:**
   Verify the exported MP4 in `export/` (framing inside safe zones, audio loudness, caption accuracy for PC hardware terms like `RTX`, `DDR5`, `NVMe`, `AM5`, `FPS`).
6. **Upload to YouTube (explicit, defaults to `private`):**
   - Always test first with `--dry-run`:
     ```bash
     python3 cli.py upload --video export/sample_bundle.mp4 --spec work/my_short.json --dry-run
     ```
   - Real upload (still `private` unless `--privacy` is explicitly passed):
     ```bash
     python3 cli.py upload --video export/sample_bundle.mp4 --spec work/my_short.json
     ```
7. **Before finishing any code change:**
   ```bash
   python3 -m unittest discover -s tests -v
   git status
   ```
   Confirm no media outputs, `.env`, or credential JSON files are staged.

---

## 5. Architecture Map (For Future Edits & GUI Wrapping)

All core logic lives in `apex_studio/` as importable Python functions returning structured dataclasses/dicts, so a future desktop or web GUI can call them directly without subprocess hacks:

| File | Responsibility |
| --- | --- |
| `cli.py` | Thin `argparse` CLI (`doctor`, `analyze`, `voice`, `captions`, `overlays`, `compose`, `build`, `upload`) |
| `apex_studio/config.py` | Loads `.env` & env vars into typed dataclasses (`PipelineConfig`, `YouTubeConfig`) |
| `apex_studio/models.py` | Project manifest dataclasses (`ShortProject`, `MediaClip`, `OverlayCue`, `YouTubeMeta`) |
| `apex_studio/analyzer.py` | Measures `style_reference/` clips via `ffprobe` + FFmpeg scene/loudness filters |
| `apex_studio/voiceover.py` | Edge TTS synthesis or recorded voiceover validation, silence trimming, normalization |
| `apex_studio/captions.py` | Low-RAM Whisper transcription + SHA-256 cache + PC glossary fixes + `.srt`/`.ass` export |
| `apex_studio/hyperframes_bridge.py` | Injects variables into `hyperframes/compositions/shorts_overlay/index.html` and renders WebM alpha |
| `apex_studio/composer.py` | FFmpeg 9:16 framing, Ken Burns stills, WebM overlay compositing, `.ass` burn, audio mix (`-14 LUFS`) |
| `apex_studio/pipeline.py` | Orchestrator with optional `progress_callback(stage, message)` hook for GUI progress bars |
| `apex_studio/youtube_uploader.py` | `youtube.upload` scope resumable uploader with repo-path secret guard, ToS notice, `--dry-run` |
| `apex_studio/doctor.py` | Dependency & config health check (safe: never prints secrets) |
| `hyperframes/` | Node `@hyperframes/cli` workspace and seekable GSAP 1080×1920 overlay composition |
| `tests/test_core.py` | Offline unit tests (no GPU, network, FFmpeg binary, or OAuth secrets required) |

### Extending Overlay Components or Style Rules
- Update visual/pacing/caption specs in [style.md](style.md) first.
- Keep HyperFrames animations **seekable** (`window.__timelines[...]`), use `data-track-index` instead of negative CSS `z-index`, and load `gsap` from `hyperframes/node_modules/gsap` (vendored locally, never a CDN `<script>`).
- Keep hardware glossary terms updated in `apex_studio/captions.py` (`HARDWARE_GLOSSARY`) to match `style.md`.
- Maintain docstrings and keep existing comments intact; run `python3 -m unittest discover -s tests -v` after changes.
