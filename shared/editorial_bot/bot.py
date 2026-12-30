import asyncio
import html
import json
import logging
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Set

from .agent_brain import EditorialAgentBrain
from .comfyui_client import ComfyUIClient
from .config import (
    CREDIT_AUTO_APPROVE_UNDER_USD,
    PROJECTS_DIR,
    TELEGRAM_ALLOWED_USER_ID,
    TELEGRAM_BOT_TOKEN,
)
from logging.handlers import RotatingFileHandler
from .credit_guard import CreditGuard
from .news_curator import NewsCurator
from .researcher import EditorialResearcher, ensure_dated_slug
from .release_scheduler import (
    assign_release_slot,
    get_due_releases,
    get_next_available_slot,
    get_schedule_overview,
    mark_cloud_scheduled,
    now_brazil,
)
from .cloud_queue import (
    _brt_noon_to_utc_iso,
    enqueue_ig_release,
    enqueue_yt_release,
    list_cloud_queue,
    sync_cloud_ig_receipt,
)
from .telegram_client import TelegramClient, make_callback_data, resolve_callback_slug, split_text_chunks
from .video_pipeline import VideoPipelineRunner
from .visual_qa_agent import run_agentic_project_qa
from .taste_engine import TasteEngine
from .youtube_publisher import (
    YOUTUBE_CHANNELS,
    detect_locale_from_slug,
    has_valid_credentials,
    upload_video_to_youtube,
)
from .instagram_publisher import (
    INSTAGRAM_ACCOUNTS,
    has_valid_instagram_credentials,
    upload_reel_to_instagram,
)

_log_file = Path(__file__).resolve().parent.parent.parent / "bot_daemon.log"
_file_handler = RotatingFileHandler(_log_file, maxBytes=5 * 1024 * 1024, backupCount=2, encoding="utf-8")
_file_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[_file_handler, logging.StreamHandler(sys.stdout)]
)
# Prevent httpx/httpcore from logging full Telegram Bot API URLs (which contain the bot token)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logger = logging.getLogger("editorial_bot")

