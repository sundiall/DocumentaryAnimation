import asyncio
import hashlib
import json
import logging
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional
import httpx

from .config import COMFYUI_DIR, COMFYUI_PYTHON, COMFYUI_URL

logger = logging.getLogger("comfyui_client")

FLUX_UNET_PATH = COMFYUI_DIR.parents[2] / "ComfyUI-Shared" / "models" / "unet" / "flux1-schnell-Q4_0.gguf"

class ComfyUIClient:
    def __init__(self, url: str = COMFYUI_URL):
        self.url = url.rstrip("/")
        self.proc: Optional[subprocess.Popen] = None
        self.last_error: str = ""

    async def is_running(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                resp = await client.get(f"{self.url}/system_stats")
                return resp.status_code == 200
        except Exception:
            return False

    async def get_queue_status(self) -> Dict[str, Any]:
        """Return live ComfyUI online status and running/pending queue counts."""
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                resp = await client.get(f"{self.url}/queue")
                if resp.status_code == 200:
                    data = resp.json()
                    running = [item[1] for item in data.get("queue_running", []) if len(item) > 1]
                    pending = [item[1] for item in data.get("queue_pending", []) if len(item) > 1]
                    return {
                        "online": True,
                        "running": len(running),
                        "pending": len(pending),
                        "running_ids": running,
                        "pending_ids": pending,
                    }
        except Exception:
            pass
        return {"online": await self.is_running(), "running": 0, "pending": 0, "running_ids": [], "pending_ids": []}

    async def ensure_running(self, timeout_sec: int = 45) -> bool:
        if await self.is_running():
            logger.info("ComfyUI server already running.")
            return True

        logger.info("ComfyUI server not running. Starting silently in background...")
        if not COMFYUI_PYTHON.exists() or not COMFYUI_DIR.exists():
            logger.error(f"ComfyUI paths invalid:\n  Python: {COMFYUI_PYTHON}\n  Dir: {COMFYUI_DIR}")
            return False

        creationflags = 0x08000000 if os.name == "nt" else 0
        cmd = [
            str(COMFYUI_PYTHON),
            "main.py",
            "--listen", "127.0.0.1",
            "--port", "8188",
            "--preview-method", "auto"
        ]

        self.proc = subprocess.Popen(
            cmd,
            cwd=str(COMFYUI_DIR),
            creationflags=creationflags,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
        )

        start_time = time.time()
        while time.time() - start_time < timeout_sec:
            await asyncio.sleep(2.0)
            if await self.is_running():
                logger.info("ComfyUI server initialized successfully.")
                return True

        logger.error("ComfyUI server failed to start within timeout.")
        return False

    DEFAULT_SUNDIALL_CLIP_L = (
        "Full-bleed edge-to-edge flat 2D Bauhaus constructivist paper-cut illustration, Precisionist geometry, "
        "crisp scissor-cut matte paper layers, diagonal axes, solid background extending to all four edges, "
        "clean graphic surfaces, warm cream, deep teal, charcoal black, vermilion red."
    )

    def build_flux_schnell_workflow(
        self,
        prompt: str,
        width: int = 1024,
        height: int = 768,
        steps: int = 6,
        reference_image_name: Optional[str] = None,
        denoise: float = 0.38,
        clip_l_prompt: Optional[str] = None,
        guidance: float = 1.0,
    ) -> Dict[str, Any]:
        """
        FLUX.1 [schnell] GGUF Q4 Workflow (Apache 2.0 - Fully commercial/monetizable).
        Runs in 4 steps with BasicGuider, BasicScheduler, and SamplerCustomAdvanced.
        When reference_image_name is provided, uses LoadImage + ImageScale + VAEEncode (img2img).
        """
        seed = int(time.time() * 1000) % 100000000000000
        workflow: Dict[str, Any] = {
            "1": {
                "inputs": {"unet_name": "flux1-schnell-Q4_0.gguf"},
                "class_type": "UnetLoaderGGUF",
                "_meta": {"title": "Unet Loader GGUF (FLUX Schnell)"}
            },
            "2": {
                "inputs": {
                    "clip_name1": "t5xxl_fp8_e4m3fn.safetensors",
                    "clip_name2": "clip_l.safetensors",
                    "type": "flux"
                },
                "class_type": "DualCLIPLoader",
                "_meta": {"title": "Dual CLIP Loader (FLUX)"}
            },
            "3": {
                "inputs": {"vae_name": "ae.safetensors"},
                "class_type": "VAELoader",
                "_meta": {"title": "VAE Loader (FLUX)"}
            },
            "4": {
                "inputs": {
                    "clip": ["2", 0],
                    "clip_l": (clip_l_prompt or self.DEFAULT_SUNDIALL_CLIP_L).strip(),
                    "t5xxl": prompt,
                    "guidance": guidance,
                },
                "class_type": "CLIPTextEncodeFlux",
                "_meta": {"title": "Dual Prompt FLUX (CLIP-L Style + T5 Scene)"}
            },
            "5": {
                "inputs": {"model": ["1", 0], "conditioning": ["4", 0]},
                "class_type": "BasicGuider",
                "_meta": {"title": "Basic Guider (FLUX)"}
            },
            "7": {
                "inputs": {"noise_seed": seed},
                "class_type": "RandomNoise",
                "_meta": {"title": "Random Noise"}
            },
            "8": {
                "inputs": {"sampler_name": "euler"},
                "class_type": "KSamplerSelect",
                "_meta": {"title": "KSampler Select"}
            },
            "9": {
                "inputs": {
                    "model": ["1", 0],
                    "scheduler": "simple",
                    "steps": steps,
                    "denoise": denoise if reference_image_name else 1.0
                },
                "class_type": "BasicScheduler",
                "_meta": {"title": "Basic Scheduler"}
            },
            "10": {
                "inputs": {
                    "noise": ["7", 0],
                    "guider": ["5", 0],
                    "sampler": ["8", 0],
                    "sigmas": ["9", 0],
                    "latent_image": ["6", 0]
                },
                "class_type": "SamplerCustomAdvanced",
                "_meta": {"title": "Sampler Custom Advanced"}
            },
            "11": {
                "inputs": {"samples": ["10", 0], "vae": ["3", 0]},
                "class_type": "VAEDecode",
                "_meta": {"title": "Decodificador VAE"}
            },
            "12": {
                "inputs": {"filename_prefix": "editorial_flux_asset", "images": ["11", 0]},
                "class_type": "SaveImage",
                "_meta": {"title": "Salvar Imagem"}
            }
        }

        if reference_image_name:
            workflow["13"] = {
                "inputs": {"image": reference_image_name, "upload": "image"},
                "class_type": "LoadImage",
                "_meta": {"title": "Load Geo Reference"}
            }
            workflow["14"] = {
                "inputs": {
                    "upscale_method": "lanczos",
                    "width": width,
                    "height": height,
                    "crop": "center",
                    "image": ["13", 0]
                },
                "class_type": "ImageScale",
                "_meta": {"title": "Scale Geo Reference"}
            }
            workflow["6"] = {
                "inputs": {"pixels": ["14", 0], "vae": ["3", 0]},
                "class_type": "VAEEncode",
                "_meta": {"title": "Encode Geo Reference"}
            }
        else:
            workflow["6"] = {
                "inputs": {"width": width, "height": height, "batch_size": 1},
                "class_type": "EmptySD3LatentImage",
                "_meta": {"title": "Latent SD3/FLUX"}
            }
        return workflow

    def build_juggernaut_workflow(
        self,
        prompt: str,
        negative_prompt: str = "flat colors, 3D render, CGI, deformed, blurry, textless",
        width: int = 1024,
        height: int = 768,
        steps: int = 25,
        cfg: float = 4.5
    ) -> Dict[str, Any]:
        seed = int(time.time() * 1000) % 100000000000000
        return {
            "4": {
                "inputs": {"ckpt_name": "juggernautXL_ragnarok.safetensors"},
                "class_type": "CheckpointLoaderSimple",
                "_meta": {"title": "Checkpoint Juggernaut"}
            },
            "6": {
                "inputs": {"text": prompt, "clip": ["4", 1]},
                "class_type": "CLIPTextEncode",
                "_meta": {"title": "Prompt Positivo"}
            },
            "7": {
                "inputs": {"text": negative_prompt, "clip": ["4", 1]},
                "class_type": "CLIPTextEncode",
                "_meta": {"title": "Prompt Negativo"}
            },
            "5": {
                "inputs": {"width": width, "height": height, "batch_size": 1},
                "class_type": "EmptyLatentImage",
                "_meta": {"title": "Latent Vazio"}
            },
            "3": {
                "inputs": {
                    "seed": seed,
                    "steps": steps,
                    "cfg": cfg,
                    "sampler_name": "dpmpp_2m_sde",
                    "scheduler": "karras",
                    "denoise": 1.0,
                    "model": ["4", 0],
                    "positive": ["6", 0],
                    "negative": ["7", 0],
                    "latent_image": ["5", 0]
                },
                "class_type": "KSampler",
                "_meta": {"title": "KSampler"}
            },
            "8": {
                "inputs": {"samples": ["3", 0], "vae": ["4", 2]},
                "class_type": "VAEDecode",
                "_meta": {"title": "Decodificador VAE"}
            },
            "9": {
                "inputs": {"filename_prefix": "editorial_asset", "images": ["8", 0]},
                "class_type": "SaveImage",
                "_meta": {"title": "Salvar Imagem"}
            }
        }

    async def generate_image(
        self,
        prompt: str,
        output_file: Path,
        negative_prompt: str = "3d render, cgi, blurry, text, watermark, bad anatomy",
        width: int = 576,
        height: int = 1024,
        timeout_sec: int = 600,
        reference_image: Optional[Path] = None,
        denoise: float = 0.38,
        clip_l_prompt: Optional[str] = None,
    ) -> bool:
        if not await self.ensure_running():
            return False

        ref_name: Optional[str] = None
        if reference_image and reference_image.exists():
            input_dir = COMFYUI_DIR / "input"
            input_dir.mkdir(parents=True, exist_ok=True)
            ref_name = f"ref_{int(time.time())}_{reference_image.name}"
            shutil.copy2(reference_image, input_dir / ref_name)
            logger.info(f"Using geopolitical reference image: {ref_name} (denoise={denoise})")

        # If FLUX.1 schnell GGUF is available, use it (Apache 2.0 monetizable + 4 steps ultra fast)
        use_flux = FLUX_UNET_PATH.exists()
        if use_flux:
            logger.info("Using FLUX.1 [schnell] GGUF (Apache 2.0 Monetizable) for generation...")
            workflow = self.build_flux_schnell_workflow(
                prompt=prompt,
                width=width,
                height=height,
                reference_image_name=ref_name,
                denoise=denoise,
                clip_l_prompt=clip_l_prompt,
            )
        else:
            logger.info("FLUX.1 schnell not yet downloaded. Using Juggernaut XL fallback...")
            workflow = self.build_juggernaut_workflow(prompt=prompt, negative_prompt=negative_prompt, width=width, height=height)

        async with httpx.AsyncClient(timeout=timeout_sec) as client:
            prompt_res = await client.post(f"{self.url}/prompt", json={"prompt": workflow})
            if prompt_res.status_code != 200:
                logger.error(f"ComfyUI prompt error: {prompt_res.text}")
                return False

            prompt_id = prompt_res.json().get("prompt_id")
            logger.info(f"ComfyUI prompt queued. ID: {prompt_id}")

            start_poll = time.time()
            while time.time() - start_poll < timeout_sec:
                await asyncio.sleep(2.0)
                hist_res = await client.get(f"{self.url}/history/{prompt_id}")
                if hist_res.status_code == 200:
                    hist_data = hist_res.json()
                    if prompt_id in hist_data:
                        outputs = hist_data[prompt_id].get("outputs", {})
                        images = []
                        for node_output in outputs.values():
                            if isinstance(node_output, dict) and "images" in node_output:
                                images = node_output["images"]
                                break
                        if images:
                            img_info = images[0]
                            filename = img_info.get("filename")
                            subfolder = img_info.get("subfolder", "")
                            img_type = img_info.get("type", "output")

                            view_res = await client.get(
                                f"{self.url}/view",
                                params={"filename": filename, "subfolder": subfolder, "type": img_type}
                            )
                            if view_res.status_code == 200:
                                output_file.parent.mkdir(parents=True, exist_ok=True)
                                output_file.write_bytes(view_res.content)
                                logger.info(f"Image saved successfully to {output_file}")
                                return True
                            else:
                                logger.error(f"Failed to download image: {view_res.status_code}")
                                return False

            logger.error("ComfyUI generation timed out.")
            return False

    def build_minimax_fewstep_workflow(
        self,
        ref_image_filename: str,
        prompt_text: str,
        width: int = 576,
        height: int = 1024,
        length: int = 124,
        steps: int = 6
    ) -> Dict[str, Any]:
        """
        MiniMax-H3-Tiny 17B FewStep Reference-to-Video workflow (5.16s @ 24fps, 6 steps).
        """
        seed = int(time.time() * 1000) % 100000000000000
        return {
            "1": {
                "inputs": {"unet_name": "minimax_h3_tiny_17b_fewstep_ref2va_int8_convrot.safetensors"},
                "class_type": "H3TinyFewStepLoader",
                "_meta": {"title": "H3-Tiny Few-Step Loader (17B INT8)"}
            },
            "2": {
                "inputs": {
                    "clip_name": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
                    "type": "minimax",
                    "device": "default"
                },
                "class_type": "CLIPLoader",
                "_meta": {"title": "Load Text Encoder (Qwen3-VL 32B)"}
            },
            "3": {
                "inputs": {"vae_name": "minimax_h3_video_vae_fp16.safetensors"},
                "class_type": "VAELoader",
                "_meta": {"title": "Load Video VAE"}
            },
            "4": {
                "inputs": {"vae_name": "minimax_h3_audio_vae_fp32.safetensors"},
                "class_type": "VAELoader",
                "_meta": {"title": "Load Audio VAE"}
            },
            "5": {
                "inputs": {"image": ref_image_filename},
                "class_type": "LoadImage",
                "_meta": {"title": "Reference Image (Beat Keyframe)"}
            },
            "6": {
                "inputs": {
                    "clip": ["2", 0],
                    "vae": ["3", 0],
                    "audio_vae": ["4", 0],
                    "prompt": prompt_text,
                    "width": width,
                    "height": height,
                    "length": length,
                    "ref_image_size": "match",
                    "ref_images.ref_image_0": ["5", 0]
                },
                "class_type": "MiniMaxH3ReferenceToVideo",
                "_meta": {"title": "MiniMax H3 Reference to Video"}
            },
            "7": {
                "inputs": {"model": ["1", 0], "conditioning": ["6", 0]},
                "class_type": "BasicGuider",
                "_meta": {"title": "Basic Guider (CFG 1.0)"}
            },
            "8": {
                "inputs": {"noise_seed": seed},
                "class_type": "RandomNoise",
                "_meta": {"title": "Random Noise"}
            },
            "9": {
                "inputs": {"sampler_name": "euler"},
                "class_type": "KSamplerSelect",
                "_meta": {"title": "KSampler Select"}
            },
            "10": {
                "inputs": {"steps": steps},
                "class_type": "H3TinyFewStepSigmas",
                "_meta": {"title": "H3-Tiny Few-Step Sigmas"}
            },
            "11": {
                "inputs": {
                    "noise": ["8", 0],
                    "guider": ["7", 0],
                    "sampler": ["9", 0],
                    "sigmas": ["10", 0],
                    "latent_image": ["6", 1]
                },
                "class_type": "SamplerCustomAdvanced",
                "_meta": {"title": "Sampler Custom Advanced"}
            },
            "12": {
                "inputs": {"samples": ["11", 0], "vae": ["3", 0]},
                "class_type": "VAEDecode",
                "_meta": {"title": "VAE Decode (Video)"}
            },
            "13": {
                "inputs": {
                    "images": ["12", 0],
                    "filename_prefix": f"minimax_fewstep_{Path(ref_image_filename).stem}",
                    "fps": 24.0,
                    "lossless": False,
                    "quality": 85,
                    "method": "fastest"
                },
                "class_type": "SaveAnimatedWEBP",
                "_meta": {"title": "Save Animated WEBP"}
            }
        }

    async def generate_minimax_clip(
        self,
        ref_image_path: Path,
        prompt_text: str,
        output_mp4: Path,
        width: int = 576,
        height: int = 1024,
        length: int = 124,
        steps: int = 6,
        timeout_sec: int = 1800,
        on_progress: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> bool:
        """
        Generates a ~5s animated video clip from an approved keyframe using MiniMax-H3-Tiny FewStep.
        """
        self.last_error = ""
        if not ref_image_path.exists():
            self.last_error = f"Imagem de referência não encontrada: {ref_image_path}"
            logger.error(self.last_error)
            return False

        if not await self.ensure_running():
            self.last_error = "ComfyUI não está acessível em http://127.0.0.1:8188"
            return False

        comfy_input = COMFYUI_DIR / "input"
        comfy_input.mkdir(parents=True, exist_ok=True)
        img_hash = hashlib.md5(ref_image_path.read_bytes()).hexdigest()[:8]
        unique_ref_name = f"{output_mp4.parent.parent.name}_{ref_image_path.stem}_{img_hash}{ref_image_path.suffix}"
        shutil.copy2(ref_image_path, comfy_input / unique_ref_name)

        workflow = self.build_minimax_fewstep_workflow(
            ref_image_filename=unique_ref_name,
            prompt_text=prompt_text,
            width=width,
            height=height,
            length=length,
            steps=steps
        )

        async with httpx.AsyncClient(timeout=timeout_sec) as client:
            res = await client.post(f"{self.url}/prompt", json={"prompt": workflow})
            if res.status_code != 200:
                self.last_error = f"Erro HTTP {res.status_code} ao enviar workflow MiniMax: {res.text[:300]}"
                logger.error(self.last_error)
                return False

            prompt_id = res.json().get("prompt_id")
            logger.info(f"MiniMax clip queued. ID: {prompt_id}")
            if on_progress:
                await on_progress("⏳ MiniMax-H3-Tiny na fila do ComfyUI (6 steps)...")

            start_poll = time.time()
            gen_start: Optional[float] = None
            last_notify = start_poll
            while time.time() - start_poll < timeout_sec:
                await asyncio.sleep(4.0)

                # Check ComfyUI /queue to distinguish queued vs actively generating
                in_queue_pending = False
                in_queue_running = False
                try:
                    q_res = await client.get(f"{self.url}/queue")
                    if q_res.status_code == 200:
                        q_data = q_res.json()
                        pending_ids = [item[1] for item in q_data.get("queue_pending", []) if len(item) > 1]
                        running_ids = [item[1] for item in q_data.get("queue_running", []) if len(item) > 1]
                        in_queue_pending = prompt_id in pending_ids
                        in_queue_running = prompt_id in running_ids
                except Exception:
                    pass

                if in_queue_running and gen_start is None:
                    gen_start = time.time()
                    last_notify = gen_start
                    if on_progress:
                        await on_progress("🎬 MiniMax-H3-Tiny iniciou a geração no ComfyUI (0s)...")

                if on_progress and (time.time() - last_notify >= 25.0):
                    last_notify = time.time()
                    if in_queue_pending and gen_start is None:
                        await on_progress("⏳ Em fila no ComfyUI (aguardando outro trabalho terminar)...")
                    else:
                        if gen_start is None:
                            gen_start = time.time()
                        elapsed = int(time.time() - gen_start)
                        await on_progress(f"🎬 MiniMax-H3-Tiny gerando clipe (~5s) no ComfyUI... ({elapsed}s em geração)")

                hist_res = await client.get(f"{self.url}/history/{prompt_id}")
                if hist_res.status_code == 200:
                    hist_data = hist_res.json()
                    if prompt_id in hist_data:
                        prompt_info = hist_data[prompt_id]
                        status = prompt_info.get("status", {})
                        if status.get("status_str") == "error":
                            self.last_error = f"ComfyUI erro na execução MiniMax: {json.dumps(status.get('messages', []))[:350]}"
                            logger.error(self.last_error)
                            return False
                        if status.get("completed", False):
                            outputs = prompt_info.get("outputs", {})
                            images = outputs.get("13", {}).get("images", [])
                            if images:
                                saved_meta = images[0]
                                view_res = await client.get(
                                    f"{self.url}/view",
                                    params={
                                        "filename": saved_meta.get("filename"),
                                        "subfolder": saved_meta.get("subfolder", ""),
                                        "type": saved_meta.get("type", "output")
                                    }
                                )
                                if view_res.status_code == 200:
                                    output_mp4.parent.mkdir(parents=True, exist_ok=True)
                                    webp_path = output_mp4.with_suffix(".webp")
                                    webp_path.write_bytes(view_res.content)
                                    cmd = [
                                        "ffmpeg", "-i", str(webp_path),
                                        "-c:v", "libx264", "-pix_fmt", "yuv420p",
                                        "-movflags", "+faststart",
                                        str(output_mp4), "-y"
                                    ]
                                    proc = subprocess.run(cmd, capture_output=True, text=True)
                                    if proc.returncode != 0:
                                        self.last_error = f"FFmpeg erro ao converter WebP->MP4: {proc.stderr[:300]}"
                                        return False
                                    return output_mp4.exists()
                                self.last_error = f"Erro HTTP {view_res.status_code} ao baixar WebP do ComfyUI"
                                return False
                            self.last_error = "ComfyUI concluiu sem saída de vídeo no nó 13"
                            return False
            self.last_error = f"Timeout após {timeout_sec}s aguardando MiniMax no ComfyUI."
            logger.error(self.last_error)
            return False
