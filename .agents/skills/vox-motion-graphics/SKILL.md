---
name: vox-motion-graphics
description: Programmatic Remotion components and motion graphics in the Vox aesthetic: paper textures, hand-drawn marker highlights, boiling grain overlays, bar chart races, animated counters, and editorial lower-thirds.
---

# Vox Motion Graphics & Remotion Toolkit

Provides ready-to-render React/Remotion components replicating the tactile, editorial look of Vox videos.

---

## Core Components (Located in `tools/vox-styled-reels/remotion/components/`)

### 1. `PaperTexture.tsx`
Procedural SVG fractal noise (`feTurbulence`) with low-frequency fiber simulation:
```tsx
<svg style={{ position: "absolute", inset: 0, opacity: 0.18, mixBlendMode: "multiply", pointerEvents: "none" }}>
  <filter id="paper-texture">
    <feTurbulence type="fractalNoise" baseFrequency="0.012 0.02" numOctaves={4} seed={42} stitchTiles="stitch" />
    <feColorMatrix type="saturate" values="0" />
  </filter>
  <rect width="100%" height="100%" filter="url(#paper-texture)" />
</svg>
```

### 2. `MarkerText.tsx`
Hand-drawn felt-tip highlighter with frame boiling and slight sag:
```tsx
<MarkerText 
  text="ESTO CAMBIÓ TODO" 
  marked={true} 
  frame={frame} 
  fontSize={48} 
  drawProgress={drawProgress} 
/>
```

### 3. `GrainOverlay.tsx`
12fps boiling film grain layered over the render to break digital perfection.

### 4. Floating Paper Shadow & Tactile Cutouts
Every card or container must look like a physical sheet of paper hovering above the collage:
```tsx
export const FLOATING_PAPER_SHADOW = 
  "0 28px 56px -12px rgba(0,0,0,0.58), 0 14px 28px -8px rgba(0,0,0,0.38), 0 4px 10px rgba(0,0,0,0.22)";

// Apply to paper cards along with subtle rotation (-0.4° to +0.4°) and tape strips
<div style={{
  background: "#faf6ee",
  border: "2px solid rgba(60, 50, 40, 0.4)",
  borderRadius: 6,
  padding: "20px 24px",
  boxShadow: FLOATING_PAPER_SHADOW,
  transform: "rotate(-0.3deg)",
  position: "relative",
}}>
  <Tape style={{ top: -10, left: 30 }} rotate={-4} width={110} />
  ...
</div>
```

### 5. `ChartAnimation` (from `tools/data-animation-skills`)
- Drive every bar/line purely from `useCurrentFrame()` — never from internal timers or CSS transitions.
- Bar chart races: Map data via `d3-scale`, interpolate values, and apply `spring` on rank transitions.

---

## Rules of Frame-Accurate Video & Scene Synchronization

1. **Pure Functions of Frame**: Never use `setTimeout`, `setInterval`, or CSS keyframe transitions inside video components.
2. **Deterministic Output**: At frame $F$, the component must render identical pixels every time.
3. **Sound Sync**: Marker draw sound effect plays at frame 0 of the `drawProgress` animation.
4. **Zero Hidden Animations (Overlay Sync Protocol)**:
   When a beat starts with a flash transition card (`BeatTransitionCard`) covering the viewport (frames 0 to 45):
   - The underlying scene container MUST fade in between frames 35 and 45: `opacity: interpolate(frame, [35, 45], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" })`.
   - All internal motions, dial odometers, vector shifts, and spring pops MUST be computed using `activeFrame = Math.max(0, frame - 45)`.
   - Never allow counters or vector arrows to animate unseen behind an overlay card.
5. **No Faint Preview Cards**:
   Cards must never sit at faint opacity (`0.15` or light gray) before their spoken cue. They must remain completely invisible (`opacity: 0`), transitioning in with solid contrast only when called out by the narrator.
6. **Frame 0 Header State**:
   The primary beat header must be at `scale(1)` and visible at the top from frame 0. Never spring-pop a header from scale 0 if it leaves secondary cards alone in the viewport.
