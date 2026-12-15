---
name: vox-creative-orchestrator
description: Translates natural language creative briefs, video topics, and visual ideas into the exact structured prompt architectures and operational schemas of the workspace animation skills (vox-director, vox-paper-collage, animated-infographic, photographic paper-cutout sticker, vox-editorial-map, vox-motion-graphics, and AI music generation).
---

# Vox Creative Orchestrator (Natural Language → Structured Skills)

Translates high-level, natural language requests (e.g. "make a video explaining why we prioritized vaccines", "show a doctor explaining the risk matrix", "animate a map showing hospital locations in Rio") into **exact, structured specifications** consumed by the project's specialized skills.

---

## 1. Intent Translation Matrix

Whenever a user gives a prompt or idea in natural language, map the creative concepts to the target skills:

| Natural Creative Concept | Target Domain Skill | Structured Output Produced |
|---|---|---|
| "Quiero un video explicativo tipo Vox sobre X" / "Haz un mini-documental de Y" | **`vox-director`** | `beats.json` con arco narrativo, cortes cada 4–6s (plano general `a` + plano detalle `b`), movimientos de cámara (`camera_move`), y locución por beat. |
| "Haz un fondo artístico / collage de papel / estilo periódico o archivo" | **`vox-paper-collage`** | Prompt canónico de 5 partes: `[STYLE BLOCK]` (verbatim) + `[SCENE]` (recortes con sombra) + `[BACKGROUND]` (color plano) + `[HEADLINE]` (titular horneado) + `[TECH]` (9:16, 2k). |
| "Muestra a una persona hablando / un médico / el presentador integrado en el collage" | **`photographic paper-cutout sticker`** (A-roll / C-roll) | Especificación de silueta troquelada con borde de pegatina blanco, expresiones faciales 100% reales preservadas fotograma a fotograma, sobre fondo collage. |
| "Explica la matriz de riesgo / muestra números subiendo / estadísticas y flujos" | **`animated-infographic`** & **`diagram-animation`** | Composición estática en 5 capas reveladas en cascada: Tier 1 (Título solo) → Tier 2 (Icono con pop overshoot) → Tier 3 (Contador con desaceleración cúbica) → Tier 4 (Etiqueta) → Tier 5 (Conector). |
| "Muestra un mapa de Río / rutas de contagio / sedes de vacunación" | **`vox-editorial-map`** & **`map-animation`** | Mapa vectorial con interpolación de cámara, trazado de rutas, chinchetas (pin drops) y cadencia de animación de 12fps sobre master a 30fps. |
| "Crea música de fondo tensa / ambiental / documental que no tape la voz" | **AI Music BGM** (`minimax/music-2.6` / Audio Engine) | Prompt de música instrumental estructurado (Género, Instrumentos acústicos, Tempo/BPM, Mood) + configuración de ducking sidechain a -18dB. |
| "Formato vertical para Reels / TikTok / que se lea bien en el móvil" | **`mobile-video-accessibility`** | Canvas 1080×1920 a 30fps, 1/6 inferior vacío (320px) para la UI de las plataformas, títulos a 60–70px, cuerpo a 24–28px, orden de lectura estricto arriba-abajo. |

---

## 2. Structured Prompt Schemas

### A. Collage Poster Schema (5-Part Formula)
Translates requests like *"make an archival image of medical emergency"* into:
```text
[STYLE BLOCK]: Mixed-media hand-cut PAPER COLLAGE, editorial zine style. Torn/scissor-cut paper edges, tape corners, halftone print dots, newspaper clippings, paper-stencil shapes, real paper drop shadows. Figures are PRINTED-texture cut-outs, NOT CGI, NOT 3D render, keep print grain and paper imperfections. High-contrast.
[SCENE]: Layered paper cut-outs of {SUBJECT_A}, {PROP_B}, and {DOCUMENT_C}; elements have clear edges, distinct layers, each with its own drop shadow.
[BACKGROUND]: Bold flat {COLOR} paper background.
[HEADLINE]: A torn-paper banner with a big bold headline "{HEADLINE_TEXT}" (+ small subtitle), plus a {COLOR} rubber stamp.
[TECH]: aspect ratio 9:16, 2k resolution.
```

### B. Presenter / Person Schema (`photographic paper-cutout sticker`)
Translates requests like *"have the doctor explain this"* into:
```text
Photographic paper-cutout sticker treatment of {SUBJECT}:
- Subject Likeness: Crisp photographic cutout with a 3px white die-cut sticker border around the silhouette.
- Face & Performance: Real skin texture, lip movement, and eye-line 100% preserved frame-for-frame (no AI re-drawing of faces).
- Environment: Placed on a layered newsprint and archival collage background with a subtle soft paper drop shadow behind the cutout.
```

### C. Kinetic Data & Infographics Schema (`animated-infographic`)
Translates requests like *"show the CD4 count going from 100 to 200"* into:
```tsx
// 1. Static Layout: Full balanced layout designed first
// 2. Staggered Cascading Reveal (by Importance Tier, not by chance):
const activeFrame = Math.max(0, frame - overlayExitFrame);

// Tier 1: Section Title (alone at activeFrame = 0, scale 1)
// Tier 2: Icon Anchor (pop overshoot with spring damping: 10, stiffness: 180)
const iconPop = spring({ frame: activeFrame, config: { damping: 10, stiffness: 180 } });

// Tier 3: Key Number (ease-out cubic settling, tabular-nums)
const counterVal = Math.round(interpolate(activeFrame, [10, 80], [100, 200], {
  easing: Easing.out(Easing.cubic),
  extrapolateLeft: "clamp",
  extrapolateRight: "clamp",
}));

// Tier 4: Explanatory Label (settles under counter with no drama)
// Tier 5: Animated Vector Path / Connector (strokeDashoffset lands when step finishes)
```

### D. Audio & Music Schema
Translates requests like *"put some serious documentary music"* into:
```text
PROMPT: "Cinematic investigative documentary background score, minimal acoustic bassline, warm cello ostinato, subtle brushed percussion, delicate piano accents, analytical and steady 100 BPM rhythm, building quiet intellectual tension, clean dry mix, no lead vocal, pure instrumental BGM."
MIXING RULES:
- Speech: Normalized dry voiceover (LUFS -16dB).
- Music: Sidechain ducking to -18dB during narration, fading up +4dB during beat pauses.
- Tactile SFX: Paper tear on beat cuts, tape stick on card pops, marker stroke on text highlights.
```

---

## 3. Orchestration Workflow

When starting or refactoring a documentary beat:
1. **Pass 1: Beat Sheet (`beats.json`) & Didactic 5W Simplification**: Segment the narrative into 4–6s shots. Never exceed 7s per shot. Alternate Wide shot (`title: true`) with Detail shot (`title: false`). Regardless of visual style, **every beat must be didactic**: simplify the narration into one clear visual by (a) identifying the **single most important action** in the beat, (b) describing it with the applicable **Who, What, How, When, Where** questions, and (c) writing prompts in **specific, common everyday language** so image/video models interpret them accurately.
2. **Pass 2: Visual Layer**: Apply the 5-part Collage formula for B-roll or the Cutout Sticker formula for subjects, keeping the single-action 5W plain-language description as the core scene.
3. **Pass 3: Motion & Graphics**: Apply `animated-infographic` static-first layout, `FLOATING_PAPER_SHADOW`, and zero hidden animations behind transitions.
4. **Pass 4: Soundscape**: Pair with tailored instrumental BGM and synchronized tactile SFX.