class EditorialBotDaemon:
    def __init__(self):
        if not TELEGRAM_BOT_TOKEN:
            raise ValueError("TELEGRAM_BOT_TOKEN não configurado no .env")

        self.tg = TelegramClient(TELEGRAM_BOT_TOKEN)
        self.allowed_user_id = str(TELEGRAM_ALLOWED_USER_ID).strip()
        self.curator = NewsCurator()
        self.researcher = EditorialResearcher()
        self.comfy = ComfyUIClient()
        self.credit_guard = CreditGuard(threshold_usd=CREDIT_AUTO_APPROVE_UNDER_USD)
        self.video_pipeline = VideoPipelineRunner(comfy_client=self.comfy)
        self.taste_engine = TasteEngine()

        # In-memory session state per active topic
        self.current_proposals: Dict[str, Dict[str, Any]] = {}
        self.current_angles: Dict[str, Dict[str, Any]] = {}
        self.current_visuals: Dict[str, Dict[str, Any]] = {}

        self.active_topic: Optional[Dict[str, Any]] = None
        self.active_angle: Optional[Dict[str, Any]] = None
        self.active_visual: Optional[Dict[str, Any]] = None
        self.active_project_slug: Optional[str] = None
        self.pending_topic_text: Optional[str] = None

        self.current_state: str = "IDLE"  # IDLE, STAGE_1_TOPICS, STAGE_2_ANGLES, STAGE_3_VISUALS, STAGE_3B_BEAT_EXPLANATIONS, STAGE_4_SCRIPT, STAGE_5_KEYFRAMES
        self.editing_beat_id: Optional[str] = None
        self.editing_base_prompt: Optional[str] = None
        self.editing_visual_beat_id: Optional[str] = None
        self.keep_script_on_visual_change: bool = False
        self.seen_topic_titles: List[str] = []
        self.seen_topic_links: List[str] = []
        self.approved_beats: Dict[str, Set[str]] = {}
        self.approved_beat_visuals: Dict[str, Set[str]] = {}
        self.approved_clips: Dict[str, Set[str]] = {}
        self.active_clip_tasks: Dict[tuple, asyncio.Task] = {}
        self.clip_task_status: Dict[tuple, Dict[str, Any]] = {}
        self.active_publish_tasks: Dict[str, asyncio.Task] = {}
        self._minimax_semaphore = asyncio.Semaphore(1)
        self._slug_aliases: Dict[str, str] = {}
        self.agent = EditorialAgentBrain()
        self.agent.load_session(self)

    def _cb(self, action: str, slug: str, *extra: Any) -> str:
        return make_callback_data(action, slug, *extra, aliases=self._slug_aliases)

    def _resolve_slug(self, token: str) -> str:
        return resolve_callback_slug(token, aliases=self._slug_aliases, projects_dir=PROJECTS_DIR)

    def is_authorized(self, user_id: int) -> bool:
        if not self.allowed_user_id:
            self.allowed_user_id = str(user_id)
            logger.info(f"Auto-paired to user ID: {user_id}")
            return True
        return str(user_id) == self.allowed_user_id

    async def register_commands(self):
        """Register Telegram slash commands menu so options appear when user types '/'."""
        commands = [
            {"command": "pautas", "description": "Investigar notícias e ver opções em alta"},
            {"command": "proyectos", "description": "Reactivar o retomar un proyecto anterior"},
            {"command": "agenda", "description": "Ver agenda de releases (Seg-Sex 12:00 BRT)"},
            {"command": "cola", "description": "Consultar fila agendada na nuvem (GCS + YT)"},
            {"command": "qa_auto", "description": "Executar QA agéntico de fotogramas e vídeos"},
            {"command": "restart", "description": "Reiniciar bot e limpar fila/histórico do agente"},
            {"command": "status", "description": "Verificar se o bot está online e seu estado atual"},
            {"command": "comfyui", "description": "Verificar status do gerador de imagens"},
            {"command": "start", "description": "Menu inicial e orientações"}
        ]
        ok = await self.tg.set_my_commands(commands)
        if ok:
            logger.info("Comandos do Telegram registrados com sucesso.")

    async def handle_start(self, chat_id: int):
        text = (
            "🔬 <b>Estúdio Editorial de Vídeos Explicativos</b>\n\n"
            "Bem-vindo ao fluxo de produção de vídeos curtos (ciência, tecnologia e saúde no Brasil e no mundo).\n\n"
            "<b>Fluxo Automatizado (4 Etapas):</b>\n"
            "1. 📰 <b>Pautas em Alta:</b> Notícias com métricas reais de viralidade.\n"
            "2. 🎯 <b>Enfoque Editorial:</b> 3 opções de abordagem e por que viralizam.\n"
            "3. 🎨 <b>Direção Visual:</b> 3 opções de estilo visual (ao escolher, dispara o pipeline automático).\n"
            "4. 🤖 <b>Produção & QA Agéntico:</b> Geração + revisão automática de fotogramas e clipes, renderização das 3 versões (PT-BR, EN-US, ES-MX) e publicação manual (YT + IG).\n\n"
            "<i>Toque abaixo para começar ou retomar um projeto:</i>"
        )
        markup = {
            "inline_keyboard": [
                [{"text": "📰 Ver Pautas em Alta", "callback_data": "cmd:fetch_news"}],
                [{"text": "📂 Retomar Projeto Anterior", "callback_data": "cmd:list_projects"}],
                [{"text": "⚙️ Status do ComfyUI", "callback_data": "cmd:comfy_status"}]
            ]
        }
        await self.tg.send_message(chat_id, text, reply_markup=markup)

    async def handle_list_projects(self, chat_id: int):
        """Lists recent projects in PROJECTS_DIR so the user can reactivate/resume any of them."""
        if not PROJECTS_DIR.exists():
            await self.tg.send_message(chat_id, "⚠️ Nenhum diretório de projetos encontrado.")
            return

        project_dirs = sorted(
            [p for p in PROJECTS_DIR.iterdir() if p.is_dir() and (p / "beats.json").exists()],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )[:8]

        if not project_dirs:
            await self.tg.send_message(chat_id, "📭 Nenhum projeto anterior com <code>beats.json</code> encontrado.")
            return

        rows = []
        lines = ["📂 <b>Projetos Anteriores Disponíveis:</b>\n"]
        for p in project_dirs:
            slug = p.name
            kf_count = len(list((p / "keyframes").glob("beat-*.png"))) if (p / "keyframes").exists() else 0
            clip_count = len([c for c in (p / "clips").glob("beat-*.mp4") if "_ramped" not in c.name]) if (p / "clips").exists() else 0
            render_ok = (p / "renders").exists() and any((p / "renders").glob("*.mp4"))
            badge = "🎬" if render_ok else ("🎞️" if clip_count > 0 else "🖼️")
            lines.append(f"{badge} <code>{html.escape(slug)}</code> — KF:{kf_count} | Clips:{clip_count}")
            rows.append([{"text": f"{badge} {slug[:34]}", "callback_data": self._cb("resume_proj", slug)}])

        await self.tg.send_message(chat_id, "\n".join(lines), reply_markup={"inline_keyboard": rows})

    async def handle_resume_project(self, chat_id: int, slug: str):
        """Reactivates a previous project in the bot session and shows its action menu."""
        project_dir = PROJECTS_DIR / slug
        beats_file = project_dir / "beats.json"
        if not beats_file.exists():
            await self.tg.send_message(chat_id, f"⚠️ Projeto <code>{html.escape(slug)}</code> não encontrado.")
            return

        try:
            data = json.loads(beats_file.read_text(encoding="utf-8"))
        except Exception as e:
            await self.tg.send_message(chat_id, f"❌ Erro ao ler <code>beats.json</code>: {html.escape(str(e))}")
            return

        beats = data.get("beats", [])
        total_beats = len(beats)
        title = data.get("title", slug)

        self.active_project_slug = slug
        self.active_topic = {"slug": slug, "title": title}
        self.current_state = "STAGE_5_KEYFRAMES"
        if slug not in self.approved_beats:
            self.approved_beats[slug] = set()
        for b in beats:
            bid = b.get("id")
            if bid and (project_dir / "clips" / f"{bid}.mp4").exists():
                self.approved_beats[slug].add(bid)
        self.agent.save_session(self)

        kf_count = sum(1 for b in beats if (project_dir / "keyframes" / f"{b.get('id')}.png").exists())
        clip_count = sum(1 for b in beats if (project_dir / "clips" / f"{b.get('id')}.mp4").exists())
        audio_ok = (project_dir / "audio" / "full_narration.mp3").exists()

        rows = [
            [{"text": "🤖 Auto-QA Agéntico (Imagem + Vídeo)", "callback_data": self._cb("qa_auto", slug)}],
            [{"text": "📩 Ver / Reenviar Fotogramas", "callback_data": self._cb("kf_resend_pending", slug)}],
        ]
        if clip_count >= total_beats and total_beats > 0:
            rows.insert(0, [{"text": "🎬 Renderizar Vídeo MP4 Final (Remotion)", "callback_data": self._cb("start_video_render", slug)}])

        await self.tg.send_message(
            chat_id,
            f"✅ <b>Projeto reativado:</b> <code>{html.escape(slug)}</code>\n"
            f"📌 <b>Título:</b> {html.escape(title)}\n"
            f"• <b>Fotogramas:</b> {kf_count}/{total_beats}\n"
            f"• <b>Clipes MiniMax:</b> {clip_count}/{total_beats}\n"
            f"• <b>Narração MP3:</b> {'✅ Pronta' if audio_ok else '⏳ Pendente'}\n\n"
            f"<i>Escolha o próximo passo abaixo:</i>",
            reply_markup={"inline_keyboard": rows},
        )

    # --- ETAPA 1: Pautas com Título, Resumo e Viralidade (Botões: 1, 2, 3) ---
    async def handle_fetch_news(self, chat_id: int, topic_query: Optional[str] = None):
        header_label = f'Pautas sobre "{html.escape(topic_query)}"' if topic_query else "Pautas em Alta"
        status_msg = await self.tg.send_message(
            chat_id,
            f"🔍 <b>[Status: Buscando {header_label}]</b>\n"
            "• Iniciando conexão com feeds RSS...\n"
            "<i>Aguarde alguns segundos...</i>"
        )

        async def report_progress(msg_text: str):
            if status_msg and "message_id" in status_msg:
                try:
                    await self.tg.edit_message_text(chat_id, status_msg["message_id"], msg_text)
                except Exception:
                    pass

        try:
            proposals = await self.curator.get_yesterday_news_proposals(
                on_progress=report_progress,
                excluded_titles=self.seen_topic_titles,
                excluded_links=getattr(self, "seen_topic_links", []),
                topic_query=topic_query,
            )
            self.current_proposals = {p["id"]: p for p in proposals}
            if not hasattr(self, "seen_topic_links"):
                self.seen_topic_links = []
            for p in proposals:
                t = (p.get("title") or "").strip()
                if t and t not in self.seen_topic_titles:
                    self.seen_topic_titles.append(t)
                for key in ("source_link", "raw_source_link"):
                    lnk = (p.get(key) or "").strip()
                    if lnk and lnk not in self.seen_topic_links:
                        self.seen_topic_links.append(lnk)
            self.seen_topic_titles = self.seen_topic_titles[-60:]
            self.seen_topic_links = self.seen_topic_links[-60:]
            self.current_state = "STAGE_1_TOPICS"
            self.agent.save_session(self)

            msg_data = self.curator.format_proposals_message(proposals)
            if status_msg and "message_id" in status_msg:
                await self.tg.edit_message_text(
                    chat_id,
                    status_msg["message_id"],
                    msg_data["text"],
                    reply_markup=msg_data["reply_markup"]
                )
            else:
                await self.tg.send_message(chat_id, msg_data["text"], reply_markup=msg_data["reply_markup"])
        except Exception as e:
            logger.error(f"Error fetching news: {e}", exc_info=True)
            err_text = f"❌ <b>Erro ao buscar notícias:</b> <code>{e}</code>\n<i>Tente novamente com /pautas.</i>"
            if status_msg and "message_id" in status_msg:
                await self.tg.edit_message_text(chat_id, status_msg["message_id"], err_text)
            else:
                await self.tg.send_message(chat_id, err_text)

    @staticmethod
    def _format_dated_slug(raw_slug: str) -> str:
        return ensure_dated_slug(raw_slug)

    # --- ETAPA 2: Seleção do Tema -> Sugestão de 3 Enfoques Editoriais ---
    async def handle_select_topic(self, chat_id: int, topic_id: str):
        topic = self.current_proposals.get(topic_id)
        if not topic:
            await self.tg.send_message(chat_id, "⚠️ Pauta não encontrada. Use /pautas para atualizar.")
            return

        dated_slug = self._format_dated_slug(topic["slug"])
        topic["slug"] = dated_slug
        self.active_topic = topic
        self.active_project_slug = dated_slug
        self.current_state = "STAGE_2_ANGLES"

        await self.tg.send_message(chat_id, f"🎯 <i>Tema selecionado: <b>{topic['title']}</b>\nGerando 3 enfoques editoriais com potencial de viralização...</i>")

        try:
            angles = await self.researcher.generate_angles(topic)
            self.current_angles = {a["id"]: a for a in angles}

            text = f"🎯 <b>Enfoques Editoriais para:</b> <i>{topic['title']}</i>\n\n"
            buttons_row = []
            for i, a in enumerate(angles, 1):
                text += f"<b>[{i}] {a['title']}</b>\n"
                text += f"📖 <b>Foco:</b> {a['focus']}\n"
                text += f"🚀 <b>Por que viraliza:</b> <i>{a['viral_why']}</i>\n\n"
                buttons_row.append({"text": str(i), "callback_data": f"sel_angle:{a['id']}"})

            text += "👉 <i>Selecione o número do enfoque desejado ou envie uma mensagem descrevendo seu próprio enfoque específico:</i>"
            markup = {"inline_keyboard": [buttons_row]}
            await self.tg.send_message(chat_id, text, reply_markup=markup)

        except Exception as e:
            logger.error(f"Error generating angles: {e}")
            await self.tg.send_message(chat_id, f"❌ Erro ao gerar enfoques: {e}")

    # --- ETAPA 3: Seleção do Enfoque -> Roteiro Fixo (61s) -> 3 Propostas de Visual ---
    async def handle_select_angle(self, chat_id: int, angle_id: str):
        angle = self.current_angles.get(angle_id)
        if not angle or not self.active_topic:
            await self.tg.send_message(chat_id, "⚠️ Enfoque expirado. Selecione novamente via /pautas.")
            return

        self.active_angle = angle
        slug = self.active_project_slug or self.active_topic.get("slug")
        if slug:
            slug = self._format_dated_slug(slug)
            self.active_project_slug = slug
        self.current_state = "STAGE_4_SCRIPT"

        await self.tg.send_message(
            chat_id,
            f"📝 <i>Enfoque escolhido: <b>{angle['title']}</b>\n"
            f"Gerando o roteiro completo de 5 beats (61s exatos) antes das propostas visuais...</i>"
        )

        try:
            script_result = await self.researcher.generate_beats_and_script(
                slug=slug,
                topic=self.active_topic,
                angle=angle,
                visual=None,
            )
            self.current_state = "STAGE_4_SCRIPT"
            self.agent.save_session(self)
            await self.send_script_result(chat_id, script_result)
        except Exception as e:
            logger.error(f"Error generating script: {e}")
            await self.tg.send_message(chat_id, f"❌ Erro ao gerar roteiro: {e}")

    async def handle_approve_script_and_start_visuals(self, chat_id: int, slug: str):
        """
        Ao aprovar o roteiro:
        1) Gera o áudio da narração em paralelo;
        2) Gera apenas as 3 direções visuais gerais (sem beat a beat ainda).
        """
        beats_file = PROJECTS_DIR / slug / "beats.json"
        beats_brief: List[Dict[str, Any]] = []
        topic = self.active_topic
        angle = self.active_angle
        if beats_file.exists():
            try:
                with open(beats_file, "r", encoding="utf-8") as f:
                    bdata = json.load(f)
                beats_brief = [
                    {"id": b.get("id"), "title": b.get("title"), "narration": b.get("narration")}
                    for b in bdata.get("beats", [])
                ]
                if not topic:
                    topic = {"slug": slug, "title": bdata.get("title", slug), "summary": ""}
                    self.active_topic = topic
                if not angle:
                    angle = {"title": "Editorial", "focus": bdata.get("title", slug)}
                    self.active_angle = angle
            except Exception as e:
                logger.warning(f"Could not read beats.json for {slug}: {e}")

        if not topic or not angle:
            await self.tg.send_message(chat_id, "⚠️ Dados do roteiro não encontrados. Reinicie via /pautas.")
            return

        await self.tg.send_message(
            chat_id,
            "✅ <b>Roteiro aprovado!</b>\n"
            "🎙️ Sintetizando a narração em paralelo com 🎨 3 direções visuais gerais..."
        )

        async def _gen_audio():
            ok_vo = await self.video_pipeline.generate_voiceover(slug)
            if ok_vo:
                full_mp3 = await self.video_pipeline.build_full_narration_mp3(slug)
                if full_mp3 and full_mp3.exists():
                    await self.tg.send_audio(
                        chat_id,
                        full_mp3,
                        caption=f"🎙️ <b>Narração completa gerada:</b> <code>{slug}</code>",
                        title=f"Narração - {slug}",
                        performer="Sundiall Editorial",
                    )
            else:
                err_msg = getattr(self.video_pipeline, "last_voiceover_error", "") or "Erro desconhecido no edge-tts"
                await self.tg.send_message(
                    chat_id,
                    f"⚠️ <b>Falha ao sintetizar áudio para <code>{slug}</code></b> (após múltiplas tentativas).\n"
                    f"<code>{html.escape(err_msg[-300:])}</code>",
                    reply_markup={
                        "inline_keyboard": [[{"text": "🎙️ Tentar Áudio Novamente", "callback_data": self._cb("regen_audio", slug)}]]
                    },
                )

        async def _gen_visual_dirs():
            return await self.researcher.generate_visual_options(
                topic,
                angle,
                beats_brief=beats_brief,
                general_only=True,
            )

        try:
            _, visuals = await asyncio.gather(_gen_audio(), _gen_visual_dirs())
            self.current_visuals = {v["id"]: v for v in visuals}
            self.current_state = "STAGE_3_VISUALS"
            self.agent.save_session(self)

            lines = ["🎨 <b>Direções Visuais Gerais (Escolha 1):</b>\n"]
            buttons_row = []
            for i, v in enumerate(visuals, 1):
                title_esc = html.escape(v.get("title", f"Opção {i}"))
                aesthetic = html.escape(v.get("aesthetic") or v.get("description", ""))
                palette = html.escape(v.get("palette", ""))
                lines.append(f"<b>[{i}] {title_esc}</b>")
                if aesthetic:
                    lines.append(f"🎨 <b>Estética:</b> {aesthetic}")
                if palette:
                    lines.append(f"🖌️ <b>Paleta:</b> <i>{palette}</i>")
                lines.append("")
                buttons_row.append({"text": str(i), "callback_data": f"sel_vis:{v['id']}"})

            lines.append("👉 <i>Selecione o número da direção visual desejada para detalhar beat por beat:</i>")
            await self.tg.send_message(
                chat_id,
                "\n".join(lines),
                reply_markup={"inline_keyboard": [buttons_row]},
            )
        except Exception as e:
            logger.error(f"Error in parallel audio/visual directions: {e}", exc_info=True)
            await self.tg.send_message(chat_id, f"❌ Erro ao gerar direções visuais: {e}")

    # --- ETAPA 4: Seleção do Visual -> Gera Explicações Beat a Beat para Aprovação Individual ---
    async def handle_select_visual(self, chat_id: int, visual_id: str):
        visual = self.current_visuals.get(visual_id)
        if not visual or not self.active_topic or not self.active_angle:
            await self.tg.send_message(chat_id, "⚠️ Dados incompletos. Reinicie via /pautas.")
            return

        self.active_visual = visual
        self.current_state = "STAGE_3B_BEAT_EXPLANATIONS"
        slug = self.active_project_slug or self.active_topic["slug"]
        self.approved_beats[slug] = set()
        self.approved_beat_visuals[slug] = set()
        has_fixed_script = (PROJECTS_DIR / slug / "beats.json").exists()
        keep_script = has_fixed_script or self.keep_script_on_visual_change
        self.keep_script_on_visual_change = False

        await self.tg.send_message(
            chat_id,
            f"🎨 <i>Direção visual escolhida: <b>{html.escape(visual['title'])}</b>\n"
            f"Criando e revisando (Fidelidade Didática) as explicações beat por beat...</i>"
        )

        try:
            if keep_script:
                result = await self.researcher.update_visuals_keeping_script(
                    slug=slug,
                    topic=self.active_topic,
                    angle=self.active_angle,
                    visual=visual
                )
            else:
                result = await self.researcher.generate_beats_and_script(
                    slug=slug,
                    topic=self.active_topic,
                    angle=self.active_angle,
                    visual=visual
                )

            beats = result.get("beats", [])
            await self.send_beat_explanations_for_approval(chat_id, slug, beats)
            await self.tg.send_message(
                chat_id,
                f"🚀 <b>Fluxo automático ativado para <code>{slug}</code>!</b>\n"
                f"Disparando geração de fotogramas, QA agéntico (imagem + vídeo) e renderização das 3 versões..."
            )
            asyncio.create_task(self.handle_agentic_qa(chat_id, slug, auto_render_3_locales=True))
        except Exception as e:
            logger.error(f"Error generating beat explanations: {e}", exc_info=True)
            await self.tg.send_message(chat_id, f"❌ Erro ao detalhar visuais por beat: {e}")

    async def send_beat_explanations_for_approval(
        self,
        chat_id: int,
        slug: str,
        beats: List[Dict[str, Any]],
    ):
        """Sends each beat's narration + literal visual explanation + proposed animation for individual approval."""
        total = len(beats)
        for idx, b in enumerate(beats, 1):
            bid = b.get("id", f"beat-{idx:02d}")
            dur_sec = float(b.get("duration_est_sec", 5.0) or 5.0)
            anim_sec = 6 if dur_sec > 5.0 else 5
            narration = html.escape((b.get("narration") or "").strip())
            vis_exp = html.escape((b.get("visual_explanation_pt") or b.get("scene_description") or "").strip())
            anim_sum = html.escape((b.get("animation_summary") or b.get("motion_type") or "Animação sutil da cena").strip())
            title = html.escape((b.get("title") or bid).strip())

            text = (
                f"🎬 <b>Beat {idx}/{total}: {title}</b> ({dur_sec:.1f}s)\n\n"
                f"🗣️ <b>Narração:</b>\n<i>\"{narration}\"</i>\n\n"
                f"🎨 <b>Cena visual:</b>\n{vis_exp}\n\n"
                f"🎞️ <b>Animação (~{anim_sec}s):</b>\n{anim_sum}"
            )
            markup = {
                "inline_keyboard": [
                    [
                        {"text": f"✏️ Ajustar Beat {idx}", "callback_data": self._cb("edit_beat_vis", slug, bid)},
                    ]
                ]
            }
            await self.tg.send_message(chat_id, text, reply_markup=markup)

    async def handle_approve_single_beat_visual(self, chat_id: int, slug: str, bid: str):
        """Approves a single beat's visual explanation and immediately generates its individual keyframe."""
        self.approved_beat_visuals.setdefault(slug, set()).add(bid)
        self.current_state = "STAGE_5_KEYFRAMES"
        self.agent.save_session(self)

        await self.tg.send_message(
            chat_id,
            f"🎨 <i>Beat <b>{html.escape(bid)}</b> aprovado! Gerando fotograma individual no ComfyUI...</i>"
        )
        if not await self.comfy.ensure_running():
            await self.tg.send_message(chat_id, "❌ Não foi possível iniciar o ComfyUI local. Verifique os caminhos.")
            return

        img_path = await self.video_pipeline.generate_single_keyframe(slug, bid)
        if not img_path or not img_path.exists():
            await self.tg.send_message(chat_id, f"❌ Falha ao gerar o fotograma de <b>{html.escape(bid)}</b>.")
            return

        beats_file = PROJECTS_DIR / slug / "beats.json"
        beat_data: Dict[str, Any] = {"id": bid, "title": bid}
        idx, total = 1, 5
        if beats_file.exists():
            with open(beats_file, "r", encoding="utf-8") as f:
                beats = json.load(f).get("beats", [])
            total = len(beats) or total
            for i, b in enumerate(beats, 1):
                if b.get("id") == bid:
                    beat_data = b
                    idx = i
                    break

        await self.send_keyframe_to_chat(chat_id, slug, bid, idx, total, img_path, beat_data)
        await self.send_keyframe_summary(chat_id, slug)

    def _has_existing_visuals(self, slug: str) -> bool:
        proj_dir = PROJECTS_DIR / slug
        kf_dir = proj_dir / "keyframes"
        clips_dir = proj_dir / "clips"
        has_kf = kf_dir.exists() and any(kf_dir.glob("beat-*.png"))
        has_clips = clips_dir.exists() and any(clips_dir.glob("beat-*.mp4"))
        return has_kf or has_clips

    async def send_script_result(self, chat_id: int, result: Dict[str, Any]):
        """Sends full untruncated script across separate messages if needed, with buttons on the last message."""
        messages = result.get("telegram_messages") or [result.get("telegram_summary", "")]
        markup = result.get("markup")
        slug = result.get("slug") or self.active_project_slug
        if markup and slug and self._has_existing_visuals(slug):
            markup = json.loads(json.dumps(markup))
            kb = markup.setdefault("inline_keyboard", [])
            if not any("skip_to_visuals:" in btn.get("callback_data", "") for row in kb for btn in row):
                kb.append([{"text": "⏭️ Saltar (Usar Fotogramas/Clipes Existentes)", "callback_data": f"skip_to_visuals:{slug}"}])
        for idx, msg in enumerate(messages):
            is_last = idx == len(messages) - 1
            await self.tg.send_message(chat_id, msg, reply_markup=markup if is_last else None)

    # --- ETAPA 5: Geração de Fotogramas no ComfyUI com Progresso em Tempo Real ---
    async def handle_generate_keyframes(self, chat_id: int, slug: str):
        self.current_state = "STAGE_5_KEYFRAMES"
        if slug not in self.approved_beats:
            self.approved_beats[slug] = set()

        await self.tg.send_message(
            chat_id,
            f"🎨 <b>Iniciando produção para <code>{slug}</code></b>\n"
            f"• Modelo: <code>FLUX.1 [schnell] GGUF Q4 (Apache 2.0 Monetizável)</code>\n"
            f"• Verificando conexão com ComfyUI..."
        )

        if not await self.comfy.ensure_running():
            await self.tg.send_message(chat_id, "❌ Não foi possível iniciar o ComfyUI local. Verifique os caminhos.")
            return

        # 1. Voiceover (skip if already synthesized in parallel at script approval)
        audio_dir = PROJECTS_DIR / slug / "audio"
        has_all_audio = self.video_pipeline.has_valid_beat_audio(slug)
        if has_all_audio:
            await self.tg.send_message(chat_id, "🎙️ <b>[1/2] Narração em áudio já pronta!</b> Pulando para renderização...")
        else:
            await self.tg.send_message(chat_id, "🎙️ <b>[1/2] Sintetizando locução em português brasileiro...</b>")
            ok_vo = await self.video_pipeline.generate_voiceover(slug)
            if ok_vo:
                full_mp3 = await self.video_pipeline.build_full_narration_mp3(slug)
                if full_mp3 and full_mp3.exists():
                    await self.tg.send_audio(
                        chat_id,
                        full_mp3,
                        caption=f"🎙️ <b>Narração completa gerada:</b> <code>{slug}</code>",
                        title=f"Narração - {slug}",
                        performer="Sundiall Editorial",
                    )
                else:
                    for mp3_path in sorted(audio_dir.glob("beat-*.mp3")) if audio_dir.exists() else []:
                        await self.tg.send_audio(
                            chat_id,
                            mp3_path,
                            caption=f"🎙️ <b>{mp3_path.stem}</b> (<code>{slug}</code>)",
                            title=f"{slug} - {mp3_path.stem}",
                            performer="Sundiall Editorial",
                        )
            else:
                err_msg = getattr(self.video_pipeline, "last_voiceover_error", "") or "Erro desconhecido no edge-tts"
                await self.tg.send_message(
                    chat_id,
                    f"❌ <b>Falha ao sintetizar o áudio de narração para <code>{slug}</code></b> (processo interrompido para não renderizar sem áudio).\n"
                    f"<code>{html.escape(err_msg[-300:])}</code>",
                    reply_markup={
                        "inline_keyboard": [[{"text": "🎙️ Tentar Áudio Novamente", "callback_data": self._cb("regen_audio", slug)}]]
                    },
                )
                return

        # 2. Keyframes
        await self.tg.send_message(
            chat_id,
            "🎨 <b>[2/2] Renderizando os 5 fotogramas no ComfyUI...</b>\n"
            "<i>(Tempo estimado: ~20-25s por imagem na sua RTX 5070. Cada uma será enviada assim que concluir)</i>"
        )

        async def on_keyframe_ready(bid: str, idx: int, total: int, img_path: Path, beat_data: Dict[str, Any]):
            await self.send_keyframe_to_chat(chat_id, slug, bid, idx, total, img_path, beat_data)

        await self.video_pipeline.generate_all_keyframes(slug, on_keyframe_ready=on_keyframe_ready)
        await self.send_keyframe_summary(chat_id, slug)

    async def send_keyframe_to_chat(
        self,
        chat_id: int,
        slug: str,
        bid: str,
        idx: int,
        total: int,
        img_path: Path,
        beat_data: Dict[str, Any],
    ) -> bool:
        v_data = self.video_pipeline.get_keyframe_versions(slug, bid)
        v_count = len(v_data.get("versions", []))
        active_v = v_data.get("active_version", 1)

        full_narration = (beat_data.get("narration") or "").strip()
        dur_sec = float(beat_data.get("duration_est_sec", 5.0) or 5.0)
        anim_sec = 6 if dur_sec > 5.0 else 5
        anim_desc = (beat_data.get("animation_summary") or beat_data.get("motion_type") or "Movimento sutil e literal da cena").strip()
        full_caption = (
            f"📸 <b>Fotograma Beat {idx}/{total}:</b> {html.escape(str(beat_data.get('title', bid)))}\n"
            f"🗣️ <i>\"{html.escape(full_narration)}\"</i>\n"
            f"🎞️ <b>Animação proposta (~{anim_sec}s):</b> {html.escape(anim_desc)}\n"
            f"🏷️ <i>Versão Ativa: v{active_v}</i>"
        )
        narration_overflow = len(full_caption) > 1000
        caption = (
            f"📸 <b>Fotograma Beat {idx}/{total}:</b> {html.escape(str(beat_data.get('title', bid)))}\n"
            f"🎞️ <b>Animação proposta (~{anim_sec}s):</b> {html.escape(anim_desc[:220])}\n"
            f"🏷️ <i>Versão Ativa: v{active_v}</i>"
            if narration_overflow else full_caption
        )
        buttons = [
            {"text": "✅ Aprovar", "callback_data": self._cb("kf_approve", slug, bid)},
            {"text": "🔄 Reroll", "callback_data": self._cb("kf_reroll", slug, bid)},
            {"text": "✏️ Modificar", "callback_data": self._cb("kf_edit", slug, bid)}
        ]
        rows = [
            buttons,
            [{"text": "📝 Ver Prompt", "callback_data": self._cb("kf_show_prompt", slug, bid)}],
        ]
        if v_count > 1:
            rows.append([{"text": f"⏮️ Versões Anteriores ({v_count} salvas)", "callback_data": self._cb("kf_versions", slug, bid)}])

        photo_res = await self.tg.send_photo(chat_id, img_path, caption=caption, reply_markup={"inline_keyboard": rows})
        if not photo_res:
            logger.error(f"Failed to deliver keyframe photo {bid} ({img_path}) to chat {chat_id}")
            await self.tg.send_message(
                chat_id,
                f"⚠️ Falha ao enviar a imagem de <b>{bid}</b> (<code>{img_path.name}</code>) no Telegram. "
                f"Toque em <b>📩 Reenviar Fotogramas Pendentes</b> no resumo."
            )
            return False

        if narration_overflow and full_narration:
            await self.tg.send_message(
                chat_id,
                f"🗣️ <b>Locução completa ({bid}):</b>\n<i>\"{html.escape(full_narration)}\"</i>"
            )
        return True

    async def send_keyframe_summary(self, chat_id: int, slug: str):
        approved = self.approved_beats.get(slug, set())
        project_dir = PROJECTS_DIR / slug
        beats_file = project_dir / "beats.json"
        total_beats = 5
        beat_ids = []
        if beats_file.exists():
            try:
                import json as _json
                with open(beats_file, "r", encoding="utf-8") as _f:
                    beat_ids = [b.get("id") for b in _json.load(_f).get("beats", []) if b.get("id")]
                total_beats = len(beat_ids) or total_beats
            except Exception:
                pass

        clips_dir = project_dir / "clips"
        clips_ready = sum(1 for bid in beat_ids if (clips_dir / f"{bid}.mp4").exists())

        text = (
            f"📊 <b>Status de Produção: <code>{slug}</code></b>\n"
            f"• <b>Fotogramas aprovados:</b> {len(approved)}/{total_beats}\n"
            f"• <b>Clipes MiniMax (~5s) gerados:</b> {clips_ready}/{total_beats}\n\n"
            f"🤖 Toque em <b>Auto-QA Agéntico</b> abaixo para revisar/regenerar os pendentes (pulando os já aprovados) e renderizar as 3 versões finais."
        )
        rows = []
        if clips_ready >= total_beats:
            rows.append([{"text": "🎬 Renderizar Vídeo MP4 Final (Remotion)", "callback_data": self._cb("start_video_render", slug)}])
        if len(approved) < total_beats:
            rows.append([{"text": "📩 Reenviar Fotogramas Pendentes", "callback_data": self._cb("kf_resend_pending", slug)}])
        rows.append([{"text": "🤖 Auto-QA Agéntico (Imagem + Vídeo)", "callback_data": self._cb("qa_auto", slug)}])
        rows.append([{"text": "🔄 Reroll de Todos os Fotogramas", "callback_data": self._cb("kf_reroll_all", slug)}])

        await self.tg.send_message(chat_id, text, reply_markup={"inline_keyboard": rows})

    async def handle_agentic_qa(
        self,
        chat_id: int,
        slug: str,
        beat_id: Optional[str] = None,
        auto_render_3_locales: bool = True,
    ):
        await self.tg.send_message(
            chat_id,
            f"🤖 <b>Iniciando QA Agéntico (Imagem + Vídeo Diferencial)</b> para <code>{slug}</code>...\n"
            f"<i>(Fotogramas e vídeos já aprovados serão pulados automaticamente)</i>"
        )
        async def _notify(msg: str):
            await self.tg.send_message(chat_id, msg)

        async def _on_image_reviewed(img_path: Path, beat: Dict[str, Any], attempt: int, img_res: Dict[str, Any]):
            bid = beat.get("id", "beat")
            verdict = img_res.get("verdict", "REJECT")
            icon = "✅" if verdict == "APPROVE" else "🖼️"
            vis_desc = (beat.get("visual_explanation_pt") or beat.get("narration") or "").strip()[:260]
            caption = (
                f"{icon} <b>[{bid}] Fotograma (tentativa {attempt}) — {verdict}</b>\n"
                f"📝 <b>Beat:</b> {html.escape(vis_desc)}"
            )
            await self.tg.send_photo(chat_id, img_path, caption=caption)

        async def _on_video_approved(clip_path: Path, beat: Dict[str, Any], vid_res: Dict[str, Any]):
            bid = beat.get("id", "beat")
            action_txt = (vid_res.get("interpreted_action") or "").strip()[:280]
            await self.tg.send_video(
                chat_id,
                clip_path,
                caption=f"🎞️ <b>[{bid}] Vídeo Aprovado pelo QA</b>\n<i>{html.escape(action_txt)}</i>",
            )

        try:
            # Ensure valid non-empty audio is generated before QA / final rendering
            if not self.video_pipeline.has_valid_beat_audio(slug):
                ok_vo = await self.video_pipeline.generate_voiceover(slug)
                if not ok_vo:
                    err_msg = getattr(self.video_pipeline, "last_voiceover_error", "") or "Erro no edge-tts"
                    await self.tg.send_message(
                        chat_id,
                        f"❌ <b>Falha na geração de áudio para <code>{slug}</code></b> — QA/renderização pausados.\n"
                        f"<code>{html.escape(err_msg[-300:])}</code>",
                        reply_markup={
                            "inline_keyboard": [[{"text": "🎙️ Tentar Áudio Novamente", "callback_data": self._cb("regen_audio", slug)}]]
                        },
                    )
                    return

            results = await run_agentic_project_qa(
                slug=slug,
                projects_dir=PROJECTS_DIR,
                video_pipeline=self.video_pipeline,
                notify=_notify,
                on_image_reviewed=_on_image_reviewed,
                on_video_approved=_on_video_approved,
                beat_id=beat_id,
                auto_regenerate=True,
                skip_approved=True,
            )
            approved = sum(1 for r in results if r.get("status") == "APPROVED")
            await self.tg.send_message(
                chat_id,
                f"🏁 <b>QA Agéntico concluído para <code>{slug}</code>:</b> {approved}/{len(results)} beats aprovados."
            )
            if auto_render_3_locales and len(results) > 0 and approved == len(results):
                # Trigger agent learning cycle as soon as all beats pass QA and go to render
                try:
                    base_slug = slug.split("/locales/")[0]
                    bpath = PROJECTS_DIR / base_slug / "beats.json"
                    bdata = json.loads(bpath.read_text(encoding="utf-8")) if bpath.exists() else {}
                    learn = self.taste_engine.record_published_video_learning(slug, bdata, platform="qa_approved")
                    await self.tg.send_message(
                        chat_id,
                        f"🧠 <b>Ciclo de aprendizado concluído (QA 100% aprovado):</b>\n"
                        f"• <b>Tema registrado:</b> {html.escape(learn['title'][:80])}\n"
                        f"• <b>Estilo validado:</b> {html.escape(learn['visual_direction'][:80])}\n"
                        f"• <b>Sinais deste projeto:</b> {learn['positive_signals']} ✅ | {learn['negative_lessons']} lições ❌\n"
                        f"• <b>Regras consolidadas no TasteEngine:</b> {learn['total_constraints']}"
                    )
                except Exception as le:
                    logger.warning(f"Post-QA learning warning for {slug}: {le}")

                await self.tg.send_message(
                    chat_id,
                    f"🎬 <b>Todos os {len(results)} vídeos aprovados!</b> Renderizando as 3 versões finais (PT-BR, EN-US, ES-MX)...\n"
                    f"<i>(Publicação no YouTube e Instagram permanece manual nos botões abaixo de cada vídeo)</i>"
                )
                await self.handle_render_video(chat_id, slug)
                await self.handle_localize_and_render(chat_id, slug, "both")
        except Exception as e:
            logger.error(f"Agentic QA error for {slug}: {e}", exc_info=True)
            await self.tg.send_message(chat_id, f"❌ <b>Erro no QA Agéntico:</b> <pre>{html.escape(str(e))}</pre>")

    async def handle_resend_pending_keyframes(self, chat_id: int, slug: str):
        project_dir = PROJECTS_DIR / slug
        beats_file = project_dir / "beats.json"
        if not beats_file.exists():
            await self.tg.send_message(chat_id, f"⚠️ <code>beats.json</code> não encontrado para <code>{slug}</code>.")
            return
        import json as _json
        with open(beats_file, "r", encoding="utf-8") as _f:
            beats = _json.load(_f).get("beats", [])
        approved = self.approved_beats.get(slug, set())
        sent_any = False
        for idx, beat in enumerate(beats, 1):
            bid = beat.get("id", f"beat-{idx:02d}")
            if bid in approved:
                continue
            img_path = project_dir / "keyframes" / f"{bid}.png"
            if img_path.exists():
                await self.send_keyframe_to_chat(chat_id, slug, bid, idx, len(beats), img_path, beat)
                sent_any = True
        if not sent_any:
            await self.tg.send_message(chat_id, f"ℹ️ Todos os fotogramas disponíveis de <code>{slug}</code> já estão aprovados.")

    async def handle_reroll_keyframe(self, chat_id: int, slug: str, bid: str, prompt_override: Optional[str] = None):
        if slug in self.approved_beats:
            self.approved_beats[slug].discard(bid)
            self.agent.save_session(self)
        await self.tg.send_message(chat_id, f"🔄 <i>Regenerando fotograma no ComfyUI para <b>{bid}</b>...</i>")
        out_img = await self.video_pipeline.generate_single_keyframe(
            slug=slug,
            beat_id=bid,
            prompt_override=prompt_override
        )
        if out_img and out_img.exists():
            beats_list = []
            beats_file = PROJECTS_DIR / slug / "beats.json"
            if beats_file.exists():
                try:
                    with open(beats_file, "r", encoding="utf-8") as _f:
                        beats_list = json.load(_f).get("beats", [])
                except Exception:
                    beats_list = []
            idx = next((i for i, b in enumerate(beats_list, 1) if b.get("id") == bid), 1)
            total = len(beats_list) or 5
            beat_data = next((b for b in beats_list if b.get("id") == bid), {"id": bid, "title": bid})
            await self.send_keyframe_to_chat(chat_id, slug, bid, idx, total, out_img, beat_data)
        else:
            await self.tg.send_message(chat_id, f"⚠️ Falha ao regenerar fotograma para {bid}.")

    async def handle_generate_narration(self, chat_id: int, slug: str) -> bool:
        """Generates ONLY the TTS voiceover from beats.json and sends the audio to Telegram."""
        await self.tg.send_message(
            chat_id,
            f"🎙️ <i>Gerando apenas a narração (edge-tts) para <code>{slug}</code> sem alterar fotogramas ou clipes...</i>"
        )
        ok = await self.video_pipeline.generate_voiceover(slug)
        if not ok:
            await self.tg.send_message(chat_id, f"❌ Falha ao gerar a narração para <code>{slug}</code>.")
            return False

        project_dir = PROJECTS_DIR / slug
        audio_dir = project_dir / "audio"
        beats_file = project_dir / "beats.json"
        beat_ids = []
        if beats_file.exists():
            try:
                beat_ids = [b.get("id") for b in json.loads(beats_file.read_text(encoding="utf-8")).get("beats", []) if b.get("id")]
            except Exception:
                beat_ids = []
        clips_dir = project_dir / "clips"
        clips_ready = bool(beat_ids) and all((clips_dir / f"{bid}.mp4").exists() for bid in beat_ids)

        markup = None
        if clips_ready:
            markup = {
                "inline_keyboard": [
                    [{"text": "🎬 Renderizar Vídeo MP4 Final (Remotion)", "callback_data": self._cb("start_video_render", slug)}]
                ]
            }

        full_mp3 = await self.video_pipeline.build_full_narration_mp3(slug)
        if full_mp3 and full_mp3.exists():
            res = await self.tg.send_audio(
                chat_id,
                full_mp3,
                caption=f"🎙️ <b>Narração completa atualizada:</b> <code>{slug}</code>",
                title=f"Narração - {slug}",
                performer="Sundiall Editorial",
                reply_markup=markup,
            )
            if res:
                return True

        sent_any = False
        mp3_files = [audio_dir / f"{bid}.mp3" for bid in beat_ids if (audio_dir / f"{bid}.mp3").exists()]
        if not mp3_files and audio_dir.exists():
            mp3_files = sorted(audio_dir.glob("beat-*.mp3"))
        for idx, mp3_path in enumerate(mp3_files):
            is_last = idx == len(mp3_files) - 1
            res = await self.tg.send_audio(
                chat_id,
                mp3_path,
                caption=f"🎙️ <b>{mp3_path.stem}</b> (<code>{slug}</code>)",
                title=f"{slug} - {mp3_path.stem}",
                performer="Sundiall Editorial",
                reply_markup=markup if is_last else None,
            )
            sent_any = sent_any or bool(res)
        if not sent_any:
            await self.tg.send_message(chat_id, f"⚠️ Narração gerada, mas nenhum arquivo MP3 foi encontrado em <code>{slug}/audio</code>.")
        return sent_any

    # --- ETAPA 6: Renderização do Vídeo Final em Remotion ---
    def _build_video_ready_markup(self, slug: str, include_new_pauta_label: str = "📰 Nova Pauta") -> Dict[str, Any]:
        is_base = "/locales/" not in slug
        kb_rows = [
            [
                {"text": "🚀 Publicar Este (YT + IG)", "callback_data": self._cb("approve_video", slug)},
                {"text": "☁️ Agendar Este na Nuvem", "callback_data": self._cb("cloud_sched_one", slug)},
            ],
        ]
        if is_base:
            kb_rows.append([{"text": "🌐 Renderizar EN-US + ES-MX", "callback_data": self._cb("loc_render", slug, "both")}])
        kb_rows.append([{"text": include_new_pauta_label, "callback_data": "cmd:fetch_news"}])
        return {"inline_keyboard": kb_rows}

    def _rendered_variants(self, base_slug: str) -> List[str]:
        variants = []
        for s in (base_slug, f"{base_slug}/locales/en_us", f"{base_slug}/locales/es_mx"):
            rdir = PROJECTS_DIR / s / "renders"
            if (rdir / "final_opt.mp4").exists() or (rdir / "final.mp4").exists():
                variants.append(s)
        return variants

    async def _maybe_send_batch_publish_dialog(self, chat_id: int, slug: str) -> None:
        base_slug = slug.split("/locales/")[0]
        variants = self._rendered_variants(base_slug)
        if len(variants) < 3:
            return
        await self.tg.send_message(
            chat_id,
            f"🎬 <b>Todos os 3 vídeos (PT-BR, EN-US, ES-MX) de <code>{html.escape(base_slug)}</code> estão prontos!</b>\n"
            f"Escolha como deseja publicar todos:",
            reply_markup={
                "inline_keyboard": [
                    [{"text": "🚀 Publicar TODOS Agora (YT + IG)", "callback_data": self._cb("pub_all_now", base_slug)}],
                    [{"text": "☁️ Agendar TODOS na Nuvem (12:00 BRT)", "callback_data": self._cb("cloud_sched_all", base_slug)}],
                ]
            },
        )

    async def handle_render_video(self, chat_id: int, slug: str):
        render_status_msg = await self.tg.send_message(
            chat_id,
            f"🎬 <b>Iniciando montagem e renderização do vídeo para <code>{slug}</code></b>\n"
            f"• Formato: 9:16 Vertical Reel (1080x1920 @ 30fps)\n"
            f"• Aplicando rampa trapezoidal + composição Remotion..."
        )

        async def _report_render_progress(msg_text: str):
            if render_status_msg and "message_id" in render_status_msg:
                try:
                    await self.tg.edit_message_text(chat_id, render_status_msg["message_id"], msg_text)
                except Exception:
                    pass

        try:
            video_path = await self.video_pipeline.render_video(slug, on_progress=_report_render_progress)
            if video_path and video_path.exists():
                try:
                    from .remotion_qa_agent import run_remotion_qa
                    await self.tg.send_message(
                        chat_id,
                        f"🔍 <b>Agente Revisor Remotion QA</b> analizando píldoras, encuadre y sincronía con el diálogo en <code>{slug}</code>..."
                    )
                    async def _remotion_notify(msg: str):
                        await self.tg.send_message(chat_id, msg)
                    await run_remotion_qa(
                        slug=slug,
                        video_path=video_path,
                        projects_dir=PROJECTS_DIR,
                        render_fn=lambda s: self.video_pipeline.render_video(s, on_progress=_report_render_progress),
                        notify=_remotion_notify,
                        max_retries=1,
                    )
                except Exception as qa_err:
                    logger.warning(f"Remotion QA skipped/error for {slug}: {qa_err}")
        except Exception as e:
            logger.error(f"Unhandled render_video error for {slug}: {e}", exc_info=True)
            self.video_pipeline.last_render_error = str(e)
            video_path = None
        self.current_state = "IDLE"

        if video_path and video_path.exists():
            markup = self._build_video_ready_markup(slug)
            await self._send_video_with_fallback(
                chat_id,
                video_path,
                caption=f"🎉 <b>Vídeo Pronto:</b> <code>{slug}</code>",
                reply_markup=markup
            )
            if "/locales/" not in slug:
                await self._maybe_send_batch_publish_dialog(chat_id, slug)
        else:
            err_detail = self.video_pipeline.last_render_error or "Erro desconhecido no render_documentary.py"
            await self.tg.send_message(
                chat_id,
                f"❌ <b>Falha ao renderizar vídeo final de <code>{slug}</code>:</b>\n"
                f"<pre>{err_detail[-500:]}</pre>",
                reply_markup={
                    "inline_keyboard": [
                        [{"text": "🔄 Tentar Render Novamente", "callback_data": self._cb("start_video_render", slug)}],
                        [{"text": "📰 Ver Mais Pautas", "callback_data": "cmd:fetch_news"}]
                    ]
                }
            )

    async def _send_video_with_fallback(
        self,
        chat_id: int,
        video_path: Path,
        caption: str,
        reply_markup: Optional[Dict[str, Any]] = None,
    ):
        """Sends MP4 to Telegram; compresses a lightweight _tg.mp4 copy if >45MB or upload fails."""
        size_mb = video_path.stat().st_size / (1024 * 1024)
        sent = None
        if size_mb <= 45.0:
            sent = await self.tg.send_video(chat_id, video_path, caption=caption, reply_markup=reply_markup)

        if not sent:
            import subprocess as _sp
            tg_copy = video_path.with_name(f"{video_path.stem}_tg.mp4")
            await self.tg.send_message(
                chat_id,
                f"📦 <i>Otimizando cópia leve de <code>{video_path.name}</code> ({size_mb:.1f} MB) para envio no Telegram...</i>"
            )
            cmd = [
                "ffmpeg", "-i", str(video_path),
                "-c:v", "libx264", "-crf", "26", "-preset", "veryfast",
                "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
                str(tg_copy), "-y"
            ]
            proc = await asyncio.to_thread(_sp.run, cmd, capture_output=True)
            if proc.returncode == 0 and tg_copy.exists():
                sent = await self.tg.send_video(chat_id, tg_copy, caption=caption, reply_markup=reply_markup)

        if not sent:
            await self.tg.send_message(
                chat_id,
                f"⚠️ <b>Vídeo renderizado em disco, mas falhou o envio ao Telegram:</b>\n<code>{video_path}</code>",
                reply_markup=reply_markup
            )

    async def handle_localize_and_render(
        self,
        chat_id: int,
        base_slug: str,
        mode: str,
        custom_instructions: Optional[str] = None,
    ):
        targets = ["en_us", "es_mx"] if mode == "both" else [mode]
        for loc in targets:
            flag = "🇺🇸" if loc == "en_us" else "🇲🇽"
            await self.tg.send_message(
                chat_id,
                f"{flag} <b>Localizando e renderizando <code>{base_slug}</code> ({loc.upper()})...</b>\n"
                f"<i>Reutilizando keyframes e clipes MiniMax existentes (sem duplicar mídia).</i>"
            )
            try:
                loc_slug = await self.researcher.localize_beats_json(
                    base_slug, loc, custom_instructions=custom_instructions
                )
                ok_tts = await self.video_pipeline.generate_voiceover(loc_slug)
                if not ok_tts:
                    await self.tg.send_message(chat_id, f"❌ Falha ao sintetizar locução TTS para <code>{loc_slug}</code>.")
                    continue
                await self.handle_render_video(chat_id, loc_slug)
            except Exception as e:
                logger.error(f"Localization render error for {base_slug}/{loc}: {e}", exc_info=True)
                await self.tg.send_message(chat_id, f"❌ Erro ao localizar <code>{loc}</code>: <pre>{html.escape(str(e))}</pre>")
        await self._maybe_send_batch_publish_dialog(chat_id, base_slug)

    async def handle_publish_youtube(self, chat_id: int, slug: str, force: bool = False):
        locale = detect_locale_from_slug(slug)
        ch = YOUTUBE_CHANNELS[locale]
        if not has_valid_credentials(locale):
            await self.tg.send_message(
                chat_id,
                f"⚠️ <b>YouTube não autenticado para {ch['flag']} {ch['name']} ({ch['handle']})</b>\n\n"
                f"Execute no terminal:\n"
                f"<code>python shared/scripts/auth_youtube.py --locale {locale}</code>",
            )
            return

        existing_task = self.active_publish_tasks.get(slug)
        if existing_task and not existing_task.done():
            await self.tg.send_message(
                chat_id,
                f"⏳ <b>Publicação já em andamento</b> para {ch['flag']} <code>{slug}</code>.",
            )
            return

        receipt_path = PROJECTS_DIR / slug / "youtube_publish.json"
        if receipt_path.exists() and not force:
            try:
                existing_receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
                if existing_receipt.get("url"):
                    await self.tg.send_message(
                        chat_id,
                        f"ℹ️ <b>Vídeo já publicado anteriormente!</b>\n"
                        f"• Canal: {ch['flag']} <b>{ch['name']}</b> (<code>{ch['handle']}</code>)\n"
                        f"• Título: <b>{html.escape(existing_receipt.get('title', slug))}</b>\n"
                        f"• Link: {existing_receipt['url']}",
                    )
                    return
            except Exception:
                pass

        status_msg = await self.tg.send_message(
            chat_id,
            f"📤 <b>Publicando no YouTube...</b>\n"
            f"• Canal: {ch['flag']} <b>{ch['name']}</b> (<code>{ch['handle']}</code>)\n"
            f"• Projeto: <code>{slug}</code>\n"
            f"<i>Gerando título/descrição SEO e enviando vídeo...</i>",
        )
        status_msg_id = status_msg.get("message_id") if isinstance(status_msg, dict) else None

        async def _on_upload_progress(pct: int):
            if status_msg_id:
                await self.tg.edit_message_text(
                    chat_id,
                    status_msg_id,
                    f"📤 <b>Publicando no YouTube ({pct}%)...</b>\n"
                    f"• Canal: {ch['flag']} <b>{ch['name']}</b> (<code>{ch['handle']}</code>)\n"
                    f"• Projeto: <code>{slug}</code>",
                )

        async def _run_publish():
            try:
                result = await upload_video_to_youtube(
                    slug,
                    privacy_status="public",
                    gemini_client=self.researcher.gemini_client,
                    on_progress=_on_upload_progress,
                    force=force,
                )
                if result.get("already_published"):
                    await self.tg.send_message(
                        chat_id,
                        f"ℹ️ <b>Vídeo já publicado anteriormente!</b>\n"
                        f"• Canal: {ch['flag']} <b>{result['channel_name']}</b> (<code>{result['channel_handle']}</code>)\n"
                        f"• Link: {result['url']}",
                    )
                    return
                await self.tg.send_message(
                    chat_id,
                    f"✅ <b>Publicado no YouTube (Público)!</b>\n"
                    f"• Canal: {ch['flag']} <b>{result['channel_name']}</b> (<code>{result['channel_handle']}</code>)\n"
                    f"• Título: <b>{html.escape(result['title'])}</b>\n"
                    f"• Link: {result['url']}",
                )
            except Exception as e:
                logger.error(f"YouTube publish failed for {slug}: {e}", exc_info=True)
                await self.tg.send_message(
                    chat_id,
                    f"❌ <b>Falha ao publicar no YouTube ({ch['handle']}):</b>\n"
                    f"<pre>{html.escape(str(e)[-600:])}</pre>",
                )

        self.active_publish_tasks[slug] = asyncio.create_task(_run_publish())

    async def handle_publish_instagram(self, chat_id: int, slug: str, force: bool = False):
        locale = detect_locale_from_slug(slug)
        acc = INSTAGRAM_ACCOUNTS[locale]
        if not has_valid_instagram_credentials(locale):
            await self.tg.send_message(
                chat_id,
                f"⚠️ <b>Instagram não configurado para {acc['flag']} {acc['name']} ({acc['handle']})</b>\n\n"
                f"Configure <code>shared/credentials/instagram_credentials.json</code> "
                f"(use <code>instagram_credentials.example.json</code> como modelo) "
                f"ou defina <code>IG_{locale.upper()}_USER_ID</code> e <code>IG_{locale.upper()}_ACCESS_TOKEN</code> no <code>.env</code>.",
            )
            return

        task_key = f"ig:{slug}"
        existing_task = self.active_publish_tasks.get(task_key)
        if existing_task and not existing_task.done():
            await self.tg.send_message(
                chat_id,
                f"⏳ <b>Publicação no Instagram já em andamento</b> para {acc['flag']} <code>{slug}</code>.",
            )
            return

        receipt_path = PROJECTS_DIR / slug / "instagram_publish.json"
        if receipt_path.exists() and not force:
            try:
                existing_receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
                if existing_receipt.get("url"):
                    await self.tg.send_message(
                        chat_id,
                        f"ℹ️ <b>Reel já publicado anteriormente no Instagram!</b>\n"
                        f"• Conta: {acc['flag']} <b>{acc['name']}</b> (<code>{acc['handle']}</code>)\n"
                        f"• Link: {existing_receipt['url']}",
                    )
                    return
            except Exception:
                pass

        status_msg = await self.tg.send_message(
            chat_id,
            f"📸 <b>Publicando Reel no Instagram...</b>\n"
            f"• Conta: {acc['flag']} <b>{acc['name']}</b> (<code>{acc['handle']}</code>)\n"
            f"• Projeto: <code>{slug}</code>\n"
            f"<i>Gerando legenda com fontes verificadas e enviando vídeo...</i>",
        )
        status_msg_id = status_msg.get("message_id") if isinstance(status_msg, dict) else None

        async def _on_ig_progress(pct: int):
            if status_msg_id:
                await self.tg.edit_message_text(
                    chat_id,
                    status_msg_id,
                    f"📸 <b>Publicando Reel no Instagram ({pct}%)...</b>\n"
                    f"• Conta: {acc['flag']} <b>{acc['name']}</b> (<code>{acc['handle']}</code>)\n"
                    f"• Projeto: <code>{slug}</code>",
                )

        async def _run_ig_publish():
            try:
                result = await upload_reel_to_instagram(
                    slug,
                    gemini_client=self.researcher.gemini_client,
                    on_progress=_on_ig_progress,
                    force=force,
                )
                if result.get("already_published"):
                    await self.tg.send_message(
                        chat_id,
                        f"ℹ️ <b>Reel já publicado anteriormente!</b>\n"
                        f"• Conta: {acc['flag']} <b>{result['account_name']}</b> (<code>{result['account_handle']}</code>)\n"
                        f"• Link: {result['url']}",
                    )
                    return
                await self.tg.send_message(
                    chat_id,
                    f"✅ <b>Reel publicado no Instagram!</b>\n"
                    f"• Conta: {acc['flag']} <b>{result['account_name']}</b> (<code>{result['account_handle']}</code>)\n"
                    f"• Link: {result['url']}",
                )
            except Exception as e:
                logger.error(f"Instagram publish failed for {slug}: {e}", exc_info=True)
                await self.tg.send_message(
                    chat_id,
                    f"❌ <b>Falha ao publicar no Instagram ({acc['handle']}):</b>\n"
                    f"<pre>{html.escape(str(e)[-600:])}</pre>",
                )

        self.active_publish_tasks[task_key] = asyncio.create_task(_run_ig_publish())

    async def trigger_approve_and_animate(self, chat_id: int, slug: str, bid: str):
        if slug not in self.approved_beats:
            self.approved_beats[slug] = set()
        self.approved_beats[slug].add(bid)

        total_beats = 5
        beats_path = PROJECTS_DIR / slug / "beats.json"
        if beats_path.exists():
            try:
                import json as _json
                with open(beats_path, "r", encoding="utf-8") as _f:
                    total_beats = len(_json.load(_f).get("beats", [])) or total_beats
            except Exception:
                pass

        self.taste_engine.record_feedback(slug, "visual", "positive", f"Fotograma {bid} aprovado", f"Aprovado visual de {bid}")
        self.agent.save_session(self)

        task_key = (slug, bid)
        existing_task = self.active_clip_tasks.get(task_key)
        if existing_task and not existing_task.done():
            await self.tg.send_message(
                chat_id,
                f"⏳ <b>{bid}</b> já está na fila/geração do MiniMax-H3-Tiny."
            )
            return

        self.clip_task_status[task_key] = {"status": "queued", "detail": "Na fila do MiniMax-H3-Tiny"}
        status_clip_msg = await self.tg.send_message(
            chat_id,
            f"✅ <b>{bid} aprovado ({len(self.approved_beats[slug])}/{total_beats}).</b>\n"
            f"🎬 <i>Na fila para gerar animação de ~5s com MiniMax-H3-Tiny para <b>{bid}</b>...</i>"
        )

        async def _report_minimax_progress(msg_text: str):
            self.clip_task_status[task_key] = {"status": "running", "detail": msg_text}
            if status_clip_msg and "message_id" in status_clip_msg:
                try:
                    await self.tg.edit_message_text(
                        chat_id,
                        status_clip_msg["message_id"],
                        f"✅ <b>{bid} aprovado ({len(self.approved_beats[slug])}/{total_beats}).</b>\n{msg_text}"
                    )
                except Exception:
                    pass

        async def _run_minimax_for_beat():
            try:
                async with self._minimax_semaphore:
                    self.clip_task_status[task_key] = {"status": "running", "detail": "Iniciando MiniMax-H3-Tiny no ComfyUI..."}
                    clip_path = await self.video_pipeline.generate_minimax_clip(
                        slug, bid, on_progress=_report_minimax_progress
                    )
                    err_detail = self.video_pipeline.last_minimax_error or "Erro desconhecido no MiniMax-H3-Tiny."

                if clip_path and clip_path.exists():
                    self.clip_task_status[task_key] = {"status": "done", "detail": "Clipe pronto"}
                    if not hasattr(self, "approved_clips"):
                        self.approved_clips = {}
                    if slug in self.approved_clips:
                        self.approved_clips[slug].discard(bid)
                    clip_markup = {
                        "inline_keyboard": [
                            [
                                {"text": "✅ Aceitar Clipe", "callback_data": self._cb("clip_approve", slug, bid)},
                                {"text": "🔄 Reroll Clipe", "callback_data": self._cb("clip_reroll", slug, bid)},
                            ]
                        ]
                    }
                    await self.tg.send_video(
                        chat_id,
                        clip_path,
                        caption=f"🎞️ <b>Clipe MiniMax-H3-Tiny pronto:</b> <code>{slug}/{bid}</code> (~5s)\n<i>Aceita este clipe ou deseja fazer reroll?</i>",
                        reply_markup=clip_markup,
                    )
                    clips_dir = PROJECTS_DIR / slug / "clips"
                    ready_count = len([p for p in clips_dir.glob("beat-*.mp4") if "_ramped" not in p.name])
                    if ready_count >= total_beats:
                        await self.tg.send_message(
                            chat_id,
                            f"🎉 <b>Todos os {total_beats} clipes MiniMax estão prontos para <code>{slug}</code>!</b>\n"
                            f"Agora podemos aplicar a rampa trapezoidal e montar o vídeo final no Remotion.",
                            reply_markup={
                                "inline_keyboard": [
                                    [{"text": "🎬 Renderizar Vídeo MP4 Final", "callback_data": self._cb("start_video_render", slug)}]
                                ]
                            }
                        )
                else:
                    self.clip_task_status[task_key] = {"status": "error", "detail": err_detail}
                    err_txt = f"❌ <b>Falha no MiniMax para <code>{bid}</code>:</b>\n<pre>{html.escape(err_detail)}</pre>"
                    if status_clip_msg and "message_id" in status_clip_msg:
                        await self.tg.edit_message_text(chat_id, status_clip_msg["message_id"], err_txt)
                    else:
                        await self.tg.send_message(chat_id, err_txt)
            except Exception as exc:
                self.clip_task_status[task_key] = {"status": "error", "detail": str(exc)}
                logger.error(f"Unhandled MiniMax error for {slug}/{bid}: {exc}", exc_info=True)
                await self.tg.send_message(
                    chat_id,
                    f"❌ <b>Erro inesperado no MiniMax para <code>{bid}</code>:</b>\n<pre>{html.escape(str(exc))}</pre>"
                )

        task = asyncio.create_task(_run_minimax_for_beat())
        self.active_clip_tasks[task_key] = task

    async def resume_missing_approved_clips(self, chat_id: int, slug: Optional[str] = None) -> List[str]:
        """Re-queue MiniMax clip generation for approved beats that are missing their .mp4 clip."""
        target_slug = slug or self.active_project_slug
        if not target_slug:
            return []
        approved = sorted(self.approved_beats.get(target_slug, set()))
        if not approved:
            return []

        project_dir = PROJECTS_DIR / target_slug
        triggered: List[str] = []
        for bid in approved:
            ref_img = project_dir / "keyframes" / f"{bid}.png"
            clip_mp4 = project_dir / "clips" / f"{bid}.mp4"
            task_key = (target_slug, bid)
            existing = self.active_clip_tasks.get(task_key)
            if ref_img.exists() and not clip_mp4.exists() and not (existing and not existing.done()):
                await self.trigger_approve_and_animate(chat_id, target_slug, bid)
                triggered.append(bid)
        return triggered

    async def build_status_report(self) -> str:
        """Build a detailed status report including ComfyUI queue and per-beat generation progress."""
        q = await self.comfy.get_queue_status()
        comfy_line = (
            f"🟢 ONLINE (em execução: {q['running']}, na fila: {q['pending']})"
            if q["online"] else "🔴 OFFLINE"
        )
        slug = self.active_project_slug
        lines = [
            "🟢 <b>Bot Editorial Online</b>",
            f"• <b>PID:</b> <code>{os.getpid()}</code>",
            f"• <b>Estado:</b> <code>{self.current_state}</code>",
            f"• <b>Projeto ativo:</b> <code>{slug or 'Nenhum'}</code>",
            f"• <b>ComfyUI:</b> {comfy_line}",
        ]
        if not slug:
            return "\n".join(lines)

        project_dir = PROJECTS_DIR / slug
        beats_file = project_dir / "beats.json"
        beat_ids: List[str] = []
        if beats_file.exists():
            try:
                import json as _json
                with open(beats_file, "r", encoding="utf-8") as _f:
                    beat_ids = [b.get("id") for b in _json.load(_f).get("beats", []) if b.get("id")]
            except Exception:
                pass
        if not beat_ids:
            beat_ids = [f"beat-{i:02d}" for i in range(1, 6)]

        approved = self.approved_beats.get(slug, set())
        ready_clips = 0
        beat_lines: List[str] = []
        for bid in beat_ids:
            kf_ok = (project_dir / "keyframes" / f"{bid}.png").exists()
            clip_path = project_dir / "clips" / f"{bid}.mp4"
            task_info = self.clip_task_status.get((slug, bid))
            active_task = self.active_clip_tasks.get((slug, bid))
            is_running = bool(active_task and not active_task.done())

            if clip_path.exists():
                ready_clips += 1
                size_kb = max(1, clip_path.stat().st_size // 1024)
                beat_lines.append(f"  • <code>{bid}</code>: ✅ Clipe pronto ({size_kb} KB)")
            elif is_running and task_info:
                st_label = "🎬" if task_info.get("status") == "running" else "⏳"
                detail = html.escape(str(task_info.get("detail", "Em andamento"))[:90])
                beat_lines.append(f"  • <code>{bid}</code>: {st_label} {detail}")
            elif bid in approved:
                if task_info and task_info.get("status") == "error":
                    detail = html.escape(str(task_info.get("detail", "Erro"))[:80])
                    beat_lines.append(f"  • <code>{bid}</code>: ❌ Erro ({detail})")
                else:
                    beat_lines.append(f"  • <code>{bid}</code>: ⚠️ Aprovado, clipe pendente")
            elif kf_ok:
                beat_lines.append(f"  • <code>{bid}</code>: 🖼️ Fotograma aguardando aprovação")
            else:
                beat_lines.append(f"  • <code>{bid}</code>: ⬜ Fotograma pendente")

        lines.append(f"• <b>Clipes MiniMax:</b> {ready_clips}/{len(beat_ids)} prontos")
        lines.extend(beat_lines)

        final_opt = project_dir / "renders" / "final_opt.mp4"
        final_raw = project_dir / "renders" / "final.mp4"
        if final_opt.exists() or final_raw.exists():
            lines.append("• <b>Render final:</b> ✅ MP4 pronto")
        else:
            lines.append("• <b>Render final:</b> ⏳ Aguardando renderização")

        return "\n".join(lines)

    async def handle_callback_query(self, query: Dict[str, Any]):
        cq_id = query["id"]
        from_user = query["from"]["id"]
        data = query.get("data", "")
        chat_id = query["message"]["chat"]["id"]

        if not self.is_authorized(from_user):
            await self.tg.answer_callback_query(cq_id, "Não autorizado", show_alert=True)
            return

        if data in ("cmd:fetch_news", "cmd:more_news"):
            await self.tg.answer_callback_query(cq_id, "🔍 Buscando pautas inéditas...")
            await self.handle_fetch_news(chat_id)
        elif data == "cmd:list_projects":
            await self.tg.answer_callback_query(cq_id, "📂 Carregando projetos anteriores...")
            await self.handle_list_projects(chat_id)
        elif data == "cmd:agenda":
            await self.tg.answer_callback_query(cq_id, "📅 Carregando agenda de releases...")
            await self.handle_release_agenda(chat_id)
        elif data.startswith("cloud_sched_one:"):
            slug = self._resolve_slug(data.split(":", 1)[1])
            await self.tg.answer_callback_query(cq_id, f"☁️ Agendando {slug} na nuvem...")
            asyncio.create_task(self.handle_schedule_to_cloud(chat_id, slug, include_locales=False))
        elif data.startswith("cloud_sched_all:") or data.startswith("cloud_sched:"):
            slug = self._resolve_slug(data.split(":", 1)[1])
            await self.tg.answer_callback_query(cq_id, "☁️ Agendando todos na nuvem...")
            asyncio.create_task(self.handle_schedule_to_cloud(chat_id, slug, include_locales=True))
        elif data.startswith("pub_all_now:"):
            base_slug = self._resolve_slug(data.split(":", 1)[1]).split("/locales/")[0]
            await self.tg.answer_callback_query(cq_id, "🚀 Publicando todos agora (YT + IG)...")
            variants = self._rendered_variants(base_slug) or [base_slug]
            for v_slug in variants:
                await asyncio.gather(
                    self.handle_publish_youtube(chat_id, v_slug),
                    self.handle_publish_instagram(chat_id, v_slug),
                )
        elif data.startswith("resume_proj:"):
            slug = self._resolve_slug(data.split(":", 1)[1])
            await self.tg.answer_callback_query(cq_id, f"✅ Reativando {slug}...")
            await self.handle_resume_project(chat_id, slug)
        elif data in ["cmd:comfy_status", "cmd:status_comfy"]:
            await self.tg.answer_callback_query(cq_id, "⚙️ Verificando status...")
            running = await self.comfy.is_running()
            status_text = "🟢 ComfyUI está <b>ONLINE</b> em http://127.0.0.1:8188." if running else "🔴 ComfyUI está <b>OFFLINE</b>."
            markup = None
            if not running:
                markup = {"inline_keyboard": [[{"text": "🚀 Ligar ComfyUI", "callback_data": "cmd:start_comfy"}]]}
            await self.tg.send_message(chat_id, status_text, reply_markup=markup)
        elif data == "cmd:start_comfy":
            await self.tg.answer_callback_query(cq_id, "🚀 Iniciando ComfyUI...")
            await self.tg.send_message(chat_id, "⏳ <i>Iniciando ComfyUI em segundo plano...</i>")
            ok = await self.comfy.ensure_running(timeout_sec=45)
            if ok:
                await self.tg.send_message(chat_id, "✅ ComfyUI online em http://127.0.0.1:8188")
            else:
                await self.tg.send_message(chat_id, "❌ Falha ao iniciar o ComfyUI.")
        elif data.startswith("qa_auto:"):
            slug = self._resolve_slug(data.split(":", 1)[1])
            await self.tg.answer_callback_query(cq_id, "🤖 Iniciando QA Agéntico...")
            asyncio.create_task(self.handle_agentic_qa(chat_id, slug))
        elif data.startswith("sel_topic:"):
            await self.tg.answer_callback_query(cq_id, "🎯 Tema selecionado! Carregando enfoques...")
            topic_id = data.split(":", 1)[1]
            await self.handle_select_topic(chat_id, topic_id)
        elif data.startswith("sel_angle:"):
            await self.tg.answer_callback_query(cq_id, "🎨 Enfoque escolhido! Gerando roteiro...")
            angle_id = data.split(":", 1)[1]
            await self.handle_select_angle(chat_id, angle_id)
        elif data.startswith("sel_vis:"):
            await self.tg.answer_callback_query(cq_id, "🎨 Direção visual escolhida! Detalhando beats...")
            visual_id = data.split(":", 1)[1]
            await self.handle_select_visual(chat_id, visual_id)
        elif data.startswith("approve_script_only:"):
            await self.tg.answer_callback_query(cq_id, "✅ Roteiro aprovado! Gerando áudio e direções visuais...")
            slug = self._resolve_slug(data.split(":", 1)[1])
            await self.handle_approve_script_and_start_visuals(chat_id, slug)
        elif data.startswith("approve_beat_vis:"):
            parts = data.split(":")
            slug, bid = self._resolve_slug(parts[1]), parts[2]
            await self.tg.answer_callback_query(cq_id, f"✅ {bid} aprovado! Gerando fotograma...")
            await self.handle_approve_single_beat_visual(chat_id, slug, bid)
        elif data.startswith("edit_beat_vis:"):
            parts = data.split(":")
            slug, bid = self._resolve_slug(parts[1]), parts[2]
            await self.tg.answer_callback_query(cq_id, f"✏️ Ajustar visual de {bid}")
            self.active_project_slug = slug
            self.editing_visual_beat_id = bid
            self.current_state = "STAGE_3B_BEAT_EXPLANATIONS"
            await self.tg.send_message(
                chat_id,
                f"✏️ Diga o que deseja ajustar na cena ou animação de <b>{html.escape(bid)}</b>:"
            )
        elif data.startswith("approve_script:"):
            await self.tg.answer_callback_query(cq_id, "🚀 Roteiro aprovado! Iniciando produção...")
            slug = self._resolve_slug(data.split(":", 1)[1])
            await self.handle_generate_keyframes(chat_id, slug)
        elif data.startswith("modify_script:"):
            await self.tg.answer_callback_query(cq_id, "✏️ Modo edição de roteiro")
            slug = self._resolve_slug(data.split(":", 1)[1])
            self.current_state = "STAGE_4_SCRIPT"
            skip_markup = None
            if self._has_existing_visuals(slug):
                skip_markup = {
                    "inline_keyboard": [
                        [{"text": "⏭️ Saltar (Usar Fotogramas/Clipes Existentes)", "callback_data": f"skip_to_visuals:{slug}"}]
                    ]
                }
            await self.tg.send_message(
                chat_id,
                f"✍️ Digite aqui as alterações desejadas no roteiro de <code>{slug}</code> (ou pule para os ativos já gerados):",
                reply_markup=skip_markup,
            )
        elif data.startswith("skip_to_visuals:"):
            await self.tg.answer_callback_query(cq_id, "⏭️ Usando fotogramas/clipes existentes...")
            slug = self._resolve_slug(data.split(":", 1)[1])
            await self.tg.send_message(chat_id, f"⏭️ <b>Etapa de geração de imagens pulada.</b> Sincronizando locução e ativos existentes de <code>{slug}</code>...")
            await self.video_pipeline.generate_voiceover(slug)
            await self.send_keyframe_summary(chat_id, slug)
        elif data.startswith("regen_audio:"):
            await self.tg.answer_callback_query(cq_id, "🎙️ Regerando áudio...")
            slug = self._resolve_slug(data.split(":", 1)[1])
            await self.handle_generate_narration(chat_id, slug)
        elif data.startswith("kf_approve:"):
            parts = data.split(":")
            slug, bid = self._resolve_slug(parts[1]), parts[2]
            await self.tg.answer_callback_query(cq_id, f"✅ {bid} aprovado! Gerando clipe MiniMax...")
            await self.trigger_approve_and_animate(chat_id, slug, bid)
        elif data.startswith("clip_approve:"):
            parts = data.split(":")
            slug, bid = self._resolve_slug(parts[1]), parts[2]
            await self.tg.answer_callback_query(cq_id, f"✅ Clipe {bid} aceito!")
            if not hasattr(self, "approved_clips"):
                self.approved_clips = {}
            self.approved_clips.setdefault(slug, set()).add(bid)
            self.taste_engine.record_feedback(slug, "motion", "positive", f"Clipe {bid} aceito", f"Clipe {bid} aprovado")
            self.agent.save_session(self)
            total_beats = 5
            beats_path = PROJECTS_DIR / slug / "beats.json"
            if beats_path.exists():
                try:
                    with open(beats_path, "r", encoding="utf-8") as _f:
                        total_beats = len(json.load(_f).get("beats", [])) or total_beats
                except Exception:
                    pass
            accepted_count = len(self.approved_clips[slug])
            await self.tg.send_message(
                chat_id,
                f"✅ <b>Clipe {html.escape(bid)} aceito ({accepted_count}/{total_beats}).</b>",
                reply_markup=(
                    {"inline_keyboard": [[{"text": "🎬 Renderizar Vídeo MP4 Final", "callback_data": self._cb("start_video_render", slug)}]]}
                    if accepted_count >= total_beats else None
                ),
            )
        elif data.startswith("clip_reroll:"):
            parts = data.split(":")
            slug, bid = self._resolve_slug(parts[1]), parts[2]
            await self.tg.answer_callback_query(cq_id, f"🔄 Regerando clipe {bid}...")
            if hasattr(self, "approved_clips") and slug in self.approved_clips:
                self.approved_clips[slug].discard(bid)
                self.agent.save_session(self)
            self.taste_engine.record_feedback(slug, "motion", "negative", f"Reroll de clipe solicitado para {bid}", f"Reroll clipe {bid}")
            await self.trigger_approve_and_animate(chat_id, slug, bid)
        elif data.startswith("kf_reroll:"):
            await self.tg.answer_callback_query(cq_id, "🎲 Regenerando fotograma...")
            parts = data.split(":")
            slug, bid = self._resolve_slug(parts[1]), parts[2]
            self.taste_engine.record_feedback(slug, "visual", "negative", f"Reroll solicitado para {bid}", f"Reroll solicitado para {bid}")
            await self.handle_reroll_keyframe(chat_id, slug, bid)
        elif data.startswith("kf_reroll_all:"):
            await self.tg.answer_callback_query(cq_id, "🔄 Regenerando todos os fotogramas...")
            slug = self._resolve_slug(data.split(":", 1)[1])
            self.approved_beats[slug] = set()
            self.agent.save_session(self)
            await self.handle_generate_keyframes(chat_id, slug)
        elif data.startswith("kf_versions:"):
            await self.tg.answer_callback_query(cq_id, "⏮️ Abrindo histórico de versões...")
            parts = data.split(":")
            slug, bid = self._resolve_slug(parts[1]), parts[2]
            await self.handle_show_keyframe_versions(chat_id, slug, bid)
        elif data.startswith("kf_resend_pending:"):
            await self.tg.answer_callback_query(cq_id, "📩 Reenviando fotogramas pendentes...")
            slug = self._resolve_slug(data.split(":", 1)[1])
            await self.handle_resend_pending_keyframes(chat_id, slug)
        elif data.startswith("kf_rollback:"):
            parts = data.split(":")
            slug, bid, v_num = self._resolve_slug(parts[1]), parts[2], int(parts[3])
            await self.tg.answer_callback_query(cq_id, f"⏮️ Revertendo para v{v_num}...")
            await self.handle_rollback_keyframe(chat_id, slug, bid, v_num)
        elif data.startswith("kf_show_prompt:"):
            await self.tg.answer_callback_query(cq_id, "📝 Carregando prompt completo...")
            parts = data.split(":")
            slug, bid = self._resolve_slug(parts[1]), parts[2]
            full_prompt = self.video_pipeline.get_active_keyframe_prompt(slug, bid)
            if full_prompt:
                await self.tg.send_message(
                    chat_id,
                    f"📝 <b>Prompt FLUX completo ({html.escape(bid)}):</b>\n<pre>{html.escape(full_prompt)}</pre>"
                )
            else:
                await self.tg.send_message(chat_id, f"ℹ️ Prompt não encontrado para <code>{html.escape(bid)}</code>.")
        elif data.startswith("kf_edit:"):
            await self.tg.answer_callback_query(cq_id, "🎨 Carregando prompt atual...")
            parts = data.split(":")
            slug, bid = self._resolve_slug(parts[1]), parts[2]
            self.active_project_slug = slug
            self.editing_beat_id = bid
            self.editing_base_prompt = self.video_pipeline.get_active_keyframe_prompt(slug, bid)
            self.current_state = "EDIT_PROMPT"
            prompt_preview = html.escape(self.editing_base_prompt or "(prompt não encontrado)")
            await self.tg.send_message(
                chat_id,
                f"✏️ <b>Modificar Prompt de <code>{bid}</code></b>\n\n"
                f"<b>Prompt atual carregado:</b>\n<pre>{prompt_preview}</pre>\n\n"
                f"👉 <i>Envie o prompt completo editado OU apenas a instrução de alteração (ex: \"trocar fundo para azul escuro\", \"remover a figura humana\"):</i>"
            )
        elif data.startswith("start_video_render:"):
            await self.tg.answer_callback_query(cq_id, "🎬 Renderizando vídeo...")
            slug = self._resolve_slug(data.split(":", 1)[1])
            await self.handle_render_video(chat_id, slug)
        elif data.startswith("loc_render:"):
            parts = data.split(":")
            base_slug, mode = self._resolve_slug(parts[1]), parts[2]
            await self.tg.answer_callback_query(cq_id, f"🌐 Iniciando versão {mode.upper()}...")
            await self.handle_localize_and_render(chat_id, base_slug, mode)
        elif data.startswith("approve_video:"):
            await self.tg.answer_callback_query(cq_id, "🚀 Publicando no YouTube + Instagram...")
            slug = self._resolve_slug(data.split(":", 1)[1])
            await asyncio.gather(
                self.handle_publish_youtube(chat_id, slug),
                self.handle_publish_instagram(chat_id, slug),
            )
        elif data.startswith("approve_instagram:"):
            await self.tg.answer_callback_query(cq_id, "📸 Publicando no Instagram...")
            slug = self._resolve_slug(data.split(":", 1)[1])
            await self.handle_publish_instagram(chat_id, slug)
        elif data.startswith("modify_video:"):
            await self.tg.answer_callback_query(cq_id, "📝 Ajustar edição...")
            slug = self._resolve_slug(data.split(":", 1)[1])
            self.active_project_slug = slug
            self.current_state = "MODIFY_VIDEO"
            await self.tg.send_message(chat_id, f"📝 Diga quais ajustes na edição você precisa em <code>{slug}</code>:")
        elif data == "cmd:view_video":
            await self.tg.answer_callback_query(cq_id, "🎬 Carregando vídeo...")
            await self.handle_show_latest_video(chat_id)
        elif data == "cmd:create_from_text":
            await self.tg.answer_callback_query(cq_id, "💡 Criando tema...")
            await self.handle_create_topic_from_text(chat_id)
        else:
            await self.tg.answer_callback_query(cq_id)

        self.agent.save_session(self)

    async def handle_show_keyframe_versions(self, chat_id: int, slug: str, bid: str):
        v_data = self.video_pipeline.get_keyframe_versions(slug, bid)
        versions = v_data.get("versions", [])
        active_v = v_data.get("active_version", 1)
        if not versions:
            await self.tg.send_message(chat_id, f"ℹ️ Nenhuma versão anterior encontrada para {bid}.")
            return

        text = (
            f"⏮️ <b>Histórico de Versões para {bid}</b>\n"
            f"• Projeto: <code>{slug}</code>\n"
            f"• Versão ativa atual: <b>v{active_v}</b>\n"
            f"• Total de gerações salvas: {len(versions)}\n\n"
            f"<i>Selecione uma versão abaixo para reverter o fotograma imediatamente:</i>"
        )
        buttons_row = []
        for v in versions:
            v_num = v.get("version", 1)
            is_active = (v_num == active_v)
            label = f"v{v_num} (Ativa)" if is_active else f"Restaurar v{v_num}"
            buttons_row.append({"text": label, "callback_data": self._cb("kf_rollback", slug, bid, v_num)})

        rows = [buttons_row[i:i+3] for i in range(0, len(buttons_row), 3)]
        await self.tg.send_message(chat_id, text, reply_markup={"inline_keyboard": rows})

    async def handle_agentic_qa(
        self,
        chat_id: int,
        slug: str,
        beat_id: Optional[str] = None,
        auto_render_3_locales: bool = True,
    ):
        await self.tg.send_message(
            chat_id,
            f"🤖 <b>Iniciando QA Agéntico (Imagem + Vídeo Diferencial)</b> para <code>{slug}</code>...\n"
            f"<i>(Fotogramas e vídeos já aprovados serão pulados automaticamente)</i>"
        )
        async def _notify(msg: str):
            await self.tg.send_message(chat_id, msg)

        async def _on_image_reviewed(img_path: Path, beat: Dict[str, Any], attempt: int, img_res: Dict[str, Any]):
            bid = beat.get("id", "beat")
            verdict = img_res.get("verdict", "REJECT")
            icon = "✅" if verdict == "APPROVE" else "🖼️"
            vis_desc = (beat.get("visual_explanation_pt") or beat.get("narration") or "").strip()[:260]
            caption = (
                f"{icon} <b>[{bid}] Fotograma (tentativa {attempt}) — {verdict}</b>\n"
                f"📝 <b>Beat:</b> {html.escape(vis_desc)}"
            )
            await self.tg.send_photo(chat_id, img_path, caption=caption)

        async def _on_video_approved(clip_path: Path, beat: Dict[str, Any], vid_res: Dict[str, Any]):
            bid = beat.get("id", "beat")
            action_txt = (vid_res.get("interpreted_action") or "").strip()[:280]
            await self.tg.send_video(
                chat_id,
                clip_path,
                caption=f"🎞️ <b>[{bid}] Vídeo Aprovado pelo QA</b>\n<i>{html.escape(action_txt)}</i>",
            )

        try:
            # Ensure valid non-empty audio is generated before QA / final rendering
            if not self.video_pipeline.has_valid_beat_audio(slug):
                ok_vo = await self.video_pipeline.generate_voiceover(slug)
                if not ok_vo:
                    err_msg = getattr(self.video_pipeline, "last_voiceover_error", "") or "Erro no edge-tts"
                    await self.tg.send_message(
                        chat_id,
                        f"❌ <b>Falha na geração de áudio para <code>{slug}</code></b> — QA/renderização pausados.\n"
                        f"<code>{html.escape(err_msg[-300:])}</code>",
                        reply_markup={
                            "inline_keyboard": [[{"text": "🎙️ Tentar Áudio Novamente", "callback_data": self._cb("regen_audio", slug)}]]
                        },
                    )
                    return

            results = await run_agentic_project_qa(
                slug=slug,
                projects_dir=PROJECTS_DIR,
                video_pipeline=self.video_pipeline,
                notify=_notify,
                on_image_reviewed=_on_image_reviewed,
                on_video_approved=_on_video_approved,
                beat_id=beat_id,
                auto_regenerate=True,
                skip_approved=True,
            )
            approved = sum(1 for r in results if r.get("status") == "APPROVED")
            await self.tg.send_message(
                chat_id,
                f"🏁 <b>QA Agéntico concluído para <code>{slug}</code>:</b> {approved}/{len(results)} beats aprovados."
            )
            if auto_render_3_locales and len(results) > 0 and approved == len(results):
                # Trigger agent learning cycle as soon as all beats pass QA and go to render
                try:
                    base_slug = slug.split("/locales/")[0]
                    bpath = PROJECTS_DIR / base_slug / "beats.json"
                    bdata = json.loads(bpath.read_text(encoding="utf-8")) if bpath.exists() else {}
                    learn = self.taste_engine.record_published_video_learning(slug, bdata, platform="qa_approved")
                    await self.tg.send_message(
                        chat_id,
                        f"🧠 <b>Ciclo de aprendizado concluído (QA 100% aprovado):</b>\n"
                        f"• <b>Tema registrado:</b> {html.escape(learn['title'][:80])}\n"
                        f"• <b>Estilo validado:</b> {html.escape(learn['visual_direction'][:80])}\n"
                        f"• <b>Sinais deste projeto:</b> {learn['positive_signals']} ✅ | {learn['negative_lessons']} lições ❌\n"
                        f"• <b>Regras consolidadas no TasteEngine:</b> {learn['total_constraints']}"
                    )
                except Exception as le:
                    logger.warning(f"Post-QA learning warning for {slug}: {le}")

                await self.tg.send_message(
                    chat_id,
                    f"🎬 <b>Todos os {len(results)} vídeos aprovados!</b> Renderizando as 3 versões finais (PT-BR, EN-US, ES-MX)...\n"
                    f"<i>(Publicação no YouTube e Instagram permanece manual nos botões abaixo de cada vídeo)</i>"
                )
                await self.handle_render_video(chat_id, slug)
                await self.handle_localize_and_render(chat_id, slug, "both")
        except Exception as e:
            logger.error(f"Agentic QA error for {slug}: {e}", exc_info=True)
            await self.tg.send_message(chat_id, f"❌ <b>Erro no QA Agéntico:</b> <pre>{html.escape(str(e))}</pre>")

    async def handle_rollback_keyframe(self, chat_id: int, slug: str, bid: str, version: int):
        restored_path = self.video_pipeline.rollback_keyframe(slug, bid, version)
        if restored_path and restored_path.exists():
            caption = (
                f"⏮️ <b>Rollback Concluído!</b>\n"
                f"O fotograma de <b>{bid}</b> foi revertido para a versão <b>v{version}</b>.\n"
                f"Esta versão agora está ativa para a renderização do vídeo."
            )
            markup = {
                "inline_keyboard": [
                    [
                        {"text": "✅ Manter / Aprovar", "callback_data": self._cb("kf_approve", slug, bid)},
                        {"text": "⏮️ Outras Versões", "callback_data": self._cb("kf_versions", slug, bid)}
                    ]
                ]
            }
            await self.tg.send_photo(chat_id, restored_path, caption=caption, reply_markup=markup)
            self.taste_engine.record_feedback(
                slug=slug,
                feedback_type="visual",
                sentiment="positive",
                raw_feedback=f"Rollback para v{version}",
                rule_codified=f"Preferencia por versao anterior v{version} em {bid}"
            )
        else:
            await self.tg.send_message(chat_id, f"❌ Erro ao reverter {bid} para a versão v{version}.")

    async def handle_show_latest_video(self, chat_id: int):
        slug = self.active_project_slug
        if not slug and PROJECTS_DIR.exists():
            candidates = sorted(
                [p for p in PROJECTS_DIR.iterdir() if p.is_dir() and ((p / "renders" / "final_opt.mp4").exists() or (p / "renders" / "final.mp4").exists())],
                key=lambda p: p.stat().st_mtime,
                reverse=True
            )
            if candidates:
                slug = candidates[0].name

        if not slug:
            await self.tg.send_message(chat_id, "⚠️ Nenhum vídeo renderizado encontrado ainda. Use /pautas para iniciar um projeto.")
            return

        project_dir = PROJECTS_DIR / slug
        renders_dir = project_dir / "renders"
        video_path = renders_dir / "final_opt.mp4"
        if not video_path.exists():
            video_path = renders_dir / "final.mp4"

        if video_path.exists():
            markup = self._build_video_ready_markup(slug, include_new_pauta_label="📰 Ver Novas Pautas")
            await self.tg.send_video(
                chat_id,
                video_path,
                caption=f"🎬 <b>Vídeo Atual ({slug})</b>",
                reply_markup=markup
            )
            await self._maybe_send_batch_publish_dialog(chat_id, slug)
        else:
            await self.tg.send_message(
                chat_id,
                f"ℹ️ Nenhum vídeo renderizado encontrado em <code>projects/{slug}/renders/</code>.",
                reply_markup={"inline_keyboard": [[{"text": "📰 Ver Pautas", "callback_data": "cmd:fetch_news"}]]}
            )

    async def handle_custom_topic_text(self, chat_id: int, text: str):
        self.pending_topic_text = text
        await self.handle_create_topic_from_text(chat_id)

    async def handle_create_topic_from_text(self, chat_id: int):
        if not self.pending_topic_text:
            await self.tg.send_message(chat_id, "ℹ️ Nenhum tema pendente. Envie um tema por texto ou use /pautas.")
            return

        text = self.pending_topic_text
        self.pending_topic_text = None

        raw_slug = re.sub(r"[^a-z0-9]+", "-", text[:28].lower()).strip("-") or f"sci-{abs(hash(text)) % 100000}"
        slug = self._format_dated_slug(raw_slug)
        custom_topic = {
            "id": "custom",
            "slug": slug,
            "title": text[:60],
            "summary": text,
            "viral_stats": "Sugestão direta do usuário"
        }
        self.current_proposals["custom"] = custom_topic
        self.active_topic = custom_topic
        self.active_project_slug = slug
        self.current_state = "STAGE_2_ANGLES"

        await self.tg.send_message(
            chat_id,
            f"💡 <i>Tema confirmado:</i> <b>{text[:120]}</b>\n\nGerando 3 enfoques editoriais e motivos de viralização...",
        )
        try:
            angles = await self.researcher.generate_angles(custom_topic)
            self.current_angles = {a["id"]: a for a in angles}

            reply_text = f"🎯 <b>Enfoques Editoriais:</b>\n\n"
            buttons_row = []
            for i, a in enumerate(angles, 1):
                reply_text += f"<b>[{i}] {a['title']}</b>\n"
                reply_text += f"📖 <b>Foco:</b> {a['focus']}\n"
                reply_text += f"🚀 <b>Por que viraliza:</b> <i>{a['viral_why']}</i>\n\n"
                buttons_row.append({"text": str(i), "callback_data": f"sel_angle:{a['id']}"})

            reply_text += "👉 <i>Selecione o número do enfoque desejado:</i>"
            await self.tg.send_message(chat_id, reply_text, reply_markup={"inline_keyboard": [buttons_row]})
        except Exception as e:
            logger.error(f"Erro ao gerar enfoques: {e}")
            await self.tg.send_message(chat_id, f"❌ Erro ao gerar enfoques: {e}")

    async def handle_text_message(self, message: Dict[str, Any]):
        chat_id = message["chat"]["id"]
        from_user = message["from"]["id"]
        text = (message.get("text") or message.get("caption") or "").strip()

        if not self.is_authorized(from_user):
            logger.warning(f"Unauthorized message from user {from_user}")
            return

        image_bytes: Optional[bytes] = None
        if message.get("photo"):
            try:
                file_id = message["photo"][-1]["file_id"]
                image_bytes = await self.tg.download_file_bytes(file_id)
            except Exception as e:
                logger.warning(f"Failed to download user photo: {e}")

        if not text and not image_bytes:
            return
        if image_bytes and not text:
            text = "Analiza esta imagen que te envié."

        clean_text = text.lower()
        clean_text = re.sub(r"@\w+", "", clean_text).strip()

        if clean_text in ["/start", "start", "/menu", "menu", "/ajuda", "ajuda", "/help", "help"]:
            await self.handle_start(chat_id)
            return

        if clean_text in ["/agenda", "agenda", "/programar", "programar", "/schedule", "schedule"]:
            await self.handle_release_agenda(chat_id)
            return

        if clean_text in ["/cola", "cola", "/fila", "fila", "/queue", "queue"]:
            await self.handle_cloud_queue(chat_id)
            return

        if clean_text in ["/restart", "restart", "/reset", "reset"]:
            self.agent.reset_session(self)
            await self.tg.send_message(
                chat_id,
                "🔄 <b>Bot e fila do agente reiniciados!</b>\n"
                "• Estado redefinido para <code>IDLE</code>\n"
                "• Histórico de conversa e cache de sessão limpos (economia de tokens)."
            )
            await self.handle_start(chat_id)
            return

        if clean_text in ["/pautas", "pautas", "/noticias", "noticias", "/news", "news", "pauta", "/pauta"]:
            await self.handle_fetch_news(chat_id)
            return

        if clean_text.startswith("/pautas "):
            q_arg = text.strip().split(None, 1)[1].strip()
            await self.handle_fetch_news(chat_id, topic_query=q_arg or None)
            return

        # Deterministic fast-path ONLY for pure generic "more pautas / other news" phrases (no topic modifiers)
        if re.fullmatch(
            r"(?:dame|hazme|busca|procura|genera|quiero|ver|mostrar)?\s*(?:m[aá]s|mais|otras?|outras?|novas?|nuevas?)\s+(?:pautas?|not[ií]cias?|temas?)\s*[.!?]*",
            clean_text,
        ):
            await self.handle_fetch_news(chat_id)
            return
        if self.current_state == "STAGE_1_TOPICS" and re.search(
            r"\b(m[aá]s|mais|otras?|outras?|ninguna|nenhuma)\b", clean_text
        ) and not re.search(r"\b(enfoque|angle|visual|estilo|beat|guion|roteiro)\b", clean_text):
            await self.handle_fetch_news(chat_id)
            return

        if clean_text in ["/status", "status", "/ping", "ping"]:
            report = await self.build_status_report()
            await self.tg.send_message(chat_id, report)
            return

        if clean_text in ["/proyectos", "proyectos", "/projetos", "projetos", "/retomar", "retomar", "/projects", "projects", "/resume", "resume"]:
            await self.handle_list_projects(chat_id)
            return

        if clean_text.startswith("/qa_auto") or clean_text.startswith("qa_auto"):
            parts = text.strip().split()
            slug = parts[1] if len(parts) >= 2 else self.active_project_slug
            if not slug:
                await self.tg.send_message(chat_id, "⚠️ Informe o slug: <code>/qa_auto &lt;slug&gt;</code>")
                return
            asyncio.create_task(self.handle_agentic_qa(chat_id, slug))
            return

        if clean_text in ["/video", "video", "/ultimo", "ultimo", "último", "/último"]:
            await self.handle_show_latest_video(chat_id)
            return

        if clean_text.startswith("/rollback") or clean_text.startswith("rollback"):
            parts = clean_text.split()
            slug = self.active_project_slug
            if not slug:
                await self.tg.send_message(chat_id, "⚠️ Nenhum projeto ativo no momento. Inicie uma pauta com /pautas.")
                return
            if len(parts) >= 2:
                raw_b = parts[1].replace("beat", "").replace("-", "")
                bid = f"beat-{int(raw_b):02d}" if raw_b.isdigit() else parts[1]
                target_v = int(parts[2].replace("v", "")) if len(parts) >= 3 and parts[2].replace("v", "").isdigit() else 1
                await self.handle_rollback_keyframe(chat_id, slug, bid, target_v)
            else:
                await self.tg.send_message(chat_id, "ℹ️ <b>Uso:</b> <code>/rollback &lt;beat-01..05&gt; [versão]</code>\nExemplo: <code>/rollback 1 1</code> para voltar o beat-01 para a v1.")
            return

        if clean_text in ["/comfyui", "comfyui", "/comfy", "comfy"]:
            running = await self.comfy.is_running()
            status_text = "🟢 ComfyUI está <b>ONLINE</b>." if running else "🔴 ComfyUI está <b>OFFLINE</b>."
            markup = None
            if not running:
                markup = {"inline_keyboard": [[{"text": "🚀 Ligar ComfyUI", "callback_data": "cmd:start_comfy"}]]}
            await self.tg.send_message(chat_id, status_text, reply_markup=markup)
            return

        if self.current_state == "EDIT_PROMPT" and self.editing_beat_id and self.active_project_slug:
            bid = self.editing_beat_id
            slug = self.active_project_slug
            base_prompt = self.editing_base_prompt or self.video_pipeline.get_active_keyframe_prompt(slug, bid)
            self.current_state = "STAGE_5_KEYFRAMES"
            self.editing_beat_id = None
            self.editing_base_prompt = None

            if len(text) > 180 or "full-bleed" in text.lower():
                final_override = text
            elif base_prompt:
                await self.tg.send_message(chat_id, f"🧠 <i>Aplicando sua alteração sobre o prompt de <b>{bid}</b>...</i>")
                final_override = await self.researcher.modify_flux_prompt(base_prompt, text)
            else:
                final_override = text

            await self.handle_reroll_keyframe(chat_id, slug, bid, prompt_override=final_override)
            return

        if self.current_state == "MODIFY_VIDEO" and self.active_project_slug:
            slug = self.active_project_slug
            self.current_state = "IDLE"
            self.taste_engine.record_feedback(
                slug=slug,
                feedback_type="editing",
                sentiment="negative",
                raw_feedback=text,
                rule_codified=text
            )
            self.agent.save_session(self)
            await self.tg.send_message(chat_id, f"⚙️ <i>Ajustes na edição de <code>{slug}</code> anotados e aprendidos pelo Taste Engine: \"{text}\".</i>")
            return

        # Natural-language requests are handled by the stateful Gemini Agent Brain
        await self.agent.process_message(chat_id, text, bot=self, image_bytes=image_bytes)

    async def handle_cloud_queue(self, chat_id: int):
        """Lists pending Instagram/YouTube cloud-scheduled jobs from GCS bucket."""
        await self.tg.send_message(chat_id, "☁️ <i>Consultando fila na nuvem (GCS)...</i>")
        try:
            jobs = await asyncio.to_thread(list_cloud_queue)
            if not jobs:
                await self.tg.send_message(chat_id, "📭 <b>Fila na nuvem vazia.</b> Nenhum Reel pendente em <code>gs://contechsto-ig-staging-506220/scheduled/</code>.")
                return
            lines = ["☁️ <b>Fila Agendada na Nuvem (IG + YT):</b>\n"]
            for j in jobs:
                lines.append(
                    f"• <code>{html.escape(j.get('slug', j.get('job_id', '')))}</code> ({j.get('locale', '')})\n"
                    f"  ⏰ <code>{j.get('publish_at', '')}</code> | Status: <code>{j.get('status', 'pending')}</code>"
                )
            await self.tg.send_message(chat_id, "\n".join(lines))
        except Exception as e:
            await self.tg.send_message(chat_id, f"❌ <b>Erro ao consultar fila na nuvem:</b> <pre>{html.escape(str(e))}</pre>")

    async def handle_schedule_to_cloud(
        self,
        chat_id: int,
        slug: str,
        schedule_date_iso: Optional[str] = None,
        include_locales: bool = True,
    ):
        """Uploads target(s) to YouTube (with publishAt) and GCS scheduled/ bucket (for Cloud Scheduler IG)."""
        base_slug = slug.split("/locales/")[0]
        pdir = PROJECTS_DIR / base_slug
        bf = pdir / "beats.json"
        if not bf.exists():
            await self.tg.send_message(chat_id, f"⚠️ Projeto <code>{html.escape(base_slug)}</code> não encontrado.")
            return

        bdata = json.loads(bf.read_text(encoding="utf-8"))
        sched_date = schedule_date_iso or str(bdata.get("scheduled_release_date") or "").strip() or get_next_available_slot(PROJECTS_DIR)
        _, needs_rerender = assign_release_slot(pdir, sched_date, projects_dir=PROJECTS_DIR)
        if needs_rerender:
            await self.tg.send_message(
                chat_id,
                f"🔄 Data do vídeo ajustada para <code>{sched_date}</code>. Re-renderizando antes de enviar à nuvem..."
            )
            await self.handle_render_video(chat_id, base_slug)
            for loc in ("en_us", "es_mx"):
                if (pdir / "locales" / loc / "beats.json").exists():
                    await self.handle_render_video(chat_id, f"{base_slug}/locales/{loc}")

        utc_iso = _brt_noon_to_utc_iso(sched_date)
        targets = [slug]
        if include_locales and "/locales/" not in slug:
            targets = [base_slug]
            for loc in ("en_us", "es_mx"):
                if (pdir / "locales" / loc / "beats.json").exists():
                    targets.append(f"{base_slug}/locales/{loc}")

        await self.tg.send_message(
            chat_id,
            f"☁️ <b>Agendando {len(targets)} variante(s) na nuvem para <code>{sched_date} 12:00 BRT</code>...</b>"
        )
        ok_list, err_list = [], []
        for t_slug in targets:
            try:
                yt_res = await upload_video_to_youtube(
                    t_slug,
                    privacy_status="private",
                    gemini_client=self.researcher.gemini_client,
                    publish_at=utc_iso,
                )
                await enqueue_yt_release(t_slug, sched_date, yt_res)
                await enqueue_ig_release(t_slug, sched_date, gemini_client=self.researcher.gemini_client)
                ok_list.append(t_slug)
            except Exception as e:
                err_list.append(f"{t_slug}: {e}")

        if ok_list:
            mark_cloud_scheduled(pdir, True)

        msg = (
            f"✅ <b>Agendamento na Nuvem Concluído (<code>{sched_date} 12:00 BRT</code>)</b>\n"
            f"• <b>Agendados (YT + IG):</b> <code>{', '.join(ok_list) or 'Nenhum'}</code>\n"
            f"💡 <i>Você já pode desligar o computador — o YouTube e o Cloud Scheduler publicarão automaticamente.</i>"
        )
        if err_list:
            msg += "\n⚠️ <b>Avisos:</b>\n<pre>" + html.escape("\n".join(err_list)[:500]) + "</pre>"
        await self.tg.send_message(chat_id, msg)

    async def handle_release_agenda(self, chat_id: int):
        """Displays the Mon-Fri 12:00 BRT release schedule and next free slot."""
        items = get_schedule_overview(PROJECTS_DIR)
        next_slot = get_next_available_slot(PROJECTS_DIR)
        now_br = now_brazil().strftime("%Y-%m-%d %H:%M BRT")

        lines = [
            f"📅 <b>Agenda de Releases (Seg–Sex 12:00 BRT)</b>",
            f"🕒 <i>Agora: {now_br}</i>",
            f"🆕 <b>Próximo slot livre:</b> <code>{next_slot} 12:00 BRT</code>\n",
        ]
        if not items:
            lines.append("<i>Nenhum projeto pendente ou agendado.</i>")
        else:
            for it in items:
                sdate = it["scheduled_date"] or "<i>sem slot</i>"
                cdate = it["creation_date"] or "<i>sem data</i>"
                match_icon = "✅" if it["date_matches"] else "⚠️ re-render"
                yt_icon = "✅" if it["yt_published"] else "⏳"
                ig_icon = "✅" if it["ig_published"] else "⏳"
                lines.append(
                    f"• <code>{html.escape(it['slug'])}</code>\n"
                    f"  Slot: <code>{sdate}</code> | Vídeo: <code>{cdate}</code> ({match_icon}) | YT:{yt_icon} IG:{ig_icon}"
                )
        await self.tg.send_message(chat_id, "\n".join(lines))

    async def publish_due_release(self, chat_id: int, item: Dict[str, Any]):
        """Verifies date match (re-rendering if needed) and publishes only missing YT/IG targets."""
        from .cloud_queue import is_slug_in_cloud_ig

        slug = item["slug"]
        sched = item["scheduled_date"]
        targets = [slug]
        for loc in ("en_us", "es_mx"):
            if (PROJECTS_DIR / slug / "locales" / loc / "beats.json").exists():
                targets.append(f"{slug}/locales/{loc}")

        pending_yt = [t for t in targets if not (PROJECTS_DIR / t / "youtube_publish.json").exists()]
        pending_ig = []
        for t in targets:
            if (PROJECTS_DIR / t / "instagram_publish.json").exists():
                continue
            if await asyncio.to_thread(sync_cloud_ig_receipt, t):
                continue
            if await asyncio.to_thread(is_slug_in_cloud_ig, t):
                continue
            pending_ig.append(t)

        if not pending_yt and not pending_ig:
            logger.info(f"Skipping due release {slug} ({sched}): all YT/IG targets already scheduled/published.")
            return

        await self.tg.send_message(
            chat_id,
            f"⏰ <b>Release local pendente (<code>{sched} 12:00 BRT</code>):</b> <code>{html.escape(slug)}</code>\n"
            f"• <b>YT pendente:</b> <code>{', '.join(pending_yt) or 'Nenhum'}</code>\n"
            f"• <b>IG pendente:</b> <code>{', '.join(pending_ig) or 'Nenhum'}</code>\n"
            f"💡 <i>Não publicado automaticamente ao ligar o PC. Use</i> <code>agendar na nuvem</code> <i>ou</i> <code>publicar {html.escape(slug)}</code>."
        )

    async def _release_scheduler_loop(self):
        """Background loop checking every 60s for due Mon-Fri 12:00 BRT releases."""
        while True:
            try:
                await asyncio.sleep(60.0)
                if not self.allowed_user_id:
                    continue
                chat_id = int(self.allowed_user_id)
                for item in get_due_releases(PROJECTS_DIR):
                    key = f"{item['slug']}:{item['scheduled_date']}"
                    if key in self._dispatched_releases:
                        continue
                    self._dispatched_releases.add(key)
                    asyncio.create_task(self.publish_due_release(chat_id, item))
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning(f"Release scheduler loop error: {e}")

    async def run(self):
        logger.info("Iniciando Bot Editorial Científico...")
        me = await self.tg.get_me()
        bot_username = me.get("username", "UnknownBot")
        logger.info(f"Bot conectado como @{bot_username}. Usuário autorizado: {self.allowed_user_id}")

        await self.register_commands()
        self._dispatched_releases: set = set()
        asyncio.create_task(self._release_scheduler_loop())

        if self.allowed_user_id and self.active_project_slug:
            try:
                resumed = await self.resume_missing_approved_clips(int(self.allowed_user_id), self.active_project_slug)
                if resumed:
                    logger.info(f"Resumed missing approved MiniMax clips on startup: {resumed}")
            except Exception as resume_err:
                logger.warning(f"Failed to resume missing approved clips on startup: {resume_err}")

        offset = None
        while True:
            try:
                updates = await self.tg.get_updates(offset=offset, timeout=20)
                for u in updates:
                    offset = u["update_id"] + 1

                    try:
                        if "callback_query" in u:
                            await self.handle_callback_query(u["callback_query"])
                        elif "message" in u:
                            await self.handle_text_message(u["message"])
                    except Exception as handler_err:
                        logger.error(f"Error handling update {u.get('update_id')}: {handler_err}", exc_info=True)
                        try:
                            cid = None
                            if "callback_query" in u:
                                cid = u["callback_query"]["message"]["chat"]["id"]
                            elif "message" in u:
                                cid = u["message"]["chat"]["id"]
                            if cid:
                                await self.tg.send_message(cid, f"⚠️ Erro ao processar comando: <code>{handler_err}</code>")
                        except Exception:
                            pass

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in polling loop: {e}")
                await asyncio.sleep(3.0)

        await self.tg.close()

if __name__ == "__main__":
    daemon = EditorialBotDaemon()
    asyncio.run(daemon.run())
