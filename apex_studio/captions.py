"""Whisper caption generation with SHA-256 caching and PC hardware glossary fixes.

Defaults to ``faster-whisper`` (``tiny`` / ``int8`` CPU) so runners with
limited RAM stay responsive, with optional ``openai-whisper`` fallback.
Exports both ``.srt`` and 9:16 safe-zone ``.ass`` subtitles styled per ``style.md``.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import re
from typing import Optional

from .config import PipelineConfig


# Post-Whisper normalization dictionary aligned with style.md.
HARDWARE_GLOSSARY: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\br\s*t\s*x\b", re.IGNORECASE), "RTX"),
    (re.compile(r"\br\s*x\b", re.IGNORECASE), "RX"),
    (re.compile(r"\bryzen\b", re.IGNORECASE), "Ryzen"),
    (re.compile(r"\bd\s*d\s*r\s*5\b", re.IGNORECASE), "DDR5"),
    (re.compile(r"\bd\s*d\s*r\s*4\b", re.IGNORECASE), "DDR4"),
    (re.compile(r"\bn\s*v\s*m\s*e\b", re.IGNORECASE), "NVMe"),
    (re.compile(r"\bp\s*c\s*i\s*e\b", re.IGNORECASE), "PCIe"),
    (re.compile(r"\bp\s*s\s*u\b", re.IGNORECASE), "PSU"),
    (re.compile(r"\bf\s*p\s*s\b", re.IGNORECASE), "FPS"),
    (re.compile(r"\b14\s*40\s*p\b", re.IGNORECASE), "1440p"),
    (re.compile(r"\b10\s*80\s*p\b", re.IGNORECASE), "1080p"),
    (re.compile(r"\ba\s*m\s*5\b", re.IGNORECASE), "AM5"),
    (re.compile(r"\ba\s*m\s*4\b", re.IGNORECASE), "AM4"),
    (re.compile(r"\bx\s*3\s*d\b", re.IGNORECASE), "X3D"),
    (re.compile(r"\bbio\s*s\b", re.IGNORECASE), "BIOS"),
    (re.compile(r"\bx\s*m\s*p\b", re.IGNORECASE), "XMP"),
    (re.compile(r"\be\s*x\s*p\s*o\b", re.IGNORECASE), "EXPO"),
    (re.compile(r"\bq\s*a\s*r\b", re.IGNORECASE), "QAR"),
    (re.compile(r"\b80\s*plus\s*gold\b", re.IGNORECASE), "80+ Gold"),
    (re.compile(r"\bg\s*p\s*u\b", re.IGNORECASE), "GPU"),
    (re.compile(r"\bc\s*p\s*u\b", re.IGNORECASE), "CPU"),
    (re.compile(r"\bs\s*s\s*d\b", re.IGNORECASE), "SSD"),
)

_HIGHLIGHT_TOKEN_RE = re.compile(
    r"^(?:\$[\d,.]+|[\d,.]+\+?(?:fps|gb|tb|w|hz|p)?|qar|rtx|rx|ddr5|ddr4|nvme|am5|am4|x3d|psu|fps)$",
    re.IGNORECASE,
)

# ASS colors use &HBBGGRR& order (BGR, not RGB).
ASS_WHITE = "&H00FCFAF8&"   # #F8FAFC
ASS_OUTLINE = "&H000B0705&" # #05070B
ASS_CYAN = "&H00FFD400&"    # #00D4FF
ASS_AMBER = "&H00006AFF&"   # #FF6A00


@dataclass
class WordStamp:
    """Single word timing entry from Whisper."""

    word: str
    start: float
    end: float


@dataclass
class CaptionCue:
    """Short vertical-video caption card (2-4 words)."""

    start: float
    end: float
    text: str
    words: list[WordStamp]


@dataclass
class CaptionArtifacts:
    """Output paths and metadata from caption generation."""

    srt_path: Path
    ass_path: Path
    cache_path: Path
    cue_count: int
    cache_hit: bool


def normalize_hardware_terms(text: str) -> str:
    """Fix common Whisper mis-transcriptions of PC hardware acronyms."""
    result = text
    for pattern, replacement in HARDWARE_GLOSSARY:
        result = pattern.sub(replacement, result)
    return re.sub(r"\s+", " ", result).strip()


def compute_transcript_cache_key(
    audio_path: Path,
    backend: str,
    model: str,
    language: str,
    compute_type: str = "int8",
) -> str:
    """Compute a deterministic SHA-256 cache key for an audio file + Whisper settings."""
    hasher = hashlib.sha256()
    with audio_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            hasher.update(chunk)
    meta = f"|{backend}|{model}|{language}|{compute_type}|v1"
    hasher.update(meta.encode("utf-8"))
    return hasher.hexdigest()[:24]


def _load_cached_words(cache_path: Path) -> Optional[list[WordStamp]]:
    if not cache_path.is_file():
        return None
    payload = json.loads(cache_path.read_text(encoding="utf-8"))
    return [
        WordStamp(word=str(item["word"]), start=float(item["start"]), end=float(item["end"]))
        for item in payload.get("words", [])
    ]


def _save_cached_words(
    cache_path: Path,
    words: list[WordStamp],
    metadata: dict[str, object],
) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "metadata": metadata,
        "words": [asdict(w) for w in words],
    }
    cache_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _transcribe_faster_whisper(
    audio_path: Path,
    model_name: str,
    device: str,
    compute_type: str,
    language: str,
) -> list[WordStamp]:
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "faster-whisper is not installed. Run `pip install -r requirements.txt` "
            "or set WHISPER_BACKEND=openai-whisper."
        ) from exc

    model = WhisperModel(model_name, device=device, compute_type=compute_type)
    segments, _ = model.transcribe(
        str(audio_path),
        language=language or None,
        word_timestamps=True,
        vad_filter=True,
    )
    words: list[WordStamp] = []
    for seg in segments:
        seg_words = getattr(seg, "words", None) or []
        if seg_words:
            for item in seg_words:
                token = str(item.word).strip()
                if token:
                    words.append(
                        WordStamp(
                            word=token,
                            start=max(0.0, float(item.start)),
                            end=max(float(item.start) + 0.05, float(item.end)),
                        )
                    )
        else:
            # Fallback if word timestamps are unavailable for a segment.
            tokens = str(seg.text).strip().split()
            if not tokens:
                continue
            step = max(0.05, (float(seg.end) - float(seg.start)) / len(tokens))
            for idx, token in enumerate(tokens):
                start = max(0.0, float(seg.start) + idx * step)
                words.append(WordStamp(word=token, start=start, end=start + step))
    return words


def _transcribe_openai_whisper(
    audio_path: Path,
    model_name: str,
    device: str,
    language: str,
) -> list[WordStamp]:
    try:
        import whisper  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "openai-whisper is not installed. Install `faster-whisper` (recommended) "
            "or `pip install openai-whisper`."
        ) from exc

    model = whisper.load_model(model_name, device=device)
    result = model.transcribe(
        str(audio_path),
        language=language or None,
        word_timestamps=True,
    )
    words: list[WordStamp] = []
    for seg in result.get("segments", []):
        seg_words = seg.get("words") or []
        if seg_words:
            for item in seg_words:
                token = str(item.get("word", "")).strip()
                if token:
                    start = max(0.0, float(item["start"]))
                    end = max(start + 0.05, float(item["end"]))
                    words.append(WordStamp(word=token, start=start, end=end))
        else:
            tokens = str(seg.get("text", "")).strip().split()
            if not tokens:
                continue
            start_base = max(0.0, float(seg.get("start", 0.0)))
            end_base = max(start_base + 0.05, float(seg.get("end", start_base + 0.5)))
            step = (end_base - start_base) / len(tokens)
            for idx, token in enumerate(tokens):
                words.append(
                    WordStamp(
                        word=token,
                        start=start_base + idx * step,
                        end=start_base + (idx + 1) * step,
                    )
                )
    return words


def transcribe_audio_cached(
    audio_path: Path,
    config: PipelineConfig,
    force_refresh: bool = False,
) -> tuple[list[WordStamp], Path, bool]:
    """Transcribe audio with Whisper and cache results under ``WHISPER_CACHE_DIR``."""
    if not audio_path.is_file():
        raise FileNotFoundError(f"Audio file for captions not found: {audio_path}")

    cache_key = compute_transcript_cache_key(
        audio_path=audio_path,
        backend=config.whisper_backend,
        model=config.whisper_model,
        language=config.whisper_language,
        compute_type=config.whisper_compute_type,
    )
    cache_path = config.whisper_cache_dir / f"{cache_key}.transcript.json"

    if not force_refresh:
        cached = _load_cached_words(cache_path)
        if cached is not None:
            return cached, cache_path, True

    if config.whisper_backend == "faster-whisper":
        words = _transcribe_faster_whisper(
            audio_path=audio_path,
            model_name=config.whisper_model,
            device=config.whisper_device,
            compute_type=config.whisper_compute_type,
            language=config.whisper_language,
        )
    elif config.whisper_backend == "openai-whisper":
        words = _transcribe_openai_whisper(
            audio_path=audio_path,
            model_name=config.whisper_model,
            device=config.whisper_device,
            language=config.whisper_language,
        )
    else:
        raise ValueError(
            f"Unsupported WHISPER_BACKEND={config.whisper_backend!r}; "
            "expected 'faster-whisper' or 'openai-whisper'."
        )

    _save_cached_words(
        cache_path,
        words,
        metadata={
            "backend": config.whisper_backend,
            "model": config.whisper_model,
            "language": config.whisper_language,
            "compute_type": config.whisper_compute_type,
            "audio_name": audio_path.name,
        },
    )
    return words, cache_path, False


def build_caption_cues(
    words: list[WordStamp],
    max_words: int = 4,
    max_chars: int = 22,
    min_cue_duration: float = 0.35,
    bridge_gap_s: float = 0.12,
) -> list[CaptionCue]:
    """Group word timestamps into punchy 2-4 word Shorts captions."""
    if not words:
        return []

    # First apply multi-word glossary normalization cleanly across adjacent words,
    # including phrases whose replacement contains spaces (e.g. "80 plus gold" -> "80+ Gold").
    normalized_tokens: list[WordStamp] = []
    idx = 0
    while idx < len(words):
        merged = False
        for span in (3, 2):
            if idx + span <= len(words):
                slice_words = words[idx : idx + span]
                joined = " ".join(w.word for w in slice_words)
                fixed = normalize_hardware_terms(joined)
                per_word_fixed = " ".join(
                    normalize_hardware_terms(w.word) for w in slice_words
                )
                if fixed != per_word_fixed:
                    parts = [p for p in fixed.split() if p]
                    span_start = slice_words[0].start
                    span_end = max(span_start + 0.05, slice_words[-1].end)
                    if len(parts) == 1:
                        normalized_tokens.append(
                            WordStamp(word=parts[0], start=span_start, end=span_end)
                        )
                    elif parts:
                        step = (span_end - span_start) / len(parts)
                        for p_idx, part in enumerate(parts):
                            normalized_tokens.append(
                                WordStamp(
                                    word=part,
                                    start=span_start + p_idx * step,
                                    end=span_start + (p_idx + 1) * step,
                                )
                            )
                    idx += span
                    merged = True
                    break
        if not merged:
            w = words[idx]
            normalized_tokens.append(
                WordStamp(
                    word=normalize_hardware_terms(w.word),
                    start=w.start,
                    end=w.end,
                )
            )
            idx += 1

    cues: list[CaptionCue] = []
    bucket: list[WordStamp] = []

    def _flush() -> None:
        if not bucket:
            return
        raw_text = " ".join(item.word for item in bucket)
        text = normalize_hardware_terms(raw_text)
        start = bucket[0].start
        end = max(start + min_cue_duration, bucket[-1].end)
        cues.append(CaptionCue(start=start, end=end, text=text, words=list(bucket)))
        bucket.clear()

    for stamp in normalized_tokens:
        if not stamp.word:
            continue
        candidate_text = " ".join([*(b.word for b in bucket), stamp.word])
        if bucket and (len(bucket) >= max_words or len(candidate_text) > max_chars):
            _flush()
        bucket.append(stamp)
        if stamp.word.endswith((".", "!", "?", ":")):
            _flush()
    _flush()

    # Bridge micro-gaps to prevent caption flicker and prevent overlaps after min duration.
    for i in range(len(cues) - 1):
        current = cues[i]
        nxt = cues[i + 1]
        if current.end > nxt.start:
            current.end = max(current.start + 0.05, nxt.start - 0.01)
        elif 0 < (nxt.start - current.end) <= bridge_gap_s:
            current.end = nxt.start

    return cues


def _format_srt_time(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(ms_total, 3600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def _format_ass_time(seconds: float) -> str:
    cs_total = max(0, int(round(seconds * 100)))
    hours, rem = divmod(cs_total, 360_000)
    minutes, rem = divmod(rem, 6_000)
    secs, cs = divmod(rem, 100)
    return f"{hours:d}:{minutes:02d}:{secs:02d}.{cs:02d}"


def _escape_ass_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def _colorize_ass_word(word: str, active: bool) -> str:
    clean = re.sub(r"[^\w$+]", "", word)
    escaped = _escape_ass_text(word)
    if _HIGHLIGHT_TOKEN_RE.match(clean):
        return f"{{\\c{ASS_AMBER}}}{escaped}{{\\c{ASS_WHITE}}}"
    if active:
        return f"{{\\c{ASS_CYAN}}}{escaped}{{\\c{ASS_WHITE}}}"
    return escaped


def write_srt(cues: list[CaptionCue], output_path: Path) -> Path:
    """Write standard ``.srt`` subtitles."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    blocks = []
    for idx, cue in enumerate(cues, start=1):
        blocks.append(
            f"{idx}\n"
            f"{_format_srt_time(cue.start)} --> {_format_srt_time(cue.end)}\n"
            f"{cue.text}\n"
        )
    output_path.write_text("\n".join(blocks), encoding="utf-8")
    return output_path


