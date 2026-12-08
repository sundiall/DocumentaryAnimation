"""Interactive OAuth2 setup for ConTechsto Studios YouTube channels.

Usage:
    python shared/scripts/auth_youtube.py --locale pt_br
    python shared/scripts/auth_youtube.py --locale en_us
    python shared/scripts/auth_youtube.py --locale es_mx
    python shared/scripts/auth_youtube.py --all
"""

import argparse
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from shared.editorial_bot.config import CREDENTIALS_DIR
from shared.editorial_bot.youtube_publisher import (
    YOUTUBE_CHANNELS,
    YOUTUBE_CLIENT_SECRETS,
    YOUTUBE_SCOPES,
    get_token_path,
)


def authenticate_locale(locale: str) -> None:
    cfg = YOUTUBE_CHANNELS[locale]
    if not YOUTUBE_CLIENT_SECRETS.exists():
        print(f"\n[ERROR] No se encontró {YOUTUBE_CLIENT_SECRETS}")
        print("Descarga tu OAuth 2.0 Client ID (Desktop app) desde Google Cloud Console")
        print(f"y guárdalo en:\n  {YOUTUBE_CLIENT_SECRETS}\n")
        sys.exit(1)

    CREDENTIALS_DIR.mkdir(parents=True, exist_ok=True)
    print(f"\n=== Autenticando {cfg['flag']} {cfg['name']} ({cfg['handle']}) [{locale}] ===")
    print("En el navegador, selecciona la cuenta/canal de YouTube correspondiente a este idioma.\n")

    flow = InstalledAppFlow.from_client_secrets_file(str(YOUTUBE_CLIENT_SECRETS), YOUTUBE_SCOPES)
    creds = flow.run_local_server(port=0, prompt="consent select_account")

    youtube = build("youtube", "v3", credentials=creds, cache_discovery=False)
    resp = youtube.channels().list(part="snippet", mine=True).execute()
    items = resp.get("items", [])
    if items:
        snippet = items[0]["snippet"]
        actual_title = snippet.get("title", "?")
        actual_handle = snippet.get("customUrl", "?")
        print(f"Canal autenticado: {actual_title} ({actual_handle})")
        if cfg["handle"].lower() != actual_handle.lower():
            print(f"[AVISO] Esperado {cfg['handle']}, pero se autenticó {actual_handle}.")
    else:
        print("[AVISO] No se pudo leer el snippet del canal (verifica que la cuenta tenga canal de YouTube).")

    token_path = get_token_path(locale)
    token_path.write_text(creds.to_json(), encoding="utf-8")
    print(f"Token guardado en: {token_path}\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Autenticar canales de YouTube para ConTechsto Studios")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--locale", choices=list(YOUTUBE_CHANNELS.keys()), help="Canal a autenticar")
    group.add_argument("--all", action="store_true", help="Autenticar los 3 canales secuencialmente")
    args = parser.parse_args()

    locales = list(YOUTUBE_CHANNELS.keys()) if args.all else [args.locale]
    for loc in locales:
        authenticate_locale(loc)


if __name__ == "__main__":
    main()
