# Credential Templates (Safe Placeholders)

These files contain **placeholder values only** so you can see the exact format required to configure your own YouTube Data API v3 uploader (`youtube.upload` scope).

**Never put real credentials inside the repository.**

## Setup Steps

1. Copy `.env.example` in the repo root to `.env` and fill in your local settings:
   ```bash
   cp .env.example .env
   ```
2. Create an external folder outside the repository:
   ```bash
   mkdir -p ~/.config/apex-rigs
   ```
3. Download your OAuth 2.0 **Desktop App** JSON from Google Cloud Console (or fill in `client_secret.example.json` as a reference) and save it to:
   ```text
   ~/.config/apex-rigs/client_secret.json
   ```
4. Point `.env` to your external paths:
   ```dotenv
   YOUTUBE_CLIENT_SECRET_PATH=/home/<you>/.config/apex-rigs/client_secret.json
   YOUTUBE_TOKEN_PATH=/home/<you>/.config/apex-rigs/token.json
   YOUTUBE_DEFAULT_PRIVACY=private
   ```
   - `token.json` is generated automatically the first time you run a live upload (see `token.example.json` for its schema).
   - For headless/CI runners, leave the file paths blank and inject `YOUTUBE_TOKEN_JSON` (or `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`, `YOUTUBE_REFRESH_TOKEN`) via environment variables instead.
5. Verify your setup safely (prints no secrets):
   ```bash
   python3 cli.py doctor
   ```

> **Note:** `apex_studio/youtube_uploader.py` blocks credential/token paths located inside this repository to prevent accidental secret leaks, in compliance with `PRIVACY.md` and `TERMS.md`.
