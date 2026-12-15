---
name: vox-paper-collage
description: Formats, crafts, and styles Vox-style paper collage image and video prompts. Use when generating keyframe posters, assembling stickers, choosing color palettes, styling cut-out elements, or writing motion prompts for collage animation.
---

# Vox Paper Collage Prompt Engine

The Vox editorial aesthetic is **born in the image step**. If the poster lacks authentic paper-craft DNA, no video model or post-processing can rescue it.

---

## The 5-Part Image Prompt Formula

Every collage keyframe prompt MUST follow this exact structure:

```text
[1 STYLE BLOCK — verbatim across all beats]
Mixed-media hand-cut PAPER COLLAGE, editorial zine style. Torn and scissor-cut paper edges,
scotch tape on corners, halftone print dots, newspaper clippings, paper-stencil shapes,
real paper drop shadows. Figures are PRINTED-texture cut-outs of real photography / archival imagery,
NOT CGI, NOT 3D render, keep authentic print grain, paper fiber imperfections, and micro-creases. High-contrast.

[2 SCENE — described as SEPARATE cut-out pieces]
SCENE as layered paper cut-outs: {subject photographic cutout}, {prop/document cutout},
{hand-drawn marker arrow / stamp}, {decorative torn scrap}; each element has clear visible edges,
distinct physical layers, and its own real drop shadow.

[3 BACKGROUND — one bold flat color]
on a bold flat {solid color, e.g., deep cadmium yellow / rich navy / vibrant crimson / sage green} paper background.

[4 TEXTLESS & NUMBERLESS MANDATE]
completely textless, numberless, and chart-free; NO words, NO letters, NO digits, NO numbers, NO percentages, NO labels, NO data charts (all typography, numbers, and animated graphs are rendered programmatically in Remotion).

[5 TECH]
aspect ratio {16:9|9:16}, 2k resolution.
```

---

## Crucial Guardrails

1. **Never drop the anti-CGI clause**: Always include `NOT CGI, NOT 3D render, keep print grain and paper fiber imperfections`. Without this, models drift to glossy plastic 3D.
2. **Describe pieces with distinct drop shadows**: This produces tactile depth and gives video models distinct planes for realistic parallax.
3. **One bold flat color per beat**: Cluttered or photographic backgrounds destroy cut-out silhouettes. The flat background acts as an editorial anchor.
4. **Keep images 100% textless, numberless, and chart-free**: Even if the spoken script contains numbers or statistics, NEVER include numbers, text, labels, or data charts in FLUX or video prompts. All typography, numbers, and animated charts are rendered programmatically in Remotion.
5. **Universal Didactic 1-Action + 5W Plain-Language Rule**: Regardless of visual style, simplify the beat's narration into one clear didactic scene. Identify the **single most important action** in the beat, describe it using the applicable **Who, What, How, When, Where** questions, and use **specific, common/everyday language** so image models interpret it reliably.
5. **Didactic Beat Context & Action Alignment**: Every keyframe MUST be **figurative and didactic**, depicting recognizable real-world objects/actors that show the exact context of that beat's narration (never pure abstract geometry or unprompted regional motifs). Every video/motion prompt MUST animate the **main causal action** described in that beat's narration rather than generic ambient drift alone.

---

## Video / Motion Prompts for Collage

When animating the collage poster:
```text
Subtle stop-motion paper collage animation, 12fps graphic motion feel.
Camera {slowly zooms in / pans smoothly right} across the layered paper scene.
Torn paper elements exhibit subtle paper flutter and parallax depth between layers;
the background stays flat and stationary. No morphing, no AI warping. Clean paper aesthetic.
```
