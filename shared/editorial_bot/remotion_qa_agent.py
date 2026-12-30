#!/usr/bin/env python3
"""
Remotion Composition QA Agent.
Reviews the final rendered Remotion MP4 composition without ever regenerating
keyframes or MiniMax video clips. Validates and tunes:
  1. Pill placement & safe margins (no overlap with header, subtitles, or focal art).
  2. 9:16 video framing (crop, vertical offset, camera_type).
  3. Dialogue-synchronized pill timing (pills appear when their concept is spoken,
     never all dumped at the start of the beat).
"""

import asyncio
import json
import logging
import os
import subprocess
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

from google import genai
from google.genai import types

from .config import GEMINI_MODEL

logger = logging.getLogger("remotion_qa_agent")

ALLOWED_REMOTION_FIELDS = (
    "pill_cues",
    "header_top",
    "framing_y_offset",
    "object_position",
    "camera_type",
)


def extract_remotion_beat_frames(
    video_path: Path,
    compiled_beats: List[Dict[str, Any]],
    out_dir: Path,
    fps: int = 30,
) -> List[Dict[str, Any]]:
    """
    Extracts 3 representative frames per non-outro beat (early, mid, late)
    from the rendered Remotion MP4 for multimodal layout & framing inspection.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("rem_*.png"):
        old.unlink(missing_ok=True)

    extracted: List[Dict[str, Any]] = []
    for b in compiled_beats:
        if b.get("is_silent_outro"):
            continue
        bid = b.get("id", "beat-01")
        start_f = int(b.get("start", 0))
        dur_f = max(30, int(b.get("duration", 90)))
        sample_offsets = [
            ("early", min(dur_f - 10, 15)),
            ("mid", dur_f // 2),
            ("late", max(15, dur_f - 25)),
        ]
        for label, offset_f in sample_offsets:
            t_sec = round((start_f + offset_f) / max(1, fps), 3)
            out_png = out_dir / f"rem_{bid}_{label}.png"
            cmd = [
                "ffmpeg", "-y", "-v", "error",
                "-ss", f"{t_sec:.3f}",
                "-i", str(video_path),
                "-frames:v", "1",
                "-q:v", "2",
                str(out_png),
            ]
            try:
                subprocess.run(cmd, check=True, capture_output=True)
                if out_png.exists():
                    extracted.append({
                        "beat_id": bid,
                        "phase": label,
                        "local_frame": offset_f,
                        "timestamp_sec": t_sec,
                        "path": out_png,
                    })
            except Exception as e:
                logger.warning(f"Could not extract Remotion frame {bid}/{label}: {e}")
    return extracted


class RemotionQAAgent:
    """
    Multimodal QA agent for the final Remotion composition.
    Strictly read-only with respect to keyframes and MiniMax video clips:
    it only tunes Remotion layout, framing, and dialogue-synced pill cues.
    """

    def __init__(self, gemini_client: Optional[genai.Client] = None):
        if gemini_client is not None:
            self.client = gemini_client
        else:
            api_key = os.getenv("GEMINI_API_KEY", "").strip()
            if not api_key:
                raise ValueError("GEMINI_API_KEY no configurada en el ambiente.")
            self.client = genai.Client(api_key=api_key)

    async def review_composition(
        self,
        video_path: Path,
        compiled_project: Dict[str, Any],
        snap_dir: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """
        Inspects rendered frames + compiled beat timing (subtitles & pills) and returns:
        {
          "verdict": "APPROVE" | "REJECT",
          "issues": [{"beat_id": "...", "category": "...", "description": "..."}],
          "adjustments": [{"beat_id": "...", "pill_cues": [...], "header_top": 130, ...}]
        }
        """
        beats = compiled_project.get("beats", [])
        fps = int(compiled_project.get("fps", 30) or 30)
        style_ref = str(compiled_project.get("style_block") or compiled_project.get("visual_direction") or "").strip()
        target_snap_dir = snap_dir or (video_path.parent / "remotion_qa_snapshots")
        frames = extract_remotion_beat_frames(video_path, beats, target_snap_dir, fps=fps)

        if not frames:
            return {
                "verdict": "REJECT",
                "issues": [{"beat_id": "all", "category": "video_framing", "description": "No se pudieron extraer fotogramas del render de Remotion."}],
                "adjustments": [],
            }

        beats_summary = []
        for b in beats:
            if b.get("is_silent_outro"):
                continue
            beats_summary.append({
                "id": b.get("id"),
                "duration_frames": b.get("duration"),
                "audio_frames": b.get("audio_frames"),
                "cameraType": b.get("cameraType"),
                "header_top": b.get("header_top", 130),
                "framing_y_offset": b.get("framing_y_offset", 0),
                "object_position": b.get("object_position", "center center"),
                "pills": b.get("pills", []),
                "subtitles": b.get("subtitles", []),
            })

        instruction = f"""Eres el Agente Revisor de Composición Final de Remotion del estudio Sundiall.
