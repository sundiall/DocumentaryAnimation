---
name: sundiall-visual-identity
description: Comprehensive visual identity, art direction, and FLUX prompt engineering standards for Sundiall scientific explainers. Synthesizes Constructivism, Precisionism, and Bauhaus into a unified, high-contrast editorial aesthetic with watermark integration.
---

# Sundiall Visual Identity & FLUX Prompting Standard

The **Sundiall** aesthetic is an editorial scientific art direction designed for short-form video documentaries (9:16 vertical and 16:9 widescreen). It repudiates generic AI glossy 3D renders and replaces them with a disciplined, tactile synthesis of three core early-to-mid 20th-century modern art movements: **Constructivism**, **Precisionism**, and **Bauhaus** (executed with clean tactile paper materiality and subtle kinetic motion).

---

## 1. Aesthetic Synthesis: The Three Core Channel Movements

| Movement | Core Contribution to Sundiall | Concrete Visual Motifs |
| :--- | :--- | :--- |
| **Constructivism** | Bold structural axes, dynamic diagonals, industrial cut-out composition, high-impact two-tone contrast. | Diagonal 45-degree layout axes, vermilion/black/cream palette, bold geometric framing, technical drafting overlays. |
| **Precisionism** | Razor-sharp mechanical edges, celebration of engineering and technology, smooth industrial surfaces, pristine clarity. | Crisp silhouettes of turbines, microchips, laboratory glassware, satellites, solar panels, and molecular lattices. |
| **Bauhaus** | **Figurative and didactic Bauhaus with recognizable elements**: strict grid discipline, primary geometric primitives (circle, triangle, rectangle) used to build identifiable real-world objects and mechanisms (never pure abstract art), asymmetrical balance, functional minimalism. | Clean modular layouts, generous negative space, recognizable geometric-constructed silhouettes (servers, screens, organs, turbines), form strictly following didactic clarity. |

### The Common DNA (The 4 Non-Negotiables)
1. **Physical Tactility (Anti-CGI)**: Every object must appear as if physically cut from archival photographic print or screen-printed paper stock, casting a soft, diffuse drop shadow over a flat surface. Zero plastic specular gloss.
2. **Mathematical Precision**: Organic chaos is strictly bounded by geometric grids, isometric axes, and kinetic measurement vectors.
3. **High-Contrast Editorial Palette**: Uncoated tactile base (`#F4F1EA` paper cream or `#121316` matte graphite) anchored by carbon black (`#1A1A1A`) and energized by high-saturation accents (Constructivist Vermilion `#E63946`, Kinetic Cyan `#00B4D8`, or Precision Amber `#FFB703`).
4. **Division of Labor (FLUX $\rightarrow$ Clean Assets, Remotion $\rightarrow$ Sharp Typography)**: FLUX generates **100% textless, clean graphic plates**. Remotion renders sharp vector typography, animated metric counters, and the official Sundiall watermark.

---

## 2. FLUX.1 [schnell] Prompt Engineering Rules

FLUX.1 is a **flow matching** architecture. Unlike legacy Stable Diffusion models:
* **No comma-soup / keyword spamming**: Do not write `masterpiece, 8k, trending on artstation, sharp focus`. Write **structured descriptive prose**.
* **Zero negative prompts**: FLUX.1 ignores negative prompt embeddings (CFG = 1.0). Describe **what you want to see** with direct, unambiguous positive language.
* **No token weighting**: Never use `(word:1.3)`. It confuses the text encoder and can cause literal parentheses to appear.
* **Single-pass speed**: FLUX.1 [schnell] runs in 4 steps. Focus prompts on clear focal subjects, distinct physical materials, and clean silhouettes.

### The Sundiall Master FLUX Formula

```text
[TACTILE ART DIRECTION] + [SCIENTIFIC SUBJECT & ACTION] + [GEOMETRIC & KINETIC ELEMENTS] + [COLOR PALETTE & LIGHTING] + [COMPOSITION & TEXTLESS MANDATE]
```

#### Detailed Slot Breakdown:
1. **Tactile Art Direction**:
   `"A tactile editorial paper collage and Precisionist scientific illustration..."`
