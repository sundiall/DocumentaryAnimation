---
name: mobile-video-accessibility
description: Standards and design rules for mobile vertical video explainers (9:16 - 1080x1920) in Reels, TikTok, and Shorts. Covers typography sizing, safe margins, non-stigmatizing public health framing, and full-screen space optimization.
---

# Mobile Video Accessibility & Editorial Vertical Standards (9:16)

Operational standard for designing, animating, and rendering mobile vertical explainers (1080×1920 at 24fps) adhering to WCAG 2.2 accessibility, non-stigmatizing public health communication, and maximum vertical canvas efficiency.

---

## 1. Vertical 9:16 Safe Zones (Reels / TikTok / Shorts)

Mobile video platforms overlay UI elements (search bars, account names, captions, like/share buttons). All primary educational content must be contained within the **Action & Caption Safe Zone**:

```text
┌───────────────────────────────────────────────┐ y = 0
│   Top System / Audio Bar Margin (110px)       │
├───────────────────────────────────────────────┤ y = 110
│                                               │
│   PRIMARY CANVAS (Width: 960px - 1000px)      │
│   Centered Horizontally (Margins: 40-60px)    │
│   Vertical Span: y = 110 to y = 1600          │
│   (Height: ~1490px utilized with 0 voids)     │
│                                               │
├───────────────────────────────────────────────┤ y = 1600
│   Bottom 1/6th Safe Area (320px)              │
│   (Captions, like/share buttons, description) │
└───────────────────────────────────────────────┘ y = 1920
```

- **Standard Cadence:** Render master compositions at **30fps** for smooth motion.
- **Top Margin:** 80px – 110px (leaves room for progress bar and beat indicator).
- **Bottom 1/6th Margin:** ~320px (y: 1600 to 1920). Do not place critical text or cards in this zone.
- **Lateral Margins:** 50px – 60px left and right. Total card width: **960px**.
- **No Faint Ghost Cards:** Never render placeholder cards with faint opacity (`0.15` or light gray) before their spoken cue. They distract viewers and clutter the screen. Elements must remain invisible (`opacity: 0`) until cued.
- **Explicit 2D Matrix Axes:** Any 2D chart, scatter plot, or risk matrix must include unambiguous, high-contrast labels on BOTH axes (vertical and horizontal).

---

## 2. Strict Typography Hierarchy for Mobile Handheld Displays (1080×1920)

On a 6-inch phone display, desktop font sizes are unreadable. **Never use font sizes below 18px.**

| Role | Font Size | Weight | Line Height | Usage |
|---|---|---|---|---|
| **Hero Title** | 56px – 72px | 900 (Black) | 1.05 – 1.15 | Main beat headline (uppercase, high impact, top screen) |
| **Section Header** | 36px – 48px | 800 – 900 | 1.2 – 1.3 | Card headers, category tags |
| **Spoken Narration Subtitles** | 32px – 38px | 700 | 1.35 – 1.45 | Subtitle caption box (safely above 320px bottom zone) |
| **Key Technical Pills / Chips** | 28px – 34px | 700 – 800 | 1.2 | Highlighted concepts, mechanisms, data badges |
| **Data Counters / Odometer** | 90px – 130px | 900 (Monospace) | 1.0 | Key metrics, cell counts, percentages |
| **Outro Bibliography Sources** | 24px – 30px | 700 | 1.5 | Full institutional source citations on black screen |

- **Strict Mobile Floor:** No explanatory body text or subtitles under `30px`. Key pills minimum `28px`.
- **Contrast Requirement:** Minimum 7:1 (WCAG AAA) using rich charcoal (`#1c1917`, `#0f172a`) on high-reflectance paper (`#ffffff`, `#fafaf9`) or high-contrast crisp white/cream (`#FFFFFF`, `#F4F1EA`) with dark frosted scrims (`rgba(16,18,22,0.88)`).

---

## 3. Full-Canvas Text Distribution (Zero Clumping & Zero Empty Voids)

Never cram all typography into a tiny card at the bottom while leaving the upper 60% of the canvas empty. Distribute elements deliberately across the vertical 9:16 axis:
1. **Top Zone (y: 100px – 280px)**:
   - Creation Date Badge (top-left) & Sundiall Logo Watermark (top-right).
   - Category Tag / Pill (`backgroundColor: #dc2626`, font: 18px–22px, uppercase).
   - Hero Title: Massive, bold headline (`52px – 64px`, uppercase, high-contrast drop shadow).
2. **Upper-Middle Zone (y: 320px – 850px)**:
   - Key Technical Pills / Concept Chips: Staggered animated chips (`font: 28px – 34px`) spaced vertically with generous breathing room (`gap: 14px – 20px`), allowing key takeaway points to be read effortlessly.
