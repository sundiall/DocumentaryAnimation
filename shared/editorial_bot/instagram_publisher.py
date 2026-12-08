"""Instagram Graph API (Resumable Reels Upload) publisher for ConTechsto Studios."""

import asyncio
import json
import logging
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Optional

import requests

from .config import CREDENTIALS_DIR, GEMINI_MODEL, PROJECTS_DIR
from .youtube_publisher import (
    _build_verified_sources_block,
    _normalize_source_line,
    _verify_description_urls,
    detect_locale_from_slug,
)

logger = logging.getLogger("editorial_bot.instagram")

GRAPH_API_VERSION = "v21.0"
GRAPH_BASE_URL = f"https://graph.facebook.com/{GRAPH_API_VERSION}"
IG_CREDENTIALS_FILE = CREDENTIALS_DIR / "instagram_credentials.json"
IG_STAGING_BUCKET = os.getenv("IG_STAGING_BUCKET", "contechsto-ig-staging-506220").strip()

INSTAGRAM_ACCOUNTS: Dict[str, Dict[str, str]] = {
    "pt_br": {
        "name": "ConTechsto Studios - Brasil",
        "handle": "@contechstobr",
        "language": "pt-BR",
        "flag": "🇧🇷",
    },
    "en_us": {
        "name": "ConTechsto Studios",
        "handle": "@contechsto",
        "language": "en-US",
        "flag": "🇺🇸",
    },
    "es_mx": {
        "name": "ConTechsto Studios - MX",
        "handle": "@contechstomx",
        "language": "es-MX",
        "flag": "🇲🇽",
    },
}


def _load_ig_credentials_map() -> Dict[str, Dict[str, str]]:
    """Load Instagram credentials from JSON file with .env fallback per locale."""
    data: Dict[str, Dict[str, str]] = {}
    if IG_CREDENTIALS_FILE.exists():
        try:
            raw = json.loads(IG_CREDENTIALS_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data = raw
        except Exception as e:
            logger.warning(f"Failed to parse {IG_CREDENTIALS_FILE}: {e}")

    for locale in INSTAGRAM_ACCOUNTS:
        entry = dict(data.get(locale) or {})
        env_prefix = f"IG_{locale.upper()}"
        ig_user_id = str(entry.get("ig_user_id") or os.getenv(f"{env_prefix}_USER_ID", "")).strip()
        access_token = str(entry.get("access_token") or os.getenv(f"{env_prefix}_ACCESS_TOKEN", "")).strip()
        data[locale] = {
            "ig_user_id": ig_user_id,
            "access_token": access_token,
        }
    return data


def get_instagram_credentials(locale: str) -> Dict[str, str]:
    """Return {ig_user_id, access_token} for the given locale or raise FileNotFoundError."""
    if locale not in INSTAGRAM_ACCOUNTS:
        raise ValueError(f"Unsupported Instagram locale: {locale}")
    creds = _load_ig_credentials_map().get(locale, {})
    if not creds.get("ig_user_id") or not creds.get("access_token"):
        acc = INSTAGRAM_ACCOUNTS[locale]
        raise FileNotFoundError(
            f"Credenciales de Instagram no configuradas para {locale} ({acc['handle']}). "
            f"Configura {IG_CREDENTIALS_FILE} o las variables IG_{locale.upper()}_USER_ID / IG_{locale.upper()}_ACCESS_TOKEN."
        )
    return creds


def has_valid_instagram_credentials(locale: str) -> bool:
    """Return True if ig_user_id and access_token are present for the locale."""
    if locale not in INSTAGRAM_ACCOUNTS:
        return False
    creds = _load_ig_credentials_map().get(locale, {})
    return bool(creds.get("ig_user_id") and creds.get("access_token"))


async def generate_instagram_caption(
    beats_data: Dict[str, Any],
    locale: str,
    gemini_client: Any = None,
) -> str:
    """Generate localized Instagram Reels caption with verified source URLs (<= 2200 chars)."""
    verified_sources_block = await _build_verified_sources_block(beats_data, locale)
    raw_title = (beats_data.get("title") or "ConTechsto Studios").strip()

    def _fallback_caption() -> str:
        narrations = [b.get("subtitle", "").strip() for b in beats_data.get("beats", []) if b.get("subtitle")]
        summary = " ".join(narrations[:3]) or raw_title
        parts = [f"🔬 {raw_title}", summary]
        if verified_sources_block:
            parts.append(verified_sources_block)
        else:
            raw_sources = [_normalize_source_line(s) for s in (beats_data.get("sources") or []) if str(s).strip()]
            if raw_sources:
                parts.append("Sources:\n" + "\n".join(f"• {s}" for s in raw_sources))
        parts.append("#ConTechsto #Science #Tech #Documentary #Reels")
        return "\n\n".join(parts).strip()[:2200]

    if gemini_client is None:
        return await _verify_description_urls(_fallback_caption())

    acc = INSTAGRAM_ACCOUNTS[locale]
    lang_label = {
        "pt_br": "Português do Brasil (pt-BR)",
        "en_us": "English (en-US)",
        "es_mx": "Español de México (es-MX)",
    }[locale]
    beats_summary = "\n".join(
        f"- {b.get('title', '')}: {b.get('narration', '')}"
        for b in beats_data.get("beats", [])
    )

    prompt = (
        f"You are the Instagram Reels strategist for {acc['name']} ({acc['handle']}).\n"
        f"Write a punchy Reels caption strictly in {lang_label}.\n\n"
        f"ORIGINAL TITLE: {raw_title}\n"
        f"SCRIPT BEATS:\n{beats_summary}\n\n"
        "Return ONLY valid JSON with keys:\n"
        '  "hook": string (1 short attention-grabbing opening line),\n'
        '  "summary": string (2 concise sentences with the key takeaway, NO URLs, NO hashtags),\n'
        '  "hashtags": string (5 relevant hashtags space-separated).\n'
    )

    try:
        from google.genai import types

        resp = await asyncio.to_thread(
            lambda: gemini_client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.4,
                ),
            )
        )
        data = json.loads(resp.text)
        if isinstance(data, list) and data:
            data = data[0]
        if not isinstance(data, dict):
            raise ValueError(f"Unexpected JSON type: {type(data)}")

        hook = str(data.get("hook") or raw_title).strip()
        summary = str(data.get("summary") or "").strip()
        hashtags = str(data.get("hashtags") or "#ConTechsto #Science #Tech").strip()
        if len(summary) < 15:
            raise ValueError("Gemini returned empty/too-short summary")

        parts = [hook, summary]
        if verified_sources_block:
            parts.append(verified_sources_block)
        parts.append(hashtags)
        return "\n\n".join(parts).strip()[:2200]
    except Exception as e:
        logger.warning(f"Gemini Instagram caption fallback for {locale}: {e}")
        return await _verify_description_urls(_fallback_caption())


