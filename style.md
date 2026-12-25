# Apex Rigs Shorts Style Guide (`style.md`)

> **Reference Clip Status (2026-12-25):** No `style_reference/` directory or reference clips were present during initial repository setup. This document defines the **v1 Baseline Style Spec** tailored for **Apex Rigs** YouTube Shorts (PC hardware bundles, upgrade tips, and quick build/value breakdowns). Once reference clips are placed in `style_reference/`, run the analyzer command (`python3 cli.py analyze --update-style-md`) to measure real cut cadence, framing, and loudness, then refine the baseline metrics in the **Measured Reference Analysis Log** at the bottom.

---

## 1. Channel Identity & Visual Authenticity

- **Channel:** Apex Rigs
- **Core Formats:**
  - **Bundle Breakdowns** (e.g., CPU + motherboard + RAM value combos, budget build totals)
  - **Upgrade Tips** (e.g., "Stop upgrading X before checking Y", bottleneck fixes, airflow/BIOS wins)
  - **Quick Benchmarks / Comparisons** (e.g., GPU A vs GPU B cost-per-FPS)
- **Authenticity Rule (Hybrid Footage):** Always aim to mix real hardware photos or phone clips from `raw_videos/` (desk shots, GPU/case B-roll, peel/install clips, BIOS/task-manager captures) with HyperFrames animated overlays. Do **not** ship 100% synthetic text-on-gradient slides unless explicitly prototyping.

---

## 2. Pacing & Beat Structure

- **Target Duration:** `25–42s` sweet spot (`60s` hard ceiling for classic Shorts pacing; shorter wins retention on upgrade tips).
- **Cut Cadence:** Visual change every **`1.8–3.2s`** (hard cut, B-roll swap, zoom punch, or new HyperFrames spec card). Never hold a completely static shot for more than `3.0s`.
- **Frame-0 Rule:** Frame 0 must already show the hardware hook + readable headline (no blank fade-ins from black).

| Beat | Window | Goal | Visual / Motion Cue |
| --- | --- | --- | --- |
| **Hook** | `0.0–2.5s` | State the bold claim, price, or mistake to stop scrolling | Tight real hardware shot + punchy Hook Banner overlay |
| **Context / Problem** | `2.5–7.0s` | Why the viewer cares (FPS loss, wasted budget, bottleneck) | Quick cut + red/amber highlight callout |
| **Proof / Parts / Steps** | `7.0–28.0s` | 2–4 rapid beats showing parts, prices, or upgrade steps | Alternate phone B-roll with spec pills, bar chart, or step badge |
| **Verdict / Payoff** | `28.0–36.0s` | Clear winner, total bundle price, or exact fix | Verdict card + FPS/value comparison bar |
| **Loop / CTA** | `36.0–40.0s` | Crisp CTA or seamless sentence loop back to frame 0 | Small corner CTA pill ("Drop your specs below") — end on active frame |

---

## 3. Framing & Safe Zones (9:16 — `1080 × 1920`)

YouTube Shorts overlays UI chrome along the top, bottom, and right edge. Keep all critical text, prices, and logos inside the safe zone.

- **Canvas:** `1080 × 1920`, square pixels (`SAR 1:1`), `30 fps` default (`60 fps` optional for gameplay captures).
- **Avoid Zones:**
  - **Top chrome:** `y: 0–180px` (keep primary titles below `180px`)
  - **Bottom chrome (title, handle, audio bar, progress):** `y: 1460–1920px` (keep captions/CTAs above `1460px`)
  - **Right action rail (like/comment/share/remix):** `x: 920–1080px` across `y: 900–1600px`
  - **Left edge margin:** `x: 0–60px`
- **Primary Zones:**
  - **Visual Hero / Hardware / Spec Cards:** `x: 60–920px`, `y: 220–1160px`
  - **Caption Band:** `x: 80–900px`, `y: 1180–1420px` (centered slightly left of raw 540px midpoint if a word runs wide near the right rail; otherwise horizontal center `x=500–540` bounded to `<= 820px` wide)
- **Mixed Footage Framing:**
  - **9:16 phone clips:** Full-bleed `scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920` (bias crop toward subject when needed).
  - **16:9 bench/screen clips:** Place crisp 16:9 foreground card (`1020px` wide, rounded feel via overlay frame) centered around `y=450–1050` over a darkened, blurred duplicate of the same clip (`gblur=sigma=24`, brightness `-0.18`).
  - **Still hardware photos:** Subtle Ken Burns push (`1.00 → 1.07` over clip duration) so frames never feel frozen.

---

## 4. Visual System & HyperFrames Overlays

HyperFrames renders deterministic HTML/CSS/GSAP motion graphics at `1080 × 1920` (`data-width="1080"`, `data-height="1920"`, `30 fps`) to transparent WebM (`VP9` + alpha) for FFmpeg compositing over real footage, or standalone MP4 for pure graphic beats.

### Palette
| Token | Hex | Usage |
| --- | --- | --- |
| Background Base | `#0B0E14` | Full-card graphics, blurred-backdrop tint |
| Card Surface | `#131926` (90% opacity) | Spec cards, price pills, verdict plates |
| Surface Border | `rgba(148,163,184,0.22)` | Hairline borders (`1.5px`) |
| Primary Accent | `#00D4FF` | Apex cyan — active caption word, highlights, step tags |
| Price / Alert Accent | `#FF6A00` | Bundle prices, "STOP" hooks, warning callouts |
| Positive / Win | `#22C55E` | FPS gains, recommended pick, savings |
| Bottleneck / Warning | `#EF4444` | Bad pairings, thermals, dead-end upgrades |
| Text Primary | `#F8FAFC` | Headlines, values, captions |
| Text Muted | `#94A3B8` | Sublabels, units, footnotes |

