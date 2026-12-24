---
name: flux-schnell-sundiall
description: Prompt engineering, dual-encoder CLIPTextEncodeFlux architecture, and Bauhaus/Constructivist keyword standards for FLUX.1 [schnell] Q4_0 GGUF in ComfyUI. Use whenever generating or refining 9:16 keyframes in DocumentaryAnimation.
---

# FLUX.1 [schnell] Q4_0 GGUF — Sundiall Prompting Standard

This skill governs all image generation using **`flux1-schnell-Q4_0.gguf`** (`t5xxl_fp8_e4m3fn` + `clip_l`, `euler` / `simple`, `6 steps`, `guidance=1.0`) in ComfyUI.

---

## 1. Dual-Encoder Architecture (`CLIPTextEncodeFlux`)

Never send a single bloated 250-word paragraph to `CLIPTextEncode`. Always use **`CLIPTextEncodeFlux`** so each encoder receives what it processes best:

| Encoder | Hard Token Limit | Target Length | Content |
| :--- | :--- | :--- | :--- |
| **`clip_l`** | **77 tokens** | **25–45 words** | Aesthetic & medium anchors + flat palette names (Bauhaus, Constructivist, Precisionist, paper-cut poster, flat 2D, matte uncoated paper). |
| **`t5xxl`** | **256 tokens** | **50–75 words** | Natural-language prose: `[Style anchor] + [1 Subject + 1 Clear 5W Action] + [Max 2–3 Key Props] + [Flat Color Names + Soft Paper Drop Shadows]`. |
| **`guidance`** | — | **`1.0`** | Schnell is LADD-distilled for CFG 1.0; higher values (e.g. 3.5) oversaturate or distort Q4_0. |

---

## 2. Hard Rules for `flux1-schnell-Q4_0.gguf`

1. **50–75 Words Max in `t5xxl`**: Prompts over ~180 words are silently truncated by T5-XXL. Front-load the style and core action in the first 35 words.
2. **Positive Phrasing Only (Zero Pink Elephant Effect)**: FLUX.1 [schnell] ignores negative prompts. Never write *"no words, no letters, no digits, no labels, no typography, no watermarks, no 3D, no CGI"*. Instead, describe clean surfaces positively: *"clean graphic surfaces, blank minimalist background, flat 2D paper cutout, pure visual composition"*.
3. **Zero `#HEX` Color Codes**: Never put `#F4F1EA`, `#0E2A2F`, or `#1A1A1A` inside prompts. Use plain color names (`warm cream`, `deep slate teal`, `charcoal black`, `vermilion red`, `cobalt blue`, `mustard amber`).
4. **Zero Stray Colons (`vertical :`)**: Strip aspect ratio strings like `9:16` cleanly before building prompts so `vertical :` never appears at token #3.
5. **Max 2–3 Key Props per Scene (4-Step Budget)**: In 4 steps at `576x1024`, 6+ small objects merge or drop. Keep 1 clear subject, 1 clear action, and at most 2–3 well-separated foreground props.
6. **Zero Contradictory Mediums & Zero `poster` Word**: Never mix `gouache`, `thick brushwork`, `photorealistic`, or `enamel` with flat 2D paper-cut. Never use the word `poster` (FLUX renders literal framed wall mockups/borders); use `edge-to-edge full-bleed flat 2D Bauhaus constructivist paper-cut illustration, zero outer border, zero frame`.

---

## 3. Proven Keyword Bank

### `clip_l` Default Style Anchor (~32 words)
```text
Flat 2D Bauhaus constructivist paper-cut poster illustration, Precisionist geometric framing, crisp scissor-cut matte archival paper layers, diagonal axes, subtle paper drop shadows, clean graphic surfaces, warm cream, deep teal, charcoal black, vermilion red.
```

### `t5xxl` Positive Anchors
* **Flatness & Anti-3D (Q4_0):** `completely flat 2D graphic`, `layered matte construction paper`, `crisp scissor-cut edges`, `clean vector-like silhouettes`, `zero gradients`
* **Bauhaus + Constructivism:** `figurative didactic Bauhaus geometry`, `bold Constructivist diagonal axes`, `screen-printed archival paper texture`, `high-contrast editorial poster`
* **Textless Without Negative Words:** `clean graphic surfaces`, `blank minimalist paper backdrop`, `pure visual storytelling`
