"""CLI helper to publish a rendered documentary project to YouTube.

Usage:
    python shared/scripts/publish_youtube.py --slug sci-spacex-datacenters-orbita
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
from shared.editorial_bot.youtube_publisher import upload_video_to_youtube


async def _run(slug: str, privacy: str) -> None:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    gemini_client = genai.Client(api_key=api_key) if api_key else None

    async def _progress(pct: int) -> None:
        print(f"Upload progress: {pct}%", flush=True)

    result = await upload_video_to_youtube(
        slug=slug,
        privacy_status=privacy,
        gemini_client=gemini_client,
        on_progress=_progress,
    )
    print("\n=== PUBLICADO ===")
    print(f"Canal:   {result['channel_name']} ({result['channel_handle']})")
    print(f"Título:  {result['title']}")
    print(f"URL:     {result['url']}")
    print(f"Studio:  {result['studio_url']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Publicar video renderizado en YouTube")
    parser.add_argument("--slug", required=True, help="Slug del proyecto (ej. sci-spacex-datacenters-orbita)")
    parser.add_argument("--privacy", default="public", choices=["public", "unlisted", "private"])
    args = parser.parse_args()
    asyncio.run(_run(args.slug, args.privacy))


if __name__ == "__main__":
    main()
