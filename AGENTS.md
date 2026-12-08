# Documentary Animation Studio (Vox Style)

## Workspace Architecture

- `projects/<slug>/`: Isolated directory for each short documentary project.
- `shared/`:
  - `assets/sfx/`: Common tactile sound effects (paper tears, pops, clicks, bg music).
  - `assets/textures/`: Common paper, tape, grain, and grid textures.
  - `scripts/`: Shared automation scripts (`scaffold_project.py`, `generate_voiceover.py`).
- `tools/`: Cloned specialized animation engines and skill libraries:
  - `vox-director`: Story beat engine and collage pipeline.
  - `vox-styled-reels`: Remotion-based animated cards and graphic overlays.
  - `map-animation-skills`: Vox-style editorial animated maps (12fps stutter).
  - `data-animation-skills`: Animated data graphics, charts, and counters.
  - `explainer-video-skills`: Diagrams, isometric, and whiteboard explainers.
  - `antialgorithm`: Anti-cliché creative seeding and visual irregularity engine.

## Execution Principles

1. **Isolation**: When asked to create or work on a documentary, always work within `projects/<slug>/`. Never pollute the root workspace.
2. **Beats & Script First**: Always write or review `projects/<slug>/beats.json` and `script.md` before generating images, audio, or video clips.
3. **Script-Visual Fidelity**: Visual cards must 100% reflect the spoken narration of the current beat. Never invent or place cards, statistics, or components not mentioned in that beat's script.
4. **Mandatory Reading Order**: The order of appearance is a hard **RULE**, not a suggestion: strictly top-to-bottom and left-to-right.
5. **Frame 0 Header State**: The main beat header must always be visible at the top from frame 0 at `scale(1)` (`opacity: 1`). Never initialize top headers with a spring at scale 0 if it leaves orphaned elements alone on screen.
6. **Zero Hidden Animations**: When using overlay cards (e.g., `BeatTransitionCard` for 45 frames), the underlying scene must NOT animate behind it. The scene container fades in between frames 35 and 45 (`opacity: interpolate(frame, [35, 45], [0, 1])`), and all internal animations, dials, and vector progressions must be driven by `activeFrame = Math.max(0, frame - 45)`.
7. **No Distracting Preview Cards**: Never render faint/washed-out/semi-transparent cards (`opacity: 0.15` or light gray text) before they are cued. Elements must remain invisible (`opacity: 0`) until their spoken cue, then smoothly animate in.
8. **Floating Paper Aesthetics**: Every card must look like an authentic cut piece of paper floating over the background artwork. Always use multi-layered soft diffused drop shadows (`FLOATING_PAPER_SHADOW = "0 28px 56px -12px rgba(0,0,0,0.58), 0 14px 28px -8px rgba(0,0,0,0.38), 0 4px 10px rgba(0,0,0,0.22)"`), taped corners (`<Tape />`), rubber stamps (`<RubberStamp />`), and subtle organic rotations (-0.4° to +0.4°). Never use flat white website-style cards.
9. **30fps Standard**: Compositions and video renders run at 30fps for smooth motion, with stop-motion elements stepping at 15fps (`Math.floor(f / 2) * 2`).
10. **Vertical Canvas (9:16) Safe Zones**: In 1080×1920 vertical format, leave only the bottom 1/6th (~320px) empty for platform UI (captions, like/share buttons). Utilize the rest of the canvas (y: 80px to 1600px) with generous typography (titles 50–70px, body 24–28px).
11. **Matrix & Data Axes**: Any 2D chart or risk matrix must feature explicit, readable labels for both axes (e.g., vertical axis: PROBABILIDADE ▼, horizontal axis: SEVERIDADE ▶).
12. **Collage Look**: Use the 5-part prompt formula from `.agents/skills/vox-paper-collage/SKILL.md`. Always forbid 3D/CGI and enforce paper textures and distinct drop shadows.
13. **Tactile Sound**: Layer sound effects at transitions and duck background music under voice narration.
14. **Exact Duration & Outro Buffers**: Video renders must provide comfortable audio buffers (minimum 20–45 frames trailing silence per beat) so narration is NEVER clipped.
15. **Full-Canvas Text Distribution & Legibility**: In vertical 9:16, never cram all text into a tiny box at the bottom. Distribute text cleanly across the vertical canvas:
    - Top (y: 120px–280px): Category pill + bold Hero Title (50px–65px).
    - Upper-Middle (y: 320px–850px): Key technical concept pills (28px–34px) with generous padding and vertical spacing.
    - Lower Zone (bottom: 240px–260px): Dynamic sentence-level phrased subtitles (32px, bold 700, clean dark glassmorphic box), strictly **without quotation marks**. Elevated above native social platform UI/captions (~240px) while staying well below central artwork or diagrams. Always keep canonical on-screen spelling (`Hospital A.C.Camargo`).
    - Footer Source Bar: Display **ONLY institution names** (e.g. `FONTES: MINISTÉRIO DA SAÚDE • FIOCRUZ • UNIVERSIDADE DE OXFORD • HOSPITAL A.C.Camargo • ANVISA`) in **18px–20px** font. Never put raw URLs in the bottom ticker during scenes.