IMPORTANTE: NO debes sugerir regenerar fotogramas (FLUX) ni clips de video (MiniMax). Solo puedes revisar y ajustar parámetros de composición Remotion.

TIMING Y METADATOS COMPILADOS DE LOS BEATS (30fps):
{json.dumps(beats_summary, ensure_ascii=False, indent=2)}
{f"ESTILO OFICIAL DEL PROYECTO: {style_ref}" if style_ref else ""}

CRITERIOS OBLIGATORIOS DE REVISIÓN:
1. **pill_placement (Ubicación de píldoras)**:
   - Verifica que las píldoras no se recorten en los bordes, no choquen con el badge de fecha (`top: 55`), el logo/marca de agua, el título/subtítulo ni la caja de subtítulos inferior (`bottom: 240`), y no tapen el punto focal principal de la escena.
   - Si colisionan o tapan el sujeto central, sugiere ajustar `header_top` (p. ej. 110–155).
2. **video_framing (Encuadre 9:16 del video)**:
   - Verifica que el encuadre vertical 9:16 sea limpio, sin cortes bruscos del sujeto principal, sin barras negras ni zoom excesivo.
   - Si el sujeto queda descentrado verticalmente, sugiere `framing_y_offset` (entero en px, p. ej. -80 a +80), `object_position` (ej. `"center top"`, `"center 35%"`, `"center center"`) o `camera_type` (`"zoom-in"`, `"pan-up"`, `"diagonal-drift"`, `"zoom-out"`, `"slow-ascend"`).
3. **pill_dialogue_sync (Sincronización píldoras vs diálogo)**:
   - Cada píldora DEBE aparecer cuando su concepto es mencionado o descrito en los `subtitles` / narración hablada del beat.
   - RECHAZA si todas las píldoras aparecen juntas o casi al mismo tiempo al inicio del beat (ej. todas con `cue_frame < 55` en un beat con `audio_frames > 150`) o fuera de sincronía con el segmento del subtítulo correspondiente.
   - Cuando rechaces por sincronía, devuelve `pill_cues`: lista exacta de enteros (`cue_frame` local dentro del beat) alineados al `start` del subtítulo donde se describe cada píldora.
4. **style_consistency (Consistencia de estilo visual entre todos los beats)**:
   - Compara TODOS los beats entre sí (`beat-01`, `beat-02`, ..., `beat-0N`) y verifica que compartan la MISMA técnica visual, paleta cromática, nivel de abstracción y lenguaje gráfico.
   - RECHAZA (`category: "style_consistency"`) si el video mezcla estilos distintos entre beats (por ejemplo: un beat en ilustración plana Bauhaus de papel recortado, otro con collage fotográfico realista, otro en 3D CGI, acuarela o paleta/textura incompatible). Reporta exactamente qué `beat_id`(s) rompen la unidad estética (sin inventar regeneración de clips).

