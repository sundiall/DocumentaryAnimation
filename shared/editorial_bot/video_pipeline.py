import asyncio
import datetime
import json
import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

from .comfyui_client import ComfyUIClient
from .config import PROJECTS_DIR, ROOT_DIR, SHARED_SCRIPTS_DIR, TOOLS_DIR
from .geo_reference import generate_geopolitical_reference_map, geocode_place
from .project_compiler import get_audio_duration_seconds

logger = logging.getLogger("video_pipeline")

class VideoPipelineRunner:
    def __init__(self, comfy_client: Optional[ComfyUIClient] = None):
        self.comfy_client = comfy_client or ComfyUIClient()
        self.last_render_error: str = ""
        self.last_minimax_error: str = ""
        self.last_voiceover_error: str = ""

    def has_valid_beat_audio(self, slug: str) -> bool:
        """Returns True iff every beat with narration has a non-empty (>0 bytes) MP3."""
        project_dir = PROJECTS_DIR / slug
        audio_dir = project_dir / "audio"
        beats_file = project_dir / "beats.json"
        if not audio_dir.exists() or not beats_file.exists():
            return False
        try:
            beats = json.loads(beats_file.read_text(encoding="utf-8")).get("beats", [])
        except Exception:
            return False
        expected = [b.get("id") for b in beats if (b.get("narration") or "").strip() and b.get("id")]
        if not expected:
            return False
        for bid in expected:
            mp3 = audio_dir / f"{bid}.mp3"
            if not mp3.exists() or mp3.stat().st_size <= 0:
                return False
        return True

    async def generate_voiceover(self, slug: str, max_retries: int = 2) -> bool:
        """
        Runs shared/scripts/generate_voiceover.py for the given project with automatic retries
        and validates that every beat MP3 is non-empty (> 0 bytes).
        """
        self.last_voiceover_error = ""
        script_path = SHARED_SCRIPTS_DIR / "generate_voiceover.py"
        project_dir = PROJECTS_DIR / slug
        if not script_path.exists() or not project_dir.exists():
            self.last_voiceover_error = "generate_voiceover script or project dir missing"
            logger.error(self.last_voiceover_error)
            return False

        for attempt in range(max_retries + 1):
            proc = await asyncio.create_subprocess_exec(
                "python", str(script_path), slug,
                cwd=str(ROOT_DIR),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            stdout, stderr = await proc.communicate()
            err_txt = (stderr.decode("utf-8", errors="ignore").strip() or stdout.decode("utf-8", errors="ignore").strip())
            if proc.returncode == 0 and self.has_valid_beat_audio(slug):
                logger.info(f"Voiceover generated for {slug} (attempt {attempt + 1})")
                return True
            self.last_voiceover_error = err_txt[-500:] if err_txt else f"Exit code {proc.returncode}"
            logger.warning(f"Voiceover attempt {attempt + 1}/{max_retries + 1} failed for {slug}: {self.last_voiceover_error}")
            if attempt < max_retries:
                await asyncio.sleep(2.0 * (attempt + 1))

        logger.error(f"Voiceover generation failed for {slug} after {max_retries + 1} attempts: {self.last_voiceover_error}")
        return False

    async def build_full_narration_mp3(self, slug: str) -> Optional[Path]:
        """Concatenates beat-XX.mp3 files in order into audio/full_narration.mp3 using ffmpeg."""
        project_dir = PROJECTS_DIR / slug
        audio_dir = project_dir / "audio"
        beats_file = project_dir / "beats.json"
        if not audio_dir.exists():
            return None

        beat_mp3s: List[Path] = []
        if beats_file.exists():
            try:
                beats = json.loads(beats_file.read_text(encoding="utf-8")).get("beats", [])
                for b in beats:
                    bid = b.get("id")
                    if bid and (audio_dir / f"{bid}.mp3").exists():
                        beat_mp3s.append(audio_dir / f"{bid}.mp3")
            except Exception:
                beat_mp3s = []
        if not beat_mp3s:
            beat_mp3s = sorted(p for p in audio_dir.glob("beat-*.mp3") if p.is_file())
        if not beat_mp3s:
            return None

        out_mp3 = audio_dir / "full_narration.mp3"
        concat_list = audio_dir / "_concat_list.txt"
        try:
            lines = [f"file '{p.resolve().as_posix()}'" for p in beat_mp3s]
            concat_list.write_text("\n".join(lines), encoding="utf-8")
            proc = await asyncio.create_subprocess_exec(
                "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list), "-c", "copy", str(out_mp3),
                cwd=str(ROOT_DIR),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            await proc.communicate()
            if proc.returncode == 0 and out_mp3.exists() and out_mp3.stat().st_size > 0:
                return out_mp3
        except Exception as e:
            logger.warning(f"Failed to concatenate full narration MP3 for {slug}: {e}")
        finally:
            try:
                concat_list.unlink(missing_ok=True)
            except Exception:
                pass
        return None

    @staticmethod
    def _strip_text_and_numbers(text: str) -> str:
        """
        Removes quoted text, aspect-ratio digits, standalone numbers, digits, percentages,
        and stray colons so FLUX and MiniMax never render numbers, text, or broken punctuation.
        """
        import re
        cleaned = re.sub(r'\b\d+:\d+\b', '', text)
        cleaned = re.sub(r'["“”\'][^"“”\']*["“”\']', '', cleaned)
        cleaned = re.sub(r'\b\d+(?:[.,]\d+)?%?\b', '', cleaned)
        cleaned = re.sub(r'\s+:\s+', ' ', cleaned)
        return re.sub(r'\s+', ' ', cleaned).strip()

    @staticmethod
    def _hex_to_color_name(hex_color: str) -> str:
        mapping = {
            "#0E2A2F": "deep slate teal",
            "#112233": "deep blueprint navy",
            "#0F2922": "deep forest green",
            "#1A1A1A": "charcoal black",
            "#F4F1EA": "warm cream",
        }
        return mapping.get((hex_color or "").strip().upper(), "deep slate teal")

    def build_clean_asset_prompt(self, beat_data: Dict[str, Any], style_block: str, scene_override: Optional[str] = None) -> str:
        """
        Builds a compact Sundiall FLUX.1 [schnell] prompt via the shared TasteEngine contract.
        """
        from .taste_engine import build_sundiall_flux_prompt

        raw_scene = scene_override if scene_override is not None else beat_data.get("scene_description", "")
        scene = self._strip_text_and_numbers(raw_scene)
        bg_name = self._hex_to_color_name(beat_data.get("bg_color", "#1A1A1A"))
        return build_sundiall_flux_prompt(scene, bg_color_name=bg_name)

    def _get_history_dir(self, slug: str, beat_id: str) -> Path:
        hist_dir = PROJECTS_DIR / slug / "keyframes" / "history" / beat_id
        hist_dir.mkdir(parents=True, exist_ok=True)
        return hist_dir

    def _load_versions(self, slug: str, beat_id: str) -> Dict[str, Any]:
        hist_dir = self._get_history_dir(slug, beat_id)
        v_file = hist_dir / "versions.json"
        if v_file.exists():
            try:
                with open(v_file, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        return {"active_version": 0, "versions": []}

    def _save_versions(self, slug: str, beat_id: str, data: Dict[str, Any]):
        hist_dir = self._get_history_dir(slug, beat_id)
        v_file = hist_dir / "versions.json"
        with open(v_file, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

    def rollback_keyframe(self, slug: str, beat_id: str, target_version: int) -> Optional[Path]:
        """
        Rolls back keyframe for beat_id to target_version from history.
        """
        hist_dir = self._get_history_dir(slug, beat_id)
        v_data = self._load_versions(slug, beat_id)
        target_img = hist_dir / f"v{target_version}.png"

        if not target_img.exists():
            logger.error(f"Version v{target_version} not found for {beat_id} in {slug}")
            return None

        out_img = PROJECTS_DIR / slug / "keyframes" / f"{beat_id}.png"
        shutil.copy2(target_img, out_img)

        # Update active status in versions.json
        restored_prompt = ""
        for v in v_data.get("versions", []):
            if v.get("version") == target_version:
                v["status"] = "active"
                restored_prompt = v.get("prompt", "")
            elif v.get("status") == "active":
                v["status"] = "replaced"
        v_data["active_version"] = target_version
        self._save_versions(slug, beat_id, v_data)

        self._invalidate_stale_clips(PROJECTS_DIR / slug, beat_id)
        if restored_prompt and restored_prompt != "Original keyframe":
            self._sync_beat_flux_prompt(PROJECTS_DIR / slug / "beats.json", beat_id, restored_prompt)

        logger.info(f"Rolled back {beat_id} in {slug} to version v{target_version}")
        return out_img

    @staticmethod
    def _invalidate_stale_clips(project_dir: Path, beat_id: str) -> None:
        """Removes any previously generated MiniMax clips for beat_id when its keyframe changes."""
        clips_dir = project_dir / "clips"
        for suffix in (f"{beat_id}.mp4", f"{beat_id}_ramped.mp4"):
            stale = clips_dir / suffix
            if stale.exists():
                try:
                    stale.unlink()
                    logger.info(f"Invalidated stale clip {stale} after keyframe update")
                except Exception as exc:
                    logger.warning(f"Could not remove stale clip {stale}: {exc}")

    @staticmethod
    def _sync_beat_flux_prompt(beats_file: Path, beat_id: str, prompt: str) -> None:
        """Persists the active FLUX prompt onto the matching beat in beats.json."""
        if not beats_file.exists() or not prompt:
            return
        try:
            bdata = json.loads(beats_file.read_text(encoding="utf-8"))
            for b in bdata.get("beats", []):
                if b.get("id") == beat_id:
                    b["flux_prompt"] = prompt
                    break
            beats_file.write_text(json.dumps(bdata, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception as exc:
            logger.warning(f"Could not sync flux_prompt for {beat_id}: {exc}")

    def get_keyframe_versions(self, slug: str, beat_id: str) -> Dict[str, Any]:
        return self._load_versions(slug, beat_id)

    def get_active_keyframe_prompt(self, slug: str, beat_id: str) -> str:
        """
        Returns the full active FLUX prompt for beat_id from versions.json,
        or reconstructs it from beats.json if not yet archived.
        """
        v_data = self._load_versions(slug, beat_id)
        active_v = v_data.get("active_version")
        for v in v_data.get("versions", []):
            if v.get("version") == active_v and v.get("prompt") and v.get("prompt") != "Original keyframe":
                return v["prompt"]

        beats_file = PROJECTS_DIR / slug / "beats.json"
        if beats_file.exists():
            with open(beats_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            target_beat = next((b for b in data.get("beats", []) if b.get("id") == beat_id), None)
            if target_beat:
                return self.build_clean_asset_prompt(target_beat, data.get("style_block", ""))
        return ""

    async def _resolve_geo_reference(self, slug: str, beat_data: Dict[str, Any]) -> Optional[Path]:
        """Resolves an existing geo_reference path or generates one from beat_data['geo_context']."""
        ref_rel = beat_data.get("geo_reference") or beat_data.get("reference_image")
        if ref_rel:
            ref_path = PROJECTS_DIR / slug / ref_rel
            if ref_path.exists():
                return ref_path

        geo_ctx = beat_data.get("geo_context")
        if isinstance(geo_ctx, dict):
            bid = beat_data.get("id", "beat")
            out_ref = PROJECTS_DIR / slug / "references" / f"geo_{bid}.png"
            if not out_ref.exists():
                hub_name = geo_ctx.get("hub")
                hub_pt = await geocode_place(hub_name) if hub_name else None
                conn_pts = []
                for target in geo_ctx.get("connections", []):
                    pt = await geocode_place(target)
                    if pt:
                        conn_pts.append(pt)
                raw_bbox = geo_ctx.get("bbox")
                bbox = tuple(float(x) for x in raw_bbox) if isinstance(raw_bbox, list) and len(raw_bbox) == 4 else (-105.0, -35.0, 25.0, 58.0)
                await generate_geopolitical_reference_map(
                    output_path=out_ref,
                    bbox=bbox,
                    highlight_brazil_nordeste=bool(geo_ctx.get("highlight_brazil_nordeste", False)),
                    hub_point=hub_pt,
                    connections=conn_pts or None,
                    mode=str(geo_ctx.get("mode") or "map"),
                    tilt_deg=float(geo_ctx.get("tilt_deg") or 0.0),
                    center_lon=float(geo_ctx.get("center_lon") if geo_ctx.get("center_lon") is not None else -45.0),
                    center_lat=float(geo_ctx.get("center_lat") if geo_ctx.get("center_lat") is not None else 15.0),
                )
            return out_ref if out_ref.exists() else None
        return None

    async def generate_single_keyframe(
        self,
        slug: str,
        beat_id: str,
        prompt_override: Optional[str] = None,
        reference_image_override: Optional[Path] = None,
        denoise_override: Optional[float] = None,
    ) -> Optional[Path]:
        """
        Generates or rerolls a specific beat keyframe using local ComfyUI,
        saving previous versions into keyframes/history/<beat_id>/ for instant rollback.
        """
        project_dir = PROJECTS_DIR / slug
        beats_file = project_dir / "beats.json"
        if not beats_file.exists():
            return None

        with open(beats_file, "r", encoding="utf-8") as f:
            data = json.load(f)

        beats = data.get("beats", [])
        style_block = data.get("style_block", "")
        target_beat = next((b for b in beats if b.get("id") == beat_id), None)
        if not target_beat:
            return None

        keyframes_dir = project_dir / "keyframes"
        keyframes_dir.mkdir(parents=True, exist_ok=True)
        out_img = keyframes_dir / f"{beat_id}.png"

        # Manage history and version numbers
        v_data = self._load_versions(slug, beat_id)
        hist_dir = self._get_history_dir(slug, beat_id)

        # If active image exists without history, archive it as v1 first
        if not v_data.get("versions") and out_img.exists():
            v1_file = hist_dir / "v1.png"
            shutil.copy2(out_img, v1_file)
            v_data["versions"].append({
                "version": 1,
                "file": "v1.png",
                "prompt": "Original keyframe",
                "timestamp": datetime.datetime.now().isoformat(),
                "status": "replaced"
            })
            v_data["active_version"] = 1

        new_version_num = len(v_data.get("versions", [])) + 1
        version_img = hist_dir / f"v{new_version_num}.png"

        if prompt_override:
            clean_override = self._strip_text_and_numbers(prompt_override)
            if "bauhaus" in clean_override.lower() or len(clean_override.split()) >= 35:
                prompt = clean_override
            else:
                prompt = (
                    f"Full-bleed edge-to-edge flat 2D Bauhaus constructivist paper-cut illustration, Precisionist geometry, "
                    f"depicting {clean_override}. "
                    f"Crisp scissor-cut matte paper layers, solid flat warm cream and deep teal paper background, "
                    f"subtle physical paper drop shadows, clean graphic surfaces."
                )
        else:
            prompt = self.build_clean_asset_prompt(target_beat, style_block)

        geo_ref_path = reference_image_override or await self._resolve_geo_reference(slug, target_beat)
        denoise = float(denoise_override) if denoise_override is not None else float(target_beat.get("geo_denoise", 0.38))

        if geo_ref_path and target_beat.get("geo_direct", False):
            shutil.copy2(geo_ref_path, version_img)
            success = True
        else:
            success = await self.comfy_client.generate_image(
                prompt=prompt,
                output_file=version_img,
                width=576,
                height=1024,
                reference_image=geo_ref_path,
                denoise=denoise,
            )
        if success and version_img.exists():
            # Copy new version to active keyframe path
            shutil.copy2(version_img, out_img)

            # Update versions.json
            for prev in v_data.get("versions", []):
                if prev.get("status") == "active":
                    prev["status"] = "replaced"

            v_data["versions"].append({
                "version": new_version_num,
                "file": f"v{new_version_num}.png",
                "prompt": prompt,
                "timestamp": datetime.datetime.now().isoformat(),
                "status": "active"
            })
            v_data["active_version"] = new_version_num
            self._save_versions(slug, beat_id, v_data)
            self._invalidate_stale_clips(project_dir, beat_id)
            self._sync_beat_flux_prompt(beats_file, beat_id, prompt)
            return out_img
        return None

    async def generate_keyframe_candidates(
        self,
        slug: str,
        beat_id: str,
        prompt_override: Optional[str] = None,
        count: int = 3,
        reference_image_override: Optional[Path] = None,
        denoise_override: float = 0.55,
    ) -> Tuple[List[Path], str]:
        """Generates `count` candidate seeds (optionally img2img from reference_image_override) for Best-of-N selection."""
        project_dir = PROJECTS_DIR / slug
        beats_file = project_dir / "beats.json"
        if not beats_file.exists():
            return [], ""
        data = json.loads(beats_file.read_text(encoding="utf-8"))
        target_beat = next((b for b in data.get("beats", []) if b.get("id") == beat_id), None)
        if not target_beat:
            return [], ""

        if prompt_override:
            clean_override = self._strip_text_and_numbers(prompt_override)
            prompt = clean_override if ("bauhaus" in clean_override.lower() or len(clean_override.split()) >= 35) else (
                f"Full-bleed edge-to-edge flat 2D Bauhaus constructivist paper-cut illustration, Precisionist geometry, "
                f"depicting {clean_override}. Crisp scissor-cut matte paper layers, solid flat warm cream and deep teal paper background, clean graphic surfaces."
            )
        else:
            prompt = self.build_clean_asset_prompt(target_beat, data.get("style_block", ""))

        hist_dir = self._get_history_dir(slug, beat_id)
        ref_img = reference_image_override or await self._resolve_geo_reference(slug, target_beat)
        denoise = float(denoise_override) if reference_image_override else float(target_beat.get("geo_denoise", 0.38))

        candidates: List[Path] = []
        for idx in range(1, count + 1):
            cand_path = hist_dir / f"cand_{idx}.png"
            cand_path.unlink(missing_ok=True)
            ok = await self.comfy_client.generate_image(
                prompt=prompt,
                output_file=cand_path,
                width=576,
                height=1024,
                reference_image=ref_img,
                denoise=denoise,
            )
            if ok and cand_path.exists():
                candidates.append(cand_path)
            await asyncio.sleep(0.05)
        return candidates, prompt

    def promote_keyframe_candidate(self, slug: str, beat_id: str, candidate_path: Path, prompt: str) -> Optional[Path]:
        """Archives the winning Best-of-N candidate as the next active version in keyframes/history/."""
        if not candidate_path.exists():
            return None
        project_dir = PROJECTS_DIR / slug
        beats_file = project_dir / "beats.json"
        out_img = project_dir / "keyframes" / f"{beat_id}.png"
        out_img.parent.mkdir(parents=True, exist_ok=True)

        v_data = self._load_versions(slug, beat_id)
        hist_dir = self._get_history_dir(slug, beat_id)
        new_version_num = len(v_data.get("versions", [])) + 1
        version_img = hist_dir / f"v{new_version_num}.png"
        shutil.copy2(candidate_path, version_img)
        shutil.copy2(candidate_path, out_img)

        for prev in v_data.get("versions", []):
            if prev.get("status") == "active":
                prev["status"] = "replaced"
        v_data["versions"].append({
            "version": new_version_num,
            "file": f"v{new_version_num}.png",
            "prompt": prompt,
            "timestamp": datetime.datetime.now().isoformat(),
            "status": "active",
        })
        v_data["active_version"] = new_version_num
        self._save_versions(slug, beat_id, v_data)
        self._invalidate_stale_clips(project_dir, beat_id)
        if beats_file.exists():
            self._sync_beat_flux_prompt(beats_file, beat_id, prompt)
        return out_img

    async def generate_all_keyframes(
        self,
        slug: str,
        on_keyframe_ready: Optional[Callable[[str, int, int, Path, Dict[str, Any]], Any]] = None
    ) -> List[Path]:
        """
        Generates paper collage keyframes and invokes callback as each is ready.
        """
        project_dir = PROJECTS_DIR / slug
        beats_file = project_dir / "beats.json"
        if not beats_file.exists():
            return []

        with open(beats_file, "r", encoding="utf-8") as f:
            data = json.load(f)

        beats = data.get("beats", [])
        style_block = data.get("style_block", "")
        keyframes_dir = project_dir / "keyframes"
        keyframes_dir.mkdir(parents=True, exist_ok=True)

        generated_paths = []

        for idx, beat in enumerate(beats, 1):
            bid = beat.get("id", f"beat-{idx:02d}")
            out_img = keyframes_dir / f"{bid}.png"

            prompt = self.build_clean_asset_prompt(beat, style_block)

            success = await self.comfy_client.generate_image(
                prompt=prompt,
                output_file=out_img,
                width=576,
                height=1024
            )

            if success and out_img.exists():
                hist_dir = self._get_history_dir(slug, bid)
                v1_file = hist_dir / "v1.png"
                shutil.copy2(out_img, v1_file)
                self._save_versions(slug, bid, {
                    "active_version": 1,
                    "versions": [{
                        "version": 1,
                        "file": "v1.png",
                        "prompt": prompt,
                        "timestamp": datetime.datetime.now().isoformat(),
                        "status": "active"
                    }]
                })
                generated_paths.append(out_img)
                if on_keyframe_ready:
                    await on_keyframe_ready(bid, idx, len(beats), out_img, beat)

        return generated_paths

    async def render_video(
        self,
        slug: str,
        comp_id: str = "PaperVerticalShort",
        on_progress: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> Optional[Path]:
        """
        Renders the video composition using Remotion with periodic progress callbacks.
        """
        project_dir = PROJECTS_DIR / slug
        renders_dir = project_dir / "renders"
        renders_dir.mkdir(parents=True, exist_ok=True)
        output_mp4 = renders_dir / "final.mp4"

        self.last_render_error = ""
        render_script = SHARED_SCRIPTS_DIR / "render_documentary.py"
        if render_script.exists():
            proc = await asyncio.create_subprocess_exec(
                "python", str(render_script), comp_id, slug,
                cwd=str(ROOT_DIR),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            import time as _time
            start_t = _time.time()
            comm_task = asyncio.create_task(proc.communicate())
            while not comm_task.done():
                await asyncio.sleep(15.0)
                if not comm_task.done() and on_progress:
                    elapsed = int(_time.time() - start_t)
                    await on_progress(f"⏳ Rampa trapezoidal + Remotion renderizando <code>{slug}</code>... ({elapsed}s decorridos)")
            stdout, stderr = await comm_task
            if proc.returncode == 0 and output_mp4.exists():
                return output_mp4
            err_msg = stderr.decode("utf-8", errors="ignore").strip() or stdout.decode("utf-8", errors="ignore").strip()
            # Keep both head (actual Remotion error) and tail if long
            if len(err_msg) > 900:
                self.last_render_error = err_msg[:450] + "\n...\n" + err_msg[-450:]
            else:
                self.last_render_error = err_msg or f"Exit code {proc.returncode}"
            logger.error(f"Remotion render failed for {slug}: {self.last_render_error}")
            return None

        if output_mp4.exists():
            return output_mp4

        return None

    async def generate_minimax_clip(
        self,
        slug: str,
        beat_id: str,
        on_progress: Optional[Callable[[str], Awaitable[None]]] = None,
        prompt_override: Optional[str] = None,
    ) -> Optional[Path]:
        """
        Generates a ~5s animated video clip from the approved keyframe for beat_id
        using MiniMax-H3-Tiny FewStep in ComfyUI.
        """
        self.last_minimax_error = ""
        project_dir = PROJECTS_DIR / slug
        beats_file = project_dir / "beats.json"
        ref_img = project_dir / "keyframes" / f"{beat_id}.png"
        if not beats_file.exists() or not ref_img.exists():
            self.last_minimax_error = f"Arquivo beats.json ou fotograma ausente para {slug}/{beat_id}"
            logger.error(self.last_minimax_error)
            return None

        with open(beats_file, "r", encoding="utf-8") as f:
            data = json.load(f)

        beats = data.get("beats", [])
        target_beat = next((b for b in beats if b.get("id") == beat_id), None)
        if not target_beat:
            self.last_minimax_error = f"Beat {beat_id} não encontrado em beats.json"
            return None

        minimax_prompt = (prompt_override or target_beat.get("minimax_prompt", "")).strip()
        if not minimax_prompt:
            scene = self._strip_text_and_numbers(target_beat.get("scene_description", "tactile paper collage"))
            minimax_prompt = (
                f"For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\n\n"
                f"integrated_multimodal_description: [Shot 1] Editorial paper collage animation in 9:16 vertical framing, completely textless, numberless, and chart-free. "
                f"The layout and main cutouts from <Picture 1> remain anchored in place while clear, literal physical action animates {scene}.\n"
                f"overall_soundscape: N/A\nnon_diegetic_music: N/A"
            )
        else:
            lines = minimax_prompt.splitlines()
            sanitized_lines = []
            for line in lines:
                if line.startswith("integrated_multimodal_description:"):
                    body = line.split("integrated_multimodal_description:", 1)[1]
                    body = body.replace("[Shot 1]", "__SHOT1__").replace("<Picture 1>", "__PIC1__").replace("9:16", "__AR__")
                    body = self._strip_text_and_numbers(body)
                    body = body.replace("__SHOT1__", "[Shot 1]").replace("__PIC1__", "<Picture 1>").replace("__AR__", "9:16")
                    if "strict 2d plane" not in body.lower():
                        lock_2d = (
                            "A flat 2D paper-cut illustration faithfully reproducing the exact style and flat color palette of <Picture 1>, "
                            "maintaining a strict 2D plane with zero 3D depth, no volumetric lighting, and no 3D morphing."
                        )
                        if "[Shot 1]" in body:
                            body = body.replace("[Shot 1]", f"[Shot 1] {lock_2d}", 1)
                        else:
                            body = f"[Shot 1] {lock_2d} {body}"
                    sanitized_lines.append(f"integrated_multimodal_description: {body}")
                else:
                    sanitized_lines.append(line)
            minimax_prompt = "\n".join(sanitized_lines)

        audio_mp3 = project_dir / "audio" / f"{beat_id}.mp3"
        probed_sec = get_audio_duration_seconds(audio_mp3) if audio_mp3.exists() else 0.0
        dialogue_sec = probed_sec if probed_sec > 0 else float(target_beat.get("duration_est_sec", 5.0) or 5.0)
        # 6s (144 frames @ 24fps) when beat dialogue > 5s; otherwise 5.16s (124 frames @ 24fps)
        target_length = 144 if dialogue_sec > 5.0 else 124
        logger.info(f"MiniMax clip {slug}/{beat_id}: dialogue_sec={dialogue_sec:.2f}s -> length={target_length} frames")

        out_mp4 = project_dir / "clips" / f"{beat_id}.mp4"
        ok = await self.comfy_client.generate_minimax_clip(
            ref_image_path=ref_img,
            prompt_text=minimax_prompt,
            output_mp4=out_mp4,
            length=target_length,
            on_progress=on_progress
        )
        if not ok:
            self.last_minimax_error = self.comfy_client.last_error or "Falha desconhecida no ComfyUI MiniMax"
            return None
        return out_mp4 if out_mp4.exists() else None
