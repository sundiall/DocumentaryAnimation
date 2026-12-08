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

    async def generate_visual_options(self, topic: Dict[str, Any], angle: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Fase 3: Sugere 3 opções de visual e direção de arte para o vídeo explicativo.
        Usa o antialgorithm seed para evitar escolhas genéricas/médias.
        """
        visual_seed = roll_antialgorithm_visual_seed()
        seed_block = f"\nSemente Antialgorithm (use como ponto de partida fora do óbvio, adaptada ao tema):\n{visual_seed}\n" if visual_seed else ""

        prompt = f"""Você é o Diretor de Arte de Animação de um estúdio de vídeos explicativos científicos.
Tema: "{topic['title']}"
Enfoque Editorial Selecionado: "{angle.get('title')}: {angle.get('focus')}"
{seed_block}
Regras Antialgorithm:
- Identifique mentalmente o visual mais óbvio/clichê para este tema (ex: fundo bege genérico, cérebro brilhante, globo azul) e EVITE-O.
- PROIBIDO ARTE PURAMENTE ABSTRATA: Todas as opções DEVEM ser **didáticas, figurativas e narrativas**, mostrando objetos reais reconhecíveis, mecanismos físicos e ações claras que ilustrem o funcionamento do tema (nunca apenas formas geométricas abstratas ou símbolos vagos).
- ZERO CONTAMINAÇÃO REGIONAL: NUNCA injete elementos arquitetônicos ou geográficos regionais (ex: Nordeste brasileiro, cobogós, sertão, etc.) se o tema da notícia não ocorrer especificamente nessa região.
- Escolha uma paleta ligada ao objeto real do tema (ex: azul ciano de laboratório, grafite industrial, amarelo cádmio, carmesim).
- LEMBRETE: Números, gráficos de dados e textos são animados via código no Remotion — os fotogramas de IA devem ser 100% visuais, sem texto nem números.

Sua tarefa:
Proponha 3 opções visuais distintas e concretas para ilustrar esse tema em formato vertical 9:16 seguindo a identidade visual Sundiall (síntese de Construtivismo, Precisionismo e Bauhaus figurativo e didático com elementos reconhecíveis):
1. Opção 1: Direção baseada na semente antialgorithm (enquadramento inesperado, contraste tátil específico do tema dentro da estética Construtivista/Bauhaus figurativo).
2. Opção 2: Diagrama Construtivista em Corte Técnico (eixos diagonais dinâmicos, camadas de maquinário ou microestruturas recortadas com sombras táteis).
3. Opção 3: Composição Bauhaus Figurativa & Didática (objetos e mecanismos reais reconhecíveis construídos com formas primárias limpas, equilíbrio assimétrico funcional e clareza técnica).

Retorne ESTRITAMENTE em PORTUGUÊS (Brasil) um JSON array com 3 objetos:
- "id": "visual_1", "visual_2", "visual_3"
- "title": Nome do estilo visual
- "description": Descrição precisa dos elementos visuais e recortes de papel (sem texto ou números nas imagens)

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
        visual: Dict[str, Any],
        custom_notes: str = ""
    ) -> Dict[str, Any]:
        """
        Fase 4: Gera o roteiro de 5 beats em Português com base no tema, enfoque e visual escolhidos.
        Duração Total Estrita: 61 segundos exatos (Regra do minuto exato + 1s).
        """
        prompt = f"""Você é o Roteirista Chefe de um vídeo explicativo em formato vertical (9:16).
Tema: "{topic['title']}"
Enfoque Editorial: "{angle.get('title')}: {angle.get('focus')}"
Direção Visual Escolhida: "{visual.get('title')}: {visual.get('description')}"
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
- "scene_description": Descrição PURAMENTE VISUAL em inglês dos recortes de papel do fotograma inicial. REGRAS CRÍTICAS: (1) DEVE ser **didática e contextualizada**, mostrando objetos/atores reconhecíveis e relações geométricas claras que representem o contexto real deste beat (evite abstração pura sem significado); (2) **TRADUÇÃO GEOMÉTRICA (ZERO JARGÃO / NOMES PRÓPRIOS)**: o VAE dos modelos de imagem/vídeo não reconhece siglas, nomes próprios ou termos técnicos (ex: nunca escreva "NIST", "FIPS", "quantum", "AI neural", "cryptographic") — traduza tudo para formas geométricas, objetos físicos e mecanismos visuais concretos; (3) ZERO referências regionais não relacionadas ao tema (ex: nunca mencionar Nordeste/cobogós se o beat não for sobre o Nordeste); (4) PROIBIDO incluir qualquer texto, palavras, letras, números, dígitos, porcentagens, datas, rótulos ou gráficos de barras/linhas com números — todo número, texto e gráfica animada será renderizado por código no Remotion!
- "minimax_prompt": Prompt de animação em inglês para o MiniMax-H3-Tiny (~5 segundos) que **contextualize e anime geometricamente a ação principal deste beat** partindo de <Picture 1>. Descreva de forma visual e geométrica o que se move na cena (formas, linhas, feixes, cabos, chaves, ondas, travas), **SEM usar nomes próprios nem jargão técnico** que o VAE não reconheça, mantendo a composição de <Picture 1> ancorada, SEM morphing caótico e SEM texto, números ou gráficas. Formato obrigatório: "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\\n\\nintegrated_multimodal_description: [Shot 1] <descrição visual e geométrica da ação do beat em 9:16 partindo de <Picture 1>, sem jargão técnico, texto, números ou gráficas>\\noverall_soundscape: N/A\\nnon_diegetic_music: N/A"
- "camera_move": Movimento de câmera ("zoom_in_slow", "pan_right", "pan_up", "zoom_out_slow", "stationary_breathing")
- "motion_type": Tipo de animação

Também inclua na raiz do JSON:
- "sources": array de 3 a 5 fontes institucionais reais e verificadas relevantes para este tema (ex: ["🏛️ Instituição — dominio.org"])
- "footer": string curta com apenas os nomes das instituições separadas por " • " (ex: "FONTES: INST A • INST B • INST C")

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

        slug = ensure_dated_slug(slug)
        project_dir = PROJECTS_DIR / slug
        for sub in ["assets", "keyframes", "audio", "clips", "renders"]:
            (project_dir / sub).mkdir(parents=True, exist_ok=True)
        ensure_project_gitignored(slug)

        voice_id = "pt-BR-AntonioNeural"

        beat_data = {
            "project": slug,
            "title": topic["title"],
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
            "sources": data.get("sources", []),
            "footer": data.get("footer", ""),
            "beats": beats
        }

        # Write beats.json
        beats_path = project_dir / "beats.json"
        with open(beats_path, "w", encoding="utf-8") as f:
            json.dump(beat_data, f, indent=2, ensure_ascii=False)

        # Write script.md
        script_md = f"""# {topic['title']}

