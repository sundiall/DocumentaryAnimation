import datetime
import html
import json
import os
import time
import functions_framework
import requests
from google.cloud import storage

GRAPH_BASE_URL = "https://graph.facebook.com/v21.0"
BUCKET_NAME = os.getenv("IG_STAGING_BUCKET", "contechsto-ig-staging-506220").strip()


def _notify_telegram(text: str) -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"},
            timeout=15,
        )
    except Exception:
        pass


def _parse_dt(iso_str: str) -> datetime.datetime:
    dt = datetime.datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(datetime.timezone.utc)


def _publish_reel(ig_user_id: str, access_token: str, video_url: str, caption: str) -> str:
    create_resp = requests.post(
        f"{GRAPH_BASE_URL}/{ig_user_id}/media",
        data={
            "media_type": "REELS",
            "video_url": video_url,
            "caption": caption,
            "share_to_feed": "true",
            "access_token": access_token,
        },
        timeout=60,
    )
    if create_resp.status_code >= 400:
        raise RuntimeError(f"IG container error: {create_resp.text}")
    creation_id = create_resp.json()["id"]

    for _ in range(36):
        time.sleep(5)
        st = requests.get(
            f"{GRAPH_BASE_URL}/{creation_id}",
            params={"fields": "status_code,status", "access_token": access_token},
            timeout=30,
        ).json()
        code = st.get("status_code", "")
        if code == "FINISHED":
            break
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"IG processing failed ({code}): {st}")
    else:
        raise TimeoutError("IG container polling timed out after 180s")

    pub_resp = requests.post(
        f"{GRAPH_BASE_URL}/{ig_user_id}/media_publish",
        data={"creation_id": creation_id, "access_token": access_token},
        timeout=60,
    )
    if pub_resp.status_code >= 400:
        raise RuntimeError(f"IG publish error: {pub_resp.text}")
    return pub_resp.json()["id"]


def _is_youtube_public(video_id: str) -> bool:
    if not video_id:
        return False
    try:
        resp = requests.get(
            f"https://www.youtube.com/watch?v={video_id}",
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=15,
        )
        return '"playabilityStatus":{"status":"OK"' in resp.text
    except Exception:
        return False


def _process_youtube_notifications(bucket, now_utc: datetime.datetime) -> tuple:
    yt_processed, yt_skipped = [], []
    for blob in bucket.list_blobs(prefix="scheduled_yt/"):
        if not blob.name.endswith(".json"):
            continue
        job = json.loads(blob.download_as_text(encoding="utf-8"))
        job_id = job.get("job_id") or blob.name
        if job.get("status") != "pending":
            continue
        pub_at = _parse_dt(job["publish_at"])
        if pub_at > now_utc:
            yt_skipped.append({"job_id": job_id, "publish_at": job["publish_at"]})
            continue

        video_id = job.get("video_id", "")
        is_pub = False
        for attempt in range(4):
            if _is_youtube_public(video_id):
                is_pub = True
                break
            if attempt < 3:
                time.sleep(5)

        if not is_pub:
            yt_skipped.append({"job_id": job_id, "reason": "still_private_or_processing"})
            continue

        job["status"] = "published"
        job["published_at"] = now_utc.isoformat()
        pub_blob = bucket.blob(f"published_yt/{blob.name.split('/')[-1]}")
        pub_blob.upload_from_string(json.dumps(job, ensure_ascii=False, indent=2), content_type="application/json")
        blob.delete()
        yt_processed.append({"job_id": job_id, "video_id": video_id})

        slug_label = job.get("slug") or job_id
        locale = job.get("locale", "")
        url = job.get("url") or f"https://youtube.com/shorts/{video_id}"
        _notify_telegram(
            f"☁️🚀 <b>Publicado desde la nube (YouTube)</b>\n"
            f"• <b>Proyecto:</b> <code>{html.escape(str(slug_label))}</code> (<code>{html.escape(str(locale))}</code>)\n"
            f"• <b>URL:</b> {html.escape(str(url))}"
        )
    return yt_processed, yt_skipped


@functions_framework.http
def ig_release_worker(request):
    creds_raw = os.getenv("IG_CREDENTIALS_JSON", "{}")
    creds_map = json.loads(creds_raw)
    client = storage.Client()
    bucket = client.bucket(BUCKET_NAME)

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    processed, skipped_future, errors = [], [], []

    for blob in bucket.list_blobs(prefix="scheduled/"):
        if not blob.name.endswith(".json"):
            continue
        job = json.loads(blob.download_as_text(encoding="utf-8"))
        job_id = job.get("job_id") or blob.name
        if job.get("status") != "pending":
            continue

        pub_at = _parse_dt(job["publish_at"])
        if pub_at > now_utc:
            skipped_future.append({"job_id": job_id, "publish_at": job["publish_at"]})
            continue

        locale = job.get("locale", "pt_br")
        loc_creds = creds_map.get(locale, {})
        ig_user_id = loc_creds.get("ig_user_id") or loc_creds.get("user_id")
        access_token = loc_creds.get("access_token")
        if not ig_user_id or not access_token:
            err_msg = f"Missing IG credentials for {locale}"
            errors.append({"job_id": job_id, "error": err_msg})
            _notify_telegram(
                f"☁️❌ <b>Error en nube (IG)</b>\n• <b>Job:</b> <code>{html.escape(str(job_id))}</code>\n• <code>{html.escape(err_msg)}</code>"
            )
            continue

        try:
            media_id = _publish_reel(ig_user_id, access_token, job["video_url"], job["caption"])
            job["status"] = "published"
            job["media_id"] = media_id
            job["published_at"] = now_utc.isoformat()

            # Archive receipt and delete staging MP4 + scheduled JSON
            pub_blob = bucket.blob(f"published/{blob.name.split('/')[-1]}")
            pub_blob.upload_from_string(json.dumps(job, ensure_ascii=False, indent=2), content_type="application/json")
            mp4_blob_name = job.get("mp4_blob")
            if mp4_blob_name:
                bucket.blob(mp4_blob_name).delete()
            blob.delete()
            processed.append({"job_id": job_id, "locale": locale, "media_id": media_id})
            slug_label = job.get("slug") or job_id
            _notify_telegram(
                f"☁️🚀 <b>Publicado desde la nube (IG)</b>\n"
                f"• <b>Proyecto:</b> <code>{html.escape(str(slug_label))}</code> (<code>{html.escape(str(locale))}</code>)\n"
                f"• <b>Media ID:</b> <code>{html.escape(str(media_id))}</code>"
            )
        except Exception as e:
            errors.append({"job_id": job_id, "error": str(e)})
            _notify_telegram(
                f"☁️❌ <b>Error publicando desde la nube (IG)</b>\n"
                f"• <b>Job:</b> <code>{html.escape(str(job_id))}</code>\n"
                f"• <code>{html.escape(str(e)[:400])}</code>"
            )

    yt_processed, yt_skipped = _process_youtube_notifications(bucket, now_utc)

    return json.dumps(
        {
            "processed": processed,
            "skipped_future": skipped_future,
            "errors": errors,
            "yt_processed": yt_processed,
            "yt_skipped": yt_skipped,
        },
        ensure_ascii=False,
    ), 200, {"Content-Type": "application/json"}
