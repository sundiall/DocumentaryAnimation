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


if __name__ == "__main__":
    engine = TasteEngine()
    print("Negative constraints:", engine.get_negative_prompt_additions()[:150])
    score = engine.score_topic_affinity("Spacex data centers no espaço e termodinâmica", "Calor sem convecção")
    print(f"Sample topic affinity score: {score:.2f}")
