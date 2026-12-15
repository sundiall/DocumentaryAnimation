import asyncio
import html
import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional
from google import genai
from google.genai import types

from .config import GEMINI_MODEL, PROJECTS_DIR

logger = logging.getLogger("agent_brain")

SESSION_FILE = Path(__file__).resolve().parent / "bot_session.json"


class EditorialAgentBrain:
    """
    Stateful conversational AI agent (Gemini Function Calling) for @Sundiall_edit_bot.
    Understands natural-language requests in full pipeline context and dispatches
    to existing EditorialBotDaemon methods without brittle state-machine fallbacks.
    """

    def __init__(self):
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise ValueError("GEMINI_API_KEY não configurada.")
        self.client = genai.Client(api_key=api_key)
        self.history: List[Dict[str, str]] = []  # [{"role": "user"|"model", "text": "..."}]

    def load_session(self, bot: Any):
        if not SESSION_FILE.exists():
            return
        try:
            with open(SESSION_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            bot.current_state = data.get("current_state", "IDLE")
            bot.active_project_slug = data.get("active_project_slug")
            bot.active_topic = data.get("active_topic")
            bot.active_angle = data.get("active_angle")
            bot.active_visual = data.get("active_visual")
            bot.current_proposals = data.get("current_proposals", {})
            bot.current_angles = data.get("current_angles", {})
            bot.current_visuals = data.get("current_visuals", {})
            bot.keep_script_on_visual_change = bool(data.get("keep_script_on_visual_change", False))
            bot.seen_topic_titles = list(data.get("seen_topic_titles", []))
            bot.approved_beats = {
                k: set(v) for k, v in data.get("approved_beats", {}).items()
            }
            bot.approved_beat_visuals = {
                k: set(v) for k, v in data.get("approved_beat_visuals", {}).items()
            }
            self.history = data.get("history", [])[-20:]
            logger.info(f"Session restored: state={bot.current_state}, slug={bot.active_project_slug}")
        except Exception as e:
            logger.warning(f"Could not restore session: {e}")

    def save_session(self, bot: Any):
        try:
            payload = {
                "current_state": bot.current_state,
                "active_project_slug": bot.active_project_slug,
                "active_topic": bot.active_topic,
                "active_angle": bot.active_angle,
                "active_visual": bot.active_visual,
                "current_proposals": bot.current_proposals,
                "current_angles": bot.current_angles,
                "current_visuals": bot.current_visuals,
                "keep_script_on_visual_change": bot.keep_script_on_visual_change,
                "seen_topic_titles": getattr(bot, "seen_topic_titles", [])[-60:],
                "approved_beats": {k: list(v) for k, v in bot.approved_beats.items()},
                "approved_beat_visuals": {k: list(v) for k, v in getattr(bot, "approved_beat_visuals", {}).items()},
                "history": self.history[-30:],
            }
            with open(SESSION_FILE, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.warning(f"Could not save session: {e}")

    def reset_session(self, bot: Any):
        self.history = []
        bot.current_state = "IDLE"
        bot.active_project_slug = None
        bot.active_topic = None
        bot.active_angle = None
        bot.active_visual = None
        bot.current_proposals = {}
        bot.current_angles = {}
        bot.current_visuals = {}
        bot.approved_beats = {}
        bot.approved_beat_visuals = {}
        bot.seen_topic_titles = []
        bot.editing_beat_id = None
        bot.editing_base_prompt = None
        bot.editing_visual_beat_id = None
        bot.pending_topic_text = None
        if SESSION_FILE.exists():
            try:
                SESSION_FILE.unlink()
            except Exception:
                pass
        logger.info("Bot session & agent history completely reset.")

    def record_turn(self, role: str, text: str, bot: Any = None):
        clean = (text or "").strip()
        if not clean:
            return
        self.history.append({"role": role, "text": clean[:3500]})
        self.history = self.history[-30:]
        if bot is not None:
            self.save_session(bot)

    @staticmethod
    def _markdown_to_telegram_html(text: str) -> str:
        """Converts accidental Markdown (**bold**, ### headers, ---) into clean Telegram HTML."""
        if not text:
            return text
        # Escape raw HTML angle brackets only if no HTML tags are already present
        if not re.search(r"</?(b|i|code|pre|a|u|s)\b", text):
            text = html.escape(text)
        text = re.sub(r"^#{1,6}\s+(.+)$", r"<b>\1</b>", text, flags=re.MULTILINE)
        text = re.sub(r"^\s*---+\s*$", "", text, flags=re.MULTILINE)
        text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
        text = re.sub(r"(?<!\*)\*([^*\n]+?)\*(?!\*)", r"<i>\1</i>", text)
        text = re.sub(r"`([^`\n]+?)`", r"<code>\1</code>", text)
        return re.sub(r"\n{3,}", "\n\n", text).strip()

    def _build_context_snapshot(self, bot: Any) -> str:
        beats_summary = ""
        existing_artifacts: Dict[str, Any] = {"keyframes": [], "clips": [], "audio": [], "renders": []}
        if bot.active_project_slug:
            proj_dir = PROJECTS_DIR / bot.active_project_slug
            bf = proj_dir / "beats.json"
            if bf.exists():
                try:
                    with open(bf, "r", encoding="utf-8") as f:
                        bdata = json.load(f)
                    beats_list = [
                        f"{b.get('id')}: {b.get('title')} ({b.get('duration_est_sec')}s)"
                        for b in bdata.get("beats", [])
                    ]
                    beats_summary = " | ".join(beats_list)
                except Exception:
                    pass
            if (proj_dir / "keyframes").exists():
                existing_artifacts["keyframes"] = sorted(p.stem for p in (proj_dir / "keyframes").glob("beat-*.png"))
            if (proj_dir / "clips").exists():
                existing_artifacts["clips"] = sorted(p.stem for p in (proj_dir / "clips").glob("beat-*.mp4") if "_ramped" not in p.stem)
            if (proj_dir / "audio").exists():
                existing_artifacts["audio"] = sorted(p.name for p in (proj_dir / "audio").glob("*.mp3"))
            if (proj_dir / "renders").exists():
                existing_artifacts["renders"] = sorted(p.name for p in (proj_dir / "renders").glob("*.mp4"))

        ctx = {
            "current_state": bot.current_state,
            "active_project_slug": bot.active_project_slug,
            "active_topic": bot.active_topic,
            "active_angle": bot.active_angle,
            "active_visual": bot.active_visual,
            "available_topics": [
                {"id": k, "title": v.get("title")} for k, v in bot.current_proposals.items()
            ],
            "available_angles": [
                {"id": k, "title": v.get("title"), "focus": v.get("focus")}
                for k, v in bot.current_angles.items()
            ],
            "available_visuals": [
                {"id": k, "title": v.get("title")} for k, v in bot.current_visuals.items()
            ],
            "approved_beats": list(bot.approved_beats.get(bot.active_project_slug or "", set())),
            "beats_summary": beats_summary,
            "existing_artifacts": existing_artifacts,
        }
        return json.dumps(ctx, indent=2, ensure_ascii=False)

    def _get_tool_declarations(self) -> types.Tool:
        return types.Tool(
            function_declarations=[
                types.FunctionDeclaration(
                    name="fetch_news_proposals",
                    description="Busca noticias recientes en feeds RSS y selecciona 3 pautas virales.",
                    parameters=types.Schema(type=types.Type.OBJECT, properties={}),
                ),
                types.FunctionDeclaration(
                    name="select_topic_or_custom",
                    description="Selecciona una de las pautas propuestas (topic_1..3) o inicia un tema personalizado nuevo y genera 3 enfoques editoriales.",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "topic_id": types.Schema(type=types.Type.STRING, description="ID existente como topic_1, topic_2, topic_3, o vacío si es tema nuevo."),
                            "custom_title": types.Schema(type=types.Type.STRING, description="Título del tema nuevo si no usa topic_id."),
                        },
                    ),
                ),
                types.FunctionDeclaration(
                    name="propose_angle_options",
                    description="Genera 3 nuevas propuestas de enfoque editorial con botones [1][2][3] en Telegram para el tema activo, retomando el flujo en STAGE_2_ANGLES.",
                    parameters=types.Schema(type=types.Type.OBJECT, properties={}),
                ),
                types.FunctionDeclaration(
                    name="set_editorial_angle",
                    description="Define el enfoque editorial sobre el tema activo (ya sea eligiendo angle_1..3 o aplicando un enfoque específico descrito por el usuario) y genera 3 opciones visuales.",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "angle_id": types.Schema(type=types.Type.STRING, description="ID existente (angle_1..3) si el usuario eligió una opción numerada; vacío si pidió un enfoque específico."),
                            "angle_title": types.Schema(type=types.Type.STRING, description="Título corto del enfoque específico."),
                            "angle_focus": types.Schema(type=types.Type.STRING, description="Descripción detallada del enfoque editorial pedido por el usuario."),
                        },
                        required=["angle_title", "angle_focus"],
                    ),
                ),
                types.FunctionDeclaration(
                    name="propose_visual_options",
                    description="Genera 3 nuevas propuestas de dirección visual con botones [1][2][3] en Telegram para el tema y enfoque activos, manteniendo el guion actual si keep_script=true.",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "keep_script": types.Schema(type=types.Type.BOOLEAN, description="True si el usuario quiere mantener el mismo guion/narración actual y solo cambiar los visuales."),
                        },
                        required=["keep_script"],
                    ),
                ),
                types.FunctionDeclaration(
                    name="set_visual_direction",
                    description="Define la dirección visual (visual_1..3 o estilo personalizado) y genera el guion de 5 beats (beats.json).",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "visual_id": types.Schema(type=types.Type.STRING, description="ID existente (visual_1..3) o vacío si es personalizado."),
                            "visual_title": types.Schema(type=types.Type.STRING, description="Nombre de la dirección visual."),
                            "visual_description": types.Schema(type=types.Type.STRING, description="Descripción visual (sin texto ni números)."),
                            "keep_script": types.Schema(type=types.Type.BOOLEAN, description="True si el usuario quiere mantener el guion actual y solo actualizar los visuales."),
                        },
                        required=["visual_title", "visual_description"],
                    ),
                ),
                types.FunctionDeclaration(
                    name="update_script",
                    description="Reescribe por completo el guion actual (los 5 beats de beats.json) cuando el usuario pide cambiar la estructura o reescribir todo el guion. NO usar para cambiar solo una palabra o frase de un beat.",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "custom_notes": types.Schema(type=types.Type.STRING, description="Instrucciones de cambio global para el guion."),
                        },
                        required=["custom_notes"],
                    ),
                ),
                types.FunctionDeclaration(
                    name="patch_beat_script",
                    description=(
                        "Edita quirúrgicamente ÚNICAMENTE un beat específico (beat-01..beat-05) en beats.json "
                        "(por ejemplo, corregir pronunciación, cambiar una frase, título, subtítulo o pill), "
                        "manteniendo intactos los otros 4 beats, los fotogramas, los clips MiniMax y toda la metadata del proyecto."
                    ),
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "beat_id": types.Schema(type=types.Type.STRING, description="ID del beat a modificar, ej. beat-04"),
                            "edit_instruction": types.Schema(type=types.Type.STRING, description="Cambio puntual a aplicar en ese beat."),
                            "regenerate_audio": types.Schema(type=types.Type.BOOLEAN, description="Si es true, regenera el audio TTS después de editar el beat (usar true si ya existían fotogramas/audio)."),
                        },
                        required=["beat_id", "edit_instruction"],
                    ),
                ),
                types.FunctionDeclaration(
                    name="approve_script_and_start_visuals",
                    description="Aprueba el roteiro estructurado actual y dispara en paralelo la generación del audio TTS y las 3 direções visuais gerais.",
                    parameters=types.Schema(type=types.Type.OBJECT, properties={}),
                ),
                types.FunctionDeclaration(
                    name="approve_beat_visual",
                    description="Aprueba la explicación visual de un beat (beat-01..beat-05) o 'all', disparando la generación del fotograma individual en ComfyUI.",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "beat_id": types.Schema(type=types.Type.STRING, description="ID del beat (ej. beat-01) o 'all'."),
                        },
                        required=["beat_id"],
                    ),
                ),
                types.FunctionDeclaration(
                    name="start_keyframe_production",
                    description="Genera el voiceover (edge-tts) y los 5 fotogramas iniciales en ComfyUI (FLUX) para el proyecto activo.",
                    parameters=types.Schema(type=types.Type.OBJECT, properties={}),
                ),
                types.FunctionDeclaration(
                    name="generate_narration_only",
                    description=(
                        "Genera ÚNICAMENTE la narración de audio (voiceover TTS con edge-tts) a partir del guion actual en beats.json "
                        "y la envía como audio a Telegram, SIN regenerar fotogramas (FLUX) ni alterar clips MiniMax existentes."
                    ),
                    parameters=types.Schema(type=types.Type.OBJECT, properties={}),
                ),
                types.FunctionDeclaration(
                    name="modify_or_reroll_keyframe",
                    description="Modifica el prompt FLUX de un beat específico (beat-01..beat-05) o hace reroll y regenera la imagen en ComfyUI.",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "beat_id": types.Schema(type=types.Type.STRING, description="ID del beat, ej. beat-01"),
                            "modification_instruction": types.Schema(type=types.Type.STRING, description="Instrucción de cambio sobre el prompt actual (vacío para reroll simple)."),
                        },
                        required=["beat_id"],
                    ),
                ),
                types.FunctionDeclaration(
                    name="approve_keyframe_and_animate",
                    description="Aprueba el fotograma de un beat (beat-01..beat-05) o 'all' para todos los beats pendientes, y dispara la generación del clip animado de ~5s con MiniMax-H3-Tiny.",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "beat_id": types.Schema(type=types.Type.STRING, description="ID del beat (ej. beat-01) o 'all' para aprobar/animar todos los fotogramas faltantes."),
                        },
                        required=["beat_id"],
                    ),
                ),
                types.FunctionDeclaration(
                    name="update_minimax_prompt_and_animate",
                    description="Modifica únicamente el prompt de animación MiniMax (minimax_prompt) de un beat específico en beats.json sin alterar el guion ni el fotograma inicial, y opcionalmente regenera el clip de ~5s en ComfyUI.",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "beat_id": types.Schema(type=types.Type.STRING, description="ID del beat, ej. beat-03"),
                            "motion_instruction": types.Schema(type=types.Type.STRING, description="Instrucción de cómo debe moverse o animarse el beat."),
                            "reanimate_now": types.Schema(type=types.Type.BOOLEAN, description="Si es true (por defecto), regenera el clip MiniMax inmediatamente."),
                        },
                        required=["beat_id", "motion_instruction"],
                    ),
                ),
                types.FunctionDeclaration(
                    name="render_final_video",
                    description="Ejecuta la rampa trapezoidal y renderiza el video MP4 final en Remotion.",
                    parameters=types.Schema(type=types.Type.OBJECT, properties={}),
                ),
                types.FunctionDeclaration(
                    name="localize_and_render",
                    description=(
                        "Traduce y adapta cultural/estadísticamente el beats.json base a EN-US, ES-MX o ambos ('both'), "
                        "genera la locución TTS en esos idiomas y renderiza los videos MP4 finales en Remotion "
                        "reutilizando los fotogramas y clips MiniMax existentes."
                    ),
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "locales": types.Schema(
                                type=types.Type.STRING,
                                description="Idiomas a localizar y renderizar: 'en_us', 'es_mx', o 'both' (por defecto 'both')."
                            ),
                            "custom_instructions": types.Schema(
                                type=types.Type.STRING,
                                description="Instrucciones adicionales de localización (ej. adaptar puntos de entrada, porcentajes o datos estadísticos por país)."
                            ),
                        },
                    ),
                ),
                types.FunctionDeclaration(
                    name="update_project_date_and_rerender",
                    description=(
                        "Actualiza la fecha editorial (creation_date en formato YYYY-MM-DD y opcionalmente editorial_timestamp) "
                        "en beats.json del proyecto activo y de todas sus traducciones locales (en_us, es_mx) SIN borrar ni perder "
                        "fotogramas, clips, audio ni archivos del proyecto, y opcionalmente vuelve a renderizar los videos."
                    ),
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "date_iso": types.Schema(type=types.Type.STRING, description="Fecha en formato YYYY-MM-DD (ej. '2026-12-01'). Si se omite, usa la fecha de hoy."),
                            "locales": types.Schema(type=types.Type.STRING, description="Idiomas a renderizar: 'all', 'pt_br', 'en_us', 'es_mx'. Por defecto 'all'."),
                            "rerender": types.Schema(type=types.Type.BOOLEAN, description="Si es true (por defecto), re-renderiza los videos tras actualizar la fecha."),
                        },
                    ),
                ),
                types.FunctionDeclaration(
                    name="check_system_status",
                    description="Verifica el estado del bot, proyecto activo, ComfyUI y clips listos.",
                    parameters=types.Schema(type=types.Type.OBJECT, properties={}),
                ),
                types.FunctionDeclaration(
                    name="publish_to_youtube",
                    description="Publica en YouTube el video renderizado del proyecto activo para uno o todos los idiomas ('pt_br', 'en_us', 'es_mx', o 'all').",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "locale": types.Schema(type=types.Type.STRING, description="Idioma/canal a publicar: 'pt_br', 'en_us', 'es_mx', o 'all'."),
                        },
                        required=["locale"],
                    ),
                ),
                types.FunctionDeclaration(
                    name="publish_to_instagram",
                    description="Publica como Reel en Instagram el video renderizado del proyecto activo para uno o todos los idiomas ('pt_br', 'en_us', 'es_mx', o 'all').",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "locale": types.Schema(type=types.Type.STRING, description="Idioma/cuenta a publicar: 'pt_br', 'en_us', 'es_mx', o 'all'."),
                        },
                        required=["locale"],
                    ),
                ),
            ]
        )

    async def process_message(self, chat_id: int, user_text: str, bot: Any):
        self.record_turn("user", user_text, bot=bot)
        ctx_json = self._build_context_snapshot(bot)

        system_instruction = f"""Eres el Agente Director Editorial de Sundiall en Telegram.
Respondes de forma concisa, natural y precisa en el idioma del usuario (español o portugués).
Tienes contexto completo del estado actual del pipeline de producción de videos verticales (61s, FLUX -> aprobación -> MiniMax-H3-Tiny ~5s -> rampa trapezoidal -> Remotion).

REGLAS CRÍTICAS DE CONTEXTUALIZACIÓN:
1. SIEMPRE revisa `current_state`, `active_topic`, `active_angle`, `active_visual`, `existing_artifacts` y el historial reciente antes de actuar.
2. El usuario puede retroceder o retomar el flujo en cualquier momento y en cualquier etapa (`fetch_news_proposals` -> STAGE_1, `propose_angle_options`/`set_editorial_angle` -> STAGE_2 -> guion fijo en STAGE_4 y 3 propuestas visuales en STAGE_3, `propose_visual_options`/`set_visual_direction` -> STAGE_3/STAGE_4 manteniendo guion, `patch_beat_script`/`update_script` -> STAGE_4, `start_keyframe_production`/`modify_or_reroll_keyframe`/`update_minimax_prompt_and_animate` -> STAGE_5, `render_final_video`/`localize_and_render`/`update_project_date_and_rerender` -> VIDEO) SIN perder el contexto. SIEMPRE llama la herramienta correspondiente para actualizar `current_state`/progreso y mostrar la misma interfaz con botones del flujo normal. NUNCA simules opciones o pasos en texto plano sin llamar a la herramienta, y NUNCA llames `select_topic_or_custom` salvo que el usuario pida explícitamente un tema nuevo distinto.
3. Si ya hay un `active_topic` y pide nuevos enfoques o volver a elegir enfoque, usa `propose_angle_options`; si describe un enfoque específico, usa `set_editorial_angle`. Usa `propose_visual_options(keep_script=true)` ÚNICAMENTE cuando pida generar 3 nuevas opciones visuales. Cuando el usuario ELIJA, CONFIRME o NOMBRE una opción ya dada (ej. "opción 2", "confirmo la opción 2", "retrocede, la opción 2 ya era un estilo visual") o describa un estilo visual concreto, usa SIEMPRE `set_visual_direction` (pasando `keep_script=true` si pide mantener el guion), NUNCA `propose_visual_options`.
4. Si pide cambiar una palabra, pronunciación, frase, título o texto de UN beat específico (o un ajuste puntual sin reescribir todo), usa SIEMPRE `patch_beat_script` (NO `update_script`). Usa `update_script` únicamente cuando pida reescribir todo el guion completo.
5. Si pide generar o regenerar ÚNICAMENTE la narración / locución / audio del guion sin rehacer imágenes, usa `generate_narration_only` (NUNCA `start_keyframe_production`, que sobreescribe los fotogramas).
6. Si pide modificar una imagen/fotograma de un beat, usa `modify_or_reroll_keyframe`. Si pide cambiar el movimiento o animación de video (MiniMax) de un beat específico, usa `update_minimax_prompt_and_animate`.
7. Si pide cambiar la fecha del proyecto, poner la fecha de hoy o re-renderizar con una fecha nueva, usa `update_project_date_and_rerender` (mantiene intactos todos los archivos y traduce la fecha a cada idioma).
8. Si pide localizar, traducir o renderizar las versiones en inglés (`en_us` / `EN-US`), español (`es_mx` / `ES-MX`) o ambas, usa `localize_and_render`, pasando cualquier instrucción sobre adaptación de datos, porcentajes o puntos de entrada en `custom_instructions`.
9. Si solo hace una pregunta, pide opinión o conversa, responde directamente sin llamar herramientas innecesarias.
10. NUNCA digas que no tienes herramienta para editar un beat (`patch_beat_script`), proponer nuevos visuales (`propose_visual_options`), cambiar la fecha (`update_project_date_and_rerender`), localizar y renderizar EN-US/ES-MX (`localize_and_render`), editar `minimax_prompt`, `beats.json` o generar únicamente la narración: SÍ tienes todas esas herramientas.
11. Si respondes texto directamente sin llamar herramienta, usa SOLO formato HTML de Telegram (`<b>`, `<i>`, `<code>`), NUNCA Markdown (`**`, `###`, `---`).

ESTADO ACTUAL DEL PIPELINE:
{ctx_json}"""

        contents = []
        for turn in self.history[-30:]:
            contents.append(
                types.Content(
                    role=turn["role"],
                    parts=[types.Part.from_text(text=turn["text"])],
                )
            )

        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(
            None,
            lambda: self.client.models.generate_content(
                model=GEMINI_MODEL,
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=system_instruction,
                    tools=[self._get_tool_declarations()],
                ),
            ),
        )

        # Check for function calls
        called_any = False
        if res.candidates and res.candidates[0].content and res.candidates[0].content.parts:
            for part in res.candidates[0].content.parts:
                if part.function_call:
                    called_any = True
                    fc = part.function_call
                    await self._dispatch_tool(chat_id, fc.name, dict(fc.args or {}), bot)

            if not called_any:
                reply_text = "".join(
                    p.text for p in res.candidates[0].content.parts if getattr(p, "text", None)
                ).strip()
                if reply_text:
                    self.record_turn("model", reply_text, bot=bot)
                    formatted_reply = self._markdown_to_telegram_html(reply_text)
                    await bot.tg.send_message(chat_id, formatted_reply)

    async def _dispatch_tool(self, chat_id: int, name: str, args: Dict[str, Any], bot: Any):
        logger.info(f"Agent invoking tool: {name}({args})")
        self.record_turn("model", f"[Tool: {name} {json.dumps(args, ensure_ascii=False)}]", bot=bot)

        if name == "fetch_news_proposals":
            await bot.handle_fetch_news(chat_id)
        elif name == "select_topic_or_custom":
            tid = args.get("topic_id", "").strip()
            if tid and tid in bot.current_proposals:
                await bot.handle_select_topic(chat_id, tid)
            else:
                title = args.get("custom_title", "").strip()
                if title:
                    await bot.handle_custom_topic_text(chat_id, title)
                else:
                    await bot.tg.send_message(chat_id, "⚠️ Indica qué tema deseas desarrollar.")
        elif name == "propose_angle_options":
            if not bot.active_topic:
                await bot.tg.send_message(chat_id, "⚠️ No hay un tema activo todavía. Usa /pautas o dime el tema primero.")
                return
            tid = bot.active_topic.get("id", "topic_1")
            if tid not in bot.current_proposals:
                bot.current_proposals[tid] = bot.active_topic
            await bot.handle_select_topic(chat_id, tid)
        elif name == "set_editorial_angle":
            aid = args.get("angle_id", "").strip()
            if aid and aid in bot.current_angles:
                await bot.handle_select_angle(chat_id, aid)
            else:
                if not bot.active_topic:
                    await bot.tg.send_message(chat_id, "⚠️ No hay un tema activo todavía. Usa /pautas o dime el tema primero.")
                    return
                custom_angle = {
                    "id": "angle_custom",
                    "title": args.get("angle_title", "Enfoque Personalizado")[:80],
                    "focus": args.get("angle_focus", ""),
                    "viral_why": "Enfoque específico definido por el usuario",
                }
                bot.current_angles["angle_custom"] = custom_angle
                await bot.handle_select_angle(chat_id, "angle_custom")
        elif name == "propose_visual_options":
            if not bot.active_topic or not bot.active_angle:
                await bot.tg.send_message(chat_id, "⚠️ Falta definir tema o enfoque antes de proponer nuevos visuales.")
                return
            bot.keep_script_on_visual_change = bool(args.get("keep_script", True))
            aid = bot.active_angle.get("id", "angle_1")
            if aid not in bot.current_angles:
                bot.current_angles[aid] = bot.active_angle
            await bot.handle_select_angle(chat_id, aid)
        elif name == "set_visual_direction":
            if "keep_script" in args:
                bot.keep_script_on_visual_change = bool(args.get("keep_script"))
            vid = args.get("visual_id", "").strip()
            if vid and vid in bot.current_visuals:
                await bot.handle_select_visual(chat_id, vid)
            else:
                if not bot.active_topic or not bot.active_angle:
                    await bot.tg.send_message(chat_id, "⚠️ Falta definir tema o enfoque antes de la dirección visual.")
                    return
                custom_vis = {
                    "id": "visual_custom",
                    "title": args.get("visual_title", "Visual Personalizado")[:80],
                    "description": args.get("visual_description", ""),
                }
                bot.current_visuals["visual_custom"] = custom_vis
                await bot.handle_select_visual(chat_id, "visual_custom")
        elif name == "update_script":
            if not bot.active_topic:
                await bot.tg.send_message(chat_id, "⚠️ No hay un guion/tema activo para modificar.")
                return
            notes = args.get("custom_notes", "")
            slug = bot.active_project_slug or bot.active_topic["slug"]
            await bot.tg.send_message(chat_id, f"✍️ <i>Reescrevendo roteiro com sua observação: \"{notes}\"...</i>")
            result = await bot.researcher.generate_beats_and_script(
                slug=slug,
                topic=bot.active_topic,
                angle=bot.active_angle or {"title": "Geral", "focus": notes},
                visual=bot.active_visual or {"title": "Padrão", "description": "Diagramas e infográficos"},
                custom_notes=notes,
            )
            bot.current_state = "STAGE_4_SCRIPT"
            bot.approved_beats[slug] = set()
            self.save_session(bot)
            await bot.send_script_result(chat_id, result)
        elif name == "patch_beat_script":
            slug = bot.active_project_slug
            if not slug:
                await bot.tg.send_message(chat_id, "⚠️ No hay proyecto activo.")
                return
            bid = (args.get("beat_id") or "beat-01").strip()
            instr = (args.get("edit_instruction") or "").strip()
            regen_audio = args.get("regenerate_audio", False)
            await bot.tg.send_message(chat_id, f"✂️ <i>Editando quirúrgicamente <b>{html.escape(bid)}</b> sin alterar los demás beats...</i>")
            patch_res = await bot.researcher.patch_beat_text(slug, bid, instr)
            ub = patch_res["updated_beat"]
            bot.current_state = "STAGE_4_SCRIPT"
            self.save_session(bot)
            await bot.tg.send_message(
                chat_id,
                f"✅ <b>{html.escape(bid)}</b> actualizado en <code>{html.escape(slug)}</code>:\n"
                f"• <b>Título:</b> {html.escape(ub.get('title', ''))}\n"
                f"• <b>Locución:</b> {html.escape(ub.get('narration', ''))}",
                reply_markup={
                    "inline_keyboard": [
                        [
                            {"text": "✅ Gerar Fotogramas no ComfyUI", "callback_data": bot._cb("approve_script", slug)},
                        ],
                        [
                            {"text": "🎙️ Regerar Áudio", "callback_data": f"regen_audio:{slug}"},
                            {"text": "⏭️ Saltar / Ver Ativos", "callback_data": f"skip_to_visuals:{slug}"},
                        ],
                    ]
                },
            )
            if regen_audio:
                await bot.handle_generate_narration(chat_id, slug)
        elif name == "approve_script_and_start_visuals":
            slug = bot.active_project_slug
            if not slug:
                await bot.tg.send_message(chat_id, "⚠️ No hay proyecto activo.")
                return
            await bot.handle_approve_script_and_start_visuals(chat_id, slug)
        elif name == "approve_beat_visual":
            slug = bot.active_project_slug
            bid = (args.get("beat_id") or "beat-01").strip()
            if not slug:
                await bot.tg.send_message(chat_id, "⚠️ No hay proyecto activo.")
                return
            if bid.lower() in ("all", "todos", "todas"):
                beats_path = PROJECTS_DIR / slug / "beats.json"
                beat_ids = [f"beat-{i:02d}" for i in range(1, 6)]
                if beats_path.exists():
                    with open(beats_path, "r", encoding="utf-8") as f:
                        beat_ids = [b.get("id") for b in json.load(f).get("beats", []) if b.get("id")] or beat_ids
                for b_item in beat_ids:
                    await bot.handle_approve_single_beat_visual(chat_id, slug, b_item)
            else:
                await bot.handle_approve_single_beat_visual(chat_id, slug, bid)
        elif name == "start_keyframe_production":
            slug = bot.active_project_slug
            if not slug:
                await bot.tg.send_message(chat_id, "⚠️ No hay proyecto activo.")
                return
            await bot.handle_generate_keyframes(chat_id, slug)
        elif name == "generate_narration_only":
            slug = bot.active_project_slug
            if not slug:
                await bot.tg.send_message(chat_id, "⚠️ No hay proyecto activo.")
                return
            await bot.handle_generate_narration(chat_id, slug)
        elif name == "modify_or_reroll_keyframe":
            slug = bot.active_project_slug
            bid = args.get("beat_id", "beat-01")
            instr = args.get("modification_instruction", "").strip()
            if not slug:
                await bot.tg.send_message(chat_id, "⚠️ No hay proyecto activo.")
                return
            override = None
            if instr:
                base_prompt = bot.video_pipeline.get_active_keyframe_prompt(slug, bid)
                if base_prompt:
                    await bot.tg.send_message(chat_id, f"🧠 <i>Aplicando ajuste sobre el prompt de <b>{bid}</b>...</i>")
                    override = await bot.researcher.modify_flux_prompt(base_prompt, instr)
                else:
                    override = instr
            bot.current_state = "STAGE_5_KEYFRAMES"
            self.save_session(bot)
            await bot.handle_reroll_keyframe(chat_id, slug, bid, prompt_override=override)
        elif name == "approve_keyframe_and_animate":
            slug = bot.active_project_slug
            bid = (args.get("beat_id") or "beat-01").strip()
            if not slug:
                await bot.tg.send_message(chat_id, "⚠️ No hay proyecto activo.")
                return
            if bid.lower() in ("all", "todos", "todas"):
                beats_path = PROJECTS_DIR / slug / "beats.json"
                beat_ids = [f"beat-{i:02d}" for i in range(1, 6)]
                if beats_path.exists():
                    with open(beats_path, "r", encoding="utf-8") as f:
                        beat_ids = [b.get("id") for b in json.load(f).get("beats", []) if b.get("id")] or beat_ids
                triggered = []
                for b_item in beat_ids:
                    ref_img = PROJECTS_DIR / slug / "keyframes" / f"{b_item}.png"
                    clip_mp4 = PROJECTS_DIR / slug / "clips" / f"{b_item}.mp4"
                    needs_clip = ref_img.exists() and (
                        not clip_mp4.exists() or ref_img.stat().st_mtime > clip_mp4.stat().st_mtime
                    )
                    if needs_clip:
                        await bot.trigger_approve_and_animate(chat_id, slug, b_item)
                        triggered.append(b_item)
                if not triggered:
                    await bot.tg.send_message(chat_id, f"✅ Todos os clipes disponíveis para <code>{slug}</code> já existem.")
            else:
                await bot.trigger_approve_and_animate(chat_id, slug, bid)
        elif name == "update_minimax_prompt_and_animate":
            slug = bot.active_project_slug
            bid = args.get("beat_id", "beat-01")
            instr = (args.get("motion_instruction") or "").strip()
            reanimate = args.get("reanimate_now", True)
            if not slug:
                await bot.tg.send_message(chat_id, "⚠️ No hay proyecto activo.")
                return
            beats_path = PROJECTS_DIR / slug / "beats.json"
            if not beats_path.exists():
                await bot.tg.send_message(chat_id, f"⚠️ No se encontró <code>beats.json</code> para <code>{slug}</code>.")
                return
            with open(beats_path, "r", encoding="utf-8") as f:
                bdata = json.load(f)
            target_beat = next((b for b in bdata.get("beats", []) if b.get("id") == bid), None)
            if not target_beat:
                await bot.tg.send_message(chat_id, f"⚠️ Beat <code>{bid}</code> no encontrado en <code>beats.json</code>.")
                return
            current_mp = target_beat.get("minimax_prompt", "")
            active_flux = (
                bot.video_pipeline.get_active_keyframe_prompt(slug, bid)
                or target_beat.get("flux_prompt", "")
                or target_beat.get("scene_description", "")
            )
            prev_flux = ""
            try:
                v_data = bot.video_pipeline.get_keyframe_versions(slug, bid)
                versions = v_data.get("versions", [])
                active_v = v_data.get("active_version")
                prior = [
                    v.get("prompt", "")
                    for v in versions
                    if v.get("version") != active_v and v.get("prompt") and v.get("prompt") != "Original keyframe"
                ]
                if prior:
                    prev_flux = prior[-1]
            except Exception:
                prev_flux = ""

            kf_path = PROJECTS_DIR / slug / "keyframes" / f"{bid}.png"
            await bot.tg.send_message(chat_id, f"🧠 <i>Actualizando prompt de animación MiniMax para <b>{bid}</b>...</i>")
            new_mp = await bot.researcher.modify_minimax_prompt(
                current_mp,
                instr,
                flux_prompt=active_flux,
                previous_flux_prompt=prev_flux,
                beat_context={
                    "title": target_beat.get("title", ""),
                    "narration": target_beat.get("narration", ""),
                    "scene_description": target_beat.get("scene_description", ""),
                },
                keyframe_image_path=kf_path if kf_path.exists() else None,
            )
            target_beat["minimax_prompt"] = new_mp
            with open(beats_path, "w", encoding="utf-8") as f:
                json.dump(bdata, f, indent=2, ensure_ascii=False)
            await bot.tg.send_message(
                chat_id,
                f"🎞️ <b>Nuevo prompt MiniMax ({bid}):</b>\n<pre>{html.escape(new_mp)}</pre>"
            )
            if reanimate:
                bot.current_state = "STAGE_5_KEYFRAMES"
                self.save_session(bot)
                await bot.trigger_approve_and_animate(chat_id, slug, bid)
        elif name == "render_final_video":
            slug = bot.active_project_slug
            if not slug:
                await bot.tg.send_message(chat_id, "⚠️ No hay proyecto activo.")
                return
            await bot.handle_render_video(chat_id, slug)
        elif name == "localize_and_render":
            slug = bot.active_project_slug
            if not slug:
                await bot.tg.send_message(chat_id, "⚠️ No hay proyecto activo.")
                return
            base_slug = slug.split("/locales/")[0]
            mode = (args.get("locales") or "both").strip().lower()
            if mode not in ("en_us", "es_mx", "both"):
                mode = "both"
            custom_instr = (args.get("custom_instructions") or "").strip() or None
            await bot.handle_localize_and_render(chat_id, base_slug, mode, custom_instructions=custom_instr)
        elif name == "update_project_date_and_rerender":
            import datetime
            slug = bot.active_project_slug
            if not slug:
                await bot.tg.send_message(chat_id, "⚠️ No hay proyecto activo.")
                return
            base_slug = slug.split("/locales/")[0]
            date_iso = (args.get("date_iso") or "").strip()
            if not date_iso:
                date_iso = datetime.date.today().isoformat()
            else:
                # Validate ISO format if given
                datetime.date.fromisoformat(date_iso)

            loc_arg = (args.get("locales") or "all").strip().lower()
            rerender = args.get("rerender", True)

            updated_targets = []
            # Always update base project beats.json + any existing locales
            candidate_slugs = [base_slug]
            for loc in ("en_us", "es_mx"):
                if (PROJECTS_DIR / base_slug / "locales" / loc / "beats.json").exists():
                    candidate_slugs.append(f"{base_slug}/locales/{loc}")

            for c_slug in candidate_slugs:
                bpath = PROJECTS_DIR / c_slug / "beats.json"
                if bpath.exists():
                    with open(bpath, "r", encoding="utf-8") as f:
                        bdata = json.load(f)
                    bdata["creation_date"] = date_iso
                    with open(bpath, "w", encoding="utf-8") as f:
                        json.dump(bdata, f, indent=2, ensure_ascii=False)
                    updated_targets.append(c_slug)

            await bot.tg.send_message(
                chat_id,
                f"📅 <b>Fecha actualizada a <code>{html.escape(date_iso)}</code></b> en {len(updated_targets)} variante(s) de <code>{html.escape(base_slug)}</code> (todos los activos preservados).",
            )
            if rerender:
                render_targets = updated_targets if loc_arg == "all" else [
                    base_slug if loc_arg == "pt_br" else f"{base_slug}/locales/{loc_arg}"
                ]
                for r_slug in render_targets:
                    if (PROJECTS_DIR / r_slug / "beats.json").exists():
                        await bot.handle_render_video(chat_id, r_slug)
        elif name == "check_system_status":
            report = await bot.build_status_report()
            await bot.tg.send_message(chat_id, report)
        elif name == "publish_to_youtube":
            slug = bot.active_project_slug
            if not slug:
                await bot.tg.send_message(chat_id, "⚠️ No hay proyecto activo.")
                return
            base_slug = slug.split("/locales/")[0]
            loc = (args.get("locale") or "pt_br").strip().lower()
            targets = ["pt_br", "en_us", "es_mx"] if loc == "all" else [loc]
            for t_loc in targets:
                target_slug = base_slug if t_loc == "pt_br" else f"{base_slug}/locales/{t_loc}"
                await asyncio.gather(
                    bot.handle_publish_youtube(chat_id, target_slug),
                    bot.handle_publish_instagram(chat_id, target_slug),
                )
        elif name == "publish_to_instagram":
            slug = bot.active_project_slug
            if not slug:
                await bot.tg.send_message(chat_id, "⚠️ No hay proyecto activo.")
                return
            base_slug = slug.split("/locales/")[0]
            loc = (args.get("locale") or "pt_br").strip().lower()
            targets = ["pt_br", "en_us", "es_mx"] if loc == "all" else [loc]
            for t_loc in targets:
                target_slug = base_slug if t_loc == "pt_br" else f"{base_slug}/locales/{t_loc}"
                await bot.handle_publish_instagram(chat_id, target_slug)
