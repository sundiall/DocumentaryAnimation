---
name: vox-documentary-director
description: Master pipeline to direct, scaffold, and assemble Vox-style editorial documentary shorts. Use whenever starting a new documentary, designing beat maps, generating voiceovers, orchestrating collage posters, or assembling final video edits.
---

# Vox Documentary Director

Orchestrates end-to-end production of Vox-style animated documentary shorts:
1. Narrative Architecture & Beat Sheet (`beats.json`) — **Universal Didactic Rule**: regardless of visual style, every beat must simplify its narrative into a clear visual by (a) identifying the **single most important action**, (b) describing it with **Who, What, How, When, Where**, and (c) using **specific, common everyday language** in prompts.
2. Visual Collage Keyframes (Text-to-Image with 5-part prompt structure)
3. Motion & Animation (AI poster-to-video, Remotion code graphics, Ken Burns)
4. Sound Design & Voiceover (`edge-tts` narration, paper/marker SFX, ducked BGM)
5. Assembly & Muxing (`ffmpeg`)

---

## Workspace Directory Layout

Every short documentary lives isolated in `projects/<slug>/`:

```text
projects/<slug>/
  ├── beats.json        # Single source of truth: beats, narration, prompts, camera moves
  ├── script.md         # Full research, sources, and narrative script
  ├── assets/           # Historical photos, archival clippings, raw images
  ├── keyframes/        # Generated collage posters (16:9 or 9:16)
  ├── audio/            # Narration voiceover (beat-XX.mp3), sound fx, bg music
  ├── clips/            # Rendered video clips (living poster / Remotion)
  └── renders/          # Final assembled video (final.mp4)
```

Shared tools and assets:
- `tools/`: Cloned reference engines (`vox-director`, `vox-styled-reels`, `map-animation-skills`, `data-animation-skills`).
- `shared/assets/`: Shared textures (paper, tape, grain) and SFX (paper tear, pop, marker).
- `shared/scripts/`: `scaffold_project.py`, `generate_voiceover.py`, `assemble_project.py`.

---

## Standard Workflow

### Step 1: Scaffold Project
Run:
```bash
python shared/scripts/scaffold_project.py <slug> "<Title>"
```

### Step 2: Write Beat Sheet (`beats.json`)
Rules:
- **Beat 1 is a ≤3s Hook**: Bold question or shocking counter-intuitive statement.
- **Beat count by duration**:
  - 30s Short/Reel: 6–8 beats.
  - 60s Explainer: 10–12 beats.
  - 3–5 min Mini-Doc: 16–24 beats.
- **Alternating Camera Moves**: Never repeat camera directions in adjacent beats (`zoom_in` → `pan_right` → `orbit_left` → `static_payoff`).

### Step 3: Collage Posters
Generate keyframes using `@vox-paper-collage`. Every image prompt strictly follows the 5-part structure:
1. `STYLE BLOCK` (verbatim across beats: mixed-media hand-cut paper collage, torn edges, scotch tape, halftone, print grain, NOT CGI/3D).
2. `SCENE` (described as distinct cutout pieces with drop shadows).
3. `BACKGROUND` (one bold flat color per beat).
4. `HEADLINE` (bold short text in quotes baked into image).
5. `TECH` (16:9 for documentary, 9:16 for reel/shorts, 2k resolution).

### Step 4: Motion & Remotion Graphics
- **Mandatory Reading Order**: Elements MUST appear strictly from top-to-bottom and left-to-right.
- **Audio-Visual Script Fidelity**: Visual cards must 100% reflect the narrator's spoken words in that beat. Never insert unscripted placeholder cards.
- **Frame 0 Header Rule**: Beat headers must be visible from frame 0 at `scale(1)`.
- **Zero Hidden Animations**: Behind transition cards (frames 0 to 45), scenes fade in at frames 35-45 and internal motion starts only after frame 45 (`activeFrame = Math.max(0, frame - 45)`).
- **Living Poster**: Animate collage with video models (`camera_move`, subtle paper flutter, parallax).
- **Editorial Maps**: Use `@vox-editorial-map` (12fps stutter cadence, GeoJSON/SVG in Remotion).
- **Data & Charts**: Use `@vox-motion-graphics` (bar chart races, number counters, 4×4 risk matrices with explicit axis labels).

### Step 5: Narration & Sound Design
- Generate voiceover:
```bash
python shared/scripts/generate_voiceover.py <slug>
```
- Layer paper tear, marker highlight, and tape click sound effects at beat boundaries.
- Duck background music to -18dB under speech.

### Step 6: Assembly
Assemble audio, clips, and transitions using `ffmpeg` into `projects/<slug>/renders/final.mp4`.
