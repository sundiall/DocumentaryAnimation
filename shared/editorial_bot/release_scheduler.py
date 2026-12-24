import datetime
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

logger = logging.getLogger("release_scheduler")

BRAZIL_TZ = ZoneInfo("America/Sao_Paulo")
RELEASE_HOUR = 12
RELEASE_MINUTE = 0


def now_brazil() -> datetime.datetime:
    return datetime.datetime.now(BRAZIL_TZ)


def _is_fully_published(project_dir: Path) -> Tuple[bool, bool]:
    """Returns (yt_published, ig_published) for a base project (or its locales)."""
    yt_ok = (project_dir / "youtube_publish.json").exists()
    ig_ok = (project_dir / "instagram_publish.json").exists()
    return yt_ok, ig_ok


def get_occupied_release_dates(projects_dir: Path, exclude_slug: Optional[str] = None) -> Set[str]:
    """Collects YYYY-MM-DD dates already reserved by scheduled or published projects."""
    occupied: Set[str] = set()
    if not projects_dir.exists():
        return occupied
    for p in projects_dir.iterdir():
        if not p.is_dir() or p.name == exclude_slug:
            continue
        beats_file = p / "beats.json"
        if not beats_file.exists():
            continue
        try:
            data = json.loads(beats_file.read_text(encoding="utf-8"))
        except Exception:
            continue
        sched = str(data.get("scheduled_release_date") or "").strip()
        if sched:
            occupied.add(sched)
        else:
            yt_ok, ig_ok = _is_fully_published(p)
            if yt_ok or ig_ok:
                cdate = str(data.get("creation_date") or "").strip()
                if cdate:
                    occupied.add(cdate)
    return occupied


def get_next_available_slot(
    projects_dir: Path,
    now: Optional[datetime.datetime] = None,
    exclude_slug: Optional[str] = None,
) -> str:
    """
    Returns the next available Mon-Fri 12:00 BRT release date (YYYY-MM-DD)
    not already occupied by another project.
    """
    ref = now or now_brazil()
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=BRAZIL_TZ)
    occupied = get_occupied_release_dates(projects_dir, exclude_slug=exclude_slug)

    candidate = ref.date()
    if ref.weekday() < 5 and (ref.hour, ref.minute) >= (RELEASE_HOUR, RELEASE_MINUTE):
        candidate += datetime.timedelta(days=1)

    for _ in range(365):
        if candidate.weekday() < 5:
            iso = candidate.isoformat()
            if iso not in occupied:
                return iso
        candidate += datetime.timedelta(days=1)
    return candidate.isoformat()


def assign_release_slot(
    project_dir: Path,
    slot_date: Optional[str] = None,
    projects_dir: Optional[Path] = None,
) -> Tuple[str, bool]:
    """
    Assigns `scheduled_release_date` and syncs `creation_date` in beats.json (and locales).
    Returns (slot_date, needs_rerender) where needs_rerender is True if creation_date changed
    while a final render already existed.
    """
    base_dir = project_dir
    if base_dir.parent.name == "locales":
        base_dir = base_dir.parent.parent

    p_root = projects_dir or base_dir.parent
    chosen_date = slot_date or get_next_available_slot(p_root, exclude_slug=base_dir.name)

    target_files = [base_dir / "beats.json"]
    locales_dir = base_dir / "locales"
    if locales_dir.exists():
        for loc in locales_dir.iterdir():
            if loc.is_dir() and (loc / "beats.json").exists():
                target_files.append(loc / "beats.json")

    date_changed = False
    for bf in target_files:
        if not bf.exists():
            continue
        data = json.loads(bf.read_text(encoding="utf-8"))
        old_cdate = str(data.get("creation_date") or "").strip()
        if old_cdate != chosen_date:
            date_changed = True
        data["creation_date"] = chosen_date
        data["scheduled_release_date"] = chosen_date
        data["scheduled_release_time"] = f"{RELEASE_HOUR:02d}:{RELEASE_MINUTE:02d}"
        data["scheduled_timezone"] = "America/Sao_Paulo"
        data.pop("release_cancelled", None)
        bf.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    has_render = (base_dir / "renders" / "final.mp4").exists()
    return chosen_date, bool(date_changed and has_render)


