import asyncio
import json
import logging
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from google import genai
from google.genai import types
from PIL import Image, ImageChops, ImageStat

from .config import GEMINI_MODEL
from .taste_engine import FLUX_STYLE_CONTRACT, TasteEngine

logger = logging.getLogger("visual_qa_agent")

# Closed catalog of safe 2D MiniMax motion presets (prevents 3D drift & off-screen hallucination)
SAFE_MOTION_PRESETS: Dict[str, str] = {
    "stationary_breathing": "Static camera. Gentle 2D breathing and subtle micro-vibration of the main paper-cut subject while the background stays anchored.",
    "zoom_in_slow": "Very slow, continuous 2D zoom-in toward the central subject without altering geometry, keeping all paper-cut layers flat.",
    "single_object_gentle_shift": "Static camera. Only one foreground paper-cut object tilts, presses, or shifts smoothly while all other layers stay completely still.",
    "subtle_light_pulse": "Static camera. Soft directional warm light pulses gently across the translucent paper-cut layer with minimal displacement.",
}


@dataclass
class SnapshotFrame:
    timestamp_sec: float
    label: str
    path: Path
    delta_from_prev_pct: Optional[float] = None


def probe_video_info(video_path: Path) -> Tuple[float, int]:
    """Returns (duration_sec, total_frames) using ffprobe."""
    cmd = [
        "ffprobe",
        "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=nb_frames,r_frame_rate:format=duration",
        "-of", "json",
        str(video_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    info = json.loads(res.stdout)
    duration = float(info.get("format", {}).get("duration", 0.0) or 0.0)
    streams = info.get("streams", [])
    nb_frames = 0
    if streams:
        raw_nb = streams[0].get("nb_frames")
        if raw_nb and str(raw_nb).isdigit():
            nb_frames = int(raw_nb)
        if duration <= 0.0:
            rate_str = streams[0].get("r_frame_rate", "30/1")
            num, den = (int(x) for x in rate_str.split("/")) if "/" in rate_str else (30, 1)
            fps = num / max(den, 1)
            duration = nb_frames / max(fps, 1.0)
    return duration, nb_frames


def compute_frame_delta_pct(img_a: Path, img_b: Path) -> float:
    """Computes normalized mean pixel difference percentage (0..100) between two frames."""
    with Image.open(img_a) as a, Image.open(img_b) as b:
        a_rgb = a.convert("RGB").resize((320, 568))
        b_rgb = b.convert("RGB").resize((320, 568))
        diff = ImageChops.difference(a_rgb, b_rgb)
        stat = ImageStat.Stat(diff)
        mean_channel = sum(stat.mean) / 3.0
        return round((mean_channel / 255.0) * 100.0, 2)


def extract_video_snapshots(video_path: Path, out_dir: Path) -> List[SnapshotFrame]:
    """
    Extracts snapshots at t=0.0s, 1.0s, 2.0s, ... up to floor(duration),
    plus the exact final frame if duration < 1.0s or not an integer second.
    Computes pairwise pixel delta % between consecutive snapshots.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("snap_*.png"):
        old.unlink(missing_ok=True)

    duration, _ = probe_video_info(video_path)
    timestamps: List[float] = [0.0]
    sec = 1
    while sec < duration - 0.05:
        timestamps.append(float(sec))
        sec += 1

    final_t = max(0.0, round(duration - 0.04, 3))
    if final_t - timestamps[-1] > 0.05 or len(timestamps) == 1:
        if duration > 0.05:
            timestamps.append(final_t)

    snapshots: List[SnapshotFrame] = []
    for idx, t in enumerate(timestamps):
        is_last = idx == len(timestamps) - 1 and idx > 0 and abs(t - round(t)) > 0.05
        label = f"t={t:.2f}s (final)" if is_last else f"t={t:.1f}s"
        out_png = out_dir / f"snap_{idx:02d}_{t:.2f}s.png"
        cmd = [
            "ffmpeg", "-y", "-v", "error",
            "-ss", f"{t:.3f}",
            "-i", str(video_path),
            "-frames:v", "1",
            "-q:v", "2",
            str(out_png),
        ]
        subprocess.run(cmd, check=True, capture_output=True)
        if not out_png.exists() and idx == len(timestamps) - 1:
            # Fallback: grab very last frame via sseof
            cmd_eof = [
                "ffmpeg", "-y", "-v", "error",
                "-sseof", "-0.05",
                "-i", str(video_path),
                "-frames:v", "1",
                str(out_png),
            ]
            subprocess.run(cmd_eof, check=True, capture_output=True)

        if out_png.exists():
            delta = None
            if snapshots:
                delta = compute_frame_delta_pct(snapshots[-1].path, out_png)
            snapshots.append(SnapshotFrame(timestamp_sec=t, label=label, path=out_png, delta_from_prev_pct=delta))

    return snapshots


class VisualQAAgent:
    """
    Dual-phase multimodal QA & prompt refinement agent:
    - review_keyframe: evaluates first frame against beat contract (5W, style, safe zones).
    - review_video: evaluates 0s..1s..end snapshots + pixel deltas differentially to interpret actions.
    - refine_prompt: rewrites flux_prompt or minimax_prompt using critic feedback + attempt history.
    """

    def __init__(
        self,
        gemini_client: Optional[genai.Client] = None,
        taste_engine: Optional[TasteEngine] = None,
    ):
        if gemini_client is not None:
            self.client = gemini_client
        else:
            api_key = os.getenv("GEMINI_API_KEY", "").strip()
            if not api_key:
                raise ValueError("GEMINI_API_KEY no configurada en el ambiente.")
            self.client = genai.Client(api_key=api_key)
        self.taste = taste_engine or TasteEngine()

    async def review_keyframe(
        self,
        image_path: Path,
        beat: Dict[str, Any],
        prompt_used: str = "",
        reference_style_image: Optional[Path] = None,
        style_block: str = "",
    ) -> Dict[str, Any]:
        """Evaluates a generated keyframe against the beat's narration, scene_description, and project style consistency."""
        img_bytes = image_path.read_bytes()
        has_ref = bool(reference_style_image and reference_style_image.exists() and reference_style_image.resolve() != image_path.resolve())
        style_note = f"\n- Estilo oficial del proyecto: \"{style_block}\"" if style_block else ""
        ref_rule = (
            "\n6. cross_beat_style_consistency: Compara este fotograma contra el [Fotograma Ancla de Estilo del Proyecto] adjunto. "
            "Ambos DEBEN pertenecer exactamente al mismo estilo visual, técnica gráfica (ej. papel recortado plano Bauhaus vs collage fotográfico vs 3D), "
            "tratamiento de bordes/sombras y paleta cromática coherente. Si mezcla otro estilo visual distinto al del ancla, RECHAZA como `deal_breaker`."
            if has_ref
            else ""
        )
        instruction = f"""Eres el Agente Crítico de Calidad Visual (Vision QA) de un estudio documental.
Tu tarea es evaluar si este primer fotograma (keyframe) cumple con el beat del guion ANTES de gastar GPU generando el video.
Sé estricto pero justo. Evalúa contra el BEAT ORIGINAL, no solo si obedeció el prompt.

BEAT:
- ID: {beat.get('id')}
- Título en pantalla: {beat.get('title')}
- Narración hablada: "{beat.get('narration', '')}"
- Descripción esperada de escena: "{beat.get('scene_description', '')}"
- Explicación didáctica: "{beat.get('visual_explanation_pt', '')}"
- Prompt usado: "{prompt_used}"{style_note}

CRITERIOS DE EVALUACIÓN (ENFÓCATE EN LO ESENCIAL, NO EN MICRO-PROPS):
1. core_action_clear: ¿Se entiende de inmediato la ACCIÓN PRINCIPAL didáctica de la narración (`narration`) con su sujeto y objeto central? IMPORTANTE: NO rechaces si faltan objetos secundarios/de fondo (ej. campana extractora, bandeja extra, tira secundaria) o si hay elementos de relleno inofensivos, siempre que la acción central sea clara.
2. style_compliance: ¿Mantiene estilo editorial/collage Bauhaus/Constructivista o ilustración de papel recortado? IMPORTANTE: Sombras de recorte de papel (drop shadows) y ligeros efectos de relieve/profundidad entre capas de papel son DESEABLES y NO son deal-breakers; NO rechaces por sombras ni por leve relieve de papel. Rechaza SOLO si es render 3D plástico/CGI brillante obvio o fotorrealismo fotográfico.
3. anatomical_consistency: Cuando la escena dibuje figuras que requieran anatomía reconocible (humanos, animales, plantas, etc.), verifica estrictamente su coherencia anatómica, proporciones y relación física con los objetos:
   - Humanos (conteo y proporciones): cuenta explícitamente los dedos de cada mano/pie visible (exactamente 5 dedos por mano/pie completo; rechaza si faltan dedos como 4 o sobran como 6+, o si están fusionados). Verifica además las **proporciones internas**: el pulgar debe tener longitud, grosor e inserción naturales (rechaza pulgares gigantes o más largos que los demás dedos), dedos proporcionales entre sí y palma proporcionada sin hipertrofia ni muñecas/brazos deformes.
   - Relación física y escala mano-objeto: si una mano sostiene objetos, el **agarre debe ser físicamente creíble** (dedos apoyando o envolviendo el objeto; rechaza objetos que parezcan flotando o pegados delante de la palma sin sujeción real). Verifica la **escala relativa realista** entre la mano y los objetos (ej. un microchip no puede medir lo mismo que un reloj inteligente o que toda la palma, salvo macro extremo sin mano completa).
   - Animales: número correcto de patas, alas, ojos, orejas y cola según la especie, con proporciones corporales coherentes y sin extremidades faltantes, extra o fusionadas.
   - Plantas y organismos: conexión estructural coherente (tallos, hojas, raíces, ramas o pétalos unidos de forma natural, sin fragmentos desconectados ni deformaciones).
   Incluso en ilustración plana Bauhaus o papel recortado, cualquier inconsistencia anatómica, desproporción grave de mano/dedos, agarre físicamente imposible o escala absurda mano-objeto es un fallo crítico (`deal_breaker`).
4. no_garbled_text: ¿Está libre de texto basura prominente o marcas de agua?
5. animation_readiness: ¿El sujeto y el objeto central tienen una pose clara para animarse?{ref_rule}

Responde ÚNICAMENTE en JSON válido con este esquema exacto (Rúbrica Ponderada):
{{
  "score": 0,
  "deal_breakers": ["SOLO fallos críticos: inconsistencia o deformidad anatómica (ej. dedos faltantes o sobrantes en manos, patas extra en animales, partes desconectadas en plantas), ruptura de estilo respecto al proyecto/ancla (estilos mezclados), texto basura grande, acción incomprensible o render 3D plástico/fotorrealismo; lista vacía [] si no hay"],
  "minor_issues": ["detalles menores no bloqueantes (ej. prop secundario faltante, ligera sombra de papel)"],
  "verdict": "APPROVE" | "REJECT",
  "confidence": 0.0,
  "observed_summary": "Descripción breve en español de lo que realmente se ve en la imagen",
  "matched_elements": ["elemento presente 1", "..."],
  "missing_or_wrong": ["problema principal si existe"],
  "actionable_fix": "Si REJECT, instrucción concreta en español para REEMPLAZAR el fallo manteniendo prompt corto. Si APPROVE, cadena vacía."
}}
REGLA DE VEREDICTO: Si deal_breakers está vacío y score >= 75, verdict DEBE ser "APPROVE"."""

        def _call():
            contents: List[Any] = []
            if has_ref and reference_style_image is not None:
                contents.append("Fotograma Ancla de Estilo del Proyecto (el nuevo fotograma DEBE mantener exactamente esta misma estética y técnica visual):")
                contents.append(types.Part.from_bytes(data=reference_style_image.read_bytes(), mime_type="image/png"))
            contents.append("Fotograma candidato a evaluar:")
            contents.append(types.Part.from_bytes(data=img_bytes, mime_type="image/png"))
            contents.append(instruction)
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
        deal_breakers = data.get("deal_breakers") or []
        score = int(data.get("score", 80 if data.get("verdict") == "APPROVE" else 50) or 0)
        data["score"] = score
        data["deal_breakers"] = deal_breakers
        data["verdict"] = "APPROVE" if (not deal_breakers and score >= 75) else "REJECT"
        return data

    async def select_best_keyframe(
        self,
        candidates: List[Path],
        beat: Dict[str, Any],
        prompt_used: str = "",
        reference_style_image: Optional[Path] = None,
        style_block: str = "",
    ) -> Tuple[Path, Dict[str, Any]]:
        """Evaluates N candidates in parallel and returns (best_path, best_review_dict)."""
        reviews = await asyncio.gather(
            *(
                self.review_keyframe(
                    c,
                    beat,
                    prompt_used=prompt_used,
                    reference_style_image=reference_style_image,
                    style_block=style_block,
                )
                for c in candidates
            )
        )
        best_idx = 0
        best_key = (-1, -1)
        for i, rev in enumerate(reviews):
            is_app = 1 if rev.get("verdict") == "APPROVE" else 0
            score = int(rev.get("score", 0) or 0)
            if (is_app, score) > best_key:
                best_key = (is_app, score)
                best_idx = i
        return candidates[best_idx], reviews[best_idx]

    async def review_video(
        self,
        snapshots: List[SnapshotFrame],
        beat: Dict[str, Any],
        motion_prompt_used: str = "",
        keyframe_path: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """
        Evaluates a sequence of video snapshots (0s, 1s, ..., end) and their pixel deltas
        using differential analysis to interpret actions and detect temporal defects.
        """
        if not snapshots:
            return {
                "verdict": "REJECT",
                "confidence": 1.0,
                "root_cause": "MOTION_ISSUE",
                "interval_deltas": [],
                "interpreted_action": "No se pudieron extraer fotogramas del video.",
                "issues": ["Sin snapshots"],
                "actionable_fix": "Verificar exportación de video y reintentar.",
            }

        deltas = [s.delta_from_prev_pct for s in snapshots if s.delta_from_prev_pct is not None]
        if deltas and max(deltas) < 0.25:
            return {
                "verdict": "REJECT",
                "confidence": 0.99,
                "root_cause": "MOTION_ISSUE",
                "interval_deltas": [
                    {"interval": f"{snapshots[i].label} -> {snapshots[i+1].label}", "delta_pct": snapshots[i+1].delta_from_prev_pct, "change": "Imagen prácticamente congelada"}
                    for i in range(len(snapshots) - 1)
                ],
                "interpreted_action": "Video estático sin movimiento perceptible entre fotogramas.",
                "issues": [f"Delta máximo de píxeles muy bajo ({max(deltas):.2f}%)"],
                "actionable_fix": "Simplificar la acción a un único movimiento físico claro y aumentar el desplazamiento visible en el motion prompt.",
            }

        delta_summary = "\n".join(
            f"- {snapshots[i].label} -> {snapshots[i+1].label}: diferencia de píxeles = {snapshots[i+1].delta_from_prev_pct}%"
            for i in range(len(snapshots) - 1)
        )

        instruction = f"""Eres el Agente Inspector Temporal de Video (Vision QA) de un estudio documental.
Recibirás una secuencia ordenada de fotogramas extraídos de un clip de video (al inicio t=0.0s, cada segundo, y el fotograma final) junto con la métrica de cambio de píxeles entre intervalos.

BEAT DEL GUION:
- ID: {beat.get('id')}
- Narración: "{beat.get('narration', '')}"
- Acción esperada (animation_summary): "{beat.get('animation_summary', '')}"
- Movimiento de cámara: "{beat.get('camera_move', '')}"
- Motion prompt usado: "{motion_prompt_used}"

MÉTRICAS OBJETIVAS DE CAMBIO ENTRE FOTOGRAMAS:
{delta_summary}

TU TAREA (ANÁLISIS DIFERENCIAL + FIDELIDAD VISUAL OBLIGATORIA):
1. FIDELIDAD DE ESTILO CON EL FOTOGRAMA ORIGINAL (REGLA CRÍTICA): Compara TODOS los fotogramas del video ([t=0.0s]..[t=end]) contra el [Fotograma de Referencia Original].
   RECHAZA INMEDIATAMENTE (verdict="REJECT", root_cause="MOTION_ISSUE") si el video:
   - Cambia el estilo visual del fotograma (ej. pasa de ilustración plana / recorte de papel / Bauhaus a render 3D plástico CGI, fotorrealismo o plastilina; nota: sombras suaves de papel recortado y leve relieve son aceptables si mantienen la estética de papel del fotograma);
   - Altera la paleta de colores, el color del fondo, la ropa/rostro del personaje o los materiales respecto al fotograma de referencia;
   - Inventa objetos, nubes, marcos o texto inexistentes en el fotograma original.
2. ANÁLISIS DIFERENCIAL POR INTERVALO: Compara cada fotograma consecutivo (t0->t1, t1->t2, etc.) e identifica QUÉ cambió exactamente (posición de manos, objetos, cámara, deformaciones).
3. ACCIÓN Y DEFECTOS TEMPORALES/ANATÓMICOS: Deduce qué acción está ocurriendo realmente y verifica si coincide con el beat, sin morphing/derretimiento de objetos, inconsistencias anatómicas (manos a las que les faltan o sobran dedos, pulgares o extremidades desproporcionadas, dedos fusionados, objetos sostenidos que flotan o cambian de escala respecto a la mano, extremidades duplicadas o deformadas en humanos/animales/plantas durante el movimiento) o escena congelada.
4. Si rechazas (REJECT), clasifica `root_cause`:
   - "MOTION_ISSUE": el keyframe inicial sirve, pero hubo deriva de estilo visual, movimiento nulo/errático o deformación.
   - "KEYFRAME_BLOCKER": la composición del primer fotograma impide físicamente realizar la acción pedida.

Responde ÚNICAMENTE en JSON válido con este esquema exacto:
{{
  "verdict": "APPROVE" | "REJECT",
  "confidence": 0.0,
  "root_cause": "NONE" | "MOTION_ISSUE" | "KEYFRAME_BLOCKER",
  "interval_deltas": [
    {{"interval": "t=0.0s -> t=1.0s", "change": "Qué se movió o cambió concretamente"}}
  ],
  "interpreted_action": "Resumen en español de la acción real observada en la secuencia",
  "issues": ["defecto 1 si existe"],
  "actionable_fix": "Si REJECT, cambio concreto para el agente de prompts. Si APPROVE, cadena vacía."
}}"""

        contents: List[Any] = []
        if keyframe_path and keyframe_path.exists():
            contents.append("Fotograma de Referencia Original (estilo visual exacto que el video DEBE mantener en todo momento):")
            contents.append(types.Part.from_bytes(data=keyframe_path.read_bytes(), mime_type="image/png"))
        for snap in snapshots:
            contents.append(f"Fotograma [{snap.label}] (delta previo: {snap.delta_from_prev_pct}%):")
            contents.append(types.Part.from_bytes(data=snap.path.read_bytes(), mime_type="image/png"))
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
        return json.loads(resp.text)

    async def refine_prompt(
        self,
        mode: str,
        beat: Dict[str, Any],
        previous_prompt: str,
        critic_feedback: Dict[str, Any],
        history: Optional[List[str]] = None,
        keyframe_path: Optional[Path] = None,
    ) -> str:
        """
        Rewrites a 'flux_prompt' (image) or 'minimax_prompt' (video) addressing the critic's
        actionable_fix while keeping full fidelity to the beat and avoiding past failed variations.
        """
        history_txt = "\n".join(f"- Intento previo {i+1}: {h[:240]}" for i, h in enumerate(history or []))
        memory_block = self.taste.get_prompt_memory_block(refresh=True)

        is_video = mode == "video"
        presets_txt = "\n".join(f"  - {k}: {v}" for k, v in SAFE_MOTION_PRESETS.items())
        target_desc = (
            "prompt de animación MiniMax-H3-Tiny en inglés (manteniendo exactamente el formato: "
            "`For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\\n\\n"
            "integrated_multimodal_description: [Shot 1] A flat 2D paper-cut illustration faithfully reproducing the exact style and flat color palette of <Picture 1>, maintaining a strict 2D plane with zero 3D depth, no volumetric lighting, and no 3D morphing. ...\\noverall_soundscape: N/A\\nnon_diegetic_music: N/A`). "
            f"CATÁLOGO CERRADO DE MOVIMIENTOS SEGUROS (elige exactamente UNO y aplícalo):\n{presets_txt}\n"
            "PROHIBIDO usar zoom_out, pan lateral o movimientos bruscos que inventen bordes nuevos."
            if is_video
            else (
                f"{FLUX_STYLE_CONTRACT} "
                "REGLA CLAVE: REEMPLAZA la cláusula problemática del prompt anterior en lugar de acumular texto extra."
            )
        )

        instruction = f"""Eres el Agente Ingeniero de Prompts del estudio Sundiall.
El Agente Crítico rechazó el resultado anterior. Debes reescribir el {target_desc}.

BEAT ORIGINAL:
- Narración: "{beat.get('narration', '')}"
- Escena esperada: "{beat.get('scene_description', '')}"
- Acción esperada: "{beat.get('animation_summary', '')}"

PROMPT ANTERIOR RECHAZADO:
{previous_prompt}

FEEDBACK DEL CRÍTICO:
- Problemas detectados: {json.dumps(critic_feedback.get('issues') or critic_feedback.get('missing_or_wrong', []), ensure_ascii=False)}
- Corrección solicitada: {critic_feedback.get('actionable_fix', '')}

HISTORIAL PREVIO (no repitas el mismo error):
{history_txt or 'Ninguno'}

{memory_block}

REGLAS:
- Aplica la corrección solicitada de forma directa y concreta.
- Si el crítico reporta un fallo anatómico (ej. dedos faltantes/sobrantes, extremidades o proporciones erróneas en humanos, animales o plantas), especifica explícitamente la anatomía correcta (ej. `anatomically accurate five-fingered hand`) o simplifica la pose/encuadre (ej. perfil limpio o silueta de mano cerrada) para evitar deformaciones del modelo.
- Si es VIDEO y recibes la imagen de <Picture 1>, OBSERVA la pose real del fotograma y ADAPTA el movimiento a lo que YA está en posición (ej. si un dedo o brazo ya está sobre el objeto, anima ESE elemento; no pidas que un elemento lejano viaje por la pantalla). Si un preset de acción falló 2 veces, pivota a `subtle_light_pulse` o `zoom_in_slow`.
- REDUCE PROPS AL MÍNIMO: elimina objetos secundarios de la escena original y quédate solo con 1 sujeto + 1 acción + máximo 2 objetos centrales.
- Cero texto, letras, números o marcas de agua en la escena.
- Devuelve ÚNICAMENTE JSON válido: {{"refined_prompt": "..."}}"""

        contents: Any = instruction
        if is_video and keyframe_path and keyframe_path.exists():
            contents = [
                "Fotograma base <Picture 1> (observa la pose y posiciones reales antes de escribir el movimiento):",
                types.Part.from_bytes(data=keyframe_path.read_bytes(), mime_type="image/png"),
                instruction,
            ]

        def _call():
            return self.client.models.generate_content(
                model=GEMINI_MODEL,
                contents=contents,
                config=types.GenerateContentConfig(
                    temperature=0.3,
                    response_mime_type="application/json",
                ),
            )

        resp = await asyncio.to_thread(_call)
        data = json.loads(resp.text)
        return (data.get("refined_prompt") or previous_prompt).strip()

    async def propose_new_scene(
        self,
        beat: Dict[str, Any],
        style_block: str,
        failure_stage: str,
        img_history: Optional[List[str]] = None,
        vid_history: Optional[List[str]] = None,
        last_feedback: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, str]:
        """
        After the reflection pause still fails, diagnoses the root difficulties and proposes
        a brand-new, simpler visual scene (keyframe + animation) preserving the project's style_block.
        """
        fb = last_feedback or {}
        issues = fb.get("deal_breakers") or fb.get("issues") or fb.get("missing_or_wrong") or []
        presets_txt = "\n".join(f"  - {k}: {v}" for k, v in SAFE_MOTION_PRESETS.items())
        prev_prompts = "\n".join(
            [f"- [IMG {i+1}] {p[:180]}" for i, p in enumerate((img_history or [])[-3:])]
            + [f"- [VID {i+1}] {p[:180]}" for i, p in enumerate((vid_history or [])[-3:])]
        )

        instruction = f"""Eres el Director Creativo de Sundiall.
La escena actual de este beat SIGUIÓ FALLANDO incluso después de la pausa reflexiva (fase: {failure_stage}).

BEAT:
- Narración: "{beat.get('narration', '')}"
- Escena que falló: "{beat.get('scene_description', '')}"
- Problemas acumulados: {json.dumps(issues, ensure_ascii=False)}
- Último ajuste fallido: "{fb.get('actionable_fix', '')}"
- Intentos recientes:\n{prev_prompts or 'Ninguno'}

ESTILO SELECCIONADO DEL PROYECTO (OBLIGATORIO MANTENERLO):
{style_block or FLUX_STYLE_CONTRACT}

TU MISIÓN:
1. Reflexiona brevemente sobre cuáles fueron las dificultades técnicas/visuales que hicieron fallar la escena anterior (ej. anatomía compleja, demasiados objetos, movimiento imposible para MiniMax-H3).
2. Propón una **NUEVA ESCENA** completamente distinta (otra metáfora visual o encuadre más limpio), fiel a la narración del beat, con MÁXIMO 1 sujeto/objeto protagonista sobre fondo limpio, cero texto/números, y manteniendo 100% el estilo seleccionado.
3. Redacta el nuevo `flux_prompt` en inglés (incorporando el estilo seleccionado y `{FLUX_STYLE_CONTRACT}`).
4. Redacta el nuevo `minimax_prompt` en inglés usando el formato estándar (`For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\\n\\nintegrated_multimodal_description: [Shot 1] A flat 2D paper-cut illustration faithfully reproducing the exact style and flat color palette of <Picture 1>, maintaining a strict 2D plane with zero 3D depth, no volumetric lighting, and no 3D morphing. ...\\noverall_soundscape: N/A\\nnon_diegetic_music: N/A`) y eligiendo UNO de estos movimientos seguros:\n{presets_txt}

Devuelve ÚNICAMENTE JSON válido con estas 4 claves:
{{"difficulties": "...", "scene_description": "...", "flux_prompt": "...", "minimax_prompt": "..."}}"""

        def _call():
            return self.client.models.generate_content(
                model=GEMINI_MODEL,
                contents=instruction,
                config=types.GenerateContentConfig(
                    temperature=0.45,
                    response_mime_type="application/json",
                ),
            )

        resp = await asyncio.to_thread(_call)
        data = json.loads(resp.text)
        return {
            "difficulties": (data.get("difficulties") or "").strip(),
            "scene_description": (data.get("scene_description") or beat.get("scene_description", "")).strip(),
            "flux_prompt": (data.get("flux_prompt") or beat.get("flux_prompt", "")).strip(),
            "minimax_prompt": (data.get("minimax_prompt") or beat.get("minimax_prompt", "")).strip(),
        }



def _update_beat_field(project_dir: Path, beat_id: str, field_name: str, value: Any) -> None:
    beats_file = project_dir / "beats.json"
    if not beats_file.exists():
        return
    data = json.loads(beats_file.read_text(encoding="utf-8"))
    for b in data.get("beats", []):
        if b.get("id") == beat_id:
            b[field_name] = value
            break
    beats_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


async def run_agentic_beat_qa(
    slug: str,
    beat: Dict[str, Any],
    projects_dir: Path,
    video_pipeline: Any = None,
    qa_agent: Optional[VisualQAAgent] = None,
    notify: Optional[Any] = None,
    on_image_reviewed: Optional[Any] = None,
    on_video_approved: Optional[Any] = None,
    max_image_retries: int = 5,
    max_video_retries: int = 3,
    reflection_image_retries: int = 3,
    reflection_video_retries: int = 2,
    auto_regenerate: bool = True,
    skip_approved: bool = True,
    style_block: str = "",
    allow_scene_redesign: bool = True,
) -> Dict[str, Any]:
    """
    Executes the full dual-phase agentic QA loop for a single beat:
      Phase A (Keyframe): review -> approve or refine flux_prompt & regenerate (up to max_image_retries).
      Phase B (Video): extract 0s..1s..end snapshots + deltas -> differential review ->
                       approve or refine minimax_prompt / escalate keyframe_blocker (up to max_video_retries).
    """
    agent = qa_agent or VisualQAAgent()
    bid = beat.get("id", "beat-01")
    project_dir = projects_dir / slug
    kf_path = project_dir / "keyframes" / f"{bid}.png"
    clip_path = project_dir / "clips" / f"{bid}.mp4"
    snap_dir = project_dir / "qa_snapshots" / bid

    async def _emit(msg: str):
        if notify:
            await notify(msg)

    if not style_block and (project_dir / "beats.json").exists():
        try:
            style_block = json.loads((project_dir / "beats.json").read_text(encoding="utf-8")).get("style_block", "")
        except Exception:
            style_block = ""

    async def _apply_new_scene_redesign(failure_stage: str, last_fb: Dict[str, Any]) -> None:
        proposal = await agent.propose_new_scene(
            beat=beat,
            style_block=style_block,
            failure_stage=failure_stage,
            img_history=img_history,
            vid_history=vid_history,
            last_feedback=last_fb,
        )
        beat["scene_description"] = proposal["scene_description"]
        beat["flux_prompt"] = proposal["flux_prompt"]
        beat["minimax_prompt"] = proposal["minimax_prompt"]
        beat["qa_image_approved"] = False
        beat["qa_video_approved"] = False
        _update_beat_field(project_dir, bid, "scene_description", proposal["scene_description"])
        _update_beat_field(project_dir, bid, "flux_prompt", proposal["flux_prompt"])
        _update_beat_field(project_dir, bid, "minimax_prompt", proposal["minimax_prompt"])
        _update_beat_field(project_dir, bid, "qa_image_approved", False)
        _update_beat_field(project_dir, bid, "qa_video_approved", False)
        if clip_path.exists():
            clip_path.unlink(missing_ok=True)
        agent.taste.record_feedback(
            slug=slug,
            feedback_type="visual",
            sentiment="negative",
            raw_feedback=f"[{bid}] Rediseño post-pausa ({failure_stage}): {proposal['difficulties'][:140]}",
            rule_codified=f"Nueva escena propuesta: {proposal['scene_description'][:140]}",
            tags=["scene_redesign", "qa_auto"],
        )
        await _emit(
            f"🧭 <b>[{bid}] Reflexión post-pausa ({failure_stage}):</b>\n"
            f"• <b>Dificultades detectadas:</b> {proposal['difficulties']}\n"
            f"• <b>Nueva escena propuesta (manteniendo estilo):</b> {proposal['scene_description']}\n"
            f"🎬 <i>Rodando nuevo fotograma y animación...</i>"
        )

    def _resolve_style_anchor() -> Optional[Path]:
        kf_dir = project_dir / "keyframes"
        if not kf_dir.exists():
            return None
        b1 = kf_dir / "beat-01.png"
        if bid != "beat-01" and b1.exists():
            return b1
        for p in sorted(kf_dir.glob("beat-*.png")):
            if p.stem != bid:
                return p
        return None

    img_history: List[str] = []
    vid_history: List[str] = []
    img_result: Dict[str, Any] = {}
    vid_result: Dict[str, Any] = {}
    keyframe_approved = False

    # --- PHASE A: KEYFRAME GATEKEEPER (Best-of-3 + img2img refinement) ---
    if skip_approved and beat.get("qa_image_approved") and kf_path.exists():
        keyframe_approved = True
        await _emit(f"⏭️ <b>[{bid}]</b> Fotograma já aprovado anteriormente — pulando.")
    else:
        best_candidate_path: Optional[Path] = kf_path if kf_path.exists() else None
        for img_attempt in range(1, max_image_retries + 1):
            current_flux_prompt = beat.get("flux_prompt") or beat.get("scene_description", "")
            if not kf_path.exists():
                if auto_regenerate and video_pipeline is not None:
                    await _emit(f"🎨 <b>[{bid}]</b> Gerando 3 candidatos (Best-of-3, tentativa {img_attempt}/{max_image_retries})...")
                    cands, used_prompt = await video_pipeline.generate_keyframe_candidates(
                        slug, bid, prompt_override=current_flux_prompt or None, count=3
                    )
                    if cands:
                        best_cand, img_result = await agent.select_best_keyframe(
                            cands, beat, prompt_used=used_prompt,
                            reference_style_image=_resolve_style_anchor(), style_block=style_block,
                        )
                        video_pipeline.promote_keyframe_candidate(slug, bid, best_cand, used_prompt)
                        best_candidate_path = kf_path
                    else:
                        await video_pipeline.generate_single_keyframe(slug, bid)
                        if kf_path.exists():
                            img_result = await agent.review_keyframe(
                                kf_path, beat, prompt_used=current_flux_prompt,
                                reference_style_image=_resolve_style_anchor(), style_block=style_block,
                            )
                            best_candidate_path = kf_path
                if not kf_path.exists():
                    return {"beat_id": bid, "status": "MISSING_KEYFRAME", "image_qa": {}, "video_qa": {}}
            elif img_attempt == 1 or not img_result:
                img_result = await agent.review_keyframe(
                    kf_path, beat, prompt_used=current_flux_prompt,
                    reference_style_image=_resolve_style_anchor(), style_block=style_block,
                )
                best_candidate_path = kf_path

            if on_image_reviewed:
                await on_image_reviewed(kf_path, beat, img_attempt, img_result)

            verdict = img_result.get("verdict", "REJECT")
            score = int(img_result.get("score", 0) or 0)
            conf = img_result.get("confidence", 0.0)

            if verdict == "APPROVE":
                keyframe_approved = True
                _update_beat_field(project_dir, bid, "qa_image_approved", True)
                agent.taste.record_feedback(
                    slug=slug,
                    feedback_type="visual",
                    sentiment="positive",
                    raw_feedback=f"[{bid}] Keyframe aprobado (score {score}): {img_result.get('observed_summary', '')[:120]}",
                    rule_codified="",
                    tags=["keyframe", "qa_auto"],
                )
                await _emit(
                    f"✅ <b>[{bid}] Fotograma APROVADO</b> (score: {score}/100, conf: {conf:.2f})\n"
                    f"👁️ <i>{img_result.get('observed_summary', '')}</i>"
                )
                break

            issues = ", ".join(img_result.get("deal_breakers") or img_result.get("missing_or_wrong", []))
            fix = img_result.get("actionable_fix", "")
            agent.taste.record_feedback(
                slug=slug,
                feedback_type="visual",
                sentiment="negative",
                raw_feedback=f"[{bid}] Keyframe rechazado (score {score}): {issues[:120]}",
                rule_codified=fix[:160] if fix else issues[:160],
                tags=["keyframe_reject", "qa_auto"],
            )
            await _emit(
                f"❌ <b>[{bid}] Fotograma REJEITADO</b> (score: {score}/100, tentativa {img_attempt}/{max_image_retries})\n"
                f"• Deal-breakers/Problemas: {issues}\n"
                f"• Ajuste: <i>{fix}</i>"
            )

            if not auto_regenerate or video_pipeline is None:
                break

            if img_attempt >= max_image_retries:
                # Deep reflection pause & second wave
                await _emit(
                    f"🧠 <b>[{bid}] Pausa de reflexão após {max_image_retries} tentativas...</b>\n"
                    f"<i>Revisando histórico de erros, simplificando a cena para 1 único objeto + 1 ação e iniciando rodada extra ({reflection_image_retries} tentativas)...</i>"
                )
                img_history.append(current_flux_prompt)
                reflection_feedback = {
                    "missing_or_wrong": img_result.get("deal_breakers") or img_result.get("missing_or_wrong", []),
                    "actionable_fix": (
                        f"PAUSA DE REFLEXIÓN: Fallaron {max_image_retries} intentos seguidos. "
                        f"Abandona la composición anterior, quédate SOLO con 1 sujeto + 1 único objeto principal y 1 acción simple "
                        f"que ilustre '{beat.get('narration', '')[:120]}', estilo recorte de papel Bauhaus con sombras suaves, cero props secundarios."
                    ),
                }
                agent.taste.record_feedback(
                    slug=slug,
                    feedback_type="visual",
                    sentiment="negative",
                    raw_feedback=f"[{bid}] Pausa de reflexión tras {max_image_retries} fallos: {issues[:120]}",
                    rule_codified="Simplificar escena a 1 sujeto + 1 objeto único cuando hay bloqueos repetidos",
                    tags=["reflection_pause", "qa_auto"],
                )
                refined_flux = await agent.refine_prompt(
                    mode="image",
                    beat=beat,
                    previous_prompt=current_flux_prompt,
                    critic_feedback=reflection_feedback,
                    history=img_history,
                )
                beat["flux_prompt"] = refined_flux
                beat["scene_description"] = refined_flux
                _update_beat_field(project_dir, bid, "flux_prompt", refined_flux)
                _update_beat_field(project_dir, bid, "scene_description", refined_flux)
                for ref_attempt in range(1, reflection_image_retries + 1):
                    await _emit(f"🔁 <b>[{bid}]</b> Rodada pós-reflexão Best-of-3 ({ref_attempt}/{reflection_image_retries})...")
                    cands, used_prompt = await video_pipeline.generate_keyframe_candidates(
                        slug, bid, prompt_override=refined_flux, count=3
                    )
                    if cands:
                        best_cand, img_result = await agent.select_best_keyframe(
                            cands, beat, prompt_used=used_prompt,
                            reference_style_image=_resolve_style_anchor(), style_block=style_block,
                        )
                        video_pipeline.promote_keyframe_candidate(slug, bid, best_cand, used_prompt)
                    else:
                        await video_pipeline.generate_single_keyframe(slug, bid, prompt_override=refined_flux)
                        img_result = await agent.review_keyframe(
                            kf_path, beat, prompt_used=refined_flux,
                            reference_style_image=_resolve_style_anchor(), style_block=style_block,
                        )
                    if on_image_reviewed:
                        await on_image_reviewed(kf_path, beat, max_image_retries + ref_attempt, img_result)
                    if img_result.get("verdict") == "APPROVE":
                        keyframe_approved = True
                        _update_beat_field(project_dir, bid, "qa_image_approved", True)
                        await _emit(
                            f"✅ <b>[{bid}] Fotograma APROVADO (pós-reflexão)</b> (score: {img_result.get('score', 0)}/100)\n"
                            f"👁️ <i>{img_result.get('observed_summary', '')}</i>"
                        )
                        break
                    img_history.append(refined_flux)
                    refined_flux = await agent.refine_prompt(
                        mode="image",
                        beat=beat,
                        previous_prompt=refined_flux,
                        critic_feedback=img_result,
                        history=img_history,
                    )
                    beat["flux_prompt"] = refined_flux
                    beat["scene_description"] = refined_flux
                    _update_beat_field(project_dir, bid, "flux_prompt", refined_flux)
                    _update_beat_field(project_dir, bid, "scene_description", refined_flux)
                break

            img_history.append(current_flux_prompt)
            refined_flux = await agent.refine_prompt(
                mode="image",
                beat=beat,
                previous_prompt=current_flux_prompt,
                critic_feedback=img_result,
                history=img_history,
            )
            beat["flux_prompt"] = refined_flux
            _update_beat_field(project_dir, bid, "flux_prompt", refined_flux)
            use_img2img = best_candidate_path is not None and best_candidate_path.exists() and int(img_result.get("score", 0) or 0) >= 45
            mode_lbl = "img2img (denoise=0.55)" if use_img2img else "Best-of-3"
            await _emit(f"🔁 <b>[{bid}]</b> Regenerando com prompt ajustado ({mode_lbl})...")
            cands, used_prompt = await video_pipeline.generate_keyframe_candidates(
                slug,
                bid,
                prompt_override=refined_flux,
                count=3,
                reference_image_override=best_candidate_path if use_img2img else None,
                denoise_override=0.55,
            )
            if cands:
                best_cand, img_result = await agent.select_best_keyframe(cands, beat, prompt_used=used_prompt)
                video_pipeline.promote_keyframe_candidate(slug, bid, best_cand, used_prompt)
                best_candidate_path = kf_path
            else:
                await video_pipeline.generate_single_keyframe(
                    slug,
                    bid,
                    prompt_override=refined_flux,
                    reference_image_override=best_candidate_path if use_img2img else None,
                    denoise_override=0.55 if use_img2img else None,
                )
                img_result = await agent.review_keyframe(
                    kf_path, beat, prompt_used=refined_flux,
                    reference_style_image=_resolve_style_anchor(), style_block=style_block,
                )

    if not keyframe_approved:
        if auto_regenerate and video_pipeline is not None and allow_scene_redesign:
            await _apply_new_scene_redesign("image", img_result)
            return await run_agentic_beat_qa(
                slug=slug,
                beat=beat,
                projects_dir=projects_dir,
                video_pipeline=video_pipeline,
                qa_agent=agent,
                notify=notify,
                on_image_reviewed=on_image_reviewed,
                on_video_approved=on_video_approved,
                max_image_retries=2,
                max_video_retries=max_video_retries,
                reflection_image_retries=1,
                reflection_video_retries=reflection_video_retries,
                auto_regenerate=True,
                skip_approved=False,
                style_block=style_block,
                allow_scene_redesign=False,
            )
        return {
            "beat_id": bid,
            "status": "ESCALATE_KEYFRAME",
            "image_qa": img_result,
            "video_qa": {},
        }

    # --- PHASE B: VIDEO DIFFERENTIAL INSPECTOR ---
    if skip_approved and beat.get("qa_video_approved") and clip_path.exists():
        await _emit(f"⏭️ <b>[{bid}]</b> Vídeo já aprovado anteriormente — pulando.")
        return {
            "beat_id": bid,
            "status": "APPROVED",
            "snapshots": [],
            "image_qa": img_result,
            "video_qa": {"verdict": "APPROVE", "skipped": True},
        }

    for vid_attempt in range(1, max_video_retries + 1):
        if not clip_path.exists() or vid_attempt > 1:
            if auto_regenerate and video_pipeline is not None:
                await _emit(f"🎬 <b>[{bid}]</b> Gerando clipe MiniMax (tentativa {vid_attempt}/{max_video_retries})...")
                await video_pipeline.generate_minimax_clip(
                    slug, bid, prompt_override=beat.get("minimax_prompt")
                )
            if not clip_path.exists():
                return {
                    "beat_id": bid,
                    "status": "MISSING_CLIP",
                    "image_qa": img_result,
                    "video_qa": {},
                }

        snapshots = extract_video_snapshots(clip_path, snap_dir)
        current_motion_prompt = beat.get("minimax_prompt", "")
        vid_result = await agent.review_video(
            snapshots, beat, motion_prompt_used=current_motion_prompt, keyframe_path=kf_path
        )
        verdict = vid_result.get("verdict", "REJECT")
        conf = vid_result.get("confidence", 0.0)
        deltas_txt = "\n".join(
            f"  • {d.get('interval')}: {d.get('change')}"
            for d in vid_result.get("interval_deltas", [])[:6]
        )

        if verdict == "APPROVE":
            _update_beat_field(project_dir, bid, "qa_video_approved", True)
            await _emit(
                f"✅ <b>[{bid}] Vídeo APROVADO</b> (conf: {conf:.2f}, {len(snapshots)} snapshots)\n"
                f"🎞️ <b>Ação interpretada:</b> {vid_result.get('interpreted_action', '')}\n"
                f"{deltas_txt}"
            )
            if on_video_approved:
                await on_video_approved(clip_path, beat, vid_result)
            return {
                "beat_id": bid,
                "status": "APPROVED",
                "snapshots": [s.label for s in snapshots],
                "image_qa": img_result,
                "video_qa": vid_result,
            }

        root_cause = vid_result.get("root_cause", "MOTION_ISSUE")
        issues = ", ".join(vid_result.get("issues", []))
        fix = vid_result.get("actionable_fix", "")
        agent.taste.record_feedback(
            slug=slug,
            feedback_type="motion",
            sentiment="negative",
            raw_feedback=f"[{bid}] Vídeo rechazado ({root_cause}): {issues[:140]}",
            rule_codified=fix[:160] if fix else issues[:160],
            tags=["video_reject", root_cause.lower(), "qa_auto"],
        )
        await _emit(
            f"❌ <b>[{bid}] Vídeo REJEITADO</b> [{root_cause}] (tentativa {vid_attempt}/{max_video_retries})\n"
            f"🎞️ <b>Ação observada:</b> {vid_result.get('interpreted_action', '')}\n"
            f"• Problemas: {issues}\n"
            f"• Ajuste: <i>{fix}</i>\n"
            f"{deltas_txt}"
        )

        if not auto_regenerate or video_pipeline is None:
            break

        if vid_attempt >= max_video_retries:
            # Deep reflection pause for video: lock static camera & single subtle motion
            await _emit(
                f"🧠 <b>[{bid}] Pausa de reflexão de vídeo após {max_video_retries} tentativas...</b>\n"
                f"<i>Travando câmera estática e simplificando movimento para 1 ação sutil fiel ao fotograma ({reflection_video_retries} tentativas)...</i>"
            )
            vid_history.append(current_motion_prompt)
            vid_reflection_fb = {
                "issues": vid_result.get("issues", []),
                "actionable_fix": (
                    "PAUSA DE REFLEXIÓN DE VIDEO: Usa cámara ESTÁTICA (prohibido zoom_out o pan lateral que invente bordes), "
                    "mantén 100% el estilo y paleta de <Picture 1> sin 3D ni objetos nuevos, y anima SOLO 1 movimiento sutil y lento dentro del cuadro."
                ),
            }
            beat["camera_move"] = "stationary_breathing"
            _update_beat_field(project_dir, bid, "camera_move", "stationary_breathing")
            refined_motion = await agent.refine_prompt(
                mode="video",
                beat=beat,
                previous_prompt=current_motion_prompt,
                critic_feedback=vid_reflection_fb,
                history=vid_history,
                keyframe_path=kf_path,
            )
            beat["minimax_prompt"] = refined_motion
            _update_beat_field(project_dir, bid, "minimax_prompt", refined_motion)
            for vref in range(1, reflection_video_retries + 1):
                await _emit(f"🎬 <b>[{bid}]</b> Rodada pós-reflexão de vídeo ({vref}/{reflection_video_retries})...")
                await video_pipeline.generate_minimax_clip(slug, bid, prompt_override=refined_motion)
                snapshots = extract_video_snapshots(clip_path, snap_dir)
                vid_result = await agent.review_video(
                    snapshots, beat, motion_prompt_used=refined_motion, keyframe_path=kf_path
                )
                v_deltas = "\n".join(
                    f"  • {d.get('interval')}: {d.get('change')}"
                    for d in vid_result.get("interval_deltas", [])[:6]
                )
                if vid_result.get("verdict") == "APPROVE":
                    _update_beat_field(project_dir, bid, "qa_video_approved", True)
                    await _emit(
                        f"✅ <b>[{bid}] Vídeo APROVADO (pós-reflexão)</b> (conf: {vid_result.get('confidence', 0.0):.2f}, {len(snapshots)} snapshots)\n"
                        f"🎞️ <b>Ação interpretada:</b> {vid_result.get('interpreted_action', '')}\n"
                        f"{v_deltas}"
                    )
                    if on_video_approved:
                        await on_video_approved(clip_path, beat, vid_result)
                    return {
                        "beat_id": bid,
                        "status": "APPROVED",
                        "snapshots": [s.label for s in snapshots],
                        "image_qa": img_result,
                        "video_qa": vid_result,
                    }
                v_issues = ", ".join(vid_result.get("issues", []))
                v_fix = vid_result.get("actionable_fix", "")
                await _emit(
                    f"❌ <b>[{bid}] Vídeo REJEITADO (pós-reflexão {vref}/{reflection_video_retries})</b>\n"
                    f"🎞️ <b>Ação observada:</b> {vid_result.get('interpreted_action', '')}\n"
                    f"• Problemas: {v_issues}\n"
                    f"• Ajuste: <i>{v_fix}</i>\n"
                    f"{v_deltas}"
                )
                vid_history.append(refined_motion)
                refined_motion = await agent.refine_prompt(
                    mode="video",
                    beat=beat,
                    previous_prompt=refined_motion,
                    critic_feedback=vid_result,
                    history=vid_history,
                    keyframe_path=kf_path,
                )
                beat["minimax_prompt"] = refined_motion
                _update_beat_field(project_dir, bid, "minimax_prompt", refined_motion)
            break

        if root_cause == "KEYFRAME_BLOCKER" or (vid_attempt >= 2 and "pose" in (issues + fix).lower()):
            # Escalate back to keyframe refinement once (Best-of-3)
            refined_flux = await agent.refine_prompt(
                mode="image",
                beat=beat,
                previous_prompt=beat.get("flux_prompt") or beat.get("scene_description", ""),
                critic_feedback=vid_result,
                history=img_history,
            )
            beat["flux_prompt"] = refined_flux
            beat["scene_description"] = refined_flux
            _update_beat_field(project_dir, bid, "flux_prompt", refined_flux)
            _update_beat_field(project_dir, bid, "scene_description", refined_flux)
            await _emit(f"🔁 <b>[{bid}]</b> Bloqueio/pose no keyframe detectado. Regenerando fotograma base (Best-of-3)...")
            cands, used_prompt = await video_pipeline.generate_keyframe_candidates(
                slug, bid, prompt_override=refined_flux, count=3
            )
            if cands:
                best_cand, img_result = await agent.select_best_keyframe(cands, beat, prompt_used=used_prompt)
                video_pipeline.promote_keyframe_candidate(slug, bid, best_cand, used_prompt)
            else:
                await video_pipeline.generate_single_keyframe(slug, bid, prompt_override=refined_flux)
        else:
            vid_history.append(current_motion_prompt)
            refined_motion = await agent.refine_prompt(
                mode="video",
                beat=beat,
                previous_prompt=current_motion_prompt,
                critic_feedback=vid_result,
                history=vid_history,
                keyframe_path=kf_path,
            )
            beat["minimax_prompt"] = refined_motion
            _update_beat_field(project_dir, bid, "minimax_prompt", refined_motion)

    if auto_regenerate and video_pipeline is not None and allow_scene_redesign:
        await _apply_new_scene_redesign("video", vid_result)
        return await run_agentic_beat_qa(
            slug=slug,
            beat=beat,
            projects_dir=projects_dir,
            video_pipeline=video_pipeline,
            qa_agent=agent,
            notify=notify,
            on_image_reviewed=on_image_reviewed,
            on_video_approved=on_video_approved,
            max_image_retries=2,
            max_video_retries=2,
            reflection_image_retries=1,
            reflection_video_retries=1,
            auto_regenerate=True,
            skip_approved=False,
            style_block=style_block,
            allow_scene_redesign=False,
        )

    return {
        "beat_id": bid,
        "status": "ESCALATE_VIDEO",
        "image_qa": img_result,
        "video_qa": vid_result,
    }


async def run_agentic_project_qa(
    slug: str,
    projects_dir: Path,
    video_pipeline: Any = None,
    notify: Optional[Any] = None,
    on_image_reviewed: Optional[Any] = None,
    on_video_approved: Optional[Any] = None,
    beat_id: Optional[str] = None,
    auto_regenerate: bool = True,
    skip_approved: bool = True,
) -> List[Dict[str, Any]]:
    """Runs the dual-phase agentic QA loop across all beats (or a single beat) of a project."""
    beats_file = projects_dir / slug / "beats.json"
    if not beats_file.exists():
        raise FileNotFoundError(f"beats.json não encontrado em {beats_file}")

    data = json.loads(beats_file.read_text(encoding="utf-8"))
    beats = data.get("beats", [])
    if beat_id:
        beats = [b for b in beats if b.get("id") == beat_id]

    qa_agent = VisualQAAgent()
    results = []
    for beat in beats:
        res = await run_agentic_beat_qa(
            slug=slug,
            beat=beat,
            projects_dir=projects_dir,
            video_pipeline=video_pipeline,
            qa_agent=qa_agent,
            notify=notify,
            on_image_reviewed=on_image_reviewed,
            on_video_approved=on_video_approved,
            auto_regenerate=auto_regenerate,
            skip_approved=skip_approved,
        )
        results.append(res)
    return results
