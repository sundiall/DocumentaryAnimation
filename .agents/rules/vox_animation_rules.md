# Reglas de Producción de Animación Documental Estilo Vox

Este conjunto de reglas rige la producción sistemática y consistente de documentales cortos animados con la estética editorial y collage de Vox en este workspace.

---

## 1. Aislamiento Estricto por Proyecto (`projects/<slug>/`)

- Cada documental corto debe habitar exclusivamente en su propio directorio dentro de `projects/<slug>/`.
- Estructura obligatoria de cada proyecto:
  ```text
  projects/<slug>/
    ├── beats.json        <-- Fuente de verdad (tiempos, guión, prompts, movimientos)
    ├── script.md         <-- Investigación, fuentes bibliográficas y notas de redacción
    ├── assets/           <-- Material histórico, fotos de archivo y recortes
    ├── keyframes/        <-- Pósters collage generados (16:9 documental o 9:16 reels)
    ├── audio/            <-- Locución por beat (beat-01.mp3), efectos de sonido, BGM
    ├── clips/            <-- Clips animados (Remotion o video model)
    └── renders/          <-- Ensamblaje final de video (final.mp4)
  ```
- **Prohibido mezclar**: Nunca colocar archivos de un documental en la raíz del workspace ni en carpetas de otros proyectos.

---

## 2. Anatomía del Guión y Beats Narrativos

- **Hook de Entrada (≤ 3 Segundos)**: El Beat 1 debe capturar la atención de inmediato con una pregunta provocadora, un dato contraintuitivo o una paradoja.
- **Alternancia de Cámaras**: Beats adyacentes nunca repiten el mismo movimiento de cámara (ej. `zoom_in` -> `pan_right` -> `tilt_down` -> `static_payoff`).
- **Densidad de Beats**:
  - Shorts / Reels (30s): 6–8 beats.
  - Explicativos estándar (60s): 10–12 beats.
  - Mini-documentales (3–5 min): 16–24 beats.

---

## 3. Fórmula Obligatoria de Prompts para Collage (5 Partes)

Cada cartel o keyframe debe construirse con la estructura de 5 bloques:
1. **Style Block (idéntico en cada beat)**:
   `Mixed-media hand-cut PAPER COLLAGE, editorial zine style. Torn and scissor-cut paper edges, scotch tape on corners, halftone print dots, newspaper clippings, paper-stencil shapes, real paper drop shadows. Figures are PRINTED-texture cut-outs of real archival imagery, NOT CGI, NOT 3D render, keep authentic print grain, paper fiber imperfections. High-contrast.`
2. **Scene**: Descrita explícitamente como piezas recortadas separadas con sombras proyectadas reales (`Layered paper cut-outs: {sujeto}, {documento}, {flecha marcador}; clear edges and real drop shadows`).
3. **Background**: Un color plano y audaz por beat (`on a bold flat vibrant crimson paper background`).
4. **Mandato Sin Texto ni Números (Remotion First)**: Prohibido incluir texto, titulares, letras, dígitos, números, porcentajes o gráficas con datos en los prompts de imagen (FLUX) o video (MiniMax). Aunque el guion hablado contenga cifras, todos los números, textos y gráficas animadas se renderizan exclusivamente por código en Remotion.
5. **Tech**: `16:9` o `9:16`, `2k resolution`.

---

## 4. Cadencia Gráfica a 12 FPS (12fps Stutter Rule)

- La base cinematográfica y el audio corren fluidos a 24fps.
- Toda animación gráfica (mapas, rutas, chinchetas, resaltadores de texto, tarjetas de datos) debe cuantizarse a **12fps** (`Math.floor(frame / 2) * 2`).
- Esto produce la estética artesanal, deliberada y no sintética de infografía editorial.

---

## 5. Diseño Sonoro Táctil y Ducking

- Cada cambio de plano/beat debe anclarse con un efecto sonoro táctil: rasgado de papel (`paper tear`), chasquido de cinta adhesiva (`tape snap`), trazo de marcador (`marker squeak`) o sonido de proyector/cámara.
- La música de fondo debe atenuarse (ducking) automáticamente a **-18dB / -20dB** durante los segmentos de voz en off para garantizar inteligibilidad cristalina.