def _resumable_reel_upload_sync(
    creds: Dict[str, str],
    video_path: Path,
    caption: str,
    account_cfg: Dict[str, str],
    progress_cb: Optional[Callable[[int], None]] = None,
) -> Dict[str, Any]:
    """Stage MP4 in temporary GCS bucket, publish Reel via video_url, then delete staged object."""
    ig_user_id = creds["ig_user_id"]
    token = creds["access_token"]
    gcloud_bin = shutil.which("gcloud")
    if not gcloud_bin:
        raise RuntimeError("gcloud CLI no encontrado en PATH para subir al bucket temporal GCS.")

    object_name = f"ig_staging/{ig_user_id}_{int(time.time())}.mp4"
    gcs_uri = f"gs://{IG_STAGING_BUCKET}/{object_name}"
    public_url = f"https://storage.googleapis.com/{IG_STAGING_BUCKET}/{object_name}"

    if progress_cb:
        progress_cb(10)

    # Step 1: Upload MP4 to temporary GCS staging bucket
    cp_proc = subprocess.run(
        [gcloud_bin, "storage", "cp", str(video_path), gcs_uri, "--quiet"],
        capture_output=True,
        text=True,
        timeout=180,
    )
    if cp_proc.returncode != 0:
        raise RuntimeError(f"Error subiendo MP4 a GCS ({gcs_uri}): {cp_proc.stderr.strip()}")

    try:
        if progress_cb:
            progress_cb(40)

        # Step 2: Create Reel container pointing to public GCS URL
        init_resp = requests.post(
            f"{GRAPH_BASE_URL}/{ig_user_id}/media",
            data={
                "media_type": "REELS",
                "video_url": public_url,
                "caption": caption,
                "share_to_feed": "true",
                "access_token": token,
            },
            timeout=30,
        )
        init_data = init_resp.json()
        if not init_resp.ok or "id" not in init_data:
            raise RuntimeError(f"Error creando contenedor IG: {init_data}")

        container_id = init_data["id"]

        if progress_cb:
            progress_cb(55)

        # Step 3: Poll container processing status while Meta ingests from GCS
        deadline = time.monotonic() + 240
        status_code = "IN_PROGRESS"
        while time.monotonic() < deadline:
            status_resp = requests.get(
                f"{GRAPH_BASE_URL}/{container_id}",
                params={"fields": "status_code,status", "access_token": token},
                timeout=20,
            )
            status_data = status_resp.json()
            status_code = status_data.get("status_code", "")
            if status_code == "FINISHED":
                break
            if status_code in ("ERROR", "EXPIRED"):
                raise RuntimeError(f"Procesamiento IG falló ({status_code}): {status_data}")
            time.sleep(5)
        else:
            raise TimeoutError(f"Timeout esperando procesamiento de Reel en Instagram (último estado: {status_code})")

        if progress_cb:
            progress_cb(85)

        # Step 4: Publish container
        pub_resp = requests.post(
            f"{GRAPH_BASE_URL}/{ig_user_id}/media_publish",
            data={"creation_id": container_id, "access_token": token},
            timeout=30,
        )
        pub_data = pub_resp.json()
        if not pub_resp.ok or "id" not in pub_data:
            raise RuntimeError(f"Error publicando Reel en Instagram: {pub_data}")

        media_id = pub_data["id"]
    finally:
        # Always remove temporary staged MP4 from GCS to keep bucket empty
        subprocess.run(
            [gcloud_bin, "storage", "rm", gcs_uri, "--quiet"],
            capture_output=True,
            text=True,
            timeout=60,
        )

    # Step 5: Fetch permalink
    permalink = f"https://www.instagram.com/{account_cfg['handle'].lstrip('@')}/"
    try:
        perm_resp = requests.get(
            f"{GRAPH_BASE_URL}/{media_id}",
            params={"fields": "permalink", "access_token": token},
            timeout=15,
        )
        if perm_resp.ok:
            permalink = perm_resp.json().get("permalink") or permalink
    except Exception:
        pass

    if progress_cb:
        progress_cb(100)

    return {
        "media_id": media_id,
        "container_id": container_id,
        "url": permalink,
        "caption": caption,
        "account_name": account_cfg["name"],
        "account_handle": account_cfg["handle"],
    }


