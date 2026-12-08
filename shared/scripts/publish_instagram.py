"""CLI helper to publish a rendered documentary project to Instagram Reels.

Usage:
    python shared/scripts/publish_instagram.py --slug sci-spacex-datacenters-orbita
"""

import argparse
import asyncio
import os
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from google import genai
from shared.editorial_bot.instagram_publisher import upload_reel_to_instagram


async def _run(slug: str, force: bool) -> None:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    gemini_client = genai.Client(api_key=api_key) if api_key else None

    async def _progress(pct: int) -> None:
        print(f"Instagram upload progress: {pct}%", flush=True)

    result = await upload_reel_to_instagram(
        slug=slug,
        gemini_client=gemini_client,
        on_progress=_progress,
        force=force,
    )
    print("\n=== PUBLICADO EN INSTAGRAM ===")
    print(f"Cuenta: {result['account_name']} ({result['account_handle']})")
    print(f"URL:    {result['url']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Publicar video renderizado en Instagram Reels")
    parser.add_argument("--slug", required=True, help="Slug del proyecto (ej. sci-spacex-datacenters-orbita)")
    parser.add_argument("--force", action="store_true", help="Forzar republicación aunque exista instagram_publish.json")
    args = parser.parse_args()
    asyncio.run(_run(args.slug, args.force))


if __name__ == "__main__":
    main()
