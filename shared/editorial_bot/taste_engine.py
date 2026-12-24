#!/usr/bin/env python3
"""
Sundiall Taste Engine & Preference Learning System.
Learns editorial taste, visual likes/dislikes, topic affinity, and feedback tags.
Allows the agent to evolve toward autonomous decision-making (auto-pilot).
"""

import datetime
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("taste_engine")

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
TASTE_PROFILE_PATH = ROOT_DIR / "shared" / "preferences" / "user_taste_profile.json"

FLUX_STYLE_CONTRACT = (
    "prompt compacto para FLUX.1 [schnell] Q4_0 en inglés (ESTRICTAMENTE <= 60 palabras en total): "
    "1) Inicia con: 'Full-bleed edge-to-edge flat 2D Bauhaus constructivist paper-cut illustration, Precisionist geometry,' "
    "2) Describe 1 sujeto y 1 acción 5W clara con MÁXIMO 1 o 2 objetos centrales en lenguaje cotidiano; "
    "3) Cierra con paleta en nombres de color simples (warm cream, deep teal, charcoal black, vermilion red) y "
    "'crisp scissor-cut matte paper layers, solid background extending to all four edges, clean graphic surfaces'. "
    "PROHIBIDO: 'poster', 'framing', 'frame', 'border', más de 65 palabras, #HEX, '9:16', 'gouache', 'photorealistic', pesos (word:1.3)."
)


def build_sundiall_flux_prompt(scene: str, bg_color_name: str = "warm cream") -> str:
    """Single source of truth for Sundiall FLUX.1 [schnell] prompts (used by initial gen & QA)."""
    clean_scene = (scene or "").strip()
    low = clean_scene.lower()
    if low.startswith("full-bleed edge-to-edge flat 2d bauhaus") and len(clean_scene.split()) <= 75:
        return clean_scene
    return (
        f"Full-bleed edge-to-edge flat 2D Bauhaus constructivist paper-cut illustration, "
        f"Precisionist geometry, depicting {clean_scene}. "
        f"Crisp scissor-cut matte paper layers, solid {bg_color_name} background extending to all four edges, "
        f"subtle physical paper drop shadows, clean graphic surfaces."
    )


