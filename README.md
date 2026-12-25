# Reels-Animation-Studio-APEX

Personal vertical YouTube Shorts automation pipeline for the **Apex Rigs** channel (PC hardware bundles, upgrade tips, and quick comparisons).

> **Compliance & Scope:** Governed by [TERMS.md](TERMS.md) and [PRIVACY.md](PRIVACY.md). This is a personal-use tool solely for authorized channels owned by the operator. Uploads request **only** `https://www.googleapis.com/auth/youtube.upload`, default to `private`, send zero telemetry, and are subject to [YouTube's Terms of Service](https://www.youtube.com/t/terms). Access can be revoked anytime via [Google Account Permissions](https://myaccount.google.com/permissions).
>
> **Working with an AI coding agent?** Read [AGENTS.md](AGENTS.md) first for full install steps, compliance guardrails, and architecture details.

---

## Hybrid Visual Rule

Mix **real hardware photos and phone clips** placed in `raw_videos/` (desk shots, GPU/case B-roll, installs, screen captures) with **HyperFrames** animated overlays instead of shipping 100% synthetic gradient slides. Real footage builds viewer trust and keeps pacing authentic.

---

## Quick Setup

### 1. System Prerequisites
- **Python 3.10+**
- **Node.js 22.19+** and `npm`
- **FFmpeg & FFprobe** (with `libx264`, `aac`, `libvpx-vp9`, and `libass` caption support)
  - Ubuntu / Debian: `sudo apt-get update && sudo apt-get install -y ffmpeg`
  - macOS: `brew install ffmpeg`
  - Windows: `winget install Gyan.FFmpeg`

### 2. Install Python & HyperFrames Dependencies
```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt

cd hyperframes && npm install && cd ..
```

### 3. Configure `.env` & External OAuth Credentials
```bash
cp .env.example .env
```
Store your Google OAuth `client_secret.json` and generated `token.json` **outside** this repository (e.g., `~/.config/apex-rigs/`), and reference them via `YOUTUBE_CLIENT_SECRET_PATH` and `YOUTUBE_TOKEN_PATH` in `.env` — or inject credentials via `YOUTUBE_TOKEN_JSON` / `YOUTUBE_CLIENT_ID`+`YOUTUBE_CLIENT_SECRET`+`YOUTUBE_REFRESH_TOKEN`. The uploader refuses credential paths inside the repo.

### 4. Verify Environment
```bash
python3 cli.py doctor
```

---

## CLI Usage

| Task | Command |
| --- | --- |
| Check environment (secret-safe) | `python3 cli.py doctor` |
| Analyze clips in `style_reference/` | `python3 cli.py analyze --update-style-md` |
| Build full Short (Edge TTS + Whisper + HyperFrames + FFmpeg) | `python3 cli.py build --spec work/my_short.json` |
| Build using a real recorded voiceover | `python3 cli.py build --spec work/my_short.json --voiceover raw_videos/vo.wav` |
| Fast FFmpeg-only draft (skip HyperFrames) | `python3 cli.py build --spec work/my_short.json --skip-overlays` |
| Generate captions only (cached Whisper `tiny`/`int8`) | `python3 cli.py captions --audio work/my_short/voiceover_norm.wav` |
| Render HyperFrames overlay WebM only | `python3 cli.py overlays --spec work/my_short.json` |
| Validate YouTube upload plan (no upload) | `python3 cli.py upload --video export/my_short.mp4 --spec work/my_short.json --dry-run` |
| Upload to YouTube (defaults to `private`) | `python3 cli.py upload --video export/my_short.mp4 --spec work/my_short.json` |

Copy [examples/sample_bundle.json](examples/sample_bundle.json) to `work/my_short.json` (gitignored) to get started. See [style.md](style.md) for pacing, 9:16 safe zones (`1080×1920`), caption styling, and `-14 LUFS` audio targets.

---

## Low-RAM Notes
- Default Whisper settings use `faster-whisper`, model `tiny`, and `int8` CPU compute with SHA-256 transcript caching in `work/transcript_cache/` so re-renders never re-run transcription.
- HyperFrames defaults to `APEX_HYPERFRAMES_WORKERS=1` to keep headless Chromium memory low.

## Tests & Repo Hygiene
```bash
python3 -m unittest discover -s tests -v
```
`.gitignore` excludes `raw_videos/`, `export/`, `work/`, temp frames, `.mp3`/`.wav`/`.srt`/`.ass`, cached transcripts, `style_reference/` video files, `.env`, `client_secret*.json`, and `token*.json`.