def write_ass(
    cues: list[CaptionCue],
    output_path: Path,
    width: int = 1080,
    height: int = 1920,
    font_name: str = "DejaVu Sans",
    font_size: int = 70,
) -> Path:
    """Write 9:16 safe-zone ``.ass`` captions with active-word cyan/amber styling."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    # Safe zone per style.md: above y=1460 (MarginV ~520), clear of right rail (MarginR=160).
    margin_v = int(round(height * 0.275))
    margin_l = int(round(width * 0.074))
    margin_r = int(round(width * 0.148))

    header = (
        "[Script Info]\n"
        "Title: Apex Rigs Shorts Captions\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {width}\n"
        f"PlayResY: {height}\n"
        "WrapStyle: 0\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: ApexShorts,{font_name},{font_size},{ASS_WHITE},{ASS_CYAN},{ASS_OUTLINE},"
        f"&H8005070B,-1,0,0,0,100,100,0,0,1,6,2,2,{margin_l},{margin_r},{margin_v},1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    lines: list[str] = []
    for cue in cues:
        words = cue.words
        if not words:
            lines.append(
                f"Dialogue: 0,{_format_ass_time(cue.start)},{_format_ass_time(cue.end)},"
                f"ApexShorts,,0,0,0,,{_escape_ass_text(cue.text)}"
            )
            continue

        # Emit word-highlight sub-events inside the cue window for dynamic Shorts rhythm.
        prev_end = cue.start
        for active_idx, stamp in enumerate(words):
            if prev_end >= cue.end:
                break
            ev_start = cue.start if active_idx == 0 else max(prev_end, min(cue.end, stamp.start))
            raw_end = (
                cue.end
                if active_idx == len(words) - 1
                else max(ev_start + 0.04, words[active_idx + 1].start)
            )
            ev_end = min(cue.end, raw_end)
            if ev_end <= ev_start:
                continue
            prev_end = ev_end
            rendered = " ".join(
                _colorize_ass_word(w.word, active=(i == active_idx))
                for i, w in enumerate(words)
            )
            lines.append(
                f"Dialogue: 0,{_format_ass_time(ev_start)},{_format_ass_time(ev_end)},"
                f"ApexShorts,,0,0,0,,{rendered}"
            )

    output_path.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")
    return output_path


def generate_captions(
    audio_path: Path,
    config: PipelineConfig,
    output_dir: Path,
    stem: str = "captions",
    width: Optional[int] = None,
    height: Optional[int] = None,
    force_refresh: bool = False,
) -> CaptionArtifacts:
    """Transcribe audio (cached), build cues, and write ``.srt`` and ``.ass`` files."""
    words, cache_path, cache_hit = transcribe_audio_cached(
        audio_path=audio_path,
        config=config,
        force_refresh=force_refresh,
    )
    cues = build_caption_cues(words)
    srt_path = write_srt(cues, output_dir / f"{stem}.srt")
    ass_path = write_ass(
        cues,
        output_dir / f"{stem}.ass",
        width=width or config.width,
        height=height or config.height,
    )
    return CaptionArtifacts(
        srt_path=srt_path,
        ass_path=ass_path,
        cache_path=cache_path,
        cue_count=len(cues),
        cache_hit=cache_hit,
    )
