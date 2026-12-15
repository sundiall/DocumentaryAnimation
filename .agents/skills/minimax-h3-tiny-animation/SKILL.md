---
name: minimax-h3-tiny-animation
description: Prompt engineering, multimodal syntax, subtle motion dynamics, and ComfyUI workflow architecture for MiniMax-H3-Tiny (17B/14B) video generation. Use when animating keyframes, creating I2V/Ref2VA motion loops without sound, or orchestrating local video diffusion.
---

# MiniMax-H3-Tiny Animation & Prompting Standard

This skill governs the prompt engineering, motion control, and ComfyUI execution for **MiniMax-H3-Tiny**—the structured-pruned (17B / 14B) multimodal video-audio diffusion model based on MiniMax-H3 Ref2VA.

---

## 1. Model Architecture & Local Checkpoints

| Component | Checkpoint File | Recommended Precision | Role |
|---|---|---|---|
| **DiT Model (Standard)** | `minimax_h3_ref2va_pruned_int8_convrot.safetensors` | INT8 ConvRot (~20.9 GB) | 50 steps (~26.5 min on 8GB VRAM) | Base pruned DiT |
| **DiT Model (Few-Step)** | `minimax_h3_tiny_17b_fewstep_ref2va_int8_convrot.safetensors` | INT8 ConvRot (~16.8 GB) | **6 steps (~3.47 min on 8GB VRAM)** | **Recommended (7.65x faster)** |
| **Text Encoder** | `qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors` | NVFP4/AWQ (~15.7 GB) | — | Multimodal visual-text encoder |
| **Video VAE** | `minimax_h3_video_vae_fp16.safetensors` | FP16 (~5.2 GB) | 3D Causal Spatiotemporal Video VAE |
| **Audio VAE** | `minimax_h3_audio_vae_fp32.safetensors` | FP32 (~605 MB) | BigVGAN audio encoder/decoder |

### Key Hardware Requirements:
- **Sampling:** 50 steps (default for standard checkpoints) or 6 steps (few-step checkpoints via `H3TinyFewStepSigmas`).
- **Guidance:** Strict `BasicGuider` at **CFG 1.0**. MiniMax-H3 operates on flow matching with single-branch conditioning; CFG > 1.0 causes color clipping and severe latent instability.
- **Triton INT8 Patch:** Loaded via `ComfyUI-MiniMax-H3-Tiny` (`patch_triton_int8()`) to avoid int32 row-overflow memory corruption on high token counts.

---

## 2. Multimodal Prompt Architecture (Mandatory Syntax)

MiniMax-H3 strictly requires a structured multi-part schema. Free-form comma-separated tags or standard SDXL negative prompt branches are **prohibited**.

### Mandatory 3-Block Layout for Ref2VA / I2V:

```text
For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.

integrated_multimodal_description: [Shot 1] <Action, camera motion, and visual progression description...>
overall_soundscape: N/A
non_diegetic_music: N/A
```

### Syntax Rules:
1. **Reference Declaration:** Opening line must explicitly declare `<Picture 1>` from `[Shot 1]`.
2. **Shot Timeline:** `[Shot 1]` starts at `0.00s` without timestamp prefix. Cuts require explicit timestamps (e.g. `[Shot 2] At 00:03.500...`).
3. **Didactic 1-Action + 5W Plain-Language Rule:** Regardless of visual style, animate only the **single most important action** of the beat, simplifying the narrative into a clear visual. Describe that action with the applicable **Who, What, How, When, Where** questions using **specific, common/everyday language** (avoiding abstract metaphors or technical jargon) so MiniMax-H3 interprets the motion accurately.
3. **Silent Mode Mandate:** For silent animations or tactile Remotion underlays:
   - `overall_soundscape: N/A`
   - `non_diegetic_music: N/A`
   *(Do NOT describe audio or music when silent video is requested).*
4. **Textless, Numberless & Chart-Free Mandate:** For Sundiall/editorial explainer clips, NEVER include text, numbers, digits, percentages, or data charts in MiniMax prompts. All typography, numbers, and animated charts are rendered programmatically in Remotion. Spoken lines `<d>...</d>` are omitted in silent mode.

---

## 3. Action-Driven Motion & Compositional Anchoring (Anti-Drift)

When animating technical diagrams, Bauhaus compositions, or scientific documentary keyframes:

