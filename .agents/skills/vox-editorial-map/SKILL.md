---
name: vox-editorial-map
description: Build Vox-style animated editorial maps with routes, pin drops, region highlights, camera pans, and the signature 12fps graphic stutter cadence. Use for geographical explainer beats, historical territorial changes, supply chains, and flight paths.
---

# Vox Editorial Map Engine

Generates data-driven, graphic animated maps imitating Vox's iconic cartography style.

---

## The Signature 12fps Stutter Cadence

The most recognizable trait of Vox map animations is animating the graphic overlay at **12fps inside a 24fps composition**:
- Base footage / background camera pan runs at 24fps (smooth).
- Graphic overlays (route drawing, pin drops, country highlights, labels) step at 12fps.
- **Why?** It reads as an intentional, hand-crafted infographic rather than sterile computer rendering.

### Remotion Implementation
```typescript
import { useCurrentFrame, useVideoConfig, interpolate } from "remotion";

const frame = useCurrentFrame();
const { fps } = useVideoConfig();

// Snap frame to 12fps step
const STEP = Math.max(1, Math.round(fps / 12)); // 2 at 24fps
const f = Math.floor(frame / STEP) * STEP;       // use `f` for all graphic overlays

// Animated route progress
const routeProgress = interpolate(f, [0, 48], [0, 1], { extrapolateRight: "clamp" });
```

---

## Vector Maps (GeoJSON + SVG)

Uses `d3-geo` projections to map coordinates to screen pixels:

```typescript
import { geoMercator, geoPath } from "d3-geo";

const W = 1920, H = 1080;
const projection = geoMercator().fitSize([W, H], geojson);
const toPath = geoPath(projection);
const [x, y] = projection([lng, lat]); // Pin coordinates
```

### Map Visual Vocabulary
- **Palette**: Dark slate ocean (`#0e1626`), muted beige/charcoal land (`#1f2937`), glowing route line (`#38bdf8` or vibrant yellow `#facc15`), drop-pin accent (`#ef4444`).
- **Texture**: Paper fiber overlay (`PaperTexture`) with `mix-blend-mode: multiply`.
- **Route Line**: Dashed stroke with `strokeDashoffset` animated to simulate pen drawing.
- **Labels**: High-contrast editorial bold sans-serif with subtle dark pill background (`rgba(15,23,42,0.85)`).
