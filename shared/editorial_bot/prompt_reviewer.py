import asyncio
import json
import logging
import os
from typing import Any, Dict, List, Optional
from google import genai
from google.genai import types

from .config import GEMINI_MODEL

logger = logging.getLogger("prompt_reviewer")


class PromptDidacticReviewer:
    """
    Agente Revisor de Fidelidade Didática:
    Revisa todos os prompts de imagem (FLUX), prompts de animação (MiniMax) e explicações visuais
    antes de serem enviados ao chat ou aos geradores, garantindo:
    - Entendimento didático da notícia, sem metáforas nem exageros;
    - Simplificações permitidas apenas quando mantêm vínculo direto com a realidade;
    - Estilo surrealista e distópico fomentado e permitido, desde que descreva as ações e objetos
      reais da narrativa (nunca representações simbólicas ou abstrações).
    """

    def __init__(self, gemini_client: Optional[genai.Client] = None):
        if gemini_client is not None:
            self.gemini_client = gemini_client
        else:
            api_key = os.getenv("GEMINI_API_KEY")
            if not api_key:
                raise ValueError("GEMINI_API_KEY não configurada no ambiente.")
            self.gemini_client = genai.Client(api_key=api_key)

    async def review_beats_visuals(
        self,
        topic_title: str,
        visual_direction: Optional[Dict[str, Any]],
        beats: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """
        Reviews and refines a list of beat visual dicts:
        Each item has: id, narration, scene_description, minimax_prompt,
        and optionally visual_explanation_pt, animation_summary.
        Returns the reviewed/corrected beats list in the same order.
        """
        if not beats:
            return beats

        vis_label = (
            f"{visual_direction.get('title', '')}: "
            f"{visual_direction.get('aesthetic') or visual_direction.get('description', '')}"
            if visual_direction
            else "Direção visual editorial"
        )

        review_input = [
            {
                "id": b.get("id"),
                "narration": b.get("narration", ""),
                "visual_explanation_pt": b.get("visual_explanation_pt", ""),
                "animation_summary": b.get("animation_summary", ""),
                "scene_description": b.get("scene_description", ""),
                "minimax_prompt": b.get("minimax_prompt", ""),
            }
            for b in beats
        ]

        prompt = f"""Você é o Agente Revisor de Fidelidade Didática do estúdio Sundiall.
Sua única função é revisar TODOS os prompts e descrições visuais ANTES de serem enviados ao chat ou aos modelos de imagem/vídeo.

Notícia / Tema: "{topic_title}"
Direção Visual / Estética Escolhida: "{vis_label}"

CRITÉRIOS RÍGIDOS DE REVISÃO (APLICAR A CADA BEAT):
1. **Entendimento Didático da Notícia**: Cada imagem e animação deve ajudar o espectador a entender literalmente o fato e o mecanismo narrado naquele beat.
2. **ZERO Metáforas e ZERO Exageros**: Elimine qualquer metáfora visual ou clichê simbólico (ex: nada de "cérebro brilhante representando IA", "tabuleiro de xadrez representando geopolítica", "cofrinho explodindo representando inflação", "hacker encapuzado em vazio neon", "raios de energia abstratos").
3. **Simplificações Permitidas com Vínculo Real**: Simplificar cenários (ex: mostrar um servidor físico, um contrato impresso, um médico com exame real, um galpão com cabos, uma pessoa usando o aplicativo) é incentivado, DESDE QUE mantenha vínculo direto com a realidade da notícia.
4. **Surrealismo e Distopia São Bem-Vindos, Sem Abstração**: O estilo surrealista e distópico é fomentado e permitido na estética/atmosfera/iluminação/escala, MAS as imagens e animações DEVEM descrever as ações e os objetos reais da narrativa — nunca representações simbólicas ou abstrações deles.
5. **100% Sem Texto, Números ou Gráficos**: `scene_description` e `minimax_prompt` em inglês NÃO podem conter palavras, letras, dígitos, porcentagens ou gráficos com números.
6. **Formato MiniMax Preservado**: Mantenha o cabeçalho obrigatório `For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\\n\\nintegrated_multimodal_description: [Shot 1] ...\\noverall_soundscape: N/A\\nnon_diegetic_music: N/A`.

Beats para revisar:
{json.dumps(review_input, ensure_ascii=False, indent=2)}

Retorne ESTRITAMENTE um JSON array com os {len(review_input)} objetos revisados (mantendo o mesmo "id"), com os campos:
- "id"
- "visual_explanation_pt": explicação clara e didática em PT-BR do que aparece na cena (objetos e ação reais, sem metáforas)
- "animation_summary": breve descrição em PT-BR (1 frase curta) da animação proposta a partir do fotograma
- "scene_description": prompt visual revisado em inglês (9:16, literal, didático, sem texto/números)
- "minimax_prompt": prompt MiniMax revisado em inglês no formato obrigatório

Retorne ÚNICAMENTE o JSON."""

        try:
            loop = asyncio.get_running_loop()
            res = await loop.run_in_executor(
                None,
                lambda: self.gemini_client.models.generate_content(
                    model=GEMINI_MODEL,
                    contents=prompt,
                    config=types.GenerateContentConfig(response_mime_type="application/json"),
                ),
            )
            reviewed_list = json.loads(res.text)
            if not isinstance(reviewed_list, list):
                return beats
            by_id = {item["id"]: item for item in reviewed_list if isinstance(item, dict) and item.get("id")}
            for b in beats:
                rev = by_id.get(b.get("id"))
                if not rev:
                    continue
                if rev.get("visual_explanation_pt"):
                    b["visual_explanation_pt"] = rev["visual_explanation_pt"]
                if rev.get("animation_summary"):
                    b["animation_summary"] = rev["animation_summary"]
                if rev.get("scene_description"):
                    b["scene_description"] = rev["scene_description"]
                if rev.get("minimax_prompt"):
                    b["minimax_prompt"] = rev["minimax_prompt"]
            logger.info(f"PromptDidacticReviewer reviewed {len(by_id)}/{len(beats)} beats for '{topic_title}'.")
        except Exception as e:
            logger.warning(f"PromptDidacticReviewer fallback (keeping original prompts): {e}")

        return beats

    async def review_single_flux_prompt(
        self,
        prompt_text: str,
        narration: str = "",
        topic_title: str = "",
    ) -> str:
        """
        Reviews a single FLUX image prompt (e.g. after user modification) to ensure
        it remains didactic, literal to actions/objects (surreal/dystopian style allowed,
        no abstract metaphors/exaggerations), and textless/numberless.
        """
        if not prompt_text or not prompt_text.strip():
            return prompt_text

        prompt = f"""You are the Didactic Fidelity Prompt Reviewer for Sundiall Editorial.
Review the following FLUX image prompt before sending it to the image generator.

Topic: "{topic_title}"
Beat Narration: "{narration}"
Candidate FLUX Prompt:
"{prompt_text}"

RULES:
1. Keep the user's intended visual style (surrealist and dystopian styles are encouraged and allowed).
2. Remove any abstract metaphors, symbolic clichés, or exaggerations (e.g. glowing brains, chessboards for politics, floating coins, abstract energy swirls). Replace them with the actual real-world objects and physical actions from the narrative.
3. Simplifications are allowed as long as they keep a clear link to reality and aid didactic understanding of the news.
4. Keep it 100% textless, numberless, and chart-free in English prose.
5. Output ONLY the final reviewed prompt in English (no quotes, no markdown, no explanation)."""

        try:
            loop = asyncio.get_running_loop()
            res = await loop.run_in_executor(
                None,
                lambda: self.gemini_client.models.generate_content(
                    model=GEMINI_MODEL,
                    contents=prompt,
                ),
            )
            cleaned = (res.text or "").strip().strip('"').strip("'")
            return cleaned or prompt_text
        except Exception as e:
            logger.warning(f"PromptDidacticReviewer single prompt fallback: {e}")
            return prompt_text