16. **5-Second Silent Black Screen Outro with Links**: Every video concludes with a dedicated 5.0-second (150 frames @ 30fps) silent black screen displaying full unabbreviated institutional sources, research partners, and editorial timestamp, **always including verified web links/domains** (`gov.br/saude`, `bio.fiocruz.br`, `ox.ac.uk`, `accomargo.org.br`, `gov.br/anvisa`).
17. **Channel Identity & Social Copy (ConTechsto Studios / Sundiall Editorial)**: Multi-language YouTube Shorts channels are **ConTechsto Studios - Brasil** (`@contechstobr`, `pt-BR`), **ConTechsto Studios** (`@contechsto`, `en-US`), and **ConTechsto Studios - MX** (`@contechstomx`, `es-MX`). Social media copy must be concise, punchy, and direct, highlighting the key takeaway and including **specific full article/filing/report URLs** (`https://...`), NEVER bare root homepages (e.g. never `https://www.spacex.com/`). Every cited URL MUST be externally verified via HTTP GET (`status < 400`, no soft-404 `<title>`) before publishing; never publish unverified, broken, or generic homepage links.
18. **Zero Cross-Project Overlay Bleed & Dynamic Compilation**: Never use static/hardcoded Remotion compositions or fallbacks. Every render MUST compile the active project's `beats.json` and probed audio durations dynamically into `active_project_data.json` via `project_compiler.py`, ensuring 100% of titles, subtitles, pills, footers, and outro links match the active topic.
19. **Keyframe Versioning & Rollback**: Every image generated or rerolled in ComfyUI MUST be archived into `keyframes/history/{beat_id}/v{N}.png` with metadata tracked in `versions.json`. Keyframes can be rolled back to any previous version on-demand via Telegram inline buttons (`[⏮️ Histórico / Rollback]`) or `/rollback <beat> [versão]`.
20. **Sundiall Taste Profile (Phase 1: Passive Observation)**: In this initial phase, the taste profile (`shared/preferences/user_taste_profile.json` and TencentDB Memory) operates in **strictly observational and recording mode**. It logs user preferences, likes, dislikes, and feedback tags without restricting, filtering, or vetoing any topics or content generated by the user. Negative visual constraints are recorded for learning, but content exploration remains 100% open and unconstrained.
21. **Zero Header-Pills Collision & Continuous Hold Zoom**: In Remotion compositions, Category Tag, Hero Title, Subtitle, and Concept Pills must share a unified flex-column container (`gap: 20px`), never disconnected fixed absolute offsets (`top: 130` vs `top: 330`), ensuring pills naturally reposition below multi-line titles without overlap. In post-freeze hold phases, camera zoom must interpolate slowly and continuously across the entire remaining beat duration (`(beatLocalFrame - holdStart) / remainingFrames`), never jumping in a sudden 30-frame window.
22. **Multi-Locale Transcreation & Global Framing**: Never translate PT-BR scripts literally into `en_us` (global audience) or `es_mx`. Distinguish Brazil-specific stories (where Brazilian regions/cities must be explicitly anchored, e.g. `Northeast Brazil`) from global science/tech stories (where incidental PT-BR hooks like `"no Brasil e no mundo"` MUST be globalized to `"around the world"` / `"on Earth"` in `en_us` and `"en todo el mundo"` in `es_mx`). Furthermore, keep place-anchored events tied to their actual location, while adapting country-specific domestic statistics, percentages, and infrastructure entry points (e.g. São Paulo / Fortaleza → Northern Virginia / US landings in `en_us`, Querétaro / Cancún in `es_mx`) when it makes editorial sense, updating narration, titles, and pills consistently.
23. **Git Hygiene & Per-Project `.gitignore`**: This repository tracks **code and logic only** — never commit media assets (`shared/assets/`, images, audio, video, model weights), credentials (`shared/credentials/`, `.env`), runtime logs, or cloned `tools/`. Whenever a new project is created under `projects/<slug>/`, you MUST append `projects/<slug>/` to `.gitignore` (automated by `shared/scripts/scaffold_project.py`).