async def upload_reel_to_instagram(
    slug: str,
    gemini_client: Any = None,
    on_progress: Optional[Callable[[int], Awaitable[None]]] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """Generate localized caption and publish rendered MP4 as an Instagram Reel."""
    project_dir = PROJECTS_DIR / slug
    receipt_path = project_dir / "instagram_publish.json"
    if receipt_path.exists() and not force:
        try:
            existing = json.loads(receipt_path.read_text(encoding="utf-8"))
            if existing.get("media_id") and existing.get("url"):
                existing["already_published"] = True
                return existing
        except Exception:
            pass

    beats_path = project_dir / "beats.json"
    if not beats_path.exists():
        raise FileNotFoundError(f"beats.json no encontrado en {project_dir}")

    video_path = project_dir / "renders" / "final_opt.mp4"
    if not video_path.exists():
        video_path = project_dir / "renders" / "final.mp4"
    if not video_path.exists():
        raise FileNotFoundError(f"Video final.mp4 no encontrado en {project_dir / 'renders'}")

    locale = detect_locale_from_slug(slug)
    account_cfg = INSTAGRAM_ACCOUNTS[locale]
    creds = get_instagram_credentials(locale)

    beats_data = json.loads(beats_path.read_text(encoding="utf-8"))
    caption = await generate_instagram_caption(beats_data, locale, gemini_client=gemini_client)

    loop = asyncio.get_running_loop()

    def _sync_progress(pct: int) -> None:
        if on_progress is not None:
            asyncio.run_coroutine_threadsafe(on_progress(pct), loop)

    result = await asyncio.to_thread(
        _resumable_reel_upload_sync,
        creds,
        video_path,
        caption,
        account_cfg,
        _sync_progress if on_progress else None,
    )
    result["locale"] = locale
    result["slug"] = slug
    result["published_at"] = datetime.now(timezone.utc).isoformat()

    receipt_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result
