import asyncio
import datetime
import json
import logging
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from .config import PROJECTS_DIR
from .instagram_publisher import IG_STAGING_BUCKET, generate_instagram_caption
from .youtube_publisher import detect_locale_from_slug, update_youtube_schedule

logger = logging.getLogger("cloud_queue")
BRAZIL_TZ = ZoneInfo("America/Sao_Paulo")


def _gcloud_bin() -> str:
    g = shutil.which("gcloud")
    if not g:
        raise RuntimeError("gcloud CLI no encontrado en PATH.")
    return g


def _brt_noon_to_utc_iso(date_iso: str) -> str:
    dt_brt = datetime.datetime.fromisoformat(f"{date_iso}T12:00:00").replace(tzinfo=BRAZIL_TZ)
    return dt_brt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _make_job_id(slug: str) -> str:
    return slug.replace("/", "__")


def _gcs_run(args: List[str], timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run([_gcloud_bin(), "storage", *args, "--quiet"], capture_output=True, text=True, timeout=timeout)


def _upload_json_sync(data: Dict[str, Any], gcs_uri: str, timeout: int = 60) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tf:
        json.dump(data, tf, ensure_ascii=False, indent=2)
        tmp_path = tf.name
    try:
        r = _gcs_run(["cp", tmp_path, gcs_uri], timeout=timeout)
        if r.returncode != 0:
            raise RuntimeError(f"Error subiendo JSON a {gcs_uri}: {r.stderr.strip()}")
    finally:
        Path(tmp_path).unlink(missing_ok=True)


async def enqueue_yt_release(
    slug: str,
    schedule_date_iso: str,
    yt_result: Dict[str, Any],
) -> Dict[str, Any]:
    """Uploads lightweight YouTube tracking JSON to gs://IG_STAGING_BUCKET/scheduled_yt/ for cloud notifications."""
    job_id = _make_job_id(slug)
    locale = yt_result.get("locale") or detect_locale_from_slug(slug)
    job = {
        "job_id": job_id,
        "slug": slug,
        "locale": locale,
        "video_id": yt_result.get("video_id", ""),
        "url": yt_result.get("url", ""),
        "title": yt_result.get("title", ""),
        "channel_handle": yt_result.get("channel_handle", ""),
        "publish_at": yt_result.get("publish_at") or _brt_noon_to_utc_iso(schedule_date_iso),
        "status": "pending",
        "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }
    json_uri = f"gs://{IG_STAGING_BUCKET}/scheduled_yt/{job_id}.json"
    await asyncio.to_thread(_upload_json_sync, job, json_uri, 60)
    return job


async def enqueue_ig_release(
    slug: str,
    schedule_date_iso: str,
    gemini_client: Any = None,
) -> Dict[str, Any]:
    """Uploads final.mp4 + job JSON to gs://IG_STAGING_BUCKET/scheduled/ for Cloud Scheduler IG release."""
    project_dir = PROJECTS_DIR / slug
    beats_path = project_dir / "beats.json"
    if not beats_path.exists():
        raise FileNotFoundError(f"beats.json no encontrado en {project_dir}")

    video_path = project_dir / "renders" / "final.mp4"
    if not video_path.exists():
        video_path = project_dir / "renders" / "final_opt.mp4"
    if not video_path.exists():
        raise FileNotFoundError(f"Video final.mp4 no encontrado en {project_dir / 'renders'}")

    beats_data = json.loads(beats_path.read_text(encoding="utf-8"))
    locale = detect_locale_from_slug(slug)
    caption = await generate_instagram_caption(beats_data, locale, gemini_client=gemini_client)

    job_id = _make_job_id(slug)
    mp4_blob = f"scheduled/{job_id}.mp4"
    json_blob = f"scheduled/{job_id}.json"
    mp4_uri = f"gs://{IG_STAGING_BUCKET}/{mp4_blob}"
    json_uri = f"gs://{IG_STAGING_BUCKET}/{json_blob}"
    public_url = f"https://storage.googleapis.com/{IG_STAGING_BUCKET}/{mp4_blob}"
    publish_at = f"{schedule_date_iso}T12:00:00-03:00"

    def _upload_sync():
        r1 = _gcs_run(["cp", str(video_path), mp4_uri], timeout=240)
        if r1.returncode != 0:
            raise RuntimeError(f"Error subiendo MP4 a {mp4_uri}: {r1.stderr.strip()}")
        job = {
            "job_id": job_id,
            "slug": slug,
            "locale": locale,
            "caption": caption,
            "mp4_blob": mp4_blob,
            "video_url": public_url,
            "publish_at": publish_at,
            "status": "pending",
            "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tf:
            json.dump(job, tf, ensure_ascii=False, indent=2)
            tmp_path = tf.name
        try:
            r2 = _gcs_run(["cp", tmp_path, json_uri], timeout=60)
            if r2.returncode != 0:
                raise RuntimeError(f"Error subiendo JSON a {json_uri}: {r2.stderr.strip()}")
        finally:
            Path(tmp_path).unlink(missing_ok=True)
        return job

    return await asyncio.to_thread(_upload_sync)


def list_cloud_queue() -> List[Dict[str, Any]]:
    """Lists all pending scheduled IG jobs in gs://IG_STAGING_BUCKET/scheduled/."""
    res = _gcs_run(["ls", f"gs://{IG_STAGING_BUCKET}/scheduled/*.json"], timeout=30)
    if res.returncode != 0 or not res.stdout.strip():
        return []
    jobs: List[Dict[str, Any]] = []
    for uri in res.stdout.splitlines():
        uri = uri.strip()
        if not uri.endswith(".json"):
            continue
        cat = _gcs_run(["cat", uri], timeout=20)
        if cat.returncode == 0 and cat.stdout.strip():
            try:
                jobs.append(json.loads(cat.stdout))
            except Exception:
                pass
    jobs.sort(key=lambda j: j.get("publish_at", ""))
    return jobs


def _matching_jobs(slug_or_job_id: str) -> List[Dict[str, Any]]:
    norm = _make_job_id(slug_or_job_id.strip())
    base = norm.split("__locales__")[0]
    return [
        j for j in list_cloud_queue()
        if j.get("job_id") == norm or j.get("slug") == slug_or_job_id or j.get("job_id", "").startswith(f"{base}__") or j.get("job_id") == base
    ]


def reschedule_cloud_release(slug_or_job_id: str, new_date_iso: str) -> Dict[str, Any]:
    """Updates publish_at in GCS scheduled JSONs and YouTube publishAt without re-uploading MP4s."""
    matches = _matching_jobs(slug_or_job_id)
    new_brt = f"{new_date_iso}T12:00:00-03:00"
    new_utc = _brt_noon_to_utc_iso(new_date_iso)
    ig_updated, yt_updated = [], []

    for job in matches:
        job["publish_at"] = new_brt
        json_uri = f"gs://{IG_STAGING_BUCKET}/scheduled/{job['job_id']}.json"
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tf:
            json.dump(job, tf, ensure_ascii=False, indent=2)
            tmp_path = tf.name
        try:
            r = _gcs_run(["cp", tmp_path, json_uri], timeout=30)
            if r.returncode == 0:
                ig_updated.append(job["slug"])
        finally:
            Path(tmp_path).unlink(missing_ok=True)

        yt_res = update_youtube_schedule(job["slug"], new_publish_at=new_utc, cancel=False)
        if yt_res.get("ok"):
            yt_updated.append(job["slug"])

    # Also try base + locales for YT even if IG wasn't queued
    if not matches:
        base_slug = slug_or_job_id.split("/locales/")[0]
        for s in [base_slug, f"{base_slug}/locales/en_us", f"{base_slug}/locales/es_mx"]:
            yt_res = update_youtube_schedule(s, new_publish_at=new_utc, cancel=False)
            if yt_res.get("ok"):
                yt_updated.append(s)

    _clean_yt_tracking(yt_updated, new_utc=new_utc)
    return {"new_publish_at": new_brt, "ig_updated": ig_updated, "yt_updated": yt_updated}


def cancel_cloud_release(slug_or_job_id: str) -> Dict[str, Any]:
    """Deletes scheduled IG JSON+MP4 from GCS and reverts YouTube scheduled publishAt to private."""
    matches = _matching_jobs(slug_or_job_id)
    ig_cancelled, yt_cancelled = [], []

    for job in matches:
        jid = job["job_id"]
        _gcs_run(["rm", f"gs://{IG_STAGING_BUCKET}/scheduled/{jid}.json"], timeout=30)
        if job.get("mp4_blob"):
            _gcs_run(["rm", f"gs://{IG_STAGING_BUCKET}/{job['mp4_blob']}"], timeout=30)
        ig_cancelled.append(job["slug"])
        yt_res = update_youtube_schedule(job["slug"], cancel=True)
        if yt_res.get("ok"):
            yt_cancelled.append(job["slug"])

    if not matches:
        base_slug = slug_or_job_id.split("/locales/")[0]
        for s in [base_slug, f"{base_slug}/locales/en_us", f"{base_slug}/locales/es_mx"]:
            yt_res = update_youtube_schedule(s, cancel=True)
            if yt_res.get("ok"):
                yt_cancelled.append(s)

    _clean_yt_tracking(yt_cancelled, delete=True)
    return {"ig_cancelled": ig_cancelled, "yt_cancelled": yt_cancelled}


def _clean_yt_tracking(slugs: List[str], new_utc: Optional[str] = None, delete: bool = False) -> None:
    """Updates or deletes scheduled_yt/<job_id>.json in GCS."""
    for s in slugs:
        jid = _make_job_id(s)
        uri = f"gs://{IG_STAGING_BUCKET}/scheduled_yt/{jid}.json"
        if delete:
            _gcs_run(["rm", uri], timeout=20)
        elif new_utc:
            cat = _gcs_run(["cat", uri], timeout=20)
            if cat.returncode == 0 and cat.stdout.strip():
                try:
                    data = json.loads(cat.stdout)
                    data["publish_at"] = new_utc
                    _upload_json_sync(data, uri, timeout=30)
                except Exception as exc:
                    logger.warning(f"Failed updating scheduled_yt for {s}: {exc}")


def is_slug_in_cloud_ig(slug: str) -> bool:
    """
    Returns True if slug has a pending (scheduled/) or completed (published/) IG job in GCS.
    Fail-safe: if gcloud fails due to network/auth issues, returns True so local bot never double-publishes.
    """
    jid = _make_job_id(slug)
    for folder in ("scheduled", "published"):
        try:
            r = _gcs_run(["ls", f"gs://{IG_STAGING_BUCKET}/{folder}/{jid}.json"], timeout=15)
        except Exception as exc:
            logger.warning(f"gcloud check failed for {slug} ({exc}); assuming cloud-managed.")
            return True
        if r.returncode == 0 and r.stdout.strip():
            return True
        err_lower = (r.stderr or "").lower()
        if "matched no objects" not in err_lower and "not found" not in err_lower and r.returncode != 0:
            logger.warning(f"gcloud ls error for {slug} ({r.stderr.strip()}); assuming cloud-managed.")
            return True
    return False


def sync_cloud_ig_receipt(slug: str) -> bool:
    """If published/<job_id>.json exists in GCS and instagram_publish.json is missing locally, syncs it."""
    target_dir = PROJECTS_DIR / slug
    local_file = target_dir / "instagram_publish.json"
    if local_file.exists():
        return True
    jid = _make_job_id(slug)
    uri = f"gs://{IG_STAGING_BUCKET}/published/{jid}.json"
    try:
        r = _gcs_run(["cat", uri], timeout=20)
    except Exception:
        return False
    if r.returncode != 0 or not r.stdout.strip():
        return False
    try:
        data = json.loads(r.stdout)
        target_dir.mkdir(parents=True, exist_ok=True)
        local_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    except Exception:
        return False