3. **Lower Zone (bottom: 240px – 260px)**:
   - **Phrased Sentence Subtitles (Max 2 Lines)**: Dynamic, phrase-level subtitles displayed in short chunks capped at a **maximum of 2 lines (`<= 68 characters` per segment, `WebkitLineClamp: 2`)** rather than large text blocks, so they never cover lower artwork and are easy to read. Elevated into the lower tier (`bottom: 240px – 260px`) to clear native social media platform UI/captions (Reels/TikTok/Shorts bottom overlay) while staying well below central artwork, diagrams, or illustrations.
   - **Zero Quotation Marks**: Never wrap subtitles in quotation marks (`"` or `“`). Render text directly for clean readability.
   - **Canonical Orthography on Screen**: Always render institutional names and medical acronyms in their standard written spelling (e.g., `Hospital A.C.Camargo`), reserving phonetic spelling overrides exclusively for the background TTS audio generator.
4. **Footer Source Bar (Bottom of Active Beats)**:
   - Display **ONLY the names of the institutions** (e.g. `FONTES: MINISTÉRIO DA SAÚDE • FIOCRUZ • UNIVERSIDADE DE OXFORD • HOSPITAL A.C.CAMARGO • ANVISA`).
   - Never display raw URLs or website domains in this ticker during active scenes.
   - **Font Size:** Minimum **18px – 20px** (never tiny 12-14px) so attribution remains effortlessly legible on mobile devices.

---

## 4. Audio Preservation & Trailing Buffer Rule

- **Zero Clipped Speech**: Never set a beat's frame duration equal to or shorter than the voiceover audio duration.
- **Mandatory Buffer**: Always add at least **20 to 50 frames (0.7s to 1.7s)** of trailing silence/buffer to every beat after speech concludes before triggering the transition to the next beat. This ensures natural audio decay, avoids abrupt cuts, and lets viewers absorb the final spoken words.

---

## 5. Silent 5-Second Black Screen Outro (Full Sources & Verified Links)

Every documentary explainer must conclude with a dedicated final beat:
- **Duration**: Exactly **5.0 seconds (150 frames @ 30fps)**.
- **Visuals**: Full matte black / graphite background (`#000000` or `#08090B`).
- **Audio**: Completely silent (zero voiceover), allowing quiet visual reading of credits.
- **Channel Identity**: Channel name is **Sundiall Editorial**.
- **Content & Direct Links**: Full, unabbreviated institutional sources, regulatory authorities, scientific partners, and editorial timestamp displayed in clean, large typography (26px – 36px), **always accompanied by their official web links/domains** (e.g. `gov.br/saude`, `bio.fiocruz.br`, `ox.ac.uk`, `accomargo.org.br`, `gov.br/anvisa`).

---

## 6. Social Media Copywriting Standard
- Captions must be **concise, punchy, and mobile-friendly** (maximum 3 to 5 short paragraphs / bullets, never long walls of text).
- Always include the verified primary link to the full news report.

---

## 3. Full-Canvas Space Optimization (Zero Empty Space)

Avoid floating cards that leave huge top/bottom black voids:
1. **Vertical Stacking:** Structure each beat as a contiguous, vertical flow:
   - Header Pill / Badge (top)
   - Hero Headline
   - Primary Graphic Focus (Matrix, Odometer, Syringe Multiplier, Balance)
   - Evidence / Synthesis Card
   - Official Seal / Stamp (anchoring the bottom)
2. **Card Dimensions:** Primary container cards should have `height: 1540px - 1600px` and `width: 980px - 1020px`, centered with `marginTop: 100px - 120px`.
3. **No Visual Occlusion:** Never animate a box over another box. Use flexbox column layout with explicit spacing (`gap: 16px - 24px`).

---

## 4. Non-Stigmatizing, Evidence-Based Public Health Language

When discussing vulnerable populations, sexual health, HIV, or marginalized groups:
- **People-First Language:** Use "Pessoas vivendo com HIV (PVHIV)", not stigmatizing shortcuts.
- **No Moralistic / Biased Language:** NEVER use terms like "alta rotatividade", "promiscuos", or "comportamento promíscuo".
- **Objective Epidemiological Framing:**
  - Justify targeting PrEP users through **otimização de serviços de saúde existentes** (usuários já vinculados a serviços preventivos especializados de alta adesão).
  - Justify targeting laboratory workers through **exposição ocupacional direta** (manipulação de amostras com vírus viável).
  - Justify 1/5th fractional dose as **estratégia de escala populacional** (multiplicar o alcance vacinal por 5 para imunizar mais pessoas no menor tempo possível).

---

## 5. Independent Analysis vs. Official Claims Mandate

Unless an official government or institutional document explicitly states a specific naming or protocol:
- **Do not assert official status:** Never claim "esta é a matriz oficial do SUS" or "protocolo oficial da Prefeitura" without formal documentary proof.
- **Explicit Framing:** Label the framework clearly as:
  - *"Análise Independente de Gestão de Risco"*
  - *"Modelo Teórico Baseado em Evidências"*
  - *"Estudo de Caso Epidemiológico"*
- **Distinguish Formal Literature from Independent Synthesis:**
  - Formal studies (e.g., Sharon Frey 2015 em *Vaccine*, Mitjà 2023 em *The Lancet*, Nota Técnica nº 45/2023-MS) are cited with their exact publication names.
  - The risk matrix mapping is presented as the author's independent analytical model explaining why that sequence of decisions makes clinical and mathematical sense.