### The 5 Principles of Beat-Aligned Motion:
1. **Beat-Context Main Action (Mandatory):** Every `minimax_prompt` MUST animate the **main action happening in that beat's narration**, grounded in the scene's context rather than generic passive breathing alone.
2. **Geometric Translation (No Jargon / No Proper Nouns):** Diffusion models and VAEs do not recognize proper nouns or technical jargon (e.g., *NIST, FIPS, quantum, AI neural, cryptographic*). Always **translate the beat's concept into plain geometric and physical descriptions** of what is visually moving on screen (e.g., *"a thin red needle weaving between intersecting straight lines and spheres toward a golden key"*, *"amber jagged waves pulsing from a cable"*).
3. **Compositional Anchoring:** Explicitly command that the primary background layout and framing from `<Picture 1>` remain locked in place while the main action unfolds:
   > *"The layout, orthogonal grid, and graphic composition shown in <Picture 1> remain strictly locked in place as [main beat action] occurs."*
4. **Physical Realism & Micro-Physics:** Pair the main causal action with believable physical motion:
   - *Mechanical / Causal:* Sliding locks, rotating gears, opening vaults, flowing cable pulses, swapping components.
   - *Thermal / Electrical:* Rhythmic pulsing glows, radiating heatwaves, subtle LED/indicator blinks, glowing circuit traces.
   - *Camera:* Subtle push-in (`slow zoom-in`), gentle macro drifting, steady cinematic hold.
5. **No Morphing or Hallucinated Geometry:** Never allow the model to replace or deform diagrams into realistic chaotic objects. Reinforce the flat/editorial/technical paper-cutout style in the shot description.
6. **Duration & Frame Quantization:** Frame count must snap to `17k + 5` at 24fps:
   - **124 frames** = ~5.17 seconds (Standard explainer beat duration).
   - **73 frames** = ~3.04 seconds (Fast transition beat).

---

## 4. Prompt Template for Editorial Science Explainers

```text
For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.

integrated_multimodal_description: [Shot 1] Editorial technical illustration in 9:16 vertical format. The server rack and orthogonal grid structure from <Picture 1> remain perfectly stationary in the center. The red circular indicator at the core pulses with a rhythmic, breathing thermal glow. Faint red heat distortion shimmers subtly along the surface of the server. The camera maintains a steady macro lock with an imperceptible, microscopic push-in.
overall_soundscape: N/A
non_diegetic_music: N/A
```

---

## 5. ComfyUI Graph Architecture

```mermaid
graph TD
    A["LoadDiffusionModel / H3TinyFewStepLoader<br/>(minimax_h3_ref2va_pruned_int8_convrot)"] --> G["BasicGuider<br/>(model + positive)"]
    B["CLIPLoader<br/>(qwen3vl_32b_minimax_h3_nvfp4_awq, type: minimax)"] --> E["MiniMaxH3ReferenceToVideo<br/>(prompt, width, height, length)"]
    C["VAELoader<br/>(minimax_h3_video_vae_fp16)"] --> E
    D["VAELoader<br/>(minimax_h3_audio_vae_fp32)"] --> E
    REF["LoadImage<br/>(beat-XX.png)"] --> E
    
    E -->|"conditioning"| G
    E -->|"latent"| S["SamplerCustomAdvanced"]
    
    G --> S
    NOISE["RandomNoise"] --> S
    KSAMPLER["KSamplerSelect (euler)"] --> S
    SCHED["BasicScheduler / H3TinyFewStepSigmas<br/>(steps: 50, simple)"] --> S
    
    S --> VDEC["VAEDecode (Video VAE)"]
    C --> VDEC
    VDEC --> SAVE["SaveAnimatedWEBP / SaveImage / VHS_VideoCombine"]
```

---

## 6. Timing & Benchmark Guidelines

- **Resolution:** 576×1024 or 768×1344 (Divisible by 32).
- **Batch Size:** 1.
- **Estimated Inferences (RTX 4090 / H100):**
  - INT8 ConvRot 50 steps (124 frames): ~90–140 seconds per beat.
  - Few-step (6 steps): ~15–25 seconds per beat.
- **Silent Outputs:** When outputting final silent clips for Remotion timelines, strip any silent dummy audio track with ffmpeg (`-an`) to conserve disk space.

---

## 7. Sundiall Motion Rhythm: 3-Phase Timing & Conservative Retiming

To bridge the duration gap between fixed MiniMax animations (124 frames = ~5.16s @ 24fps) and longer voiceover narrations (9s–20s) **without repetitive loops**:

### A. The Anti-Loop Mandate
- **NEVER loop background video clips.** Repetitive cyclical motion (e.g. rockets launching multiple times or solar panels unfolding repeatedly) degrades documentary credibility.

