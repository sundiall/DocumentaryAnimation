import asyncio
import datetime
import json
import logging
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List
from google import genai
from google.genai import types

from .config import GEMINI_MODEL, PROJECTS_DIR, ROOT_DIR
from .prompt_reviewer import PromptDidacticReviewer
from .telegram_client import make_callback_data

logger = logging.getLogger("researcher")


def ensure_dated_slug(raw_slug: str) -> str:
    """
    Ensures every project folder starts with YYMMDD_ (stripping any trailing date suffix).
    Preserves '/locales/<loc>' suffix if present.
    """
    clean = (raw_slug or "proj").strip().lstrip("/")
    loc_suffix = ""
    if "/locales/" in clean:
        clean, loc_part = clean.split("/locales/", 1)
        loc_suffix = f"/locales/{loc_part}"

    # Strip trailing _YYYYMMDD, -YYYYMMDD, _YYMMDD, -YYMMDD if LLM appended date at the end
    clean = re.sub(r"[_-](?:20\d{6}|\d{6})$", "", clean).strip("_-")
    if not re.match(r"^\d{6}_", clean):
        prefix = datetime.date.today().strftime("%y%m%d")
        clean = f"{prefix}_{clean}"
    return f"{clean}{loc_suffix}"


def _build_beat_telegram_messages(
    header_text: str,
    beat_blocks: List[str],
    footer_q: str,
    max_len: int = 3800,
) -> List[str]:
    """Returns a single message if <= max_len, else splits cleanly with one beat per message."""
    combined = header_text + "\n\n".join(beat_blocks) + footer_q
    if len(combined) <= max_len:
        return [combined]
    messages: List[str] = [header_text.strip()] if header_text.strip() else []
    messages.extend(beat_blocks)
    if footer_q.strip():
        if messages and len(messages[-1] + footer_q) <= max_len:
            messages[-1] += footer_q
        else:
            messages.append(footer_q.strip())
    return messages


def ensure_project_gitignored(slug: str, gitignore_path: Path = None):
    """Automatically adds projects/<base_slug>/ to .gitignore when a project is created."""
    gi_path = gitignore_path or (ROOT_DIR / ".gitignore")
    base_slug = slug.split("/locales/", 1)[0].strip("/")
    entry = f"projects/{base_slug}/"
    try:
        existing = gi_path.read_text(encoding="utf-8") if gi_path.exists() else ""
        lines = [line.strip() for line in existing.splitlines()]
        if entry in lines:
            return
        sep = "" if (not existing or existing.endswith("\n")) else "\n"
        with open(gi_path, "a", encoding="utf-8") as f:
            f.write(f"{sep}{entry}\n")
    except Exception as e:
        logger.warning(f"Could not update .gitignore for {entry}: {e}")


def roll_antialgorithm_visual_seed() -> str:
    """Rolls a non-repeating visual seed using tools/antialgorithm/scripts/seed.py."""
    seed_script = ROOT_DIR / "tools" / "antialgorithm" / "scripts" / "seed.py"
    if not seed_script.exists():
        return ""
    try:
        out = subprocess.check_output(
            ["python", str(seed_script), "visual"],
            cwd=str(seed_script.parent),
            stderr=subprocess.DEVNULL,
            timeout=5
        ).decode("utf-8", errors="ignore")
        # Omit typography and random region axes: FLUX plates are textless and must never inject unrelated regional motifs
        lines = [
            l for l in out.splitlines()
            if l.strip() and not l.lower().startswith(("type:", "region:"))
        ]
        return "\n".join(lines)
    except Exception as e:
        logger.warning(f"Could not roll antialgorithm seed: {e}")
        return ""