def mark_cloud_scheduled(project_dir: Path, enabled: bool = True) -> None:
    """Marks beats.json (and locales) as cloud-managed so local PC never auto-publishes them."""
    base_dir = project_dir.parent.parent if project_dir.parent.name == "locales" else project_dir
    targets = [base_dir / "beats.json"]
    locales_dir = base_dir / "locales"
    if locales_dir.exists():
        for loc in locales_dir.iterdir():
            if loc.is_dir() and (loc / "beats.json").exists():
                targets.append(loc / "beats.json")
    for bf in targets:
        if not bf.exists():
            continue
        data = json.loads(bf.read_text(encoding="utf-8"))
        if enabled:
            data["cloud_scheduled"] = True
        else:
            data.pop("cloud_scheduled", None)
        bf.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def get_due_releases(projects_dir: Path, now: Optional[datetime.datetime] = None) -> List[Dict[str, Any]]:
    """
    Returns scheduled projects whose release date is today (or earlier) and current BRT time >= 12:00
    on a weekday (Mon-Fri), and that are not yet published on both YT and IG.
    """
    ref = now or now_brazil()
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=BRAZIL_TZ)
    if ref.weekday() >= 5 or (ref.hour, ref.minute) < (RELEASE_HOUR, RELEASE_MINUTE):
        return []

    today_iso = ref.date().isoformat()
    due: List[Dict[str, Any]] = []
    if not projects_dir.exists():
        return due

    for p in sorted(projects_dir.iterdir()):
        if not p.is_dir():
            continue
        bf = p / "beats.json"
        if not bf.exists():
            continue
        try:
            data = json.loads(bf.read_text(encoding="utf-8"))
        except Exception:
            continue
        sched = str(data.get("scheduled_release_date") or "").strip()
        if not sched or sched > today_iso:
            continue
        if data.get("cloud_scheduled"):
            continue
        yt_ok, ig_ok = _is_fully_published(p)
        if yt_ok and ig_ok:
            continue
        cdate = str(data.get("creation_date") or "").strip()
        due.append({
            "slug": p.name,
            "scheduled_date": sched,
            "creation_date": cdate,
            "needs_rerender": cdate != sched,
            "yt_published": yt_ok,
            "ig_published": ig_ok,
        })
    return due


def get_schedule_overview(projects_dir: Path) -> List[Dict[str, Any]]:
    """Lists all unpublished or scheduled projects with their release slot & render/publish status."""
    items: List[Dict[str, Any]] = []
    if not projects_dir.exists():
        return items
    for p in sorted(projects_dir.iterdir(), reverse=True):
        if not p.is_dir():
            continue
        bf = p / "beats.json"
        if not bf.exists():
            continue
        try:
            data = json.loads(bf.read_text(encoding="utf-8"))
        except Exception:
            continue
        yt_ok, ig_ok = _is_fully_published(p)
        sched = str(data.get("scheduled_release_date") or "").strip()
        cdate = str(data.get("creation_date") or "").strip()
        if data.get("release_cancelled") and not sched:
            continue
        if yt_ok and ig_ok:
            continue
        items.append({
            "slug": p.name,
            "title": data.get("title", p.name),
            "scheduled_date": sched,
            "creation_date": cdate,
            "date_matches": bool(sched and cdate == sched),
            "has_render": (p / "renders" / "final.mp4").exists(),
            "yt_published": yt_ok,
            "ig_published": ig_ok,
        })
        if len(items) >= 10:
            break
    items.sort(key=lambda x: x["scheduled_date"] or "9999-99-99")
    return items



def cancel_release_slot(
    projects_dir: Path,
    slug: Optional[str] = None,
    slot_date: Optional[str] = None,
) -> List[str]:
    """
    Removes scheduled_release_date/time/timezone from matching projects (by slug or YYYY-MM-DD date),
    freeing the slot so the scheduler won't auto-publish them. Returns list of cancelled slugs.
    """
    cancelled: List[str] = []
    if not projects_dir.exists():
        return cancelled

    for p in sorted(projects_dir.iterdir()):
        if not p.is_dir():
            continue
        if slug and p.name != slug:
            continue
        bf = p / "beats.json"
        if not bf.exists():
            continue
        try:
            data = json.loads(bf.read_text(encoding="utf-8"))
        except Exception:
            continue
        sched = str(data.get("scheduled_release_date") or "").strip()
        if slot_date and sched != slot_date:
            continue
        if not sched and not slug:
            continue

        targets = [bf]
        locales_dir = p / "locales"
        if locales_dir.exists():
            for loc in locales_dir.iterdir():
                if loc.is_dir() and (loc / "beats.json").exists():
                    targets.append(loc / "beats.json")

        for tbf in targets:
            tdata = json.loads(tbf.read_text(encoding="utf-8"))
            tdata.pop("scheduled_release_date", None)
            tdata.pop("scheduled_release_time", None)
            tdata.pop("scheduled_timezone", None)
            tdata.pop("cloud_scheduled", None)
            tdata["release_cancelled"] = True
            tbf.write_text(json.dumps(tdata, ensure_ascii=False, indent=2), encoding="utf-8")

        cancelled.append(p.name)
    return cancelled