**Slug:** `{slug}`  
**Formato:** 9:16 Explainer Reel (1080x1920)  
**Duração Total:** 61s (Regra de minuto exato + 1s de margem)  
**Voz TTS:** `{voice_id}`  
**Enfoque Escolhido:** {angle.get('title')} ({angle.get('focus')})  
**Direção Visual:** {visual.get('title')} ({visual.get('description')})  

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
            f"🎨 <b>Visual:</b> {visual.get('title')}\n"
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
        footer_q = "\n\nPodemos iniciar a geração dos fotogramas no ComfyUI local para sua revisão individual?"

        # Split cleanly into <=3800-char messages so nothing is ever truncated by Telegram's 4096 limit
        telegram_messages: List[str] = []
        current_msg = header_text
        for block in beat_blocks:
            candidate = f"{current_msg}\n\n{block}" if current_msg != header_text else f"{current_msg}{block}"
            if len(candidate) > 3800:
                telegram_messages.append(current_msg)
                current_msg = block
            else:
                current_msg = candidate
        if len(current_msg + footer_q) > 4000:
            telegram_messages.append(current_msg)
            telegram_messages.append(footer_q.strip())
        else:
            telegram_messages.append(current_msg + footer_q)

        summary_text = "\n\n".join(telegram_messages)

        markup = {
            "inline_keyboard": [
                [
                    {"text": "✅ Gerar Fotogramas no ComfyUI", "callback_data": make_callback_data("approve_script", slug)},
                    {"text": "✏️ Ajustar Roteiro", "callback_data": make_callback_data("modify_script", slug)}
                ]
            ]
        }

        return {
            "project_dir": project_dir,
            "telegram_summary": summary_text,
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
Rewrite the FLUX prompt applying ONLY the user's requested modification while keeping the rest of the composition, tactile paper-collage aesthetic, and Sundiall lighting intact.
CRITICAL RULES:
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
        return (res.text or current_prompt).strip().strip('"')

    async def modify_minimax_prompt(self, current_prompt: str, instruction: str) -> str:
        """
        Applies a user motion modification onto an existing MiniMax-H3-Tiny prompt,
        strictly preserving the 3-block syntax and textless/numberless/chart-free rules.
        """
        prompt = f"""You are a senior MiniMax-H3-Tiny video prompt engineer for Sundiall Editorial.
Current MiniMax prompt:
"{current_prompt}"

User motion modification request:
"{instruction}"

Task:
Rewrite the MiniMax prompt applying the user's requested motion/animation change while keeping compositional anchoring to <Picture 1>, describing the motion in plain geometric and physical visual terms (never use proper nouns or technical jargon that the video VAE cannot recognize), and preserving tactile paper-collage integrity.

CRITICAL SYNTAX (MUST FOLLOW EXACTLY):
For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.

integrated_multimodal_description: [Shot 1] <Describe the geometric and physical motion matching the beat's context in 9:16 vertical framing without technical jargon, proper nouns, morphing, text, numbers, digits, or data charts>
overall_soundscape: N/A
non_diegetic_music: N/A

Output ONLY the 3-block prompt, no markdown fences or extra commentary."""

        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(
            None,
            lambda: self.gemini_client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
            )
        )
        return (res.text or current_prompt).strip().strip('`')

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