class TasteEngine:
    def __init__(self, profile_path: Optional[Path] = None):
        self.profile_path = profile_path or TASTE_PROFILE_PATH
        self.profile: Dict[str, Any] = self._load_profile()

    def _load_profile(self) -> Dict[str, Any]:
        if self.profile_path.exists():
            try:
                with open(self.profile_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                logger.error(f"Error reading taste profile: {e}")
        return {
            "channel": "Sundiall Editorial",
            "topic_affinities": {"high_interest": [], "low_interest": []},
            "visual_preferences": {"style_likes": [], "negative_constraints": []},
            "feedback_ledger": [],
            "autonomous_mode": {"enabled": False}
        }

    @property
    def is_passive_observation(self) -> bool:
        """Phase 1 mode: registers preferences without restricting content generation."""
        return not self.profile.get("restrict_content", False)

    def save_profile(self):
        self.profile_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.profile_path, "w", encoding="utf-8") as f:
            json.dump(self.profile, f, indent=2, ensure_ascii=False)

    def record_feedback(
        self,
        slug: str,
        feedback_type: str,
        sentiment: str,
        raw_feedback: str,
        rule_codified: str,
        tags: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        """
        Records an explicit feedback entry into the ledger and updates negative constraints or likes.
        """
        entry = {
            "timestamp": datetime.datetime.now().isoformat(),
            "slug": slug,
            "type": feedback_type,
            "sentiment": sentiment,
            "raw_feedback": raw_feedback,
            "rule_codified": rule_codified,
            "tags": tags or []
        }
        self.profile.setdefault("feedback_ledger", []).append(entry)

        # If negative visual constraint, add to list if not present
        if sentiment == "negative" and feedback_type in ["visual", "composition", "style"]:
            neg_list = self.profile.setdefault("visual_preferences", {}).setdefault("negative_constraints", [])
            formatted_rule = f"SEM {rule_codified}" if not rule_codified.upper().startswith("SEM") else rule_codified
            if formatted_rule not in neg_list:
                neg_list.append(formatted_rule)

        self.save_profile()
        logger.info(f"Recorded {sentiment} feedback for {slug}: '{rule_codified}'")
        return entry

    def get_negative_prompt_additions(self) -> str:
        """
        Returns a compiled negative prompt string to prevent disliked patterns in image generation.
        """
        constraints = self.profile.get("visual_preferences", {}).get("negative_constraints", [])
        clean_constraints = []
        for c in constraints:
            c_clean = c.replace("SEM ", "").replace("sem ", "").strip()
            clean_constraints.append(c_clean)
        return ", ".join(clean_constraints)

    def get_editorial_system_guidelines(self) -> str:
        """
        Returns the core editorial guidelines string to inject into researcher & curator prompts.
        """
        likes = self.profile.get("visual_preferences", {}).get("style_likes", [])
        dislikes = self.profile.get("visual_preferences", {}).get("negative_constraints", [])
        likes_str = "\n".join([f"- {l}" for l in likes])
        dislikes_str = "\n".join([f"- {d}" for d in dislikes])

        return (
            f"DIRETRIZES EDITORIAIS E DE ESTILO DO CANAL SUNDIALL EDITORIAL:\n"
            f"ESTILO OBRIGATÓRIO:\n{likes_str}\n\n"
            f"REGRAS NEGATIVAS / COISAS PROIBIDAS (APRENDIDAS POR FEEDBACK):\n{dislikes_str}\n"
        )

    def get_prompt_memory_block(self, refresh: bool = True) -> str:
        """Shared live memory block (style likes + negative constraints + FLUX contract) for all agents."""
        if refresh:
            self.profile = self._load_profile()
        neg = self.profile.get("visual_preferences", {}).get("negative_constraints", [])[-8:]
        likes = self.profile.get("visual_preferences", {}).get("style_likes", [])[-5:]
        neg_txt = "\n".join(f"- EVITAR (aprendido): {c}" for c in neg) or "- Ninguno aún"
        likes_txt = "\n".join(f"- MANTENER (aprendido): {s}" for s in likes) or "- Constructivism, Precisionism, figurative didactic Bauhaus"
        return (
            "MEMORIA COMPARTIDA DEL ESTUDIO (TasteEngine):\n"
            f"{neg_txt}\n{likes_txt}\n"
            f"CONTRATO FLUX.1 [schnell]: {FLUX_STYLE_CONTRACT}"
        )

    def score_topic_affinity(self, topic_title: str, summary: str) -> float:
        """
        Scores a candidate topic based on affinity keywords. Higher = better fit.
        """
        text = f"{topic_title} {summary}".lower()
        score = 0.5  # Neutral baseline

        high_list = self.profile.get("topic_affinities", {}).get("high_interest", [])
        for cat in high_list:
            w = cat.get("weight", 1.0)
            for kw in cat.get("keywords", []):
                if kw.lower() in text:
                    score += 0.15 * w

        low_list = self.profile.get("topic_affinities", {}).get("low_interest", [])
        for cat in low_list:
            w = abs(cat.get("weight", 0.8))
            for kw in ["fofoca", "influencer", "ações caem", "meme", "polêmica vazia"]:
                if kw in text:
                    score -= 0.25 * w

        return max(0.0, min(1.0, score))

    def record_published_video_learning(
        self,
        slug: str,
        beats_data: Dict[str, Any],
        platform: str = "instagram",
    ) -> Dict[str, Any]:
        """
        Post-publish learning cycle: records validated topic, visual direction, and
        consolidates lessons from this project's QA feedback into user_taste_profile.json.
        """
        base_slug = slug.split("/locales/")[0]
        title = (beats_data.get("title") or base_slug).strip()
        theme = (beats_data.get("theme") or "").strip()
        vis_dir = beats_data.get("visual_direction") or {}
        vis_title = (vis_dir.get("title") or "").strip()
        vis_aesthetic = (vis_dir.get("aesthetic") or "").strip()
        style_block = (beats_data.get("style_block") or "").strip()

        # 1. Record published video record
        published = self.profile.setdefault("published_history", [])
        if not any(p.get("slug") == slug and p.get("platform") == platform for p in published):
            published.append({
                "timestamp": datetime.datetime.now().isoformat(),
                "slug": slug,
                "base_slug": base_slug,
                "platform": platform,
                "title": title,
                "theme": theme,
                "visual_direction": vis_title or style_block[:100],
            })

        # 2. Reinforce visual style likes if a visual direction shipped to publish
        likes = self.profile.setdefault("visual_preferences", {}).setdefault("style_likes", [])
        if vis_title and vis_title not in likes:
            likes.append(vis_title)
        if vis_aesthetic:
            short_aes = f"{vis_title}: {vis_aesthetic[:120]}" if vis_title else vis_aesthetic[:140]
            if short_aes not in likes:
                likes.append(short_aes)

        # 3. Summarize project-specific QA lessons from feedback_ledger
        proj_entries = [
            e for e in self.profile.get("feedback_ledger", [])
            if base_slug in (e.get("slug") or "")
        ]
        neg_count = sum(1 for e in proj_entries if e.get("sentiment") == "negative")
        pos_count = sum(1 for e in proj_entries if e.get("sentiment") == "positive")

        # Deduplicate negative_constraints keeping most recent 40
        neg_list = self.profile.setdefault("visual_preferences", {}).setdefault("negative_constraints", [])
        seen = set()
        dedup_neg = []
        for item in reversed(neg_list):
            key = item.strip().lower()
            if key and key not in seen:
                seen.add(key)
                dedup_neg.append(item)
        self.profile["visual_preferences"]["negative_constraints"] = list(reversed(dedup_neg[-40:]))

        self.record_feedback(
            slug=slug,
            feedback_type="editorial",
            sentiment="positive",
            raw_feedback=f"Publicado em {platform}: '{title}' | Visual: '{vis_title}'",
            rule_codified=f"Tema+Estilo validados em produção ({platform}): {vis_title or title[:80]}",
            tags=["published", platform, theme or "explainer"],
        )
        self.save_profile()
        return {
            "title": title,
            "visual_direction": vis_title or "Padrão Sundiall",
            "positive_signals": pos_count,
            "negative_lessons": neg_count,
            "total_constraints": len(self.profile["visual_preferences"]["negative_constraints"]),
        }


if __name__ == "__main__":
    engine = TasteEngine()
    print("Negative constraints:", engine.get_negative_prompt_additions()[:150])
    score = engine.score_topic_affinity("Spacex data centers no espaço e termodinâmica", "Calor sem convecção")
    print(f"Sample topic affinity score: {score:.2f}")