2. **Scientific Subject, Didactic Context & Action (1-Action + 5W Plain-Language Rule)**:
   `"depicting {one clear, simplified didactic visual showing the single most important action of the beat, described with Who, What, How, When, Where in specific, common everyday words}..."`
   - **Universal Didactic Simplification (All Styles)**: Regardless of visual style, ALWAYS simplify the beat's narration into one concrete, immediately understandable visual.
   - **Single Action + 5W Method**: For every beat: (1) identify the **single most important action**; (2) describe it using the applicable questions (**Who, What, How, When, Where?**); (3) use **specific, common/everyday language** (e.g., *"a doctor holding a magnifying glass over a heart X-ray on a hospital desk"*) so image/video models interpret it accurately—avoid technical jargon, proper nouns, acronyms, or convoluted geometric metaphors.
   - **Zero Unprompted Regional Contamination**: Never inject region-specific architecture, landmarks, or cultural motifs (e.g., *Nordeste brasileiro*, *cobogós*) unless the beat's story explicitly takes place in that region.
3. **Geometric & Kinetic Elements**:
   `"framed by clean Constructivist diagonal axes, figurative and didactic Bauhaus geometry depicting recognizable real-world elements, and kinetic trajectory vectors with crisp scissor-cut edges..."`
4. **Color Palette & Lighting**:
   `"set against a solid flat {e.g. deep slate teal / warm cream} uncoated paper background, illuminated by directional studio lighting with subtle physical paper drop shadows..."`
5. **Composition & Clean Surfaces Mandate (Positive-Only — see `flux-schnell-sundiall`)**:
   `"completely flat 2D graphic silhouette, minimal clean composition, clean graphic surfaces, blank minimalist backdrop, pure visual storytelling."` (Keep total `t5xxl` prompt **50–75 words**, zero `#HEX` codes, zero negative-word lists.)

---

## 3. Production Examples by Domain

### Example 1: Nanotechnology & Materials Science
> *"A tactile editorial paper collage and Precisionist scientific illustration depicting graphene hexagonal lattice sheets interlocking with microscopic carbon nanotubes. Layered cutouts of metallic scanning electron microscopy textures and crisp geometric paper shapes. Accentuated by Bauhaus circular alignment guides and subtle kinetic force arrows. Set against a solid flat rich cream paper background (#F4F1EA), lit by soft directional gallery lighting casting realistic paper drop shadows. Minimal editorial composition, completely textless, no words, no letters."*

### Example 2: Clean Energy & Electrical Engineering
> *"A high-contrast Constructivist and kinetic art documentary illustration showing an offshore wind turbine connected to an underground power grid through glowing copper cables. Photomontage style cutouts of industrial steel engineering combined with crisp flat paper diagrams and concentric circular wave pulses. Bold color palette of industrial cobalt blue, cadmium vermilion, and carbon black over clean paper stock. Flat graphic silhouette, textless, no words, no letters, no watermark."*

### Example 3: Biotechnology & Genetics
> *"A Precisionist, Bauhaus, and Constructivist editorial illustration of CRISPR Cas9 molecular scissors cleaving a glowing double-helix DNA strand. Crisp architectural cutouts layered with geometric circular dials, technical measurement calipers, and angled structural axes with deep soft drop shadows between paper planes. Rich matte graphite background (#1A1A1A) with electric cyan and vermilion accents. Clean graphic design, completely textless, no typography."*

---

## 4. Sundiall Watermark & Branding Standard

### Brand Identity Asset
* **Logo File**: `shared/assets/branding/sundiall_digital.jpg` (mirrored in `tools/vox-styled-reels/assets/sundiall_digital.jpg`).
* **Aspect**: Sundiall Digital insignia.

### Remotion Watermark Rules
1. **Logo ONLY (Zero Text / No Letters)**: The watermark must be EXCLUSIVELY the logo insignia from `sundiall_digital.jpg`. NEVER include the word "SUNDIALL", letters, or text pills.
2. **Placement**: Upper-right corner (`top: 80px, right: 60px`) or lower-right anchor (`bottom: 340px, right: 60px`, strictly above the 320px mobile platform UI safe zone).
3. **Dimensions & Style**: Circular or smoothly rounded (`width: 52px, height: 52px, border-radius: 50%` or `14px`), subtle drop shadow (`boxShadow: "0 8px 20px rgba(0,0,0,0.35)"`), `opacity: 0.85`.
4. **Permanent Visibility**: Must stay visible throughout beats 1–5, ducking out smoothly during the final outro card (`Outro.tsx`).