### Typography
- **Display / Headlines:** `Inter` ExtraBold (`800`), tight tracking (`-0.02em`), uppercase only on short badges/hooks (`<= 4` words). Use `Space Grotesk` only when bundled locally with `@font-face` (otherwise `hyperframes lint` flags it).
- **Specs / Prices / FPS:** `JetBrains Mono` Bold (`700`) with `tabular-nums` so counters never jitter horizontally.
- **System Fallback:** `DejaVu Sans Bold` / `Liberation Sans Bold` for headless Linux FFmpeg caption burns if custom fonts are unavailable.

### Core Overlay Components
1. **Hook Banner:** Top-third pill + bold 2-line headline (`y: 230–430px`), exits cleanly by `2.5s`.
2. **Part / Spec Pill:** Compact lower-upper card showing part name, key stat, and price tag (e.g., `RX 7800 XT · 16GB · $479`).
3. **Comparison / FPS Bar:** Animated horizontal bars with numeric counters (`tabular-nums`).
4. **Bundle Total Ticker:** Running or final bundle price box with part count and verdict badge.
5. **CTA Chip:** Subtle pill above the caption band or top-left in final `3s`.

> **HyperFrames Rules:** Keep all animations seekable via GSAP (`window.__timelines[...]`), use integer-frame-friendly `data-start`/`data-duration` in seconds at `30 fps`, avoid CSS `z-index: -1` stacking traps (layer with `data-track-index`), and vendor JS locally instead of blocking on external CDNs.

---

## 5. Caption Rules (Whisper-Driven)

- **Format:** `2–4` words per cue, single line preferred (`max 18–22 chars/line`, hard max 2 lines).
- **Timing:** Prefer word-level timestamps (`faster-whisper`, `tiny`/`base` `int8` CPU default for low-RAM runners). Minimum cue duration `0.35s`; bridge micro-gaps `< 0.12s` to eliminate flicker.
- **Caching:** Cache transcripts under `work/transcript_cache/` keyed by audio hash + model so re-renders never re-run Whisper.
- **Styling:**
  - Font size: `68–76px` Bold/ExtraBold at `1080px` width.
  - Readability: `6px` dark outline (`#05070B`) + soft drop shadow, or rounded dark pill (`rgba(11,14,20,0.78)`).
  - Emphasis: Highlight the active spoken word in `#00D4FF`, and hardware numbers/prices (e.g., `$499`, `144 FPS`, `AM5`) in `#FF6A00` or `#22C55E`.
- **Placement:** `y: 1240–1400px` (above YouTube bottom chrome, clear of right action icons).
- **Post-Whisper Hardware Glossary Corrections:** Normalize common mis-transcriptions (`ryzen` → `Ryzen`, `r t x` → `RTX`, `r x` → `RX`, `d d r 5` → `DDR5`, `n v m e` → `NVMe`, `p s u` → `PSU`, `f p s` → `FPS`, `14 40 p` → `1440p`, `a m 5` → `AM5`, `x 3 d` → `X3D`, `bio s` → `BIOS`, `x m p` → `XMP`).

---

## 6. Transition Cues

- **Default (70–80% of edits):** Hard cut on phrase or bass transient — fastest and cleanest for hardware Shorts.
- **Emphasis punch:** Instant or `0.12s` scale-in (`1.00 → 1.07`) when revealing a price, FPS jump, or key mistake.
- **Beat wipes (sparingly):** `4–6` frames (`0.13–0.20s`) directional cyan/amber accent bar wipe or quick flash cut between major sections (Hook → Parts → Verdict).
- **Avoid:** Slow crossfades (`> 0.35s`), heavy spinning transitions, or excessive zoom shake that blurs hardware labels/PCBs.

---

## 7. Audio & Export Spec

- **Loudness Target:** `-14 LUFS` integrated (`±1.0 LU`), true peak `<= -1.5 dBTP`.
- **Voiceover (Edge TTS or Real Mic):**
  - Default TTS voice: `en-US-AndrewNeural` at `+8%` rate (tweak per script); always allow `--voiceover` to bypass TTS with a real recorded `.wav`/`.mp3`/`.m4a`.
  - Trim leading/trailing silence and shorten dead pauses `> 0.30s` to maintain Shorts pacing.
  - Processing: `80 Hz` high-pass filter, gentle compression (`~3:1`), normalize to target before mixing.
- **Music Bed:** Optional royalty-free instrumental bed ducked to `0.12–0.16` linear gain (`~-16` to `-18 dB` under VO; effectively `-24` to `-28 dB` relative to full scale), with `0.4s` fade-out.
- **SFX Cues (Optional):** Subtle whoosh on section wipes, crisp click/pop on spec card entries, low impact on hook/verdict (`0.25–0.35` gain, never masking speech).
- **Final Export (FFmpeg):**
  - Container: MP4 (`-movflags +faststart`)
  - Video: `H.264` (`libx264`), `yuv420p`, `1080×1920`, `30 fps` (or `60 fps`), `CRF 19`, `preset medium`
  - Audio: `AAC-LC`, `48 kHz`, stereo, `192 kbps`

---

## 8. Measured Reference Analysis Log

Drop reference Shorts into `style_reference/` and run the analyzer (`python3 cli.py analyze --update-style-md`) to populate real measurements here:

| Clip | Duration (s) | Resolution / FPS | Est. Avg Shot Length (s) | Loudness (LUFS) | Notes |
| --- | --- | --- | --- | --- | --- |
| *(none yet — `style_reference/` empty on 2026-12-25)* | — | — | — | — | Using v1 Apex Rigs baseline above |
