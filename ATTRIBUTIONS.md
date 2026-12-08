# Attributions & Third-Party Credits

This repository contains the orchestration logic, automation scripts, editorial bot, and custom skill definitions for **DocumentaryAnimation**.

All external animation engines, skill libraries, and model wrappers used under `tools/` are excluded from this repository via `.gitignore` and belong to their respective authors. Below are the upstream repositories, licenses, and attributions:

| Local Path (`tools/`) | Upstream Repository | Author / Organization | License |
|---|---|---|---|
| `tools/antialgorithm` | [mankidev/antialgorithm](https://github.com/mankidev/antialgorithm) | mankidev | MIT License |
| `tools/data-animation-skills` | [iart-ai/data-animation-skills](https://github.com/iart-ai/data-animation-skills) | iart.ai | MIT License |
| `tools/explainer-video-skills` | [iart-ai/explainer-video-skills](https://github.com/iart-ai/explainer-video-skills) | iart.ai | MIT License |
| `tools/map-animation-skills` | [iart-ai/map-animation-skills](https://github.com/iart-ai/map-animation-skills) | iart.ai | MIT License |
| `tools/motion-skills` | [iart-ai/motion-skills](https://github.com/iart-ai/motion-skills) | iart.ai | MIT License |
| `tools/MiniMax-H3-Tiny` | [fuyi25/MiniMax-H3-Tiny](https://github.com/fuyi25/MiniMax-H3-Tiny) | fuyi25 | Apache License 2.0 |
| `tools/vox-ai-motion-graphics-generator` | [Anil-matcha/vox-ai-motion-graphics-generator](https://github.com/Anil-matcha/vox-ai-motion-graphics-generator) | Anil-matcha | See upstream repo |
| `tools/vox-director` | [Alisa0808/vox-director](https://github.com/Alisa0808/vox-director) | Alisa Qian (`Alisa0808`) | MIT License |
| `tools/vox-styled-reels` | [htlin222/vox-styled-reels](https://github.com/htlin222/vox-styled-reels) | htlin222 | See upstream repo |

## Local Skill & Workflow Integrations

The custom skills in `.agents/skills/` (`vox-documentary-director`, `vox-paper-collage`, `vox-editorial-map`, `vox-motion-graphics`, `vox-creative-orchestrator`, `minimax-h3-tiny-animation`, `mobile-video-accessibility`, `sundiall-visual-identity`) orchestrate and extend the upstream toolkits listed above.