### Remotion Implementation Component (`SundiallWatermark.tsx`)
```tsx
import React from "react";
import { Img, staticFile, useCurrentFrame, interpolate } from "remotion";

export const SundiallWatermark: React.FC<{
  position?: "top-right" | "bottom-right";
  opacity?: number;
}> = ({ position = "top-right", opacity = 0.85 }) => {
  const frame = useCurrentFrame();
  const fadeIn = interpolate(frame, [0, 15], [0, opacity], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const isTop = position === "top-right";

  return (
    <div
      style={{
        position: "absolute",
        top: isTop ? 80 : undefined,
        bottom: isTop ? undefined : 340,
        right: 60,
        zIndex: 999,
        opacity: fadeIn,
      }}
    >
      <Img
        src={staticFile("sundiall_digital.jpg")}
        style={{
          width: 52,
          height: 52,
          borderRadius: "50%",
          objectFit: "cover",
          boxShadow: "0 8px 24px -4px rgba(0, 0, 0, 0.45)",
          border: "2px solid rgba(255, 255, 255, 0.2)",
        }}
      />
    </div>
  );
};
```

---

## 5. Composition & Screen Architecture Rules (Full-Bleed 9:16)

1. **Full-Bleed Backgrounds (1080×1920)**: Background artwork and collage visuals must occupy the **ENTIRE 9:16 vertical canvas** (`width: 1080, height: 1920, objectFit: "cover"`). Never trap artwork inside a small centered rectangular box with large empty margins.
2. **Zero Technical Meta-Labels (Anti-Robotic Editorial Rule)**: NEVER display production or structural metadata on screen, such as `BEAT 01 // MECANISMO`, `BEAT 02 // INOVAÇÃO`, `EDITORIAL CIÊNCIA`, scene numbers, or phase markers. All badges, tags, and cards must feature pure scientific, journalistic, or narrative content (e.g. `MECÂNICA MOLECULAR`, `IMUNOTERAPIA`, `FASE CLÍNICA BRASIL`).
3. **Eliminate Redundant Top Headers**: Top title banners ("EDITORIAL BRASIL", article headlines) clutter the vertical screen and subtract value. Remove them. Let the full-bleed visual artwork breathe.
4. **Kineticism over Stiff Framing**:
   - Avoid artificial scotch tape on perfectly straight rectangular paper borders—it makes the video look like a stiff desktop snapshot.
   - Implement continuous, fluid camera motion (slow subtle zoom `1.0 -> 1.08` and slow vertical/horizontal drift `0 -> -20px`) across each beat so the canvas stays dynamically alive.
   - Use bold diagonal Constructivist axes, organic cutouts, and kinetic pulse vectors rather than static framed pictures.
5. **Text Economy, Distribution & Subtitle Safe Zone**:
   - Distribute typography deliberately across the vertical canvas: Hero Title (52px–64px) in the upper zone (y: 160px–280px), Key Concept Pills (28px–34px) in the upper-middle zone (y: 320px–850px), and Spoken Subtitles (32px–38px) in the lower-middle zone (y: 1220px–1560px, above 320px platform UI).
   - Never cram text into tiny unreadable cards at the bottom. Body/subtitle text must never be smaller than 30px.
6. **Audio Safety Margin**: Every beat must allocate at least 20–50 frames (0.7s–1.7s) of trailing silence after speech concludes before transitioning. Never cut off voiceover.
7. **5-Second Silent Outro (Full Sources)**: Every video must end with a dedicated 5.0-second (150 frames @ 30fps) silent black screen (`#000000`) displaying complete institutional sources, regulatory bodies, and publication date in large, clear type.

---

## 5. Editorial Consistency Checklist

Before approving any script, asset, or video render, verify:
- [ ] **No Comma Soup**: Is the FLUX prompt written as natural descriptive prose?
- [ ] **No Negative Prompt**: Is the negative prompt field omitted or strictly empty?
- [ ] **Textless Graphic Assets**: Does the generated image contain zero AI-generated pseudo-words?
- [ ] **Five-Movement Aesthetic**: Does the scene contain geometric structure (Bauhaus), tactile cutouts (Neo-Dada), clean engineering (Precisionism), dynamic axes (Constructivism), and motion lines (Kineticism)?
- [ ] **Safe Zone Adherence**: Is the lower 320px left completely unobstructed for TikTok/Reels captions and UI?
- [ ] **Sundiall Watermark**: Is `SundiallWatermark` rendered above the layers with correct padding and opacity?
- [ ] **61.0s Exact Duration**: Does the final composition conform to the 61.0s (1830 frames @ 30fps) exact duration rule?
