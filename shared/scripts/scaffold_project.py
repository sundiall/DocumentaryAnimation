#!/usr/bin/env python3
"""
Scaffold a new Vox-style documentary short project.
Usage:
    python shared/scripts/scaffold_project.py <slug> "<Title>"
"""

import sys
import json
from pathlib import Path

DEFAULT_BEAT_TEMPLATE = {
    "project": "{slug}",
    "title": "{title}",
    "aspect_ratio": "16:9",
    "theme": "american-retro",
    "narrative_arc": "how_it_works",
    "target_duration_sec": 60,
    "voice": {
        "provider": "edge-tts",
        "voice_id": "es-ES-AlvaroNeural",
        "rate": "+0%",
        "pitch": "+0Hz"
    },
    "style_block": (
        "Mixed-media hand-cut PAPER COLLAGE, editorial zine style. Torn and scissor-cut paper edges, "
        "scotch tape corners, halftone print dots, newspaper clippings, paper-stencil shapes, "
        "real paper drop shadows. Figures are PRINTED-texture cut-outs of real historical imagery, "
        "NOT CGI, NOT 3D render, keep authentic print grain and paper fiber imperfections. High-contrast."
    ),
    "beats": [
        {
            "id": "beat-01",
            "hook": True,
            "duration_est_sec": 4.0,
            "title": "THE HOOK",
            "subtitle": "Por qué todo lo que sabías sobre esto está mal",
            "bg_color": "#D32F2F",
            "narration": "En los próximos 60 segundos, entenderás cómo este pequeño detalle cambió el mundo para siempre.",
            "scene_description": (
                "Layered paper cut-outs: A massive question mark cutout, a vintage newspaper headline, "
                "a magnifying glass hovering over an old photograph, torn yellow paper scrap with drop shadow."
            ),
            "camera_move": "zoom_in_slow",
            "motion_type": "living_poster"
        },
        {
            "id": "beat-02",
            "hook": False,
            "duration_est_sec": 6.0,
            "title": "EL ORIGEN",
            "subtitle": "Año 1972",
            "bg_color": "#1976D2",
            "narration": "Todo comenzó a principios de los años setenta, cuando un grupo de ingenieros tomó una decisión inesperada.",
            "scene_description": (
                "Layered paper cut-outs: Black-and-white photo cutout of 1970s engineers at a drafting table, "
                "blueprints with scotch tape on corners, vintage coffee cup sticker, hand-drawn arrow pointing right."
            ),
            "camera_move": "pan_right",
            "motion_type": "map_or_diagram"
        }
    ]
}

def scaffold(slug: str, title: str):
    root = Path(__file__).resolve().parent.parent.parent
    project_dir = root / "projects" / slug
    
    if project_dir.exists():
        print(f"Project '{slug}' already exists at {project_dir}")
        return project_dir
        
    for sub in ["assets", "keyframes", "audio", "clips", "renders"]:
        (project_dir / sub).mkdir(parents=True, exist_ok=True)
        
    template = json.loads(json.dumps(DEFAULT_BEAT_TEMPLATE).replace("{slug}", slug).replace("{title}", title))
    beats_file = project_dir / "beats.json"
    with open(beats_file, "w", encoding="utf-8") as f:
        json.dump(template, f, indent=2, ensure_ascii=False)
        
    script_file = project_dir / "script.md"
    script_file.write_text(f"""# {title}

**Slug:** `{slug}`  
**Aspect Ratio:** 16:9 (Horizontal Documentary)  
**Est. Duration:** 60s  

---

## Investigación & Fuentes
- Fuente 1: 
- Fuente 2: 

---

## Guión & Desglose
### Beat 1: Hook (0s - 4s)
- **Voz en off:** En los próximos 60 segundos, entenderás cómo este pequeño detalle cambió el mundo para siempre.
- **Visual:** Collage con titular impactante, recorte de periódico y textura de papel rasgado sobre fondo rojo.

### Beat 2: Contexto (4s - 10s)
- **Voz en off:** Todo comenzó a principios de los años setenta...
- **Visual:** Fotos históricas en B&N recortadas con cinta adhesiva y plano técnico.
""", encoding="utf-8")

    _ensure_gitignored(root, slug)
    print(f"Project scaffolded successfully at:\n  {project_dir}")
    return project_dir


def _ensure_gitignored(root: Path, slug: str) -> None:
    """Append `projects/<slug>/` to .gitignore if not already present."""
    gitignore = root / ".gitignore"
    entry = f"projects/{slug}/"
    existing = gitignore.read_text(encoding="utf-8") if gitignore.exists() else ""
    if entry in existing.splitlines():
        return
    prefix = "" if not existing or existing.endswith("\n") else "\n"
    with open(gitignore, "a", encoding="utf-8") as f:
        f.write(f"{prefix}{entry}\n")

if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: python scaffold_project.py <slug> \"<Title>\"")
        sys.exit(1)
    scaffold(sys.argv[1], sys.argv[2])
