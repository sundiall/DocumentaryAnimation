# DocumentaryAnimation (ConTechsto Studios)

Code and orchestration logic for automated Vox-style vertical documentary shorts (9:16), multi-locale transcreation (`pt_br`, `en_us`, `es_mx`), Remotion compilation, Telegram editorial bot, and YouTube / Instagram publishing.

> **Logic-only repository:** Media assets (`shared/assets/`), generated projects (`projects/`), third-party cloned tools (`tools/`), credentials (`shared/credentials/`, `.env`), and runtime logs are intentionally excluded via `.gitignore`.

## Structure

- `AGENTS.md`: Studio rules, visual standards, and git hygiene.
- `.agents/skills/`: Custom agent skills for documentary direction, collage prompts, maps, and motion graphics.
- `shared/editorial_bot/`: Telegram editorial bot, dynamic project compiler, and YouTube/Instagram publishers.
- `shared/scripts/`: CLI automation (`scaffold_project.py`, `generate_voiceover.py`, `render_documentary.py`, `auth_youtube.py`, `publish_youtube.py`, `publish_instagram.py`).
- `scripts/`: Windows daemon & tray management (`manage_bot.ps1`, `bot_tray.ps1`).
- `tests/`: Regression tests.
- `ATTRIBUTIONS.md`: Credits and licenses for all upstream skill/tool repositories.

## Setup

1. Copy `.env.example` to `.env` and fill in your API keys / bot tokens.
2. Place OAuth client secrets (`youtube_client_secrets.json`) and Instagram credentials in `shared/credentials/`, then authenticate YouTube channels:
   ```powershell
   python shared/scripts/auth_youtube.py --all
   ```
3. Clone the upstream toolkits listed in [ATTRIBUTIONS.md](ATTRIBUTIONS.md) into `tools/`.