class EditorialResearcher:
    def __init__(self):
        self.api_key = os.getenv("GEMINI_API_KEY")
        if not self.api_key:
            raise ValueError("GEMINI_API_KEY não configurada no ambiente.")
        self.gemini_client = genai.Client(api_key=self.api_key)
        self.prompt_reviewer = PromptDidacticReviewer(self.gemini_client)

    async def generate_angles(self, topic: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Fase 2: Sugere 3 enfoques editoriais e por que cada um tem potencial de viralizar.
        """
        prompt = f"""Você é um Estrategista Editorial de Vídeos Explicativos Virais.
Tema Escolhido: "{topic['title']}"
Resumo: "{topic.get('summary', '')}"

Sua tarefa:
Crie 3 enfoques editoriais distintos para um vídeo explicativo curto (61 segundos) sobre este tema.
Para cada enfoque, explique claramente por que ele tem potencial de viralizar (gatilho de curiosidade, quebra de mito, impacto na vida prática, debate público).

Retorne ESTRITAMENTE em PORTUGUÊS (Brasil) um JSON array com 3 objetos contendo:
- "id": "angle_1", "angle_2", "angle_3"
- "title": Nome conciso do enfoque
- "focus": Explicação de 1-2 frases sobre qual aspecto técnico/científico será o centro da narrativa
- "viral_why": Por que este enfoque tem alto potencial de viralização (2 frases)

Retorne ÚNICAMENTE o JSON."""

        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(
            None,
            lambda: self.gemini_client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json")
            )
        )

        angles = json.loads(res.text)
        return angles[:3]

    async def generate_visual_options(
        self,
        topic: Dict[str, Any],
        angle: Dict[str, Any],
        beats_brief: Optional[List[Dict[str, Any]]] = None,
        general_only: bool = True,
    ) -> List[Dict[str, Any]]:
        """
        Fase 3: Sugere 3 opções de direção visual geral para o vídeo explicativo.
        Quando general_only=True (padrão do novo fluxo), retorna APENAS as direções visuais
        gerais (sem detalhamento beat a beat), mantendo originalidade e vínculo literal com a realidade.
        """
        visual_seed = roll_antialgorithm_visual_seed()
        seed_block = f"\nSemente Antialgorithm (use como ponto de partida fora do óbvio, adaptada ao tema):\n{visual_seed}\n" if visual_seed else ""
        beats_context = ""
        if beats_brief and not general_only:
            beats_context = f"\nRoteiro atual dos 5 beats (mantenha 100% fiel à narração de cada beat):\n{json.dumps(beats_brief, ensure_ascii=False, indent=2)}\n"

        if general_only:
            prompt = f"""Você é o Diretor de Arte de Animação de um estúdio de vídeos explicativos.
Tema: "{topic['title']}"
Enfoque Editorial Selecionado: "{angle.get('title')}: {angle.get('focus')}"
{seed_block}
Regras Obrigatórias (Originalidade + Fidelidade Didática + Zero Metáforas):
- Identifique mentalmente o visual mais óbvio/clichê para este tema (ex: fundo bege genérico, cérebro brilhante, globo azul, tabuleiro de xadrez) e EVITE-O.
- Estilos surrealistas e distópicos são FOMENTADOS e PERMITIDOS (na iluminação, escala, atmosfera e estética), DESDE QUE o estilo trate de objetos e ações reais da notícia — nunca metáforas abstratas.
- ZERO CONTAMINAÇÃO REGIONAL: NUNCA injete elementos arquitetônicos ou geográficos regionais se o tema da notícia não ocorrer especificamente nessa região.
- Escolha paletas e texturas táteis ligadas ao universo real do tema.
- Nesta etapa, proponha APENAS as **3 direções visuais gerais** (NÃO crie cenas beat a beat ainda).

Sua tarefa:
Proponha 3 direções visuais gerais distintas e originais em formato vertical 9:16:
1. Opção 1: Direção inspirada na semente antialgorithm (enquadramento inesperado e tátil adaptado ao tema).
2. Opção 2: Estética Surrealista ou Distópica Realista (atmosfera marcante aplicada a objetos e cenários reais da notícia, sem abstrações).
3. Opção 3: Ilustração Editorial / Colagem Tátil ou Diagrama Físico (objetos e pessoas reais reconhecíveis, alta legibilidade).

Retorne ESTRITAMENTE em PORTUGUÊS (Brasil) um JSON array com 3 objetos:
- "id": "visual_1", "visual_2", "visual_3"
- "title": Nome curto e marcante da direção visual
- "aesthetic": Descrição clara do estilo visual, iluminação, materiais táteis e atmosfera (2 frases)
- "palette": Paleta de cores principal (3-4 cores reais ligadas ao tema)
- "description": Resumo completo da direção visual geral (estética + paleta + abordagem de câmera), SEM listar beats individuais

Retorne ÚNICAMENTE o JSON."""
        else:
            prompt = f"""Você é o Diretor de Arte de Animação de um estúdio de vídeos explicativos científicos.
Tema: "{topic['title']}"
Enfoque Editorial Selecionado: "{angle.get('title')}: {angle.get('focus')}"
{seed_block}{beats_context}
Regras Obrigatórias (Didática + 5W + Antialgorithm):
- Identifique mentalmente o visual mais óbvio/clichê para este tema (ex: fundo bege genérico, cérebro brilhante, globo azul) e EVITE-O.
- SEMPRE DIDÁTICO E SIMPLIFICADO: para CADA beat (Beat 1 a Beat 5), identifique **UMA única ação principal** e descreva-a respondendo às perguntas que melhor se aplicam (**Quem, O quê, Como, Quando, Onde?**) usando **linguagem específica, porém comum e cotidiana** (sem metáforas, sem jargão técnico e sem texto/números).
- ZERO CONTAMINAÇÃO REGIONAL: NUNCA injete elementos arquitetônicos ou geográficos regionais se o tema da notícia não ocorrer especificamente nessa região.

Retorne ESTRITAMENTE em PORTUGUÊS (Brasil) um JSON array com 3 objetos:
- "id": "visual_1", "visual_2", "visual_3"
- "title": Nome curto do estilo visual
- "aesthetic": Descrição breve do estilo, materiais táteis e paleta de cores (1-2 frases)
- "beats_preview": Lista com exatamente 5 objetos (um por beat, de Beat 1 a Beat 5):
  - "beat": "Beat 1" .. "Beat 5"
  - "action": A única ação principal deste beat em 1 frase curta
  - "scene": Descrição simples e didática respondendo Quem, O quê, Como, Quando, Onde em linguagem comum (sem texto/números)
- "description": Resumo completo combinando estética + os 5 beats

Retorne ÚNICAMENTE o JSON."""

        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(
            None,
            lambda: self.gemini_client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json")
            )
        )

        visuals = json.loads(res.text)
        return visuals[:3]

    async def generate_beats_and_script(
        self,
        slug: str,
        topic: Dict[str, Any],
        angle: Dict[str, Any],
        visual: Optional[Dict[str, Any]] = None,
        custom_notes: str = ""
    ) -> Dict[str, Any]:
        """
        Gera o roteiro fixo de 5 beats em Português com base no tema e enfoque escolhidos
        (com direção visual opcional; quando None, prepara o roteiro antes das propostas visuais).
        Duração Total Estrita: 61 segundos exatos (Regra do minuto exato + 1s).
        """
        visual_line = (
            f'Direção Visual Escolhida: "{visual.get("title")}: {visual.get("description")}"'
            if visual
            else "Direção Visual: Ainda será escolhida na próxima etapa; foque 100% na história, dados, narração e em uma cena didática neutra por beat."
        )
        source_link = (topic.get("source_link") or topic.get("link") or "").strip()
        source_hint = f'\nLink original da notícia (INCLUA em "sources"): {source_link}' if source_link else ""
        from .taste_engine import TasteEngine
        memory_block = TasteEngine().get_prompt_memory_block(refresh=True)
        prompt = f"""Você é o Roteirista Chefe de um vídeo explicativo em formato vertical (9:16).
{memory_block}

Tema: "{topic['title']}"
Enfoque Editorial: "{angle.get('title')}: {angle.get('focus')}"{source_hint}
{visual_line}
Observações do Usuário: "{custom_notes}"

Gere um roteiro de 5 beats com duração total de exatamente 61 segundos (ex: 6s, 14s, 18s, 14s, 9s = 61s).
O texto deve ser 100% em PORTUGUÊS (Brasil), com linguagem clara, direta, bem digerida e sem jargões desnecessários.

Estrutura dos 5 beats:
1. Beat 1 (Gancho / O Fato: 6.0s): Apresenta o acontecimento e a dúvida central de forma instigante.
2. Beat 2 (O Mecanismo / Como Funciona: 14.0s): Explica o princípio biológico/físico/técnico intuitivo.
3. Beat 3 (Dados e Esquema Visual: 18.0s): Demonstração quantitativa e o diagrama visual central.
4. Beat 4 (Impacto no Brasil e Mundo: 14.0s): Relevância prática, custos ou impacto social/econômico.
5. Beat 5 (Conclusão e Próximo Passo: 9.0s): Desfecho e o que esperar daqui para frente.

Para cada beat, defina:
- "id": "beat-01" até "beat-05"
- "duration_est_sec": float (a soma total dos 5 deve ser 61.0)
- "tag": Etiqueta curta de categoria em maiúsculas específica do tema (1 a 3 palavras, ex: "PAINÉIS SOLARES", "CRISTAL INORGÂNICO", "BRILHO VS CONTRASTE") — renderizada em vermelho no topo do vídeo
- "title": Título em maiúsculas (pode conter números/dados — renderizado via código no Remotion)
- "subtitle": Subtítulo curto (renderizado via código no Remotion)
- "pills": array com 3 pílulas técnicas curtas com emoji (podem conter números/porcentagens/estatísticas — renderizadas via código no Remotion)
- "bg_color": Cor hexadecimal harmoniosa com a direção visual (evite bege/creme padrão se o tema pedir outra cor)
- "narration": Texto da locução em português brasileiro natural (PODE e DEVE conter números, datas e dados reais da notícia)
- "scene_description": Descrição PURAMENTE VISUAL em inglês da cena inicial, **sempre didática e simplificada** (independente do estilo visual escolhido). MÉTODO OBRIGATÓRIO POR BEAT: (1) **Identifique a ação mais importante** deste beat (apenas UMA ação central clara, nunca múltiplas máquinas ou cenas competindo); (2) **Descreva essa ação respondendo às perguntas que melhor se aplicam: Quem, O quê, Como, Quando, Onde?** (ex: quem age, o que faz, como faz, em que momento/sequência e onde acontece); (3) **Use linguagem específica, porém comum e cotidiana** (palavras simples e concretas que os modelos de imagem/vídeo interpretem com precisão, como "a doctor holding a magnifying glass over a heart X-ray on a hospital desk", evitando jargão técnico, siglas, nomes próprios ou metáforas abstratas); (4) ZERO referências regionais não relacionadas ao tema; (5) PROIBIDO incluir qualquer texto, palavras, letras, números, dígitos, porcentagens, datas, rótulos ou gráficos com números — todo número, texto e gráfica animada será renderizado por código no Remotion!
- "minimax_prompt": Prompt de animação em inglês para o MiniMax-H3-Tiny (~5 segundos) que **anime de forma simples e didática apenas a ação mais importante deste beat** partindo de <Picture 1>, descrevendo **Quem, O quê, Como, Quando e Onde** com **linguagem específica e comum** (objetos e movimentos cotidianos e claros), mantendo a composição de <Picture 1> ancorada, SEM morphing caótico e SEM texto, números, jargão técnico ou gráficas. Formato obrigatório: "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\\n\\nintegrated_multimodal_description: [Shot 1] <descrição simples, didática e em linguagem comum da ação principal em 9:16 partindo de <Picture 1>, respondendo quem/o quê/como/quando/onde, sem texto, números ou jargão>\\noverall_soundscape: N/A\\nnon_diegetic_music: N/A"
- "camera_move": Movimento de câmera ("zoom_in_slow", "pan_right", "pan_up", "zoom_out_slow", "stationary_breathing")
- "motion_type": Tipo de animação
- "geo_context": null OU objeto {{"mode": "globe"|"map", "hub": "<lugar opcional>", "connections": ["<destino opcional>"], "tilt_deg": 0, "center_lon": -45, "center_lat": 15, "highlight_brazil_nordeste": false}} — OBRIGATÓRIO sempre que a cena mostrar o planeta Terra, hemisférios, continentes, mapas, países ou rotas geográficas (use `"mode": "globe"` para o planeta/hemisférios e `"mode": "map"` para mapas/rotas regionais).

Também inclua na raiz do JSON:
- "sources": array de 2 a 5 fontes reais com URLs ESPECÍFICAS completas de artigos, estudos ou comunicados (`https://...` com caminho completo do artigo, NUNCA homepages genéricas como `dominio.org` ou `https://www.site.com/`). Se houver link original da notícia acima, inclua-o obrigatoriamente (ex: ["📰 Fonte — https://exemplo.com/noticia-especifica"]).
- "footer": string curta com apenas os nomes das instituições/veículos separadas por " • " (ex: "FONTES: INST A • INST B • INST C")

Retorne ÚNICAMENTE um JSON:
{{
  "title": "{topic['title']}",
  "sources": ["..."],
  "footer": "FONTES: ...",
  "beats": [ ... 5 beats ... ]
}}"""

        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(
            None,
            lambda: self.gemini_client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json")
            )
        )

        data = json.loads(res.text)
        beats = data.get("beats", [])
        if len(beats) != 5:
            raise ValueError(f"Esperava-se 5 beats, mas o modelo retornou {len(beats)}")

        # Enforce exact 61.0s rule
        total_dur = sum(b.get("duration_est_sec", 0.0) for b in beats)
        diff = 61.0 - total_dur
        beats[-1]["duration_est_sec"] = round(beats[-1]["duration_est_sec"] + diff, 1)

        if visual:
            beats = await self.prompt_reviewer.review_beats_visuals(topic["title"], visual, beats)

        slug = ensure_dated_slug(slug)
        project_dir = PROJECTS_DIR / slug
        for sub in ["assets", "keyframes", "audio", "clips", "renders"]:
            (project_dir / sub).mkdir(parents=True, exist_ok=True)
        ensure_project_gitignored(slug)

        voice_id = "pt-BR-AntonioNeural"

        raw_sources = list(data.get("sources") or [])
        if source_link and not any(source_link in str(s) for s in raw_sources):
            raw_sources.insert(0, f"📰 Notícia original — {source_link}")

        beat_data = {
            "project": slug,
            "title": topic["title"],
            "source_url": source_link,
            "aspect_ratio": "9:16",
            "theme": "scientific-explainer",
            "narrative_arc": "mechanism_explainer",
            "target_duration_sec": 61,
            "actual_duration_sec": 61.0,
            "voice": {
                "provider": "edge-tts",
                "voice_id": voice_id,
                "rate": "+0%",
                "pitch": "+0Hz"
            },
            "style_block": (
                "Mixed-media clean scientific PAPER COLLAGE, tactile educational editorial style. "
                "Crisp scissor-cut paper edges, scotch tape corners, subtle print dots, clear schematics, "
                "real paper drop shadows. High readability, NO plastic 3D/CGI, authentic tactile paper textures."
            ),
            "sources": raw_sources,
            "footer": data.get("footer", ""),
            "beats": beats
        }

        # Auto-assign next available Mon-Fri 12:00 BRT release slot to avoid rerenders
        from .release_scheduler import assign_release_slot
        beats_path = project_dir / "beats.json"
        with open(beats_path, "w", encoding="utf-8") as f:
            json.dump(beat_data, f, indent=2, ensure_ascii=False)
        slot_date, _ = assign_release_slot(project_dir, projects_dir=PROJECTS_DIR)
        beat_data["creation_date"] = slot_date
        beat_data["scheduled_release_date"] = slot_date

        visual_md_label = f"{visual.get('title')} ({visual.get('description')})" if visual else "A definir (3 propostas a seguir)"
        visual_tg_line = f"🎨 <b>Visual:</b> {visual.get('title')}\n" if visual else ""

        # Write script.md
        script_md = f"""# {topic['title']}

**Slug:** `{slug}`  
**Formato:** 9:16 Explainer Reel (1080x1920)  
**Duração Total:** 61s (Regra de minuto exato + 1s de margem)  
**Voz TTS:** `{voice_id}`  
**Enfoque Escolhido:** {angle.get('title')} ({angle.get('focus')})  
**Direção Visual:** {visual_md_label}  

---

## Estrutura de Beats
"""
        for i, b in enumerate(beats, 1):
            script_md += f"""
### Beat {i}: {b['title']} - {b['subtitle']} ({b['duration_est_sec']}s)
- **Locução:** "{b['narration']}"
- **Visual:** {b['scene_description']}
- **Câmera:** `{b['camera_move']}` ({b['motion_type']})
"""
        (project_dir / "script.md").write_text(script_md, encoding="utf-8")

        header_text = (
            f"🎬 <b>Roteiro Estruturado (61s Exatos)</b>\n\n"
            f"📌 <b>Tema:</b> {topic['title']}\n"
            f"🎯 <b>Enfoque:</b> {angle.get('title')}\n"
            f"{visual_tg_line}"
            f"🗣️ <b>Voz:</b> <code>{voice_id}</code>\n\n"
            f"<b>Roteiro Completo ({len(beats)} Beats):</b>\n\n"
        )
        beat_blocks = []
        for idx_b, b in enumerate(beats, 1):
            tag_str = f" [{b.get('tag')}]" if b.get("tag") else ""
            beat_blocks.append(
                f"{idx_b}️⃣ <b>{b['title']}{tag_str}</b> ({b.get('duration_est_sec', 0)}s)\n"
                f"<i>\"{b['narration']}\"</i>"
            )
        footer_q = (
            "\n\nPodemos iniciar a geração dos fotogramas no ComfyUI local para sua revisão individual?"
            if visual
            else "\n\nRevise o roteiro acima. Ao clicar em <b>✅ Aprovar Roteiro</b>, gerarei a narração em áudio em paralelo com as 3 direções visuais gerais."
        )

        # Split cleanly: 1 message if <=3800 chars, otherwise header + 1 beat per message
        telegram_messages = _build_beat_telegram_messages(header_text, beat_blocks, footer_q)

        summary_text = "\n\n".join(telegram_messages)

        markup = (
            {
                "inline_keyboard": [
                    [
                        {"text": "✅ Gerar Fotogramas no ComfyUI", "callback_data": make_callback_data("approve_script", slug)},
                        {"text": "✏️ Ajustar Roteiro", "callback_data": make_callback_data("modify_script", slug)}
                    ]
                ]
            }
            if visual
            else {
                "inline_keyboard": [
                    [
                        {"text": "✅ Aprovar Roteiro", "callback_data": make_callback_data("approve_script_only", slug)},
                        {"text": "✏️ Ajustar Roteiro", "callback_data": make_callback_data("modify_script", slug)}
                    ]
                ]
            }
        )

        return {
            "project_dir": project_dir,
            "telegram_summary": summary_text,
            "telegram_messages": telegram_messages,
            "markup": markup,
            "beats": beats
        }

    async def update_visuals_keeping_script(
        self,
        slug: str,
        topic: Dict[str, Any],
        angle: Dict[str, Any],
        visual: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Updates only scene_description and minimax_prompt in beats.json while preserving the spoken script."""
        project_dir = PROJECTS_DIR / slug
        beats_path = project_dir / "beats.json"
        with open(beats_path, "r", encoding="utf-8") as f:
            beat_data = json.load(f)

        beats = beat_data.get("beats", [])
        beats_brief = [
            {
                "id": b.get("id"),
                "title": b.get("title"),
                "duration_est_sec": b.get("duration_est_sec", 5.0),
                "anim_target_sec": 6 if float(b.get("duration_est_sec", 5.0)) > 5.0 else 5,
                "narration": b.get("narration"),
            }
            for b in beats
        ]

        preview_block = ""
        if visual.get("beats_preview"):
            preview_block = f"\nPlano visual por beat aprovado pelo usuário:\n{json.dumps(visual['beats_preview'], ensure_ascii=False, indent=2)}\n"

        prompt = f"""Você é o Diretor de Arte de Animação de um estúdio científico.
MANTENHA 100% INTACTO o roteiro/narração abaixo. Sua tarefa é gerar os visuais beat a beat (`visual_explanation_pt`, `animation_summary`, `scene_description` e `minimax_prompt`) para a direção visual escolhida:

Direção Visual Escolhida: "{visual.get('title')}: {visual.get('aesthetic') or visual.get('description')}"
{preview_block}
Beats existentes:
{json.dumps(beats_brief, ensure_ascii=False, indent=2)}

REGRAS OBRIGATÓRIAS POR BEAT:
- **Entendimento didático da notícia, ZERO metáforas e ZERO exageros**: estilos surrealistas e distópicos são bem-vindos na estética e iluminação, MAS as cenas devem mostrar os objetos reais e as ações físicas reais da narrativa (nunca representações simbólicas ou abstrações).
- **Simplificações são permitidas** desde que mantenham vínculo direto com a realidade.
- Identifique a **única ação mais importante** do beat, descreva-a respondendo **Quem, O quê, Como, Quando, Onde** e use **linguagem específica, porém comum e cotidiana** (sem jargão técnico nem texto/números na imagem).
- Para cada beat, retorne:
  - "id": mesmo id ("beat-01" .. "beat-05")
  - "visual_explanation_pt": explicação clara e didática em PT-BR (1-2 frases) do que será mostrado no fotograma (objetos e ações reais da notícia, sem metáforas)
  - "animation_summary": breve descrição em PT-BR (1 frase curta) da animação proposta para esse fotograma (duração `anim_target_sec`s)
  - "scene_description": descrição puramente visual em inglês da cena inicial (9:16, sem texto/números).
  - "minimax_prompt": prompt MiniMax-H3-Tiny em inglês (duração `anim_target_sec`s) no formato:
    "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\\n\\nintegrated_multimodal_description: [Shot 1] <descrição simples e didática da ação em 9:16 partindo de <Picture 1>, sem texto ou números>\\noverall_soundscape: N/A\\nnon_diegetic_music: N/A"

Retorne ÚNICAMENTE um JSON array com os {len(beats)} objetos."""

        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(
            None,
            lambda: self.gemini_client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json")
            )
        )
        updates = {u["id"]: u for u in json.loads(res.text) if u.get("id")}
        for b in beats:
            upd = updates.get(b.get("id"))
            if upd:
                b["visual_explanation_pt"] = upd.get("visual_explanation_pt", b.get("visual_explanation_pt", ""))
                b["animation_summary"] = upd.get("animation_summary", b.get("animation_summary", ""))
                b["scene_description"] = upd.get("scene_description", b.get("scene_description", ""))
                b["minimax_prompt"] = upd.get("minimax_prompt", b.get("minimax_prompt", ""))

        beats = await self.prompt_reviewer.review_beats_visuals(topic["title"], visual, beats)
        beat_data["beats"] = beats
        if visual.get("aesthetic") or visual.get("description"):
            beat_data["visual_direction"] = {
                "title": visual.get("title", ""),
                "aesthetic": visual.get("aesthetic") or visual.get("description", ""),
            }

        with open(beats_path, "w", encoding="utf-8") as f:
            json.dump(beat_data, f, indent=2, ensure_ascii=False)
        if not beat_data.get("scheduled_release_date"):
            from .release_scheduler import assign_release_slot
            assign_release_slot(project_dir, projects_dir=PROJECTS_DIR)

        header_text = (
            f"🎨 <b>Visuais Atualizados (Roteiro Mantido)</b>\n\n"
            f"📌 <b>Tema:</b> {topic['title']}\n"
            f"🎯 <b>Enfoque:</b> {angle.get('title')}\n"
            f"🎨 <b>Novo Visual:</b> {visual.get('title')}\n\n"
            f"<b>Roteiro Mantido ({len(beats)} Beats):</b>\n\n"
        )
        beat_blocks = [
            f"{idx_b}️⃣ <b>{b['title']}</b> ({b.get('duration_est_sec', 0)}s)\n<i>\"{b['narration']}\"</i>"
            for idx_b, b in enumerate(beats, 1)
        ]
        footer_q = (
            "\n\nPodemos iniciar a geração dos fotogramas no ComfyUI local para sua revisão individual?"
            if visual
            else "\n\nRoteiro fixado! Agora gerando 3 propostas de direção visual seguindo o esquema dos 5 beats..."
        )
        telegram_messages = _build_beat_telegram_messages(header_text, beat_blocks, footer_q)
        markup = (
            {
                "inline_keyboard": [
                    [
                        {"text": "✅ Gerar Fotogramas no ComfyUI", "callback_data": make_callback_data("approve_script", slug)},
                        {"text": "✏️ Ajustar Roteiro", "callback_data": make_callback_data("modify_script", slug)}
                    ]
                ]
            }
            if visual
            else {
                "inline_keyboard": [
                    [
                        {"text": "✏️ Ajustar Roteiro", "callback_data": make_callback_data("modify_script", slug)}
                    ]
                ]
            }
        )
        return {
            "project_dir": project_dir,
            "telegram_summary": telegram_messages[0],
            "telegram_messages": telegram_messages,
            "markup": markup,
            "beats": beats
        }

    async def modify_flux_prompt(self, current_prompt: str, instruction: str) -> str:
        """
        Applies a user modification instruction onto an existing FLUX prompt,
        preserving Sundiall paper-collage style and strict textless/numberless rules.
        """
        prompt = f"""You are a senior FLUX prompt engineer for Sundiall Editorial.
Current FLUX prompt:
"{current_prompt}"

User modification request:
"{instruction}"

Task:
Rewrite the FLUX prompt applying ONLY the user's requested modification while keeping the scene didactic, simple, and focused on ONE main action.
CRITICAL RULES:
- Describe the single most important action using the applicable questions (Who, What, How, When, Where) in specific, common everyday language (no abstract metaphors or technical jargon) so the image model interprets it accurately.
- Output ONLY the final modified prompt in English prose (no markdown, no quotes, no commentary).
- Keep it 100% textless, numberless, and chart-free (no words, no letters, no digits, no numbers, no data charts)."""

        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(
            None,
            lambda: self.gemini_client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
            )
        )
        rewritten = (res.text or current_prompt).strip().strip('"')
        return await self.prompt_reviewer.review_single_flux_prompt(rewritten)

    async def modify_minimax_prompt(
        self,
        current_prompt: str,
        instruction: str,
        flux_prompt: str = "",
        previous_flux_prompt: str = "",
        beat_context: Optional[Dict[str, Any]] = None,
        keyframe_image_path: Optional[Path] = None,
    ) -> str:
        """
        Applies a user motion modification onto an existing MiniMax-H3-Tiny prompt,
        including the active FLUX keyframe prompt, any prior keyframe prompt diff,
        beat narrative context, and the actual <Picture 1> image when available.
        """
        context_parts = []
        if beat_context:
            if beat_context.get("title"):
                context_parts.append(f"Beat title: {beat_context['title']}")
            if beat_context.get("narration"):
                context_parts.append(f"Beat narration: {beat_context['narration']}")
            if beat_context.get("scene_description"):
                context_parts.append(f"Initial scene_description: {beat_context['scene_description']}")
        if flux_prompt:
            context_parts.append(f"Current active FLUX prompt for <Picture 1>:\n\"{flux_prompt}\"")
        if previous_flux_prompt and previous_flux_prompt.strip() != flux_prompt.strip():
            context_parts.append(f"Previous FLUX prompt (before image edit):\n\"{previous_flux_prompt}\"")

        context_block = "\n\n".join(context_parts)
        if context_block:
            context_block = f"\nActive Keyframe & Beat Context:\n{context_block}\n"

        prompt = f"""You are a senior MiniMax-H3-Tiny video prompt engineer for Sundiall Editorial.
Current MiniMax prompt:
"{current_prompt}"
{context_block}
User motion modification request:
"{instruction}"

Task:
Rewrite the MiniMax prompt applying the user's requested motion/animation change while keeping compositional anchoring to <Picture 1> (the attached reference image and active FLUX prompt above). Focus on ONE clear main action, describing Who, What, How, When, and Where in specific, common everyday language (never use proper nouns, abstract metaphors, or technical jargon that the video VAE cannot recognize).

CRITICAL SYNTAX (MUST FOLLOW EXACTLY):
For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.

integrated_multimodal_description: [Shot 1] <Describe the geometric and physical motion matching the beat's context in 9:16 vertical framing without technical jargon, proper nouns, morphing, text, numbers, digits, or data charts>
overall_soundscape: N/A
non_diegetic_music: N/A

Output ONLY the 3-block prompt, no markdown fences or extra commentary. NEVER refuse or ask for missing context — use the provided FLUX prompt, beat context, and attached <Picture 1> image."""

        contents: Any = prompt
        if keyframe_image_path and Path(keyframe_image_path).exists():
            try:
                img_bytes = Path(keyframe_image_path).read_bytes()
                contents = [
                    types.Part.from_bytes(data=img_bytes, mime_type="image/png"),
                    types.Part.from_text(text=prompt),
                ]
            except Exception as img_err:
                logger.warning(f"Could not attach keyframe image {keyframe_image_path}: {img_err}")

        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(
            None,
            lambda: self.gemini_client.models.generate_content(
                model=GEMINI_MODEL,
                contents=contents,
            )
        )
        candidate = (res.text or "").strip().strip('`')
        if "integrated_multimodal_description:" not in candidate:
            logger.warning("modify_minimax_prompt returned non-3-block output; keeping current_prompt.")
            return current_prompt
        return candidate

    async def patch_beat_text(self, slug: str, beat_id: str, instruction: str) -> Dict[str, Any]:
        """
        Surgically updates ONLY the requested text fields (narration, title, subtitle, tag, pills)
        of a single beat in projects/<slug>/beats.json, leaving all other beats,
        scene_description, minimax_prompt, and project metadata untouched.
        """
        beats_path = PROJECTS_DIR / slug / "beats.json"
        if not beats_path.exists():
            raise FileNotFoundError(f"beats.json not found for {slug}")

        with open(beats_path, "r", encoding="utf-8") as f:
            bdata = json.load(f)

        target_beat = next((b for b in bdata.get("beats", []) if b.get("id") == beat_id), None)
        if not target_beat:
            raise ValueError(f"Beat '{beat_id}' not found in {slug}/beats.json")

        editable_snapshot = {
            "tag": target_beat.get("tag", ""),
            "title": target_beat.get("title", ""),
            "subtitle": target_beat.get("subtitle", ""),
            "pills": target_beat.get("pills", []),
            "narration": target_beat.get("narration", ""),
        }

        prompt = f"""You are a surgical script editor for Sundiall Editorial.
Current text fields for {beat_id}:
{json.dumps(editable_snapshot, ensure_ascii=False, indent=2)}

User edit instruction:
"{instruction}"

CRITICAL RULES:
- Apply ONLY the specific change requested by the user (e.g., fix a word, pronunciation, phrase, title, or pill).
- Keep all other words, numbers, facts, and fields in {beat_id} as close to the original as possible.
- Output ONLY a valid JSON object with the exact same keys: "tag", "title", "subtitle", "pills", "narration"."""

        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(
            None,
            lambda: self.gemini_client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                ),
            ),
        )
        patched = json.loads(res.text)
        old_narration = target_beat.get("narration", "")
        for key in ("tag", "title", "subtitle", "pills", "narration"):
            if key in patched and patched[key] is not None:
                target_beat[key] = patched[key]

        with open(beats_path, "w", encoding="utf-8") as f:
            json.dump(bdata, f, indent=2, ensure_ascii=False)

        return {
            "slug": slug,
            "beat_id": beat_id,
            "old_narration": old_narration,
            "new_narration": target_beat.get("narration", ""),
            "updated_beat": target_beat,
        }

    async def localize_beats_json(
        self,
        base_slug: str,
        target_locale: str,
        custom_instructions: Optional[str] = None,
    ) -> str:
        """
        Translates/adapts base_slug's beats.json into target_locale ('en_us' or 'es_mx')
        inside projects/<base_slug>/locales/<target_locale>/, sharing base keyframes & MiniMax clips.
        Returns the localized relative slug (e.g. '<base_slug>/locales/en_us').
        """
        base_dir = PROJECTS_DIR / base_slug
        base_beats_file = base_dir / "beats.json"
        if not base_beats_file.exists():
            raise FileNotFoundError(f"beats.json not found for {base_slug}")

        with open(base_beats_file, "r", encoding="utf-8") as f:
            base_data = json.load(f)

        locale_cfg = {
            "en_us": {"lang": "en-US", "voice": "en-US-BrianNeural", "label": "US English", "footer_prefix": "SOURCES:"},
            "es_mx": {"lang": "es-MX", "voice": "es-MX-JorgeNeural", "label": "Mexican Spanish", "footer_prefix": "FUENTES:"},
        }[target_locale]

        translatable = {
            "title": base_data.get("title", ""),
            "sources": base_data.get("sources", []),
            "footer": base_data.get("footer", ""),
            "beats": [
                {
                    "id": b.get("id"),
                    "tag": b.get("tag", ""),
                    "title": b.get("title", ""),
                    "subtitle": b.get("subtitle", ""),
                    "pills": b.get("pills", []),
                    "narration": b.get("narration", ""),
                }
                for b in base_data.get("beats", [])
            ],
        }

        prompt = f"""You are a senior scientific documentary localizer and transcreator.
Adapt (do NOT translate 100% literally) the following JSON payload into natural, idiomatic, punchy {locale_cfg['label']} ({locale_cfg['lang']}).

CRITICAL CONTEXTUALIZATION RULES:
1. **No Literal Word-for-Word Translation**: Rewrite phrasing so it sounds native and journalistic in {locale_cfg['label']}, matching the rhythm and clarity of top-tier science explainers.
2. **Geographic & Regional Context**: Never assume the target audience ({locale_cfg['label']}) shares Brazilian domestic context. Regions, cities, or landmarks that are self-explanatory in PT-BR MUST be explicitly anchored to Brazil on first mention and in titles/headers where ambiguity could arise:
   - Example: "Nordeste" -> "Northeast Brazil" (en-US) / "Noreste de Brasil" or "Nordeste de Brasil" (es-MX), NEVER just "the Northeast" or "el Nordeste" alone.
   - Example: "Fortaleza" -> "Fortaleza, Brazil" / "Fortaleza, en Brasil" on first mention if country context isn't already established in that beat.
3. **Global vs. Brazil-Specific Framing (Audience Contextualization)**:
   - Distinguish whether the story itself is *about Brazil* (e.g., Northeast Brazil data centers, a Brazilian vaccine) vs. a *global* science/tech topic (e.g., SpaceX orbital data centers, AI energy/water use, display tech) where the PT-BR script only added `"no Brasil e no mundo"` as a local hook for Brazilian viewers.
   - For **global topics**, REMOVE incidental `"no Brasil e no mundo"` / `"em rios do Brasil"` hooks and frame globally for {locale_cfg['label']} (e.g., `"around the world"`, `"on Earth"`, `"across the globe"` in `en-US`; `"en todo el mundo"` / `"en la Tierra"` in `es-MX`). Never say `"in Brazil and around the world"` on a global topic unless the story is specifically about Brazil.
4. **Institutional & Cultural Context**: Briefly clarify Brazilian agencies, laws, or local references in narration if an international viewer wouldn't know them (while keeping footer institution acronyms concise).
5. **Place-Anchored Events vs. Country-Specific Statistics (Smart Data Adaptation)**:
   - If an event is happening in a **specific place** (e.g., Iran threatening data centers, a volcano in Iceland, a facility in Fortaleza), KEEP that geographic anchor intact (do not move the event to another country).
   - However, if the base PT-BR script cites **country-specific statistics, percentages, or local infrastructure entry points** as a domestic example for Brazilian viewers (e.g., *"No Brasil, cerca de 60% do tráfego em nuvem passa pelo eixo de São Paulo"* or Brazilian submarine cable landing points, or Pix), **adapt those statistics, entry points, and examples to the target country/audience** (`en-US` → United States data/entry points such as Northern Virginia / Ashburn and US submarine cable landings; `es-MX` → Mexico/LATAM data/entry points such as Querétaro, Cancún, or Mexican cable landings), updating both `narration`, `title`/`subtitle`, and `pills` consistently so on-screen cards 100% match the narration!
6. **Formatting**: Keep global/scientific numbers, beat IDs, and emojis intact (only adapt country-specific domestic figures per Rule 5). Prefix footer with "{locale_cfg['footer_prefix']}".
{f"7. **USER LOCALIZATION INSTRUCTIONS**: {custom_instructions.strip()}" if custom_instructions and custom_instructions.strip() else ""}

Return ONLY valid JSON with the exact same keys:
{json.dumps(translatable, indent=2, ensure_ascii=False)}"""

        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(
            None,
            lambda: self.gemini_client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json"),
            )
        )
        translated = json.loads(res.text)

        loc_rel_slug = f"{base_slug}/locales/{target_locale}"
        loc_dir = PROJECTS_DIR / loc_rel_slug
        for sub in ["audio", "clips", "renders"]:
            (loc_dir / sub).mkdir(parents=True, exist_ok=True)

        # Merge translated text onto base structure (preserving scene_description, minimax_prompt, bg_color, etc.)
        new_data = json.loads(json.dumps(base_data))
        new_data["project"] = loc_rel_slug
        new_data["language"] = locale_cfg["lang"]
        new_data["title"] = translated.get("title", base_data.get("title"))
        new_data["sources"] = translated.get("sources", base_data.get("sources", []))
        new_data["footer"] = translated.get("footer", base_data.get("footer", ""))
        new_data["voice"] = {
            "provider": "edge-tts",
            "voice_id": locale_cfg["voice"],
            "rate": "+0%",
            "pitch": "+0Hz",
        }

        t_beats_map = {b["id"]: b for b in translated.get("beats", []) if b.get("id")}
        for b in new_data.get("beats", []):
            tb = t_beats_map.get(b.get("id"))
            if tb:
                b["tag"] = tb.get("tag", b.get("tag", ""))
                b["title"] = tb.get("title", b.get("title", ""))
                b["subtitle"] = tb.get("subtitle", b.get("subtitle", ""))
                b["pills"] = tb.get("pills", b.get("pills", []))
                b["narration"] = tb.get("narration", b.get("narration", ""))

        with open(loc_dir / "beats.json", "w", encoding="utf-8") as f:
            json.dump(new_data, f, indent=2, ensure_ascii=False)

        return loc_rel_slug
