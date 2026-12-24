"""YouTube Data API v3 publisher for ConTechsto Studios multi-channel Shorts."""

import asyncio
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Optional

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from .config import CREDENTIALS_DIR, GEMINI_MODEL, PROJECTS_DIR

logger = logging.getLogger("editorial_bot.youtube")

YOUTUBE_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]

YOUTUBE_CLIENT_SECRETS = CREDENTIALS_DIR / "youtube_client_secrets.json"

YOUTUBE_CHANNELS: Dict[str, Dict[str, str]] = {
    "pt_br": {
        "name": "ConTechsto Studios - Brasil",
        "handle": "@contechstobr",
        "language": "pt-BR",
        "audio_language": "pt-BR",
        "flag": "🇧🇷",
        "token_file": "youtube_token_pt_br.json",
    },
    "en_us": {
        "name": "ConTechsto Studios",
        "handle": "@contechsto",
        "language": "en",
        "audio_language": "en-US",
        "flag": "🇺🇸",
        "token_file": "youtube_token_en_us.json",
    },
    "es_mx": {
        "name": "ConTechsto Studios - MX",
        "handle": "@contechstomx",
        "language": "es-MX",
        "audio_language": "es-MX",
        "flag": "🇲🇽",
        "token_file": "youtube_token_es_mx.json",
    },
}


def detect_locale_from_slug(slug: str) -> str:
    """Infer channel locale ('pt_br', 'en_us', 'es_mx') from a project slug."""
    norm = slug.replace("\\", "/").lower().strip("/")
    if "/locales/en_us" in norm or norm.endswith(("/en_us", "-en", "-en_us")):
        return "en_us"
    if "/locales/es_mx" in norm or norm.endswith(("/es_mx", "-mx", "-es_mx")):
        return "es_mx"
    return "pt_br"


def get_token_path(locale: str) -> Path:
    if locale not in YOUTUBE_CHANNELS:
        raise ValueError(f"Unsupported YouTube locale: {locale}")
    return CREDENTIALS_DIR / YOUTUBE_CHANNELS[locale]["token_file"]


def has_valid_credentials(locale: str) -> bool:
    """Return True if a token file exists for the given locale."""
    return get_token_path(locale).exists()