### B. 3-Phase Beat Timing Structure
Each beat distributes its duration across 3 distinct editorial phases:
1. **Phase 1: Entry / Initial Hold (1.0 to 2.0s)**
   - Displays **Frame 0** (keyframe state) while narration introduces the concept.
   - Kept visually active via subtle Ken Burns drift (`scale: 1.00 -> 1.015`) and stop-motion analog paper grain at 15fps.
2. **Phase 2: Physical Action / MiniMax Clip**
   - Triggers the MiniMax animation (cloning, heat expansion, wing unfolding, orbital ascent).
   - In long beats (>10s), motion is slowed down to **0.5x speed** (`setpts=2.0*PTS`, ~10.33s of physical motion).
3. **Phase 3: Editorial Hold & Continuous Subtle Push-In (Remaining audio duration)**
   - Holds the **Final Frame** (fully transformed state).
   - **Continuous Slow Zoom:** The zoom must NEVER jump in a short window (e.g. 30 frames). It MUST interpolate smoothly and continuously across the ENTIRE remaining duration until `beat.duration` (`(beatLocalFrame - holdStart) / remainingFrames`), with a subtle delta (e.g. `1.00 -> 1.05` to `1.06`).
   - Priority shifts entirely to Remotion floating paper cards, data axes, and timed subtitles.

### C. Trapezoidal Smooth Velocity Curve (Ramp-Up -> Cruise at 0.5x -> Ramp-Down)
To eliminate hard cuts, frame skips, or jarring transitions between static keyframes and video playback:
1. **Mathematical Ramp Formula:**
   - $T_{total}$: total duration of the beat (frames @ 30fps).
   - $T_{cruise}$: duration of the source video played at cruise speed (0.5x = 310 frames for long beats, 0.75x = 206 frames for short beats).
   - $T_{ramp} = (T_{total} - T_{cruise}) / 2$: duration allocated equally to smooth acceleration and deceleration.
2. **Sinusoidal Velocity Integration:**
   - Velocity starts at $v(0) = 0$ (completely still at Frame 0).
   - Smooth sinusoidal ramp-up over $T_{ramp}$ to cruise speed $v_{peak}$.
   - Steady cruise at $v_{peak}$ across $[T_{ramp}, T_{total} - T_{ramp}]$.
   - Smooth sinusoidal ramp-down over $T_{ramp}$ to $v(T_{total}) = 0$ (settling smoothly on Final Frame 123).
3. **Single Continuous Layer:**
   - Pre-render the velocity-ramped video via sub-frame interpolation (`Image.blend`).
   - Remotion plays a single, unbroken `<OffthreadVideo>` for the entire duration of the beat with ZERO conditional layer swaps (`<Img>` vs `<Video>`), completely eliminating dropped frames or jumps.

### D. Anti-Collision Typography & Pills Rule
- **Unified Flow Layout:** Hero titles and upper-middle concept pills must NEVER use disconnected hardcoded absolute tops (e.g. `top: 130` and `top: 330`), which cause overlapping when titles break into 2–3 lines.
- **Strict Constraint:** Wrap Category Tag, Hero Title, Subtitle, and Concept Pills in a single unified flex-column container (`gap: 20px`). The pills automatically adjust their vertical position below the title regardless of font size or line wrapping.

---

### E. Workspace Project Standard: Accelerated Action Prompting & Continuous Velocity Interpolation
*(Scoped strictly to this workspace project — not a global mandate for external projects)*
1. **Beat-Action Alignment Mandate (Always Describe the Beat's Action):**
   - Every `minimax_prompt` MUST explicitly describe the physical or visual **action that happens in that beat** (matching the beat's narration and narrative progression), anchoring the initial keyframe `<Picture 1>` (`beat-XX.png`), never generic idle breathing.
2. **Prompt for Complete Dynamic Transformation (Cámara Rápida):**
   - In MiniMax-H3-Tiny (17B FewStep), write prompts describing a decisive, full-arc physical or mechanical evolution across the 124 frames (5.16s), e.g. "rapidly deploys colossal geometric radiator wings, unfolding decisively and continuously outward in an accelerated mechanical sequence".
3. **Post-Processing Velocity Curve ($T_{ramp} = (T_{total} - T_{cruise}) / 2$):**
   - Stretch the 124-frame clip across the full voiceover duration (10s–20s) using the trapezoidal speed curve via `generate_ramped_clips.py`.
   - Starts at zero velocity (still keyframe), accelerates smoothly (ramp-up), cruises at constant speed (0.5x), and decelerates smoothly to zero velocity (still final frame) with sub-frame blending.
   - Remotion renders a single unbroken `<OffthreadVideo>` for the full beat duration, completely avoiding dropped frames, layer-switch jumps, and optical-flow warping.
