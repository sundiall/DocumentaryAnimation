#!/usr/bin/env python3
"""
Generate 5-part Vox paper collage prompts and motion prompts from beats.json.
Usage:
    python shared/scripts/generate_prompts.py <project_slug_or_path>
"""

import json
import sys
from pathlib import Path

def generate_prompts(project_arg: str):
    path_arg = Path(project_arg)
    if path_arg.exists() and path_arg.is_dir():
        project_dir = path_arg
    else:
        root = Path(__file__).resolve().parent.parent.parent
        project_dir = root / "projects" / project_arg

    beats_file = project_dir / "beats.json"
    if not beats_file.exists():
        print(f"Error: {beats_file} not found.")
        sys.exit(1)

    with open(beats_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    style_block = data.get("style_block", "")
    aspect_ratio = data.get("aspect_ratio", "16:9")
    beats = data.get("beats", [])

    output_lines = [
        f"# Prompts de Generación Visual y Motion: {data.get('title')}",
        f"**Slug:** `{data.get('project')}`  ",
        f"**Aspect Ratio:** `{aspect_ratio}`  ",
        f"**Total Beats:** {len(beats)}  ",
        "",
        "> **Regla Mandatoria**: Todo keyframe debe mantener idéntico el bloque de estilo (estética recorte de papel editorial zine, sin 3D/CGI, con drop shadows reales) para garantizar coherencia visual entre planos.",
        "",
        "---",
        ""
    ]

    for i, b in enumerate(beats):
        bid = b.get("id", f"beat-{i+1:02d}")
        title = b.get("title", "")
        subtitle = b.get("subtitle", "")
        bg_color = b.get("bg_color", "#111111")
        scene = b.get("scene_description", "")
        camera_move = b.get("camera_move", "slow_zoom_in")
        duration = b.get("duration_est_sec", 6.0)

        # 5-Part Image Prompt
        image_prompt = (
            f"{style_block} "
            f"SCENE as layered paper cut-outs: {scene} "
            f"on a bold flat solid {bg_color} paper background. "
            f"A torn-paper banner with a big bold headline \"{title}\" (subtitle \"{subtitle}\") and circular red ink seal. "
            f"aspect ratio {aspect_ratio}, 2k resolution."
        )

        # Motion Prompt
        motion_prompt = (
            f"Subtle stop-motion paper collage animation, 12fps graphic motion stutter. "
            f"Camera {camera_move.replace('_', ' ')} across the layered cut-out scene. "
            f"Torn paper cutouts exhibit physical parallax depth and subtle paper vibration; "
            f"flat {bg_color} background remains stationary. Authentic tactile paper craft. No CGI warping."
        )

        output_lines.extend([
            f"## Beat {i+1:02d}: {title} (`{bid}`)",
            f"- **Duración Audio:** {duration}s",
            f"- **Movimiento de Cámara:** `{camera_move}`",
            f"- **Color de Fondo:** `{bg_color}`",
            f"- **Locución:** *\"{b.get('narration')}\"*",
            "",
            "### 🖼️ Prompt de Imagen (Keyframe Poster 16:9)",
            "```text",
            image_prompt,
            "```",
            "",
            "### 🎬 Prompt de Movimiento (AI Video Model / Parallax)",
            "```text",
            motion_prompt,
            "```",
            "",
            "---",
            ""
        ])

    prompts_md = project_dir / "prompts.md"
    prompts_md.write_text("\n".join(output_lines), encoding="utf-8")
    print(f"Generated prompts saved to: {prompts_md}")

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python generate_prompts.py <project_slug_or_path>")
        sys.exit(1)
    generate_prompts(sys.argv[1])