def get_credentials(locale: str) -> Credentials:
    """Load and refresh OAuth2 credentials for the target YouTube channel."""
    token_path = get_token_path(locale)
    if not token_path.exists():
        raise FileNotFoundError(
            f"Token OAuth no encontrado para {locale} ({YOUTUBE_CHANNELS[locale]['handle']}). "
            f"Ejecuta: python shared/scripts/auth_youtube.py --locale {locale}"
        )

    creds = Credentials.from_authorized_user_file(str(token_path), YOUTUBE_SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        token_path.write_text(creds.to_json(), encoding="utf-8")

    if not creds.valid:
        raise RuntimeError(
            f"Token inválido para {locale}. Reautentica con: "
            f"python shared/scripts/auth_youtube.py --locale {locale}"
        )
    return creds


def _is_soft_404(html_head: str) -> bool:
    m = re.search(r"<title[^>]*>(.*?)</title>", html_head, re.IGNORECASE | re.DOTALL)
    if not m:
        return False
    title = m.group(1).lower()
    return any(
        marker in title
        for marker in (
            "404",
            "not found",
            "página não encontrada",
            "pagina nao encontrada",
            "página no encontrada",
            "page not found",
        )
    )


def _probe_url_sync(url: str, timeout: float = 8.0) -> Optional[str]:
    """Return final accessible URL if HTTP < 400 and no soft-404, else None."""
    if "news.google.com/" in url:
        from .news_curator import resolve_real_url_sync
        url = resolve_real_url_sync(url, timeout=timeout)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status >= 400:
                return None
            final_url = resp.geturl()
            chunk = resp.read(8192).decode("utf-8", errors="ignore")
            if _is_soft_404(chunk):
                return None
            return final_url
    except Exception:
        return None


def _is_generic_homepage_url(url: str) -> bool:
    """Return True when URL points only to a root homepage (no path and no query)."""
    try:
        parsed = urllib.parse.urlparse(url.strip())
        return parsed.path.strip("/") == "" and not parsed.query
    except Exception:
        return False


def _check_and_repair_url_sync(url: str) -> Optional[str]:
    """Verify URL is externally accessible (HTTP < 400, no soft-404) and not a generic root homepage."""
    if _is_generic_homepage_url(url):
        return None
    final_url = _probe_url_sync(url)
    if final_url and _is_generic_homepage_url(final_url):
        return None
    return final_url


async def _verify_description_urls(description: str) -> str:
    """Test every URL in description externally and repair/remove broken or soft-404 links."""
    urls = list(dict.fromkeys(re.findall(r"https?://[^\s)\]>]+", description)))
    if not urls:
        return description

    results = await asyncio.gather(*(asyncio.to_thread(_check_and_repair_url_sync, u) for u in urls))
    updated = description
    for orig, verified in zip(urls, results):
        if verified is None:
            logger.warning(f"Removing inaccessible/soft-404 source URL from description: {orig}")
            updated = re.sub(rf"^.*{re.escape(orig)}.*(?:\r?\n)?", "", updated, flags=re.MULTILINE).strip()
        elif verified != orig:
            updated = updated.replace(orig, verified)
    return updated


def _normalize_source_line(line: str) -> str:
    """Ensure domain references in a source line include a full https:// URL."""
    def _add_scheme(match: re.Match) -> str:
        token = match.group(0)
        return token if token.startswith(("http://", "https://")) else f"https://{token}"

    return re.sub(
        r"(?<!@)\b(?:https?://)?(?:[a-z0-9-]+\.)+(?:gov\.br|org\.br|ac\.uk|gov|org|edu|com|io|net|br|uk|mx)(?:/[^\s,)]*)?",
        _add_scheme,
        line,
        flags=re.IGNORECASE,
    )


def _fallback_metadata(beats_data: Dict[str, Any], locale: str) -> Dict[str, Any]:
    raw_title = (beats_data.get("title") or "ConTechsto Studios").strip()
    title = raw_title if "#shorts" in raw_title.lower() else f"{raw_title[:88].rstrip()} #Shorts"
    sources = [_normalize_source_line(s) for s in (beats_data.get("sources") or [])]
    sources_label = {
        "pt_br": "Fontes:",
        "en_us": "Sources:",
        "es_mx": "Fuentes:",
    }.get(locale, "Sources:")

    narrations = [b.get("subtitle", "").strip() for b in beats_data.get("beats", []) if b.get("subtitle")]
    summary = " ".join(narrations[:3])
    desc_parts = [summary] if summary else [raw_title]
    if sources:
        desc_parts.append(f"\n{sources_label}\n" + "\n".join(f"• {s}" for s in sources))
    desc_parts.append("\n#Shorts #ConTechsto")

    return {
        "title": title[:100],
        "description": "\n".join(desc_parts).strip()[:4900],
        "tags": ["Shorts", "ConTechsto", "Tech", "Science", "Documentary"],
    }


async def _build_verified_sources_block(beats_data: Dict[str, Any], locale: str) -> str:
    """Normalize and externally verify all specific (non-homepage) sources from beats.json."""
    raw_sources = [_normalize_source_line(s) for s in (beats_data.get("sources") or []) if str(s).strip()]
    source_url = (beats_data.get("source_url") or beats_data.get("source_link") or "").strip()
    if source_url and not any(source_url in s for s in raw_sources):
        orig_label = {
            "pt_br": "📰 Notícia original",
            "en_us": "📰 Original report",
            "es_mx": "📰 Noticia original",
        }.get(locale, "📰 Original report")
        raw_sources.insert(0, f"{orig_label} — {_normalize_source_line(source_url)}")
    if not raw_sources:
        return ""
    sources_label = {
        "pt_br": "Fontes:",
        "en_us": "Sources:",
        "es_mx": "Fuentes:",
    }.get(locale, "Sources:")
    bullets = "\n".join(f"• {s}" for s in raw_sources)
    verified = await _verify_description_urls(bullets)
    lines = [ln.strip() for ln in verified.splitlines() if ln.strip() and "http" in ln]
    if not lines:
        return ""
    return f"{sources_label}\n" + "\n".join(lines)


async def generate_seo_metadata(
    beats_data: Dict[str, Any],
    locale: str,
    gemini_client: Any = None,
) -> Dict[str, Any]:
    """Generate localized SEO title, description (preserving verified beats.json sources + #Shorts), and tags."""
    verified_sources_block = await _build_verified_sources_block(beats_data, locale)

    if gemini_client is None:
        fb = _fallback_metadata(beats_data, locale)
        fb["description"] = await _verify_description_urls(fb["description"])
        return fb

    ch = YOUTUBE_CHANNELS[locale]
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
        f"You are the YouTube Shorts strategist for {ch['name']} ({ch['handle']}).\n"
        f"Generate SEO metadata strictly in {lang_label}.\n\n"
        f"ORIGINAL TITLE: {beats_data.get('title', '')}\n"
        f"SCRIPT BEATS:\n{beats_summary}\n\n"
        "Return ONLY valid JSON with keys:\n"
        '  "title": string (<= 95 chars, punchy curiosity hook, include #Shorts at the end),\n'
        '  "summary": string (2-3 sentence engaging summary of the video, NO URLs, NO hashtags),\n'
        '  "hashtags": string (4 relevant hashtags space-separated, e.g. "#SpaceX #AI #Physics #DataCenters"),\n'
        '  "tags": array of 8-12 short keyword strings in the target language.\n'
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
            raise ValueError(f"Unexpected JSON type from Gemini: {type(data)}")

        title = str(data.get("title") or "").strip()
        summary = str(data.get("summary") or data.get("description") or "").strip()
        hashtags = str(data.get("hashtags") or "").strip()
        if len(title) < 8 or len(summary) < 20:
            raise ValueError("Gemini returned empty/too-short title or summary")

        if "#shorts" not in title.lower():
            title = f"{title[:90].rstrip()} #Shorts"

        desc_parts = [summary]
        if verified_sources_block:
            desc_parts.append(verified_sources_block)
        tag_line = "#Shorts" if "#shorts" in hashtags.lower() else f"#Shorts {hashtags}".strip()
        desc_parts.append(tag_line)

        return {
            "title": title[:100],
            "description": "\n\n".join(desc_parts).strip()[:4900],
            "tags": [str(t).strip() for t in (data.get("tags") or []) if str(t).strip()][:15],
        }
    except Exception as e:
        logger.warning(f"Gemini SEO metadata fallback for {locale}: {e}")
        fb = _fallback_metadata(beats_data, locale)
        fb["description"] = await _verify_description_urls(fb["description"])
        return fb


def _resumable_upload_sync(
    creds: Credentials,
    video_path: Path,
    metadata: Dict[str, Any],
    channel_cfg: Dict[str, str],
    privacy_status: str,
    progress_cb: Optional[Callable[[int], None]] = None,
    publish_at: Optional[str] = None,
) -> Dict[str, Any]:
    youtube = build("youtube", "v3", credentials=creds, cache_discovery=False)

    effective_privacy = "private" if publish_at else privacy_status
    status_obj: Dict[str, Any] = {
        "privacyStatus": effective_privacy,
        "selfDeclaredMadeForKids": False,
    }
    if publish_at:
        status_obj["publishAt"] = publish_at

    body = {
        "snippet": {
            "title": metadata["title"],
            "description": metadata["description"],
            "tags": metadata.get("tags", []),
            "categoryId": "28",  # Science & Technology
            "defaultLanguage": channel_cfg["language"],
            "defaultAudioLanguage": channel_cfg["audio_language"],
        },
        "status": status_obj,
    }

    media = MediaFileUpload(
        str(video_path),
        chunksize=4 * 1024 * 1024,
        resumable=True,
        mimetype="video/mp4",
    )

    request = youtube.videos().insert(
        part="snippet,status",
        body=body,
        media_body=media,
    )

    response = None
    last_reported = -1
    while response is None:
        status, response = request.next_chunk()
        if status and progress_cb:
            pct = int(status.progress() * 100)
            if pct - last_reported >= 20:
                last_reported = pct
                progress_cb(pct)

    video_id = response["id"]
    return {
        "video_id": video_id,
        "url": f"https://youtube.com/shorts/{video_id}",
        "studio_url": f"https://studio.youtube.com/video/{video_id}/edit",
        "title": metadata["title"],
        "description": metadata["description"],
        "tags": metadata.get("tags", []),
        "privacy_status": effective_privacy,
        "publish_at": publish_at,
        "channel_name": channel_cfg["name"],
        "channel_handle": channel_cfg["handle"],
    }


async def upload_video_to_youtube(
    slug: str,
    privacy_status: str = "public",
    gemini_client: Any = None,
    on_progress: Optional[Callable[[int], Awaitable[None]]] = None,
    force: bool = False,
    publish_at: Optional[str] = None,
) -> Dict[str, Any]:
    """Generate SEO metadata and upload a rendered project video to its YouTube channel."""
    project_dir = PROJECTS_DIR / slug
    receipt_path = project_dir / "youtube_publish.json"
    if receipt_path.exists() and not force:
        try:
            existing = json.loads(receipt_path.read_text(encoding="utf-8"))
            if existing.get("video_id") and existing.get("url"):
                existing["already_published"] = True
                return existing
        except Exception:
            pass

    beats_path = project_dir / "beats.json"
    if not beats_path.exists():
        raise FileNotFoundError(f"beats.json no encontrado en {project_dir}")

    video_path = project_dir / "renders" / "final.mp4"
    if not video_path.exists():
        video_path = project_dir / "renders" / "final_opt.mp4"
    if not video_path.exists():
        raise FileNotFoundError(f"Video final.mp4 no encontrado en {project_dir / 'renders'}")

    locale = detect_locale_from_slug(slug)
    channel_cfg = YOUTUBE_CHANNELS[locale]
    creds = get_credentials(locale)

    beats_data = json.loads(beats_path.read_text(encoding="utf-8"))
    metadata = await generate_seo_metadata(beats_data, locale, gemini_client=gemini_client)

    loop = asyncio.get_running_loop()

    def _sync_progress(pct: int) -> None:
        if on_progress is not None:
            asyncio.run_coroutine_threadsafe(on_progress(pct), loop)

    result = await asyncio.to_thread(
        _resumable_upload_sync,
        creds,
        video_path,
        metadata,
        channel_cfg,
        privacy_status,
        _sync_progress if on_progress else None,
        publish_at,
    )
    result["locale"] = locale
    result["slug"] = slug
    result["published_at"] = datetime.now(timezone.utc).isoformat()

    receipt_path = project_dir / "youtube_publish.json"
    receipt_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result


def update_youtube_schedule(slug: str, new_publish_at: Optional[str] = None, cancel: bool = False) -> Dict[str, Any]:
    """Updates or cancels a scheduled YouTube upload's publishAt via YouTube Data API v3."""
    project_dir = PROJECTS_DIR / slug
    receipt_path = project_dir / "youtube_publish.json"
    if not receipt_path.exists():
        return {"ok": False, "reason": "youtube_publish.json not found"}
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    video_id = receipt.get("video_id")
    if not video_id:
        return {"ok": False, "reason": "video_id missing"}
    locale = detect_locale_from_slug(slug)
    creds = get_credentials(locale)
    youtube = build("youtube", "v3", credentials=creds, cache_discovery=False)
    status_body: Dict[str, Any] = {"privacyStatus": "private", "selfDeclaredMadeForKids": False}
    if new_publish_at and not cancel:
        status_body["publishAt"] = new_publish_at
    youtube.videos().update(part="status", body={"id": video_id, "status": status_body}).execute()
    receipt["publish_at"] = None if cancel else new_publish_at
    receipt["privacy_status"] = "private"
    receipt_path.write_text(json.dumps(receipt, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "video_id": video_id, "publish_at": receipt["publish_at"]}