Responde ÚNICAMENTE en JSON válido con este esquema exacto:
{{
  "verdict": "APPROVE" | "REJECT",
  "issues": [
    {{
      "beat_id": "beat-01",
      "category": "pill_placement" | "video_framing" | "pill_dialogue_sync" | "style_consistency",
      "description": "Descripción concreta del problema"
    }}
  ],
  "adjustments": [
    {{
      "beat_id": "beat-01",
      "pill_cues": [15, 110, 220],
      "header_top": 130,
      "framing_y_offset": 0,
      "object_position": "center center",
      "camera_type": "zoom-in"
    }}
  ]
}}
Si todo cumple los 3 criterios, devuelve `"verdict": "APPROVE"`, `"issues": []`, `"adjustments": []`."""

        contents: List[Any] = []
        for fr in frames:
            contents.append(
                f"Frame [{fr['beat_id']} - {fr['phase']} | local_frame={fr['local_frame']} | t={fr['timestamp_sec']}s]:"
            )
            contents.append(types.Part.from_bytes(data=fr["path"].read_bytes(), mime_type="image/png"))
        contents.append(instruction)

        def _call():
            return self.client.models.generate_content(
                model=GEMINI_MODEL,
                contents=contents,
                config=types.GenerateContentConfig(
                    temperature=0.1,
                    response_mime_type="application/json",
                ),
            )

        resp = await asyncio.to_thread(_call)
        data = json.loads(resp.text)
        verdict = str(data.get("verdict", "APPROVE")).upper()
        if verdict not in ("APPROVE", "REJECT"):
            verdict = "APPROVE"
        return {
            "verdict": verdict,
            "issues": data.get("issues") or [],
            "adjustments": data.get("adjustments") or [],
        }


def apply_remotion_adjustments(project_dir: Path, adjustments: List[Dict[str, Any]]) -> bool:
    """
    Applies Remotion-only layout/framing/pill-timing adjustments to beats.json.
    Never modifies prompts, keyframes, or MiniMax clips.
    """
    beats_file = project_dir / "beats.json"
    if not beats_file.exists() or not adjustments:
        return False

    data = json.loads(beats_file.read_text(encoding="utf-8"))
    by_id = {adj.get("beat_id"): adj for adj in adjustments if isinstance(adj, dict) and adj.get("beat_id")}
    changed = False

    for b in data.get("beats", []):
        adj = by_id.get(b.get("id"))
        if not adj:
            continue
        for key in ALLOWED_REMOTION_FIELDS:
            if key in adj and adj[key] is not None:
                if key == "pill_cues":
                    cues = adj[key]
                    if isinstance(cues, list) and len(cues) == len(b.get("pills", [])):
                        b["pill_cues"] = [max(8, int(c)) for c in cues]
                        changed = True
                elif key == "header_top":
                    b["header_top"] = max(70, min(260, int(adj[key])))
                    changed = True
                elif key == "framing_y_offset":
                    b["framing_y_offset"] = max(-200, min(200, int(adj[key])))
                    changed = True
                elif key == "object_position":
                    b["object_position"] = str(adj[key]).strip()
                    changed = True
                elif key == "camera_type":
                    b["camera_type"] = str(adj[key]).strip()
                    changed = True

    if changed:
        beats_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return changed


async def run_remotion_qa(
    slug: str,
    video_path: Path,
    projects_dir: Path,
    render_fn: Optional[Callable[[str], Awaitable[Optional[Path]]]] = None,
    qa_agent: Optional[RemotionQAAgent] = None,
    notify: Optional[Callable[[str], Awaitable[None]]] = None,
    max_retries: int = 1,
) -> Dict[str, Any]:
    """
    Runs the Remotion Composition QA loop on final.mp4.
    If rejected and Remotion-only adjustments are returned, applies them to beats.json
    and re-renders Remotion ONLY (never regenerating keyframes or MiniMax clips).
    """
    agent = qa_agent or RemotionQAAgent()
    project_dir = projects_dir / slug
    remotion_json = project_dir.parent.parent / "tools" / "vox-styled-reels" / "remotion" / "active_project_data.json"
    if not remotion_json.exists():
        from .project_compiler import compile_project_data
        compiled_project = compile_project_data(slug)
    else:
        compiled_project = json.loads(remotion_json.read_text(encoding="utf-8"))

    current_video = video_path
    last_review: Dict[str, Any] = {"verdict": "APPROVE", "issues": [], "adjustments": []}

    for attempt in range(max_retries + 1):
        review = await agent.review_composition(current_video, compiled_project)
        last_review = review
        if review["verdict"] == "APPROVE":
            if notify:
                await notify(f"✅ <b>Remotion QA aprobado</b> para <code>{slug}</code> (píldoras, encuadre y sincronía con diálogo).")
            return review

        adjustments = review.get("adjustments") or []
        if attempt >= max_retries or not adjustments or not render_fn:
            break

        if notify:
            issues_txt = "; ".join(f"{i.get('beat_id')}: {i.get('description')}" for i in review.get("issues", [])[:3])
            await notify(f"🛠️ <b>Remotion QA ajustando composición</b> en <code>{slug}</code> (sin regenerar clips): {issues_txt}")

        changed = apply_remotion_adjustments(project_dir, adjustments)
        if not changed:
            break

        new_video = await render_fn(slug)
        if new_video and new_video.exists():
            current_video = new_video
            if remotion_json.exists():
                compiled_project = json.loads(remotion_json.read_text(encoding="utf-8"))

    return last_review
