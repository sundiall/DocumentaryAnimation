import asyncio
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from shared.editorial_bot.config import GEMINI_MODEL
from shared.editorial_bot.project_compiler import (
    extract_concept_pills,
    extract_footer_and_sources,
)
from shared.editorial_bot.video_pipeline import VideoPipelineRunner
from shared.scripts.render_documentary import build_speed_curve, sync_project_assets


class TestEditorialBotRegressions(unittest.TestCase):
    def test_01_gemini_model_default_hydrogen(self):
        """Model should default to gemini-4-hydrogen instead of hardcoded 3.8-flash."""
        self.assertEqual(GEMINI_MODEL, os.getenv("GEMINI_MODEL", "gemini-4-hydrogen").strip())

    def test_02_sync_project_assets_clears_stale_files_without_rmtree(self):
        """sync_project_assets must wipe old files from active_project without deleting locked dirs."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            proj_dir = tmp_path / "projects" / "new-proj"
            remotion_dir = tmp_path / "tools" / "vox-styled-reels"
            for sub in ["keyframes", "clips", "audio"]:
                (proj_dir / sub).mkdir(parents=True, exist_ok=True)
                stale_dir = remotion_dir / "assets" / "active_project" / sub
                stale_dir.mkdir(parents=True, exist_ok=True)
                (stale_dir / "old_bleed_file.mp4").write_bytes(b"stale")

            (proj_dir / "keyframes" / "beat-01.png").write_bytes(b"png")
            (proj_dir / "clips" / "beat-01_ramped.mp4").write_bytes(b"mp4")
            (proj_dir / "audio" / "beat-01.mp3").write_bytes(b"mp3")
            (proj_dir / "beats.json").write_text('{"beats": []}', encoding="utf-8")

            sync_project_assets(proj_dir, remotion_dir, "new-proj")

            active_assets = remotion_dir / "assets" / "active_project"
            self.assertFalse((active_assets / "clips" / "old_bleed_file.mp4").exists())
            self.assertTrue((active_assets / "keyframes" / "beat-01.png").exists())
            self.assertTrue((active_assets / "clips" / "beat-01_ramped.mp4").exists())
            self.assertTrue((active_assets / "audio" / "beat-01.mp3").exists())

    def test_03_no_hardcoded_topic_fallbacks_in_project_compiler(self):
        """project_compiler must not inject hardcoded spacex/cancer/mpox sources or pills."""
        res = extract_footer_and_sources("random-unrelated-slug", {"language": "pt-BR"}, "")
        joined = " ".join(res["sources"]).lower() + " " + res["footer"].lower()
        self.assertNotIn("spacex", joined)
        self.assertNotIn("fiocruz", joined)
        self.assertNotIn("mpox", joined)

        pills = extract_concept_pills({"title": "TELAS OLED", "subtitle": "Contraste infinito", "narration": "vácuo e radiação"})
        self.assertEqual(pills, ["📌 Contraste infinito", "🔬 TELAS OLED"])

    def test_04_flux_and_minimax_prompts_strip_numbers_and_text(self):
        """Script may have numbers, but FLUX and MiniMax prompts must be textless & numberless."""
        pipeline = VideoPipelineRunner(comfy_client=MagicMock())
        beat = {
            "id": "beat-01",
            "bg_color": "#1C1F22",
            "scene_description": 'A screen showing "2000 NITS" and 85.5% brightness bars on 2026-11-30',
        }
        flux_prompt = pipeline.build_clean_asset_prompt(beat, "")
        self.assertNotIn("2000", flux_prompt)
        self.assertNotIn("85.5", flux_prompt)
        self.assertNotIn("NITS", flux_prompt)
        self.assertIn("textless, numberless, and chart-free", flux_prompt)

        # Test MiniMax sanitization preserving <Picture 1>, [Shot 1], 9:16, 0.00 seconds
        with tempfile.TemporaryDirectory() as tmp:
            proj_dir = Path(tmp) / "proj-x"
            (proj_dir / "keyframes").mkdir(parents=True)
            (proj_dir / "keyframes" / "beat-01.png").write_bytes(b"png")
            beats_data = {
                "beats": [{
                    "id": "beat-01",
                    "minimax_prompt": (
                        "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\n\n"
                        "integrated_multimodal_description: [Shot 1] Vertical 9:16 shot with \"800 NITS\" and 42% glow.\n"
                        "overall_soundscape: N/A\nnon_diegetic_music: N/A"
                    )
                }]
            }
            (proj_dir / "beats.json").write_text(json.dumps(beats_data), encoding="utf-8")

            captured = {}

            async def fake_minimax(ref_image_path, prompt_text, output_mp4, on_progress=None):
                captured["prompt"] = prompt_text
                output_mp4.parent.mkdir(parents=True, exist_ok=True)
                output_mp4.write_bytes(b"mp4")
                return True

            pipeline.comfy_client.generate_minimax_clip = fake_minimax
            with patch("shared.editorial_bot.video_pipeline.PROJECTS_DIR", Path(tmp)):
                asyncio.run(pipeline.generate_minimax_clip("proj-x", "beat-01"))

            self.assertIn("0.00 seconds", captured["prompt"])
            self.assertIn("<Picture 1>", captured["prompt"])
            self.assertIn("[Shot 1]", captured["prompt"])
            self.assertIn("9:16", captured["prompt"])
            self.assertNotIn("800", captured["prompt"])
            self.assertNotIn("42%", captured["prompt"])

    def test_05_trapezoidal_speed_curve_properties(self):
        """build_speed_curve must match total_frames, stay in bounds, and be monotonic."""
        curve = build_speed_curve(total_frames=400, n_src=124, t_cruise=310.0)
        self.assertEqual(len(curve), 400)
        self.assertAlmostEqual(curve[0], 0.0, places=5)
        self.assertGreater(curve[-1], 120.0)
        self.assertLessEqual(curve[-1], 123.0)
        for a, b in zip(curve, curve[1:]):
            self.assertGreaterEqual(b, a)

    def test_06_keyframe_v1_prompt_persisted_and_loaded(self):
        """generate_all_keyframes must save v1 prompt in versions.json for Modificar button."""
        with tempfile.TemporaryDirectory() as tmp:
            proj_dir = Path(tmp) / "proj-kf"
            proj_dir.mkdir(parents=True)
            (proj_dir / "beats.json").write_text(json.dumps({
                "beats": [{"id": "beat-01", "bg_color": "#111111", "scene_description": "glass prism"}]
            }), encoding="utf-8")

            async def fake_gen_img(prompt, output_file, width=576, height=1024):
                output_file.parent.mkdir(parents=True, exist_ok=True)
                output_file.write_bytes(b"png")
                return True

            comfy = MagicMock()
            comfy.generate_image = fake_gen_img
            pipeline = VideoPipelineRunner(comfy_client=comfy)

            with patch("shared.editorial_bot.video_pipeline.PROJECTS_DIR", Path(tmp)):
                asyncio.run(pipeline.generate_all_keyframes("proj-kf"))
                loaded = pipeline.get_active_keyframe_prompt("proj-kf", "beat-01")

            self.assertIn("glass prism", loaded)
            self.assertIn("#111111", loaded)

    def test_07_render_video_captures_stderr_on_failure(self):
        """render_video must record stderr in last_render_error instead of silent failure."""
        pipeline = VideoPipelineRunner(comfy_client=MagicMock())
        fake_proc = MagicMock()
        fake_proc.returncode = 1
        fake_proc.communicate = AsyncMock(return_value=(b"", b"PermissionError: [WinError 5] Acceso denegado"))

        with tempfile.TemporaryDirectory() as tmp:
            with patch("shared.editorial_bot.video_pipeline.PROJECTS_DIR", Path(tmp)):
                with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=fake_proc)):
                    res = asyncio.run(pipeline.render_video("fail-proj"))

        self.assertIsNone(res)
        self.assertIn("WinError 5", pipeline.last_render_error)

    def test_08_bot_initializes_without_hardcoded_slug_and_gates_render(self):
        """Bot must start with active_project_slug=None and gate Remotion behind MiniMax clips."""
        with tempfile.TemporaryDirectory() as tmp:
            session_file = Path(tmp) / "bot_session.json"
            with patch("shared.editorial_bot.agent_brain.SESSION_FILE", session_file), \
                 patch("shared.editorial_bot.bot.PROJECTS_DIR", Path(tmp)):
                from shared.editorial_bot.bot import EditorialBotDaemon
                bot = EditorialBotDaemon()
                self.assertIsNone(bot.active_project_slug)

                proj_dir = Path(tmp) / "p1"
                (proj_dir / "clips").mkdir(parents=True)
                (proj_dir / "beats.json").write_text(json.dumps({
                    "beats": [{"id": "beat-01"}, {"id": "beat-02"}]
                }), encoding="utf-8")

                bot.tg.send_message = AsyncMock()
                asyncio.run(bot.send_keyframe_summary(123, "p1"))
                markup_0 = bot.tg.send_message.call_args.kwargs["reply_markup"]
                self.assertEqual(len(markup_0["inline_keyboard"]), 1)
                self.assertIn("Reroll de Todos os Fotogramas", markup_0["inline_keyboard"][0][0]["text"])

                (proj_dir / "clips" / "beat-01.mp4").write_bytes(b"1")
                (proj_dir / "clips" / "beat-02.mp4").write_bytes(b"2")
                asyncio.run(bot.send_keyframe_summary(123, "p1"))
                markup_2 = bot.tg.send_message.call_args.kwargs["reply_markup"]
                self.assertIn("Renderizar Vídeo MP4 Final", markup_2["inline_keyboard"][0][0]["text"])

    def test_09_agent_brain_30_turn_window_and_reset_session(self):
        """Agent brain must retain 30 turns and reset_session must clear history & session file."""
        with tempfile.TemporaryDirectory() as tmp:
            session_file = Path(tmp) / "bot_session.json"
            with patch("shared.editorial_bot.agent_brain.SESSION_FILE", session_file):
                from shared.editorial_bot.agent_brain import EditorialAgentBrain
                brain = EditorialAgentBrain()
                bot = MagicMock()
                bot.current_state = "STAGE_2_ANGLES"
                bot.active_project_slug = "test-slug"
                bot.active_topic = {"title": "Test"}
                bot.active_angle = None
                bot.active_visual = None
                bot.current_proposals = {}
                bot.current_angles = {}
                bot.current_visuals = {}
                bot.approved_beats = {}

                for i in range(35):
                    brain.record_turn("user", f"msg {i}", bot=bot)

                self.assertEqual(len(brain.history), 30)
                self.assertEqual(brain.history[0]["text"], "msg 5")
                self.assertTrue(session_file.exists())

                brain.reset_session(bot)
                self.assertEqual(len(brain.history), 0)
                self.assertEqual(bot.current_state, "IDLE")
                self.assertIsNone(bot.active_project_slug)
                self.assertFalse(session_file.exists())

    def test_10_project_compiler_no_orbital_tags_fallback(self):
        """Red category tags must never fall back to hardcoded SpaceX/orbital tags."""
        from shared.editorial_bot.project_compiler import compile_project_data
        with tempfile.TemporaryDirectory() as tmp:
            proj_dir = Path(tmp) / "proj-health"
            (proj_dir / "audio").mkdir(parents=True)
            (proj_dir / "beats.json").write_text(json.dumps({
                "title": "Saúde",
                "beats": [{"id": "beat-01", "title": "T1", "subtitle": "S1", "narration": "Texto."}]
            }), encoding="utf-8")

            remotion_dir = Path(tmp) / "remotion"
            (remotion_dir / "remotion").mkdir(parents=True)
            with patch("shared.editorial_bot.project_compiler.PROJECTS_DIR", Path(tmp)), \
                 patch("shared.editorial_bot.project_compiler.REMOTION_DIR", remotion_dir):
                compiled = compile_project_data("proj-health")

            tag = compiled["beats"][0]["tag"]
            self.assertNotIn("ORBITAL", tag)
            self.assertNotIn("TÉRMICO", tag)

    def test_11_full_script_split_and_no_render_mesmo_assim(self):
        """send_script_result sends full multi-message script with markup only on last; summary omits Renderizar Mesmo Assim."""
        with tempfile.TemporaryDirectory() as tmp:
            session_file = Path(tmp) / "bot_session.json"
            with patch("shared.editorial_bot.agent_brain.SESSION_FILE", session_file), \
                 patch("shared.editorial_bot.bot.PROJECTS_DIR", Path(tmp)):
                from shared.editorial_bot.bot import EditorialBotDaemon
                bot = EditorialBotDaemon()
                bot.tg.send_message = AsyncMock()

                result = {
                    "telegram_messages": ["Part 1 full text", "Part 2 full text"],
                    "markup": {"inline_keyboard": [[{"text": "OK", "callback_data": "ok"}]]}
                }
                asyncio.run(bot.send_script_result(123, result))
                self.assertEqual(bot.tg.send_message.call_count, 2)
                self.assertIsNone(bot.tg.send_message.call_args_list[0].kwargs["reply_markup"])
                self.assertIsNotNone(bot.tg.send_message.call_args_list[1].kwargs["reply_markup"])

                proj_dir = Path(tmp) / "p2"
                (proj_dir / "clips").mkdir(parents=True)
                (proj_dir / "beats.json").write_text(json.dumps({"beats": [{"id": "beat-01"}]}), encoding="utf-8")
                bot.tg.send_message.reset_mock()
                asyncio.run(bot.send_keyframe_summary(123, "p2"))
                kb = bot.tg.send_message.call_args.kwargs["reply_markup"]["inline_keyboard"]
                flat_texts = [btn["text"] for row in kb for btn in row]
                self.assertFalse(any("Mesmo Assim" in t for t in flat_texts))

    def test_12_minimax_timer_distinguishes_queue_from_generation(self):
        """ComfyUIClient must report queue status while pending and reset timer when running."""
        from shared.editorial_bot.comfyui_client import ComfyUIClient
        client_obj = ComfyUIClient(url="http://127.0.0.1:8188")
        client_obj.ensure_running = AsyncMock(return_value=True)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ref_img = tmp_path / "beat-01.png"
            ref_img.write_bytes(b"png")
            out_mp4 = tmp_path / "proj" / "clips" / "beat-01.mp4"

            progress_msgs = []
            async def on_prog(msg):
                progress_msgs.append(msg)

            poll_calls = {"n": 0}
            fake_http = MagicMock()
            fake_http.__aenter__ = AsyncMock(return_value=fake_http)
            fake_http.__aexit__ = AsyncMock(return_value=None)
            fake_http.post = AsyncMock(return_value=MagicMock(status_code=200, json=lambda: {"prompt_id": "pid-1"}))

            async def fake_get(url, **kwargs):
                if url.endswith("/queue"):
                    poll_calls["n"] += 1
                    if poll_calls["n"] == 1:
                        return MagicMock(status_code=200, json=lambda: {"queue_pending": [[0, "pid-1"]], "queue_running": []})
                    return MagicMock(status_code=200, json=lambda: {"queue_pending": [], "queue_running": [[0, "pid-1"]]})
                if "/history/" in url:
                    if poll_calls["n"] >= 2:
                        return MagicMock(status_code=200, json=lambda: {
                            "pid-1": {"status": {"completed": True}, "outputs": {"13": {"images": [{"filename": "a.webp"}]}}}
                        })
                    return MagicMock(status_code=200, json=lambda: {})
                return MagicMock(status_code=200, content=b"webp")

            fake_http.get = fake_get

            def fake_ffmpeg(*args, **kwargs):
                out_mp4.parent.mkdir(parents=True, exist_ok=True)
                out_mp4.write_bytes(b"mp4")
                return MagicMock(returncode=0)

            with patch("shared.editorial_bot.comfyui_client.COMFYUI_DIR", tmp_path / "comfy"), \
                 patch("httpx.AsyncClient", return_value=fake_http), \
                 patch("asyncio.sleep", AsyncMock()), \
                 patch("subprocess.run", side_effect=fake_ffmpeg):
                ok = asyncio.run(client_obj.generate_minimax_clip(ref_img, "prompt", out_mp4, on_progress=on_prog))

            self.assertTrue(ok)
            self.assertTrue(any("iniciou a geração" in m for m in progress_msgs))

    def test_13_update_minimax_prompt_and_animate_updates_single_beat(self):
        """update_minimax_prompt_and_animate must edit only target beat minimax_prompt and trigger animation."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            proj_dir = tmp_path / "proj-mm"
            proj_dir.mkdir(parents=True)
            (proj_dir / "beats.json").write_text(json.dumps({
                "beats": [
                    {"id": "beat-01", "narration": "Keep me", "minimax_prompt": "old 1"},
                    {"id": "beat-03", "narration": "Keep beat 3", "minimax_prompt": "old 3"}
                ]
            }), encoding="utf-8")

            session_file = tmp_path / "bot_session.json"
            with patch("shared.editorial_bot.agent_brain.SESSION_FILE", session_file), \
                 patch("shared.editorial_bot.agent_brain.PROJECTS_DIR", tmp_path):
                from shared.editorial_bot.agent_brain import EditorialAgentBrain
                brain = EditorialAgentBrain()
                bot = MagicMock()
                bot.active_project_slug = "proj-mm"
                bot.tg.send_message = AsyncMock()
                bot.researcher.modify_minimax_prompt = AsyncMock(
                    return_value="For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\n\nintegrated_multimodal_description: [Shot 1] Sun disc arcs overhead.\noverall_soundscape: N/A\nnon_diegetic_music: N/A"
                )
                bot.trigger_approve_and_animate = AsyncMock()

                asyncio.run(brain._dispatch_tool(
                    123,
                    "update_minimax_prompt_and_animate",
                    {"beat_id": "beat-03", "motion_instruction": "arc like the sun", "reanimate_now": True},
                    bot
                ))

                saved = json.loads((proj_dir / "beats.json").read_text(encoding="utf-8"))
                self.assertEqual(saved["beats"][0]["minimax_prompt"], "old 1")
                self.assertEqual(saved["beats"][1]["narration"], "Keep beat 3")
                self.assertIn("Sun disc arcs overhead", saved["beats"][1]["minimax_prompt"])
                bot.trigger_approve_and_animate.assert_awaited_once_with(123, "proj-mm", "beat-03")

    def test_14_dated_slug_shared_locales_and_video_fallback(self):
        """New slugs must use YYMMDD_ prefix, locales share base keyframes, and video send has fallback."""
        import datetime as _dt
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            session_file = tmp_path / "bot_session.json"
            with patch("shared.editorial_bot.agent_brain.SESSION_FILE", session_file), \
                 patch("shared.editorial_bot.bot.PROJECTS_DIR", tmp_path):
                from shared.editorial_bot.bot import EditorialBotDaemon
                bot = EditorialBotDaemon()
                expected_prefix = _dt.date.today().strftime("%y%m%d") + "_"
                self.assertEqual(bot._format_dated_slug("abc-topic"), f"{expected_prefix}abc-topic")
                self.assertEqual(bot._format_dated_slug("261130_abc-topic"), "261130_abc-topic")

                # Verify shared keyframes fallback from locales/en_us
                base_dir = tmp_path / "261130_abc-topic"
                (base_dir / "keyframes").mkdir(parents=True)
                (base_dir / "keyframes" / "beat-01.png").write_bytes(b"png")
                loc_dir = base_dir / "locales" / "en_us"
                (loc_dir / "audio").mkdir(parents=True)
                (loc_dir / "beats.json").write_text('{"beats": []}', encoding="utf-8")
                rem_dir = tmp_path / "rem"
                sync_project_assets(loc_dir, rem_dir, "261130_abc-topic/locales/en_us")
                self.assertTrue((rem_dir / "assets" / "active_project" / "keyframes" / "beat-01.png").exists())

                # Verify _send_video_with_fallback + localization buttons
                final_mp4 = base_dir / "renders" / "final.mp4"
                final_mp4.parent.mkdir(parents=True)
                final_mp4.write_bytes(b"fake-mp4")
                tg_mp4 = base_dir / "renders" / "final_tg.mp4"

                call_count = {"n": 0}
                async def fake_send_video(cid, vpath, caption=None, reply_markup=None):
                    call_count["n"] += 1
                    if call_count["n"] == 1:
                        return None
                    return {"message_id": 99}

                def fake_ffmpeg(cmd, capture_output=True):
                    tg_mp4.write_bytes(b"small-mp4")
                    return MagicMock(returncode=0)

                bot.tg.send_video = fake_send_video
                bot.tg.send_message = AsyncMock()
                with patch("subprocess.run", side_effect=fake_ffmpeg):
                    asyncio.run(bot._send_video_with_fallback(123, final_mp4, "cap", {"inline_keyboard": []}))
                self.assertEqual(call_count["n"], 2)

    def test_15_voiceover_retries_on_no_audio_received(self):
        """synthesize_beat must retry transient edge-tts failures and fall back to secondary locale voice."""
        from shared.scripts.generate_voiceover import synthesize_beat
        with tempfile.TemporaryDirectory() as tmp:
            out_mp3 = Path(tmp) / "beat-01.mp3"
            calls = []

            class FakeCommunicate:
                def __init__(self, text, voice, rate="+0%", pitch="+0Hz"):
                    self.voice = voice
                    calls.append(voice)

                async def save(self, path):
                    if self.voice == "en-US-AndrewNeural":
                        raise RuntimeError("No audio was received")
                    Path(path).write_bytes(b"mp3data")

            with patch("shared.scripts.generate_voiceover.edge_tts.Communicate", FakeCommunicate), \
                 patch("asyncio.sleep", AsyncMock()):
                asyncio.run(synthesize_beat("Hello world", "en-US-AndrewNeural", "+0%", "+0Hz", out_mp3))

            self.assertTrue(out_mp3.exists())
            self.assertEqual(calls.count("en-US-AndrewNeural"), 3)
            self.assertIn("en-US-BrianNeural", calls)

    def test_16_ensure_dated_slug_strips_trailing_date_and_gitignores_project(self):
        """ensure_dated_slug must move/prepend YYMMDD_ at start and ensure_project_gitignored must append to .gitignore."""
        import datetime as _dt
        from shared.editorial_bot.researcher import ensure_dated_slug, ensure_project_gitignored
        today_prefix = _dt.date.today().strftime("%y%m%d") + "_"

        self.assertEqual(ensure_dated_slug("tec_tv_black_friday_20261130"), f"{today_prefix}tec_tv_black_friday")
        self.assertEqual(ensure_dated_slug("261130_my-slug/locales/en_us"), "261130_my-slug/locales/en_us")

        with tempfile.TemporaryDirectory() as tmp:
            gi = Path(tmp) / ".gitignore"
            gi.write_text(".env\n", encoding="utf-8")
            ensure_project_gitignored("261130_my-slug", gitignore_path=gi)
            ensure_project_gitignored("261130_my-slug", gitignore_path=gi)  # idempotent
            content = gi.read_text(encoding="utf-8")
            self.assertEqual(content.count("projects/261130_my-slug/"), 1)

    def test_17_no_duplicate_trigger_approve_and_animate_and_serializes_minimax(self):
        """trigger_approve_and_animate must not be duplicated, must serialize MiniMax calls, and must deduplicate active tasks."""
        repo_root = Path(__file__).resolve().parents[1]
        bot_src = (repo_root / "shared" / "editorial_bot" / "bot.py").read_text(encoding="utf-8")
        self.assertEqual(bot_src.count("async def trigger_approve_and_animate("), 1)

        from shared.editorial_bot.bot import EditorialBotDaemon
        with tempfile.TemporaryDirectory() as tmp:
            tmp_projects = Path(tmp) / "projects"
            slug = "261130_test_minimax"
            pdir = tmp_projects / slug
            (pdir / "keyframes").mkdir(parents=True)
            (pdir / "clips").mkdir(parents=True)
            beats = [{"id": f"beat-{i:02d}"} for i in range(1, 4)]
            (pdir / "beats.json").write_text(json.dumps({"beats": beats}), encoding="utf-8")
            for b in beats:
                (pdir / "keyframes" / f"{b['id']}.png").write_bytes(b"png")

            with patch("shared.editorial_bot.bot.PROJECTS_DIR", tmp_projects), \
                 patch("shared.editorial_bot.agent_brain.EditorialAgentBrain.load_session"):
                bot = EditorialBotDaemon()
                bot.tg = MagicMock()
                bot.tg.send_message = AsyncMock(return_value={"message_id": 1})
                bot.tg.edit_message_text = AsyncMock()
                bot.tg.send_video = AsyncMock()
                bot.agent.save_session = MagicMock()
                bot.taste_engine.record_feedback = MagicMock()

                concurrent = 0
                max_concurrent = 0
                generated = []

                async def fake_generate(s, bid, on_progress=None):
                    nonlocal concurrent, max_concurrent
                    concurrent += 1
                    max_concurrent = max(max_concurrent, concurrent)
                    await asyncio.sleep(0.02)
                    out = pdir / "clips" / f"{bid}.mp4"
                    out.write_bytes(b"mp4data")
                    generated.append(bid)
                    concurrent -= 1
                    return out

                bot.video_pipeline.generate_minimax_clip = fake_generate

                async def run_scenario():
                    await bot.trigger_approve_and_animate(123, slug, "beat-01")
                    await bot.trigger_approve_and_animate(123, slug, "beat-01")  # duplicate while running
                    await bot.trigger_approve_and_animate(123, slug, "beat-02")
                    await bot.trigger_approve_and_animate(123, slug, "beat-03")
                    await asyncio.gather(*bot.active_clip_tasks.values())

                asyncio.run(run_scenario())
                self.assertEqual(max_concurrent, 1)
                self.assertEqual(generated, ["beat-01", "beat-02", "beat-03"])

    def test_18_resume_missing_approved_clips_and_status_report(self):
        """resume_missing_approved_clips must re-queue approved beats missing .mp4, and build_status_report must show per-beat & queue status."""
        from shared.editorial_bot.bot import EditorialBotDaemon
        with tempfile.TemporaryDirectory() as tmp:
            tmp_projects = Path(tmp) / "projects"
            slug = "261130_test_resume"
            pdir = tmp_projects / slug
            (pdir / "keyframes").mkdir(parents=True)
            (pdir / "clips").mkdir(parents=True)
            beats = [{"id": f"beat-{i:02d}"} for i in range(1, 6)]
            (pdir / "beats.json").write_text(json.dumps({"beats": beats}), encoding="utf-8")
            for b in beats:
                (pdir / "keyframes" / f"{b['id']}.png").write_bytes(b"png")
            (pdir / "clips" / "beat-05.mp4").write_bytes(b"x" * 2048)

            with patch("shared.editorial_bot.bot.PROJECTS_DIR", tmp_projects), \
                 patch("shared.editorial_bot.agent_brain.EditorialAgentBrain.load_session"):
                bot = EditorialBotDaemon()
                bot.active_project_slug = slug
                bot.current_state = "STAGE_5_KEYFRAMES"
                bot.approved_beats[slug] = {"beat-01", "beat-02", "beat-03", "beat-04", "beat-05"}
                bot.comfy.get_queue_status = AsyncMock(return_value={
                    "online": True, "running": 1, "pending": 2, "running_ids": ["a"], "pending_ids": ["b", "c"]
                })
                bot.tg = MagicMock()
                bot.tg.send_message = AsyncMock(return_value={"message_id": 1})
                bot.tg.edit_message_text = AsyncMock()
                bot.tg.send_video = AsyncMock()
                bot.agent.save_session = MagicMock()
                bot.taste_engine.record_feedback = MagicMock()

                report_before = asyncio.run(bot.build_status_report())
                self.assertIn("em execução: 1, na fila: 2", report_before)
                self.assertIn("Clipes MiniMax:</b> 1/5 prontos", report_before)
                self.assertIn("beat-05</code>: ✅ Clipe pronto", report_before)
                self.assertIn("beat-01</code>: ⚠️ Aprovado, clipe pendente", report_before)

                async def fake_generate(s, bid, on_progress=None):
                    out = pdir / "clips" / f"{bid}.mp4"
                    out.write_bytes(b"mp4data")
                    return out

                bot.video_pipeline.generate_minimax_clip = fake_generate

                async def run_resume():
                    resumed = await bot.resume_missing_approved_clips(123, slug)
                    if bot.active_clip_tasks:
                        await asyncio.gather(*bot.active_clip_tasks.values())
                    return resumed

                resumed = asyncio.run(run_resume())
                self.assertEqual(resumed, ["beat-01", "beat-02", "beat-03", "beat-04"])
                for i in range(1, 6):
                    self.assertTrue((pdir / "clips" / f"beat-{i:02d}.mp4").exists())

    def test_19_youtube_publish_idempotency_and_nonblocking_tasks(self):
        """handle_publish_youtube must prevent duplicate uploads (in-flight or already published) and run non-blocking."""
        from shared.editorial_bot.bot import EditorialBotDaemon
        with tempfile.TemporaryDirectory() as tmp:
            tmp_projects = Path(tmp) / "projects"
            slug_pt = "261130_test_yt"
            slug_en = "261130_test_yt/locales/en_us"
            for s in (slug_pt, slug_en):
                (tmp_projects / s / "renders").mkdir(parents=True)
                (tmp_projects / s / "beats.json").write_text('{"beats": []}', encoding="utf-8")
                (tmp_projects / s / "renders" / "final.mp4").write_bytes(b"mp4")

            # Pre-existing receipt for en_us -> must NOT re-upload
            (tmp_projects / slug_en / "youtube_publish.json").write_text(
                json.dumps({"video_id": "abc123", "url": "https://youtube.com/shorts/abc123", "title": "Already"}),
                encoding="utf-8",
            )

            with patch("shared.editorial_bot.bot.PROJECTS_DIR", tmp_projects), \
                 patch("shared.editorial_bot.bot.has_valid_credentials", return_value=True), \
                 patch("shared.editorial_bot.agent_brain.EditorialAgentBrain.load_session"):
                bot = EditorialBotDaemon()
                bot.tg = MagicMock()
                bot.tg.send_message = AsyncMock(return_value={"message_id": 1})
                bot.tg.edit_message_text = AsyncMock()

                uploads = []

                async def fake_upload(s, privacy_status="public", gemini_client=None, on_progress=None, force=False):
                    await asyncio.sleep(0.03)
                    uploads.append(s)
                    return {
                        "video_id": "new1", "url": "https://youtube.com/shorts/new1",
                        "title": "PT Video", "channel_name": "PT", "channel_handle": "@contechstobr"
                    }

                with patch("shared.editorial_bot.bot.upload_video_to_youtube", side_effect=fake_upload):
                    async def run_pub():
                        await bot.handle_publish_youtube(123, slug_pt)
                        await bot.handle_publish_youtube(123, slug_pt)  # duplicate while in-flight
                        await bot.handle_publish_youtube(123, slug_en)  # already published
                        if bot.active_publish_tasks:
                            await asyncio.gather(*bot.active_publish_tasks.values())

                    asyncio.run(run_pub())
                    self.assertEqual(uploads, [slug_pt])

    def test_20_callback_data_never_exceeds_64_bytes_and_resolves_statelessly(self):
        """Long slugs must produce <=64-byte Telegram callback_data and resolve back statelessly via PROJECTS_DIR."""
        from shared.editorial_bot.telegram_client import make_callback_data, resolve_callback_slug
        from shared.editorial_bot.bot import EditorialBotDaemon

        long_slug = "261130_retomada-da-pauta-vacina-terap-utica-co"
        very_long_slug = "261130_" + ("a" * 80) + "/locales/en_us"

        with tempfile.TemporaryDirectory() as tmp:
            tmp_projects = Path(tmp) / "projects"
            (tmp_projects / long_slug / "keyframes").mkdir(parents=True)
            (tmp_projects / long_slug / "keyframes" / "beat-01.png").write_bytes(b"png")
            (tmp_projects / long_slug / "beats.json").write_text(
                json.dumps({"beats": [{"id": "beat-01", "title": "T", "narration": "N"}]}),
                encoding="utf-8",
            )

            aliases = {}
            for slug in (long_slug, very_long_slug):
                for action, extra in [
                    ("kf_approve", ("beat-01",)),
                    ("kf_reroll", ("beat-01",)),
                    ("kf_edit", ("beat-01",)),
                    ("kf_versions", ("beat-01",)),
                    ("kf_rollback", ("beat-01", 12)),
                    ("start_video_render", ()),
                    ("loc_render", ("en_us",)),
                    ("approve_script", ()),
                    ("modify_script", ()),
                ]:
                    cb = make_callback_data(action, slug, *extra, aliases=aliases)
                    self.assertLessEqual(len(cb.encode("utf-8")), 64, f"Exceeded 64 bytes: {cb}")
                    token = cb.split(":")[1]
                    self.assertEqual(resolve_callback_slug(token, aliases=aliases), slug)

            # Stateless resolution without aliases dict using PROJECTS_DIR
            cb_kf = make_callback_data("kf_approve", long_slug, "beat-01")
            token = cb_kf.split(":")[1]
            self.assertEqual(resolve_callback_slug(token, aliases=None, projects_dir=tmp_projects), long_slug)

            # Short slug remains unaliased
            short_cb = make_callback_data("kf_approve", "261130_short", "beat-01")
            self.assertEqual(short_cb, "kf_approve:261130_short:beat-01")

            # Verify bot.handle_generate_keyframes sends valid <=64B buttons and resolves callback
            with patch("shared.editorial_bot.bot.PROJECTS_DIR", tmp_projects), \
                 patch("shared.editorial_bot.agent_brain.EditorialAgentBrain.load_session"), \
                 patch("shared.editorial_bot.agent_brain.EditorialAgentBrain.save_session"):
                bot = EditorialBotDaemon()
                bot.tg = MagicMock()
                bot.tg.send_message = AsyncMock(return_value={"message_id": 1})
                bot.tg.send_photo = AsyncMock(return_value={"message_id": 2})
                bot.tg.answer_callback_query = AsyncMock()
                bot.allowed_user_id = "123"

                async def fake_gen_all(s, on_keyframe_ready=None):
                    await on_keyframe_ready(
                        "beat-01", 1, 1,
                        tmp_projects / long_slug / "keyframes" / "beat-01.png",
                        {"id": "beat-01", "title": "T", "narration": "N"},
                    )

                bot.video_pipeline.generate_voiceover = AsyncMock(return_value=True)
                bot.video_pipeline.generate_all_keyframes = AsyncMock(side_effect=fake_gen_all)
                bot.video_pipeline.get_keyframe_versions = MagicMock(return_value={"versions": [1, 2], "active_version": 2})
                bot.video_pipeline.get_active_keyframe_prompt = MagicMock(return_value="prompt")
                bot.comfy.ensure_running = AsyncMock(return_value=True)
                bot.trigger_approve_and_animate = AsyncMock()

                async def run_flow():
                    await bot.handle_generate_keyframes(123, long_slug)
                    markup = bot.tg.send_photo.call_args.kwargs["reply_markup"]
                    approve_cb = markup["inline_keyboard"][0][0]["callback_data"]
                    for row in markup["inline_keyboard"]:
                        for btn in row:
                            self.assertLessEqual(len(btn["callback_data"].encode("utf-8")), 64)
                    # Simulate user tapping approve button
                    await bot.handle_callback_query({
                        "id": "cq1",
                        "from": {"id": 123},
                        "data": approve_cb,
                        "message": {"chat": {"id": 123}},
                    })

                asyncio.run(run_flow())
                bot.trigger_approve_and_animate.assert_awaited_once_with(123, long_slug, "beat-01")

    def test_21_send_photo_falls_back_on_button_data_invalid(self):
        """TelegramClient.send_photo must retry without reply_markup instead of dropping the photo on BUTTON_DATA_INVALID."""
        from shared.editorial_bot.telegram_client import TelegramClient

        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "beat-01.png"
            img.write_bytes(b"fake-png")

            tg = TelegramClient("fake-token")
            resp_400 = MagicMock(status_code=400, text='{"ok":false,"error_code":400,"description":"Bad Request: BUTTON_DATA_INVALID"}')
            resp_200 = MagicMock(status_code=200)
            resp_200.json.return_value = {"ok": True, "result": {"message_id": 99}}
            tg.client.post = AsyncMock(side_effect=[resp_400, resp_200])

            res = asyncio.run(tg.send_photo(123, img, caption="hi", reply_markup={"inline_keyboard": [[{"text": "x", "callback_data": "y" * 70}]]}))
            self.assertEqual(res, {"message_id": 99})
            self.assertEqual(tg.client.post.await_count, 2)
            self.assertNotIn("reply_markup", tg.client.post.call_args_list[1].kwargs["data"])

    def test_22_generate_narration_only_preserves_keyframes_and_sends_audio(self):
        """generate_narration_only must regenerate only audio, send it to Telegram, and leave keyframes/clips intact."""
        from shared.editorial_bot.bot import EditorialBotDaemon

        with tempfile.TemporaryDirectory() as tmp:
            tmp_projects = Path(tmp) / "projects"
            slug = "261201_narration_only"
            pdir = tmp_projects / slug
            (pdir / "keyframes").mkdir(parents=True)
            (pdir / "clips").mkdir(parents=True)
            (pdir / "audio").mkdir(parents=True)
            (pdir / "keyframes" / "beat-01.png").write_bytes(b"orig-png")
            (pdir / "clips" / "beat-01.mp4").write_bytes(b"orig-mp4")
            (pdir / "audio" / "beat-01.mp3").write_bytes(b"new-mp3")
            (pdir / "beats.json").write_text(json.dumps({"beats": [{"id": "beat-01", "title": "T"}]}), encoding="utf-8")

            with patch("shared.editorial_bot.bot.PROJECTS_DIR", tmp_projects), \
                 patch("shared.editorial_bot.agent_brain.EditorialAgentBrain.load_session"), \
                 patch("shared.editorial_bot.agent_brain.EditorialAgentBrain.save_session"):
                bot = EditorialBotDaemon()
                bot.active_project_slug = slug
                bot.approved_beats[slug] = {"beat-01"}
                bot.tg = MagicMock()
                bot.tg.send_message = AsyncMock(return_value={"message_id": 1})
                bot.tg.send_audio = AsyncMock(return_value={"message_id": 2})
                bot.video_pipeline.generate_voiceover = AsyncMock(return_value=True)
                full_mp3 = pdir / "audio" / "full_narration.mp3"
                full_mp3.write_bytes(b"full-mp3")
                bot.video_pipeline.build_full_narration_mp3 = AsyncMock(return_value=full_mp3)
                bot.video_pipeline.generate_all_keyframes = AsyncMock()

                asyncio.run(bot.agent._dispatch_tool(123, "generate_narration_only", {}, bot))

                bot.video_pipeline.generate_voiceover.assert_awaited_once_with(slug)
                bot.video_pipeline.generate_all_keyframes.assert_not_called()
                bot.tg.send_audio.assert_awaited_once()
                self.assertEqual(bot.tg.send_audio.call_args.args[1], full_mp3)
                self.assertEqual((pdir / "keyframes" / "beat-01.png").read_bytes(), b"orig-png")
                self.assertEqual((pdir / "clips" / "beat-01.mp4").read_bytes(), b"orig-mp4")
                self.assertEqual(bot.approved_beats[slug], {"beat-01"})

    def test_23_context_snapshot_preserves_existing_artifacts_when_going_back(self):
        """Going back to update_script must preserve topic/angle/visual/approved_beats and report existing_artifacts."""
        from shared.editorial_bot.bot import EditorialBotDaemon

        with tempfile.TemporaryDirectory() as tmp:
            tmp_projects = Path(tmp) / "projects"
            slug = "261201_backtrack"
            pdir = tmp_projects / slug
            (pdir / "keyframes").mkdir(parents=True)
            (pdir / "clips").mkdir(parents=True)
            (pdir / "audio").mkdir(parents=True)
            (pdir / "keyframes" / "beat-01.png").write_bytes(b"png")
            (pdir / "clips" / "beat-01.mp4").write_bytes(b"mp4")
            (pdir / "clips" / "beat-01_ramped.mp4").write_bytes(b"ramped")
            (pdir / "audio" / "beat-01.mp3").write_bytes(b"mp3")
            (pdir / "beats.json").write_text(json.dumps({"beats": [{"id": "beat-01", "title": "Beat 1", "duration_est_sec": 10}]}), encoding="utf-8")

            with patch("shared.editorial_bot.bot.PROJECTS_DIR", tmp_projects), \
                 patch("shared.editorial_bot.agent_brain.PROJECTS_DIR", tmp_projects), \
                 patch("shared.editorial_bot.agent_brain.EditorialAgentBrain.load_session"), \
                 patch("shared.editorial_bot.agent_brain.EditorialAgentBrain.save_session"):
                bot = EditorialBotDaemon()
                bot.active_project_slug = slug
                bot.active_topic = {"id": "t1", "slug": slug, "title": "Vacina"}
                bot.active_angle = {"id": "a1", "title": "Angulo"}
                bot.active_visual = {"id": "v1", "title": "Visual"}
                bot.approved_beats[slug] = {"beat-01"}
                bot.tg = MagicMock()
                bot.tg.send_message = AsyncMock(return_value={"message_id": 1})
                bot.send_script_result = AsyncMock()
                bot.researcher.generate_beats_and_script = AsyncMock(return_value={"telegram_messages": ["ok"], "markup": None})

                asyncio.run(bot.agent._dispatch_tool(123, "update_script", {"custom_notes": "ajusta beat 1"}, bot))

                self.assertEqual(bot.current_state, "STAGE_4_SCRIPT")
                self.assertEqual(bot.active_project_slug, slug)
                self.assertEqual(bot.approved_beats[slug], {"beat-01"})
                snap = json.loads(bot.agent._build_context_snapshot(bot))
                self.assertEqual(snap["existing_artifacts"]["keyframes"], ["beat-01"])
                self.assertEqual(snap["existing_artifacts"]["clips"], ["beat-01"])
                self.assertEqual(snap["existing_artifacts"]["audio"], ["beat-01.mp3"])
                self.assertEqual(snap["active_topic"]["title"], "Vacina")

    def test_24_send_audio_falls_back_on_button_data_invalid(self):
        """TelegramClient.send_audio must retry without reply_markup on BUTTON_DATA_INVALID."""
        from shared.editorial_bot.telegram_client import TelegramClient

        with tempfile.TemporaryDirectory() as tmp:
            mp3 = Path(tmp) / "full_narration.mp3"
            mp3.write_bytes(b"fake-mp3")
            tg = TelegramClient("fake-token")
            resp_400 = MagicMock(status_code=400, text='{"ok":false,"error_code":400,"description":"Bad Request: BUTTON_DATA_INVALID"}')
            resp_200 = MagicMock(status_code=200)
            resp_200.json.return_value = {"ok": True, "result": {"message_id": 77}}
            tg.client.post = AsyncMock(side_effect=[resp_400, resp_200])

            res = asyncio.run(tg.send_audio(123, mp3, caption="audio", reply_markup={"inline_keyboard": [[{"text": "x", "callback_data": "y" * 70}]]}))
            self.assertEqual(res, {"message_id": 77})
            self.assertEqual(tg.client.post.await_count, 2)
            self.assertNotIn("reply_markup", tg.client.post.call_args_list[1].kwargs["data"])

    def test_25_patch_beat_text_surgical_preserves_other_beats(self):
        """patch_beat_text must modify only the target beat text fields and leave other beats/prompts intact."""
        from shared.editorial_bot import researcher as res_mod

        with tempfile.TemporaryDirectory() as tmp:
            proj_root = Path(tmp)
            slug = "261130_test-vacina"
            (proj_root / slug).mkdir(parents=True)
            beats_payload = {
                "project": slug,
                "title": "Vacina EBV",
                "beats": [
                    {
                        "id": "beat-01",
                        "tag": "TAG1",
                        "title": "T1",
                        "subtitle": "S1",
                        "pills": ["P1"],
                        "narration": "Texto original beat 1.",
                        "scene_description": "FLUX1",
                        "minimax_prompt": "MM1",
                    },
                    {
                        "id": "beat-04",
                        "tag": "TAG4",
                        "title": "T4",
                        "subtitle": "S4",
                        "pills": ["P4"],
                        "narration": "Parceria com o Hospital A.C.Camargo no Brasil.",
                        "scene_description": "FLUX4",
                        "minimax_prompt": "MM4",
                    },
                ],
            }
            (proj_root / slug / "beats.json").write_text(json.dumps(beats_payload, ensure_ascii=False), encoding="utf-8")

            fake_resp = MagicMock()
            fake_resp.text = json.dumps({
                "tag": "TAG4",
                "title": "T4",
                "subtitle": "S4",
                "pills": ["P4"],
                "narration": "Parceria com o Hospital A C Camargo no Brasil.",
            })
            fake_client = MagicMock()
            fake_client.models.generate_content.return_value = fake_resp

            with patch.object(res_mod, "PROJECTS_DIR", proj_root):
                r = res_mod.EditorialResearcher.__new__(res_mod.EditorialResearcher)
                r.gemini_client = fake_client
                out = asyncio.run(r.patch_beat_text(slug, "beat-04", "Cambiar A.C.Camargo por A C Camargo"))

            self.assertEqual(out["beat_id"], "beat-04")
            saved = json.loads((proj_root / slug / "beats.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["beats"][0]["narration"], "Texto original beat 1.")
            self.assertEqual(saved["beats"][1]["narration"], "Parceria com o Hospital A C Camargo no Brasil.")
            self.assertEqual(saved["beats"][1]["scene_description"], "FLUX4")
            self.assertEqual(saved["beats"][1]["minimax_prompt"], "MM4")

    def test_26_skip_to_visuals_button_and_callback_preserve_assets(self):
        """send_script_result must append Skip button when visuals exist, and skip_to_visuals must preserve them."""
        from shared.editorial_bot import bot as bot_mod

        with tempfile.TemporaryDirectory() as tmp:
            proj_root = Path(tmp)
            slug = "261130_test-skip"
            (proj_root / slug / "keyframes").mkdir(parents=True)
            (proj_root / slug / "keyframes" / "beat-01.png").write_bytes(b"png")

            with patch.object(bot_mod, "PROJECTS_DIR", proj_root):
                b = bot_mod.EditorialBotDaemon.__new__(bot_mod.EditorialBotDaemon)
                b.active_project_slug = slug
                b.is_authorized = lambda uid: True
                b.agent = MagicMock()
                b.tg = MagicMock()
                b.tg.send_message = AsyncMock(return_value={"message_id": 1})
                b.tg.answer_callback_query = AsyncMock()
                b.video_pipeline = MagicMock()
                b.video_pipeline.generate_voiceover = AsyncMock()
                b.send_keyframe_summary = AsyncMock()
                b._resolve_slug = lambda s: s

                asyncio.run(b.send_script_result(123, {
                    "slug": slug,
                    "telegram_messages": ["Roteiro pronto"],
                    "markup": {"inline_keyboard": [[{"text": "✅ Gerar", "callback_data": f"approve_script:{slug}"}]]},
                }))
                sent_markup = b.tg.send_message.call_args.kwargs["reply_markup"]
                callbacks = [btn["callback_data"] for row in sent_markup["inline_keyboard"] for btn in row]
                self.assertIn(f"skip_to_visuals:{slug}", callbacks)

                asyncio.run(b.handle_callback_query({
                    "id": "cq1",
                    "from": {"id": 123},
                    "message": {"chat": {"id": 123}},
                    "data": f"skip_to_visuals:{slug}",
                }))
                b.video_pipeline.generate_voiceover.assert_awaited_once_with(slug)
                b.send_keyframe_summary.assert_awaited_once_with(123, slug)

    def test_27_update_project_date_and_rerender_localizes_and_preserves(self):
        """update_project_date_and_rerender must update creation_date across locales, preserve assets, and localize date_badge."""
        from shared.editorial_bot import agent_brain as ab_mod
        from shared.editorial_bot import project_compiler as pc_mod

        with tempfile.TemporaryDirectory() as tmp:
            proj_root = Path(tmp)
            rem_root = Path(tmp) / "remotion"
            slug = "261130_test-date"
            for sub, lang in [(slug, "pt-BR"), (f"{slug}/locales/en_us", "en-US"), (f"{slug}/locales/es_mx", "es-MX")]:
                pdir = proj_root / sub
                (pdir / "keyframes").mkdir(parents=True, exist_ok=True)
                (pdir / "keyframes" / "beat-01.png").write_bytes(b"keep-me")
                (pdir / "beats.json").write_text(json.dumps({
                    "project": sub,
                    "language": lang,
                    "title": "Test",
                    "beats": [{"id": "beat-01", "tag": "T", "title": "H", "subtitle": "S", "narration": "N", "pills": []}],
                }), encoding="utf-8")

            with patch.object(ab_mod, "PROJECTS_DIR", proj_root), patch.object(pc_mod, "PROJECTS_DIR", proj_root), patch.object(pc_mod, "REMOTION_DIR", rem_root):
                bot = MagicMock()
                bot.active_project_slug = slug
                bot.tg = MagicMock()
                bot.tg.send_message = AsyncMock()
                bot.handle_render_video = AsyncMock()
                brain = ab_mod.EditorialAgentBrain.__new__(ab_mod.EditorialAgentBrain)
                brain.history = []

                asyncio.run(brain._dispatch_tool(123, "update_project_date_and_rerender", {"date_iso": "2026-12-01", "locales": "all", "rerender": True}, bot))

                self.assertEqual(bot.handle_render_video.await_count, 3)
                self.assertTrue((proj_root / slug / "keyframes" / "beat-01.png").exists())
                pt_data = pc_mod.compile_project_data(slug)
                en_data = pc_mod.compile_project_data(f"{slug}/locales/en_us")
                es_data = pc_mod.compile_project_data(f"{slug}/locales/es_mx")
                self.assertEqual(pt_data["creation_date"], "01 DEZ 2026")
                self.assertEqual(en_data["creation_date"], "DEC 01, 2026")
                self.assertEqual(es_data["creation_date"], "01 DIC 2026")

    def test_28_select_angle_generates_script_before_visuals(self):
        """handle_select_angle must generate the fixed 5-beat script first, then propose 3 visuals mapped to it."""
        from shared.editorial_bot import bot as bot_mod

        with tempfile.TemporaryDirectory() as tmp:
            proj_root = Path(tmp)
            slug = "261210_script-first"
            with patch.object(bot_mod, "PROJECTS_DIR", proj_root):
                b = bot_mod.EditorialBotDaemon.__new__(bot_mod.EditorialBotDaemon)
                b.active_topic = {"id": "t1", "slug": slug, "title": "Tema"}
                b.active_project_slug = slug
                b.current_angles = {"a1": {"id": "a1", "title": "Enfoque 1", "focus": "Foco"}}
                b.current_visuals = {}
                b.approved_beats = {}
                b.agent = MagicMock()
                b.tg = MagicMock()
                b.tg.send_message = AsyncMock(return_value={"message_id": 1})
                b.send_script_result = AsyncMock()

                call_order = []

                async def fake_gen_script(**kwargs):
                    call_order.append(("script", kwargs.get("visual")))
                    return {
                        "slug": slug,
                        "telegram_messages": ["Roteiro"],
                        "markup": None,
                        "beats": [{"id": "beat-01", "title": "B1", "narration": "Texto 1"}],
                    }

                async def fake_gen_visuals(topic, angle, beats_brief=None):
                    call_order.append(("visuals", beats_brief))
                    return [{"id": "visual_1", "title": "V1", "aesthetic": "A1", "beats_preview": []}]

                b.researcher = MagicMock()
                b.researcher.generate_beats_and_script = AsyncMock(side_effect=fake_gen_script)
                b.researcher.generate_visual_options = AsyncMock(side_effect=fake_gen_visuals)

                asyncio.run(b.handle_select_angle(123, "a1"))

                self.assertEqual(call_order[0], ("script", None))
                self.assertEqual(call_order[1][0], "visuals")
                self.assertEqual(call_order[1][1], [{"id": "beat-01", "title": "B1", "narration": "Texto 1"}])
                b.send_script_result.assert_awaited_once()
                self.assertEqual(b.current_state, "STAGE_3_VISUALS")

    def test_29_modified_keyframe_invalidates_stale_clip_and_busts_comfy_cache(self):
        """Rerolling a keyframe must delete stale clips, sync beats.json flux_prompt, and use hashed ComfyUI input names."""
        from shared.editorial_bot import video_pipeline as vp_mod
        from shared.editorial_bot import comfyui_client as cc_mod

        with tempfile.TemporaryDirectory() as tmp:
            proj_root = Path(tmp) / "projects"
            comfy_dir = Path(tmp) / "comfy"
            slug = "261210_kf-sync"
            pdir = proj_root / slug
            (pdir / "keyframes").mkdir(parents=True)
            (pdir / "clips").mkdir(parents=True)
            (pdir / "keyframes" / "beat-01.png").write_bytes(b"v1-bytes")
            (pdir / "clips" / "beat-01.mp4").write_bytes(b"stale-clip")
            (pdir / "beats.json").write_text(json.dumps({
                "beats": [{"id": "beat-01", "scene_description": "old scene", "flux_prompt": "old prompt"}]
            }), encoding="utf-8")

            with patch.object(vp_mod, "PROJECTS_DIR", proj_root), patch.object(cc_mod, "COMFYUI_DIR", comfy_dir):
                vp = vp_mod.VideoPipelineRunner.__new__(vp_mod.VideoPipelineRunner)
                vp.comfy_client = MagicMock()

                async def fake_gen_img(prompt, output_file, **kwargs):
                    output_file.write_bytes(b"v2-modified-bytes")
                    return True

                vp.comfy_client.generate_image = AsyncMock(side_effect=fake_gen_img)
                vp._resolve_geo_reference = AsyncMock(return_value=None)

                out = asyncio.run(vp.generate_single_keyframe(slug, "beat-01", prompt_override="full-bleed 9:16 modified paper scene"))
                self.assertTrue(out and out.exists())
                self.assertFalse((pdir / "clips" / "beat-01.mp4").exists())
                updated_beats = json.loads((pdir / "beats.json").read_text(encoding="utf-8"))
                self.assertIn("modified paper scene", updated_beats["beats"][0]["flux_prompt"])

                # Verify ComfyUIClient uses a content-hashed input filename
                import hashlib
                expected_hash = hashlib.md5(b"v2-modified-bytes").hexdigest()[:8]
                cc = cc_mod.ComfyUIClient("http://127.0.0.1:8188")
                cc.ensure_running = AsyncMock(return_value=True)
                mock_client = MagicMock()
                mock_client.post = AsyncMock(return_value=MagicMock(status_code=500, text="stop"))
                mock_cm = MagicMock()
                mock_cm.__aenter__ = AsyncMock(return_value=mock_client)
                mock_cm.__aexit__ = AsyncMock(return_value=False)
                with patch.object(cc_mod.httpx, "AsyncClient", return_value=mock_cm):
                    asyncio.run(cc.generate_minimax_clip(out, "prompt", pdir / "clips" / "beat-01.mp4"))
                copied_files = [p.name for p in (comfy_dir / "input").glob("*.png")]
                self.assertEqual(copied_files, [f"{slug}_beat-01_{expected_hash}.png"])

    def test_30_update_minimax_prompt_passes_flux_prompt_and_keyframe_image(self):
        """update_minimax_prompt_and_animate must pass active flux_prompt, beat context, and <Picture 1> image."""
        from shared.editorial_bot import agent_brain as ab_mod

        with tempfile.TemporaryDirectory() as tmp:
            proj_root = Path(tmp)
            slug = "261210_mm-ctx"
            pdir = proj_root / slug
            (pdir / "keyframes").mkdir(parents=True)
            (pdir / "keyframes" / "beat-01.png").write_bytes(b"png-data")
            (pdir / "beats.json").write_text(json.dumps({
                "beats": [{
                    "id": "beat-01",
                    "title": "Titulo 1",
                    "narration": "Locucao 1",
                    "scene_description": "Cena 1",
                    "minimax_prompt": "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\n\nintegrated_multimodal_description: [Shot 1] old\noverall_soundscape: N/A\nnon_diegetic_music: N/A",
                }]
            }), encoding="utf-8")

            with patch.object(ab_mod, "PROJECTS_DIR", proj_root):
                bot = MagicMock()
                bot.active_project_slug = slug
                bot.tg = MagicMock()
                bot.tg.send_message = AsyncMock()
                bot.video_pipeline = MagicMock()
                bot.video_pipeline.get_active_keyframe_prompt.return_value = "ACTIVE FLUX PROMPT"
                bot.video_pipeline.get_keyframe_versions.return_value = {"active_version": 2, "versions": [{"version": 1, "prompt": "OLD FLUX PROMPT"}, {"version": 2, "prompt": "ACTIVE FLUX PROMPT"}]}
                bot.researcher = MagicMock()
                bot.researcher.modify_minimax_prompt = AsyncMock(return_value="For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\n\nintegrated_multimodal_description: [Shot 1] updated\noverall_soundscape: N/A\nnon_diegetic_music: N/A")

                brain = ab_mod.EditorialAgentBrain.__new__(ab_mod.EditorialAgentBrain)
                brain.history = []
                asyncio.run(brain._dispatch_tool(123, "update_minimax_prompt_and_animate", {"beat_id": "beat-01", "motion_instruction": "move hand left", "reanimate_now": False}, bot))

                kwargs = bot.researcher.modify_minimax_prompt.call_args.kwargs
                self.assertEqual(kwargs["flux_prompt"], "ACTIVE FLUX PROMPT")
                self.assertEqual(kwargs["previous_flux_prompt"], "OLD FLUX PROMPT")
                self.assertEqual(kwargs["beat_context"]["title"], "Titulo 1")
                self.assertEqual(kwargs["keyframe_image_path"], pdir / "keyframes" / "beat-01.png")

    def test_31_sources_block_rejects_generic_homepages_and_includes_article_url(self):
        """Social captions must drop generic root homepages and keep real specific article URLs."""
        from shared.editorial_bot import youtube_publisher as yp_mod

        beats_data = {
            "source_url": "https://g1.globo.com/ciencia/noticia/2026/12/10/descoberta-real.ghtml",
            "sources": [
                "🏛️ NASA — https://www.nasa.gov/",
                "🔬 Nature — https://www.nature.com/articles/d41586-026-00001-x",
                "🏛️ Generico — dominio.org",
            ],
        }
        with patch.object(yp_mod, "_probe_url_sync", side_effect=lambda u: u):
            block = asyncio.run(yp_mod._build_verified_sources_block(beats_data, "es_mx"))

        self.assertIn("https://g1.globo.com/ciencia/noticia/2026/12/10/descoberta-real.ghtml", block)
        self.assertIn("https://www.nature.com/articles/d41586-026-00001-x", block)
        self.assertNotIn("https://www.nasa.gov/", block)
        self.assertNotIn("dominio.org", block)

    def test_32_news_curator_expands_world_feeds_and_excludes_seen_titles(self):
        """NewsCurator must cover global world events, filter excluded titles, and include a More News button."""
        from shared.editorial_bot.news_curator import FEEDS, NewsCurator

        self.assertGreaterEqual(len(FEEDS), 8)
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
            curator = NewsCurator()
        fake_news = [
            {"title": "Old Seen Crisis In Europe", "snippet": "...", "source": "BBC", "region": "Global", "pubDate": "", "link": "https://a"},
            {"title": "Fresh Global Energy Breakthrough", "snippet": "...", "source": "Reuters", "region": "Global", "pubDate": "", "link": "https://b"},
            {"title": "New Ocean Cable Treaty Signed", "snippet": "...", "source": "BBC", "region": "Global", "pubDate": "", "link": "https://c"},
            {"title": "Major Grid Battery Rollout", "snippet": "...", "source": "NPR", "region": "Global", "pubDate": "", "link": "https://d"},
            {"title": "New Satellite Launch Confirmed", "snippet": "...", "source": "BBC", "region": "Global", "pubDate": "", "link": "https://e"},
            {"title": "Quantum Chip Fabrication Test", "snippet": "...", "source": "BBC", "region": "Global", "pubDate": "", "link": "https://f"},
            {"title": "Deep Sea Mining Moratorium Vote", "snippet": "...", "source": "Guardian", "region": "Global", "pubDate": "", "link": "https://g"},
        ]
        curator.fetch_real_news = AsyncMock(return_value=fake_news)
        fake_resp = MagicMock()
        fake_resp.text = json.dumps([
            {"id": "topic_1", "slug": "world-energy", "title": "Fresh Global Energy Breakthrough", "summary": "S1", "viral_stats": "V1", "source_link": "https://b"},
            {"id": "topic_2", "slug": "world-cable", "title": "New Ocean Cable Treaty Signed", "summary": "S2", "viral_stats": "V2", "source_link": "https://c"},
            {"id": "topic_3", "slug": "world-grid", "title": "Major Grid Battery Rollout", "summary": "S3", "viral_stats": "V3", "source_link": "https://d"},
        ])
        curator.gemini_client = MagicMock()
        curator.gemini_client.models.generate_content.return_value = fake_resp

        props = asyncio.run(curator.get_yesterday_news_proposals(excluded_titles=["Old Seen Crisis In Europe"]))
        self.assertEqual(len(props), 3)
        prompt_sent = curator.gemini_client.models.generate_content.call_args.kwargs["contents"]
        self.assertIn("Old Seen Crisis In Europe", prompt_sent)
        self.assertNotIn('"title": "Old Seen Crisis In Europe"', prompt_sent)

        msg = curator.format_proposals_message(props)
        callbacks = [btn["callback_data"] for row in msg["reply_markup"]["inline_keyboard"] for btn in row]
        self.assertIn("cmd:more_news", callbacks)

    def test_33_script_approval_gates_parallel_audio_and_general_visuals(self):
        """Approving script must trigger audio + general-only visual directions in parallel."""
        from shared.editorial_bot.bot import EditorialBotDaemon

        with tempfile.TemporaryDirectory() as tmp:
            tmp_projects = Path(tmp)
            slug = "261215_test-flow"
            pdir = tmp_projects / slug
            (pdir / "audio").mkdir(parents=True)
            (pdir / "beats.json").write_text(json.dumps({
                "title": "Tema Teste",
                "beats": [{"id": "beat-01", "title": "B1", "narration": "Texto 1", "duration_est_sec": 6.0}],
            }), encoding="utf-8")

            with patch("shared.editorial_bot.bot.PROJECTS_DIR", tmp_projects), \
                 patch("shared.editorial_bot.agent_brain.SESSION_FILE", Path(tmp) / "sess.json"):
                bot = EditorialBotDaemon()
                bot.active_topic = {"slug": slug, "title": "Tema Teste"}
                bot.active_angle = {"id": "angle_1", "title": "Angulo", "focus": "Foco"}
                bot.tg = MagicMock()
                bot.tg.send_message = AsyncMock(return_value={"message_id": 1})
                bot.tg.send_audio = AsyncMock(return_value={"message_id": 2})
                bot.video_pipeline.generate_voiceover = AsyncMock(return_value=True)
                bot.video_pipeline.build_full_narration_mp3 = AsyncMock(return_value=None)
                bot.researcher.generate_visual_options = AsyncMock(return_value=[
                    {"id": "visual_1", "title": "V1", "aesthetic": "Estetica 1", "palette": "Azul"},
                    {"id": "visual_2", "title": "V2", "aesthetic": "Estetica 2", "palette": "Verde"},
                    {"id": "visual_3", "title": "V3", "aesthetic": "Estetica 3", "palette": "Cinza"},
                ])

                asyncio.run(bot.handle_approve_script_and_start_visuals(123, slug))
                bot.video_pipeline.generate_voiceover.assert_awaited_once_with(slug)
                bot.researcher.generate_visual_options.assert_awaited_once()
                self.assertTrue(bot.researcher.generate_visual_options.call_args.kwargs.get("general_only"))
                self.assertEqual(bot.current_state, "STAGE_3_VISUALS")

    def test_34_beat_visual_approval_triggers_single_keyframe_and_hides_prompt(self):
        """Keyframes must show animation summary, hide full prompt by default, and expose kf_show_prompt button."""
        from shared.editorial_bot.bot import EditorialBotDaemon

        with tempfile.TemporaryDirectory() as tmp:
            tmp_projects = Path(tmp)
            slug = "261215_test-kf"
            pdir = tmp_projects / slug
            (pdir / "keyframes").mkdir(parents=True)
            img = pdir / "keyframes" / "beat-01.png"
            img.write_bytes(b"fake-png")
            (pdir / "beats.json").write_text(json.dumps({
                "beats": [{
                    "id": "beat-01",
                    "title": "Beat Um",
                    "narration": "Narracao do beat um.",
                    "duration_est_sec": 7.0,
                    "animation_summary": "A mao segura o contrato sobre a mesa enquanto a luz pisca.",
                    "flux_prompt": "SECRET FULL FLUX PROMPT",
                }],
            }), encoding="utf-8")

            with patch("shared.editorial_bot.bot.PROJECTS_DIR", tmp_projects), \
                 patch("shared.editorial_bot.agent_brain.SESSION_FILE", Path(tmp) / "sess.json"):
                bot = EditorialBotDaemon()
                bot.tg = MagicMock()
                bot.tg.send_photo = AsyncMock(return_value={"message_id": 10})
                bot.tg.send_message = AsyncMock(return_value={"message_id": 11})

                ok = asyncio.run(bot.send_keyframe_to_chat(123, slug, "beat-01", 1, 5, img, {
                    "id": "beat-01",
                    "title": "Beat Um",
                    "narration": "Narracao do beat um.",
                    "duration_est_sec": 7.0,
                    "animation_summary": "A mao segura o contrato sobre a mesa enquanto a luz pisca.",
                }))
                self.assertTrue(ok)
                caption = bot.tg.send_photo.call_args.kwargs["caption"]
                markup = bot.tg.send_photo.call_args.kwargs["reply_markup"]
                self.assertIn("Animação proposta (~6s):", caption)
                callbacks = [btn["callback_data"] for row in markup["inline_keyboard"] for btn in row]
                self.assertTrue(any("kf_show_prompt:" in cb for cb in callbacks))
                # Full prompt must NOT be auto-sent as a separate message
                bot.tg.send_message.assert_not_awaited()

    def test_35_minimax_uses_6s_for_dialogue_over_5s_and_5s_otherwise(self):
        """MiniMax must use 144 frames (6s) when beat dialogue > 5s and 124 frames (5.16s) when <= 5s."""
        from shared.editorial_bot import video_pipeline as vp_mod

        with tempfile.TemporaryDirectory() as tmp:
            tmp_projects = Path(tmp)
            slug = "261215_test-dur"
            pdir = tmp_projects / slug
            (pdir / "keyframes").mkdir(parents=True)
            (pdir / "clips").mkdir(parents=True)
            (pdir / "keyframes" / "beat-01.png").write_bytes(b"png1")
            (pdir / "keyframes" / "beat-02.png").write_bytes(b"png2")
            (pdir / "beats.json").write_text(json.dumps({
                "beats": [
                    {"id": "beat-01", "duration_est_sec": 4.5, "scene_description": "A"},
                    {"id": "beat-02", "duration_est_sec": 8.0, "scene_description": "B"},
                ],
            }), encoding="utf-8")

            with patch.object(vp_mod, "PROJECTS_DIR", tmp_projects):
                runner = vp_mod.VideoPipelineRunner(comfy_client=MagicMock())
                runner.comfy_client.generate_minimax_clip = AsyncMock(return_value=True)

                asyncio.run(runner.generate_minimax_clip(slug, "beat-01"))
                self.assertEqual(runner.comfy_client.generate_minimax_clip.call_args.kwargs["length"], 124)

                asyncio.run(runner.generate_minimax_clip(slug, "beat-02"))
                self.assertEqual(runner.comfy_client.generate_minimax_clip.call_args.kwargs["length"], 144)

    def test_36_prompt_didactic_reviewer_rewrites_metaphors_to_literal(self):
        """PromptDidacticReviewer must review and update beat prompts/explanations before sending."""
        from shared.editorial_bot.prompt_reviewer import PromptDidacticReviewer

        fake_client = MagicMock()
        fake_resp = MagicMock()
        fake_resp.text = json.dumps([{
            "id": "beat-01",
            "visual_explanation_pt": "Um servidor desligado em um galpão enquanto um técnico desconecta o cabo.",
            "animation_summary": "O técnico puxa o cabo de energia do servidor.",
            "scene_description": "A technician unplugging a power cable from a dusty server rack in a dim room, 9:16",
            "minimax_prompt": "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\n\nintegrated_multimodal_description: [Shot 1] The technician pulls the power cable out of the server rack.\noverall_soundscape: N/A\nnon_diegetic_music: N/A",
        }])
        fake_client.models.generate_content.return_value = fake_resp

        reviewer = PromptDidacticReviewer(gemini_client=fake_client)
        reviewed = asyncio.run(reviewer.review_beats_visuals(
            "Startup falida",
            {"title": "Distopia realista", "aesthetic": "Luz fria"},
            [{"id": "beat-01", "narration": "A empresa fechou e vendeu os dados.", "scene_description": "Glowing brain melting into coins"}],
        ))
        self.assertIn("server", reviewed[0]["scene_description"])
        self.assertIn("técnico", reviewed[0]["visual_explanation_pt"])

    def test_37_more_pautas_and_strict_sci_tech_feeds(self):
        """NewsCurator must strictly focus on Science/Tech/Engineering and exclude seen links; bot must route 'hazme más pautas'."""
        from shared.editorial_bot.news_curator import FEEDS, NewsCurator
        from shared.editorial_bot import bot as bot_mod

        feed_names = " ".join(f["name"] for f in FEEDS)
        self.assertNotIn("Economia", feed_names)
        self.assertNotIn("(World)", feed_names)
        self.assertIn("Ciência", feed_names)
        self.assertIn("Tecnologia", feed_names)

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
            curator = NewsCurator()
        fake_news = [
            {"title": "Quantum Processor Milestone", "snippet": "...", "source": "MIT", "region": "Global", "pubDate": "", "link": "https://seen-link"},
            {"title": "Solid State Battery Density", "snippet": "...", "source": "IEEE", "region": "Global", "pubDate": "", "link": "https://b"},
            {"title": "Orbital Telescope Mirror", "snippet": "...", "source": "ScienceDaily", "region": "Global", "pubDate": "", "link": "https://c"},
            {"title": "Neuromorphic Chip Cooling", "snippet": "...", "source": "Ars", "region": "Global", "pubDate": "", "link": "https://d"},
            {"title": "Fusion Tokamak Magnet", "snippet": "...", "source": "BBC", "region": "Global", "pubDate": "", "link": "https://e"},
            {"title": "Photonic Interconnect Fabric", "snippet": "...", "source": "Google", "region": "Global", "pubDate": "", "link": "https://f"},
            {"title": "CRISPR Prime Editing Delivery", "snippet": "...", "source": "ScienceDaily", "region": "Global", "pubDate": "", "link": "https://g"},
        ]
        curator.fetch_real_news = AsyncMock(return_value=fake_news)
        fake_resp = MagicMock()
        fake_resp.text = json.dumps([
            {"id": "topic_1", "slug": "sci-battery", "title": "Solid State Battery Density", "summary": "S1", "viral_stats": "V1", "source_link": "https://b"},
        ])
        curator.gemini_client = MagicMock()
        curator.gemini_client.models.generate_content.return_value = fake_resp

        asyncio.run(curator.get_yesterday_news_proposals(excluded_links=["https://seen-link"]))
        prompt_sent = curator.gemini_client.models.generate_content.call_args.kwargs["contents"]
        self.assertNotIn("https://seen-link", prompt_sent)
        self.assertIn("ESTRITAMENTE de **Ciência, Tecnologia ou Engenharia**", prompt_sent)

        b = bot_mod.EditorialBotDaemon.__new__(bot_mod.EditorialBotDaemon)
        b.allowed_user_id = "123"
        b.current_state = "STAGE_1_TOPICS"
        b.handle_fetch_news = AsyncMock()
        b.agent = MagicMock()
        b.agent.process_message = AsyncMock()

        asyncio.run(b.handle_text_message({"chat": {"id": 123}, "from": {"id": 123}, "text": "hazme más pautas"}))
        asyncio.run(b.handle_text_message({"chat": {"id": 123}, "from": {"id": 123}, "text": "dame otras"}))
        self.assertEqual(b.handle_fetch_news.await_count, 2)
        b.agent.process_message.assert_not_awaited()

    def test_38_gnews_url_resolution_in_curator_and_publisher(self):
        """Google News wrapper URLs must be decoded to the real publisher URL in both NewsCurator and _probe_url_sync."""
        from shared.editorial_bot import news_curator as nc_mod
        from shared.editorial_bot import youtube_publisher as yp_mod

        html_sample = '<c-wiz data-n-a-sg="SIG123" data-n-a-ts="1700000000" data-n-a-id="CBMiTest"></c-wiz>'
        body = nc_mod._decode_gnews_batchexecute(html_sample)
        self.assertIsNotNone(body)
        self.assertIn("f.req=", body)

        batch_resp = ')]}\'\n[["wrb.fr","Fbv4je","[\\"garturlres\\",\\"https://aeroin.net/real-article/\\"]",null,null,null,"generic"]]'
        decoded = nc_mod._extract_garturlres(batch_resp)
        self.assertEqual(decoded, "https://aeroin.net/real-article/")

        gnews_url = "https://news.google.com/rss/articles/CBMiTest?oc=5"
        with patch.object(nc_mod, "resolve_real_url_sync", return_value="https://aeroin.net/real-article/") as mock_res:
            fake_resp = MagicMock()
            fake_resp.status = 200
            fake_resp.geturl.return_value = "https://aeroin.net/real-article/"
            fake_resp.read.return_value = b"<html><title>Real Article</title></html>"
            fake_resp.__enter__ = MagicMock(return_value=fake_resp)
            fake_resp.__exit__ = MagicMock(return_value=False)
            with patch("urllib.request.urlopen", return_value=fake_resp) as mock_open:
                final = yp_mod._probe_url_sync(gnews_url)
                self.assertEqual(final, "https://aeroin.net/real-article/")
                mock_res.assert_called_once()
                self.assertEqual(mock_open.call_args.args[0].full_url, "https://aeroin.net/real-article/")

    def test_39_reroll_uses_new_flow_and_clips_have_accept_reroll_buttons(self):
        """Keyframe reroll must use _deliver_single_keyframe_photo (no prompt dump) and generated clips must include accept/reroll buttons."""
        from shared.editorial_bot import bot as bot_mod

        with tempfile.TemporaryDirectory() as tmp:
            proj_root = Path(tmp)
            slug = "261218_test-reroll"
            pdir = proj_root / slug
            (pdir / "keyframes").mkdir(parents=True)
            (pdir / "clips").mkdir(parents=True)
            img = pdir / "keyframes" / "beat-02.png"
            img.write_bytes(b"png")
            clip = pdir / "clips" / "beat-02.mp4"
            clip.write_bytes(b"mp4")
            (pdir / "beats.json").write_text(json.dumps({
                "beats": [
                    {"id": "beat-01", "title": "B1", "narration": "N1", "animation_summary": "A1"},
                    {"id": "beat-02", "title": "B2", "narration": "N2", "animation_summary": "A2"},
                ]
            }), encoding="utf-8")

            with patch.object(bot_mod, "PROJECTS_DIR", proj_root):
                b = bot_mod.EditorialBotDaemon.__new__(bot_mod.EditorialBotDaemon)
                b.approved_beats = {slug: {"beat-02"}}
                b.approved_clips = {}
                b._slug_aliases = {}
                b.active_clip_tasks = {}
                b.clip_task_status = {}
                b._minimax_semaphore = asyncio.Semaphore(1)
                b.agent = MagicMock()
                b.taste_engine = MagicMock()
                b.tg = MagicMock()
                b.tg.send_message = AsyncMock(return_value={"message_id": 1})
                b.tg.edit_message_text = AsyncMock()
                b.tg.send_photo = AsyncMock(return_value={"message_id": 2})
                b.tg.send_video = AsyncMock(return_value={"message_id": 3})
                b.video_pipeline = MagicMock()
                b.video_pipeline.generate_single_keyframe = AsyncMock(return_value=img)
                b.video_pipeline.get_keyframe_versions.return_value = {"active_version": 2, "versions": [{"version": 1}, {"version": 2}]}
                b.video_pipeline.generate_minimax_clip = AsyncMock(return_value=clip)
                b.video_pipeline.last_minimax_error = ""

                asyncio.run(b.handle_reroll_keyframe(123, slug, "beat-02"))
                caption = b.tg.send_photo.call_args.kwargs["caption"]
                self.assertIn("Beat 2/2", caption)
                self.assertIn("Animação proposta", caption)
                self.assertIn("A2", caption)
                # Must not auto-dump the full FLUX prompt message
                sent_texts = [c.args[1] for c in b.tg.send_message.call_args_list]
                self.assertFalse(any("Prompt FLUX completo" in t for t in sent_texts))

                async def run_clip():
                    await b.trigger_approve_and_animate(123, slug, "beat-02")
                    await b.active_clip_tasks[(slug, "beat-02")]

                asyncio.run(run_clip())
                markup = b.tg.send_video.call_args.kwargs["reply_markup"]
                callbacks = [btn["callback_data"] for row in markup["inline_keyboard"] for btn in row]
                self.assertTrue(any("clip_approve:" in c for c in callbacks))
                self.assertTrue(any("clip_reroll:" in c for c in callbacks))

    def test_40_visual_qa_checks_anatomical_consistency(self):
        from types import SimpleNamespace
        from shared.editorial_bot.visual_qa_agent import VisualQAAgent, SnapshotFrame

        captured_prompts = []

        class _FakeModels:
            def generate_content(self, model, contents, config=None):
                captured_prompts.append(contents[-1])
                return SimpleNamespace(
                    text=json.dumps({
                        "score": 40,
                        "deal_breakers": ["Faltan dedos en la mano"],
                        "minor_issues": [],
                        "verdict": "REJECT",
                        "confidence": 0.95,
                        "observed_summary": "Mano con 4 dedos",
                        "matched_elements": [],
                        "missing_or_wrong": ["4 dedos en vez de 5"],
                        "actionable_fix": "Corregir mano a 5 dedos",
                        "root_cause": "KEYFRAME_BLOCKER",
                        "interval_deltas": [],
                        "interpreted_action": "Mano moviéndose",
                        "issues": ["Faltan dedos"],
                    })
                )

        fake_client = SimpleNamespace(models=_FakeModels())
        agent = VisualQAAgent(gemini_client=fake_client)

        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "kf.png"
            img.write_bytes(b"\x89PNG\r\n\x1a\n")
            snap2 = Path(tmp) / "snap2.png"
            snap2.write_bytes(b"\x89PNG\r\n\x1a\n")
            # Ensure max delta >= 0.25 by mocking compute_frame_delta_pct or passing 0.5 delta
            snaps = [
                SnapshotFrame(timestamp_sec=0.0, label="t=0.0s", path=img, delta_from_prev_pct=None),
                SnapshotFrame(timestamp_sec=1.0, label="t=1.0s", path=snap2, delta_from_prev_pct=1.2),
            ]
            beat = {"id": "beat-02", "title": "T", "narration": "N", "scene_description": "S"}
            res_kf = asyncio.run(agent.review_keyframe(img, beat, reference_style_image=snap2, style_block="Bauhaus paper-cut"))
            res_vid = asyncio.run(agent.review_video(snaps, beat))

        self.assertEqual(res_kf["verdict"], "REJECT")
        self.assertEqual(res_vid["verdict"], "REJECT")
        self.assertIn("anatomical_consistency", captured_prompts[0])
        self.assertIn("cross_beat_style_consistency", captured_prompts[0])
        self.assertIn("5 dedos", captured_prompts[0])
        self.assertIn("proporciones internas", captured_prompts[0])
        self.assertIn("escala relativa realista", captured_prompts[0])
        self.assertIn("Animales", captured_prompts[0])
        self.assertIn("Plantas", captured_prompts[0])
        self.assertIn("inconsistencias anatómicas", captured_prompts[1])
        self.assertIn("cambian de escala respecto a la mano", captured_prompts[1])

    def test_41_remotion_qa_agent_and_dialogue_synced_pills(self):
        from types import SimpleNamespace
        from shared.editorial_bot.project_compiler import build_timed_pills
        from shared.editorial_bot.remotion_qa_agent import RemotionQAAgent, apply_remotion_adjustments

        subtitles = [
            {"text": "Primeiro, a bateria dura semanas.", "start": 0, "end": 120},
            {"text": "Seus dados ficam dentro do aparelho.", "start": 120, "end": 260},
            {"text": "Sensores funcionam sem Wi-Fi.", "start": 260, "end": 400},
        ]
        pills = ["🔌 Bateria por semanas", "🔒 Dados dentro do aparelho", "🌾 Sensores sem Wi-Fi"]
        timed = build_timed_pills({}, pills, subtitles, audio_frames=400, beat_duration=435)
        self.assertEqual(len(timed), 3)
        self.assertEqual(timed[0]["cue_frame"], 8)  # clamped >= 8 for start=0
        self.assertEqual(timed[1]["cue_frame"], 120)
        self.assertEqual(timed[2]["cue_frame"], 260)

        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "p-rem"
            proj.mkdir(parents=True)
            beats_path = proj / "beats.json"
            beats_path.write_text(json.dumps({
                "beats": [{
                    "id": "beat-01",
                    "pills": pills,
                    "flux_prompt": "keep-flux",
                    "minimax_prompt": "keep-minimax",
                    "qa_image_approved": True,
                    "qa_video_approved": True,
                }]
            }), encoding="utf-8")

            changed = apply_remotion_adjustments(proj, [{
                "beat_id": "beat-01",
                "pill_cues": [12, 130, 270],
                "header_top": 145,
                "framing_y_offset": -30,
                "object_position": "center 40%",
                "camera_type": "zoom-in",
                "flux_prompt": "MUST_BE_IGNORED",
            }])
            self.assertTrue(changed)
            saved = json.loads(beats_path.read_text(encoding="utf-8"))["beats"][0]
            self.assertEqual(saved["pill_cues"], [12, 130, 270])
            self.assertEqual(saved["header_top"], 145)
            self.assertEqual(saved["framing_y_offset"], -30)
            self.assertEqual(saved["flux_prompt"], "keep-flux")
            self.assertEqual(saved["minimax_prompt"], "keep-minimax")

            # Test RemotionQAAgent.review_composition with mocked frames & Gemini
            vid = proj / "final.mp4"
            vid.write_bytes(b"mp4")
            snap = proj / "rem_beat-01_mid.png"
            snap.write_bytes(b"\x89PNG\r\n\x1a\n")

            captured_rem_prompts = []

            class _FakeModels:
                def generate_content(self, model, contents, config=None):
                    captured_rem_prompts.append(contents[-1])
                    return SimpleNamespace(text=json.dumps({
                        "verdict": "REJECT",
                        "issues": [{"beat_id": "beat-01", "category": "pill_dialogue_sync", "description": "Pills juntas"}],
                        "adjustments": [{"beat_id": "beat-01", "pill_cues": [12, 130, 270]}],
                    }))

            agent = RemotionQAAgent(gemini_client=SimpleNamespace(models=_FakeModels()))
            with patch("shared.editorial_bot.remotion_qa_agent.extract_remotion_beat_frames", return_value=[
                {"beat_id": "beat-01", "phase": "mid", "local_frame": 100, "timestamp_sec": 3.3, "path": snap}
            ]):
                res = asyncio.run(agent.review_composition(vid, {"fps": 30, "style_block": "Bauhaus", "beats": [{"id": "beat-01", "duration": 435, "pills": timed, "subtitles": subtitles}]}))
            self.assertEqual(res["verdict"], "REJECT")
            self.assertEqual(res["issues"][0]["category"], "pill_dialogue_sync")
            self.assertIn("style_consistency", captured_rem_prompts[0])

    def test_42_telegram_persistent_outbox_flushes_on_recovery(self):
        import httpx
        from shared.editorial_bot.telegram_client import TelegramClient

        with tempfile.TemporaryDirectory() as tmp:
            outbox_file = Path(tmp) / "telegram_outbox.json"
            audio_file = Path(tmp) / "beat-01.mp3"
            audio_file.write_bytes(b"ID3test")

            tg = TelegramClient("fake-token", outbox_path=outbox_file)

            async def fail_post(*args, **kwargs):
                raise httpx.ConnectError("[Errno 11001] getaddrinfo failed")

            tg.client.post = fail_post
            with patch("shared.editorial_bot.telegram_client.asyncio.sleep", new=AsyncMock()):
                res_msg = asyncio.run(tg.send_message(123, "Hola offline"))
                res_aud = asyncio.run(tg.send_audio(123, audio_file, caption="Audio offline"))
            self.assertIsNone(res_msg)
            self.assertIsNone(res_aud)
            self.assertTrue(outbox_file.exists())
            queued = json.loads(outbox_file.read_text(encoding="utf-8"))
            self.assertEqual([q["kind"] for q in queued], ["message", "audio"])

            # Simulate restart + internet recovery
            tg2 = TelegramClient("fake-token", outbox_path=outbox_file)
            posted_urls = []

            async def ok_post(url, *args, **kwargs):
                posted_urls.append(url)
                return MagicMock(status_code=200, json=lambda: {"ok": True, "result": {"message_id": 99}})

            async def ok_get(url, *args, **kwargs):
                return MagicMock(status_code=200, json=lambda: {"ok": True, "result": []})

            tg2.client.post = ok_post
            tg2.client.get = ok_get
            asyncio.run(tg2.get_updates())

            self.assertEqual(len(posted_urls), 2)
            self.assertTrue(posted_urls[0].endswith("/sendMessage"))
            self.assertTrue(posted_urls[1].endswith("/sendAudio"))
            self.assertEqual(json.loads(outbox_file.read_text(encoding="utf-8")), [])


if __name__ == "__main__":
    unittest.main()
