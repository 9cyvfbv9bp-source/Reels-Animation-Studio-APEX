"""Offline unit tests for Apex Rigs Shorts pipeline (no GPU/network/FFmpeg/OAuth needed)."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from apex_studio.analyzer import ClipAnalysis, format_analysis_table, update_style_md
from apex_studio.captions import (
    WordStamp,
    build_caption_cues,
    compute_transcript_cache_key,
    normalize_hardware_terms,
    transcribe_audio_cached,
    write_ass,
    write_srt,
)
from apex_studio.composer import build_clip_render_command, build_final_compose_command
from apex_studio.config import ALLOWED_YOUTUBE_SCOPES, REPO_ROOT, PipelineConfig, load_config
from apex_studio.doctor import run_doctor
from apex_studio.hyperframes_bridge import (
    build_hyperframes_render_command,
    stage_overlay_composition,
)
from apex_studio.models import MediaClip, ShortProject, YouTubeMeta, load_project
from apex_studio.pipeline import resolve_target_duration
from apex_studio.voiceover import build_voice_normalize_command, prepare_voiceover
from apex_studio.youtube_uploader import (
    build_upload_plan,
    describe_credential_source,
    ensure_external_credential_path,
    upload_short,
    validate_scopes,
)
import cli


class TestConfigAndModels(unittest.TestCase):
    def test_load_config_reads_dotenv_and_env_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            env_file = tmp / ".env"
            env_file.write_text(
                "APEX_FPS=60\nWHISPER_MODEL=base\nYOUTUBE_DEFAULT_PRIVACY=unlisted\n",
                encoding="utf-8",
            )
            cfg = load_config(
                env_file=env_file,
                environ={"WHISPER_MODEL": "small"},
                repo_root=tmp,
            )
            self.assertEqual(cfg.fps, 60)
            self.assertEqual(cfg.whisper_model, "small")
            self.assertEqual(cfg.youtube.default_privacy, "unlisted")
            self.assertEqual(cfg.youtube.scopes, ALLOWED_YOUTUBE_SCOPES)

    def test_load_config_rejects_invalid_privacy(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                load_config(environ={"YOUTUBE_DEFAULT_PRIVACY": "everyone"}, repo_root=Path(td))

    def test_sample_bundle_manifest_validates(self) -> None:
        project = load_project(REPO_ROOT / "examples" / "sample_bundle.json")
        self.assertEqual(project.project_id, "sample_bundle")
        self.assertGreaterEqual(len(project.clips), 1)
        self.assertGreaterEqual(len(project.overlays), 1)
        self.assertIsNotNone(project.youtube)
        assert project.youtube is not None
        self.assertEqual(project.youtube.privacy_status, "private")

    def test_youtube_title_length_limit(self) -> None:
        meta = YouTubeMeta(title="x" * 101)
        with self.assertRaises(ValueError):
            meta.validate()


class TestAnalyzer(unittest.TestCase):
    def test_update_style_md_replaces_log_section(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            style_copy = Path(td) / "style.md"
            shutil.copy2(REPO_ROOT / "style.md", style_copy)
            items = [
                ClipAnalysis(
                    filename="ref1.mp4",
                    duration_s=31.4,
                    width=1080,
                    height=1920,
                    fps=30.0,
                    has_audio=True,
                    scene_cuts=12,
                    avg_shot_length_s=2.42,
                    integrated_lufs=-14.2,
                    aspect_label="9:16",
                    notes="Vertical ready",
                )
            ]
            update_style_md(style_copy, items)
            updated = style_copy.read_text(encoding="utf-8")
            self.assertIn("`ref1.mp4`", updated)
            self.assertIn("-14.2", updated)
            self.assertNotIn("empty on 2026-12-25", updated.split("## 8.")[1])

    def test_empty_table_message(self) -> None:
        table = format_analysis_table([])
        self.assertIn("style_reference/", table)


class TestVoiceoverAndCaptions(unittest.TestCase):
    def test_voice_normalize_command_contains_audio_filters(self) -> None:
        cmd = build_voice_normalize_command(Path("in.mp3"), Path("out.wav"), target_lufs=-14.0)
        joined = " ".join(cmd)
        self.assertIn("highpass=f=80", joined)
        self.assertIn("silenceremove=", joined)
        self.assertIn("loudnorm=I=-14.0", joined)

    def test_prepare_voiceover_errors_on_missing_recorded_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = load_config(environ={}, repo_root=Path(td))
            with self.assertRaises(FileNotFoundError):
                prepare_voiceover(cfg, Path(td) / "out", recorded_path=Path(td) / "missing.wav")

    def test_hardware_glossary_fixes_acronyms(self) -> None:
        raw = "pair an r t x card with d d r 5 on a m 5 and 14 40 p n v m e 80 plus gold q a r"
        fixed = normalize_hardware_terms(raw)
        self.assertIn("RTX", fixed)
        self.assertIn("DDR5", fixed)
        self.assertIn("AM5", fixed)
        self.assertIn("1440p", fixed)
        self.assertIn("NVMe", fixed)
        self.assertIn("80+ Gold", fixed)
        self.assertIn("QAR", fixed)

    def test_transcript_cache_hit_skips_whisper(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            audio = tmp / "vo.wav"
            audio.write_bytes(b"RIFFfakewavdata")
            cfg = load_config(environ={"WHISPER_CACHE_DIR": str(tmp / "cache")}, repo_root=tmp)

            fake_words = [
                WordStamp("pair", 0.0, 0.25),
                WordStamp("r", 0.26, 0.35),
                WordStamp("t", 0.36, 0.45),
                WordStamp("x", 0.46, 0.60),
                WordStamp("now", 0.61, 0.90),
            ]
            with patch("apex_studio.captions._transcribe_faster_whisper", return_value=fake_words) as mocked:
                words1, cache1, hit1 = transcribe_audio_cached(audio, cfg)
                words2, cache2, hit2 = transcribe_audio_cached(audio, cfg)
                self.assertFalse(hit1)
                self.assertTrue(hit2)
                self.assertEqual(cache1, cache2)
                self.assertEqual(len(words1), len(words2))
                self.assertEqual(mocked.call_count, 1)

            key_a = compute_transcript_cache_key(audio, "faster-whisper", "tiny", "en")
            key_b = compute_transcript_cache_key(audio, "faster-whisper", "base", "en")
            self.assertNotEqual(key_a, key_b)

    def test_caption_chunking_and_ass_safe_zone_export(self) -> None:
        words = [
            WordStamp("r", 0.0, 0.1),
            WordStamp("t", 0.1, 0.2),
            WordStamp("x", 0.2, 0.3),
            WordStamp("4070", 0.3, 0.6),
            WordStamp("hits", 0.65, 0.85),
            WordStamp("144", 0.86, 1.1),
            WordStamp("f", 1.12, 1.2),
            WordStamp("p", 1.21, 1.3),
            WordStamp("s", 1.31, 1.45),
        ]
        cues = build_caption_cues(words, max_words=4, max_chars=22)
        self.assertGreaterEqual(len(cues), 2)
        self.assertTrue(any("RTX" in c.text for c in cues))
        self.assertTrue(any("FPS" in c.text for c in cues))

        with tempfile.TemporaryDirectory() as td:
            srt_path = write_srt(cues, Path(td) / "out.srt")
            ass_path = write_ass(cues, Path(td) / "out.ass", width=1080, height=1920)
            self.assertIn("-->", srt_path.read_text(encoding="utf-8"))
            ass_text = ass_path.read_text(encoding="utf-8")
            self.assertIn("PlayResX: 1080", ass_text)
            self.assertIn("PlayResY: 1920", ass_text)
            self.assertIn("&H00FFD400&", ass_text)  # cyan BGR
            self.assertIn("&H00006AFF&", ass_text)  # amber BGR


class TestHyperFramesAndComposer(unittest.TestCase):
    def test_stage_overlay_composition_escapes_script_close(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = load_config(environ={}, repo_root=REPO_ROOT)
            project = ShortProject(
                project_id="escape_test",
                title="Test </script> Safety",
                clips=[],
            )
            html_path = stage_overlay_composition(
                project=project,
                config=cfg,
                staging_dir=tmp / "ov",
                duration_s=8.0,
                require_vendor_gsap=False,
            )
            html = html_path.read_text(encoding="utf-8")
            data_js = (tmp / "ov" / "overlay_data.js").read_text(encoding="utf-8")
            self.assertIn('src="vendor/gsap.min.js"', html)
            self.assertIn('src="overlay_data.js"', html)
            self.assertIn("<\\/script>", data_js)

    def test_hyperframes_render_command_uses_alpha_webm_and_single_worker(self) -> None:
        cfg = load_config(environ={"APEX_HYPERFRAMES_WORKERS": "1"}, repo_root=REPO_ROOT)
        cmd = build_hyperframes_render_command(cfg, Path("index.html"), Path("ov.webm"), fps=30)
        self.assertIn("--format", cmd)
        self.assertEqual(cmd[cmd.index("--format") + 1], "webm")
        self.assertEqual(cmd[cmd.index("--workers") + 1], "1")

    def test_composer_clip_and_final_commands(self) -> None:
        cfg = load_config(environ={}, repo_root=REPO_ROOT)
        img_clip = MediaClip(path="raw_videos/gpu.jpg", duration=3.0)
        cmd_img = build_clip_render_command(
            img_clip,
            Path("raw_videos/gpu.jpg"),
            Path("seg.mp4"),
            width=1080,
            height=1920,
            fps=30,
            fit_mode="cover",
        )
        self.assertIn("zoompan=", " ".join(cmd_img))

        vid_clip = MediaClip(path="raw_videos/bench.mp4", duration=4.0, fit="blur_card")
        cmd_vid = build_clip_render_command(
            vid_clip,
            Path("raw_videos/bench.mp4"),
            Path("seg2.mp4"),
            width=1080,
            height=1920,
            fps=30,
            fit_mode="blur_card",
        )
        self.assertIn("gblur=sigma=24", " ".join(cmd_vid))

        cmd_final = build_final_compose_command(
            base_video=Path("base.mp4"),
            output_mp4=Path("final.mp4"),
            duration_s=15.0,
            config=cfg,
            voiceover_audio=Path("vo.wav"),
            overlay_webm=Path("ov.webm"),
            ass_path=Path("caps.ass"),
            music_path=Path("bg.mp3"),
        )
        joined = " ".join(cmd_final)
        self.assertIn("-c:v libvpx-vp9 -i ov.webm", joined)
        self.assertIn("ass='", joined)
        self.assertIn("loudnorm=I=-14.0", joined)
        self.assertIn("+faststart", joined)

    def test_resolve_target_duration_priority(self) -> None:
        p = ShortProject(project_id="d", title="Dur", target_duration=22.0)
        self.assertEqual(resolve_target_duration(p, voiceover_duration=10.0), 22.0)
        p2 = ShortProject(project_id="d2", title="Dur2")
        self.assertEqual(resolve_target_duration(p2, voiceover_duration=10.0), 10.15)


class TestYouTubeComplianceAndCLI(unittest.TestCase):
    def test_scope_guard_rejects_broader_scopes(self) -> None:
        with self.assertRaises(ValueError):
            validate_scopes(("https://www.googleapis.com/auth/youtube.force-ssl",))
        self.assertEqual(validate_scopes(ALLOWED_YOUTUBE_SCOPES), ALLOWED_YOUTUBE_SCOPES)

    def test_repo_path_secret_guard_refuses_in_repo_credentials(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            repo.mkdir()
            inside = repo / "client_secret.json"
            with self.assertRaises(ValueError):
                ensure_external_credential_path(inside, repo, "YOUTUBE_CLIENT_SECRET_PATH")

            outside = Path(td) / "secrets" / "client_secret.json"
            resolved = ensure_external_credential_path(outside, repo, "YOUTUBE_CLIENT_SECRET_PATH")
            self.assertEqual(resolved, outside.resolve())

    def test_dry_run_upload_defaults_private_and_hides_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            video = tmp / "short.mp4"
            video.write_bytes(b"fake-mp4")
            secret_token = "SUPER_SECRET_REFRESH_TOKEN_12345"
            cfg: PipelineConfig = load_config(
                environ={
                    "YOUTUBE_CLIENT_ID": "fake-id",
                    "YOUTUBE_CLIENT_SECRET": "fake-secret",
                    "YOUTUBE_REFRESH_TOKEN": secret_token,
                },
                repo_root=tmp,
            )
            meta = YouTubeMeta(title="AM5 Value Tip", description="#Shorts", tags=["PC"])
            plan = build_upload_plan(video, meta, cfg)
            self.assertEqual(plan.privacy_status, "private")
            self.assertEqual(plan.scopes, list(ALLOWED_YOUTUBE_SCOPES))
            self.assertIn("youtube.com/t/terms", plan.tos_notice)

            res = upload_short(video, meta, cfg, dry_run=True)
            serialized = json.dumps(res.to_dict())
            self.assertTrue(res.dry_run)
            self.assertNotIn(secret_token, serialized)
            self.assertEqual(
                describe_credential_source(cfg.youtube, tmp),
                "env:YOUTUBE_CLIENT_ID+SECRET+REFRESH_TOKEN",
            )

    def test_doctor_and_cli_parser_never_crash_or_leak(self) -> None:
        cfg = load_config(environ={"YOUTUBE_REFRESH_TOKEN": "DO_NOT_LEAK"}, repo_root=REPO_ROOT)
        checks = run_doctor(cfg)
        self.assertTrue(any(c.name == "ffmpeg" for c in checks))
        self.assertNotIn("DO_NOT_LEAK", json.dumps([c.detail for c in checks]))
        parser = cli.build_parser()
        parsed = parser.parse_args(["upload", "--video", "x.mp4", "--title", "Hi", "--dry-run"])
        self.assertTrue(parsed.dry_run)


if __name__ == "__main__":
    unittest.main()
