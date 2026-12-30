#!/usr/bin/env python3
"""
Compiles project data from projects/<slug>/beats.json and audio/ into a dynamic
payload for Remotion: tools/vox-styled-reels/remotion/active_project_data.json.
Guarantees 100% project isolation and zero overlay/text bleed between projects.
"""

import datetime
import json
import logging
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("project_compiler")

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
PROJECTS_DIR = ROOT_DIR / "projects"
REMOTION_DIR = ROOT_DIR / "tools" / "vox-styled-reels"


def get_audio_duration_seconds(audio_path: Path) -> float:
    """Gets audio duration in seconds using ffprobe."""
    if not audio_path.exists():
        return 12.0
    try:
        cmd = [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(audio_path.resolve())
        ]
        out = subprocess.check_output(cmd, stderr=subprocess.DEVNULL).decode("utf-8").strip()
        val = float(out)
        if val > 0.5:
            return val
    except Exception as e:
        logger.warning(f"Could not probe audio duration for {audio_path}: {e}")
    return 12.0


def extract_footer_and_sources(slug: str, beats_data: Dict[str, Any], script_text: str) -> Dict[str, Any]:
    """Extracts or deduces institutional sources and short footer bar text."""
    # Check if project defines explicit footer or sources
    if "footer" in beats_data:
        explicit_sources = beats_data.get("sources", [])
        return {
            "sources": explicit_sources,
            "footer": beats_data["footer"]
        }

    explicit_sources = beats_data.get("sources", [])
    lang_val = beats_data.get("language", "").lower()
    slug_l = slug.lower()
    is_spanish = "es" in lang_val or "-es" in slug_l or "-mx" in slug_l or "/es_mx" in slug_l
    is_english = "en" in lang_val or "-en" in slug_l or "-us" in slug_l or "/en_us" in slug_l

    if explicit_sources:
        prefix = "FUENTES:" if is_spanish else ("SOURCES:" if is_english else "FONTES:")
        import re as _re
        clean_footer = " • ".join([
            _re.split(r"\s*[—:]\s*https?://|—", s)[0]
            .strip()
            .replace("🏛️", "").replace("🧬", "").replace("🔬", "").replace("🏥", "").replace("📋", "").replace("🚀", "").replace("📡", "")
            .strip()
            for s in explicit_sources
        ])
        return {
            "sources": explicit_sources,
            "footer": f"{prefix} {clean_footer}"
        }

    # Generic fallback when beats.json has no explicit sources
    if is_spanish:
        sources = ["🔬 Publicaciones Científicas y Técnicas Primarias"]
        footer = "FUENTES: INVESTIGACIÓN CIENTÍFICA Y TÉCNICA"
    elif is_english:
        sources = ["🔬 Primary Scientific & Engineering Publications"]
        footer = "SOURCES: PRIMARY SCIENTIFIC & ENGINEERING DATA"
    else:
        sources = ["🔬 Publicações Científicas e Técnicas Primárias"]
        footer = "FONTES: DADOS CIENTÍFICOS E DE ENGENHARIA"

    return {"sources": sources, "footer": footer}


def extract_concept_pills(beat: Dict[str, Any]) -> List[str]:
    """Extracts technical concept pills from beat metadata or derives clean generic ones from title/subtitle."""
    if "pills" in beat and isinstance(beat["pills"], list) and len(beat["pills"]) >= 1:
        raw = beat["pills"][:3]
        return [p["text"] if isinstance(p, dict) else str(p) for p in raw]

    title = beat.get("title", "").strip()
    subtitle = beat.get("subtitle", "").strip()

    pills = []
    if subtitle:
        pills.append(f"📌 {subtitle}")
    if title and title != subtitle:
        pills.append(f"🔬 {title}")

    return pills[:3]


def _tokenize_for_cue(text: str) -> set:
    words = re.findall(r"[a-zA-ZÀ-ÿ0-9]{3,}", (text or "").lower())
    stop = {"para", "como", "mais", "menos", "com", "sem", "uma", "uns", "das", "dos", "que", "the", "and", "for", "with", "from", "this", "that", "por", "los", "las", "del", "una"}
    return {w for w in words if w not in stop}


def build_timed_pills(
    beat: Dict[str, Any],
    pills: List[str],
    subtitles: List[Dict[str, Any]],
    audio_frames: int,
    beat_duration: int,
) -> List[Dict[str, Any]]:
    """
    Assigns dialogue-synchronized cue_frame to each concept pill so pills appear
    when their concept is spoken, rather than all popping in at the start of the beat.
    Honors explicit beat['pill_cues'] if provided by the Remotion QA Agent.
    """
    if not pills:
        return []

    max_cue = max(12, min(beat_duration - 25, max(audio_frames - 12, 12)))
    explicit_cues = beat.get("pill_cues")
    if isinstance(explicit_cues, list) and len(explicit_cues) == len(pills):
        timed = []
        for idx, p in enumerate(pills):
            raw_c = explicit_cues[idx]
            cf = int(raw_c.get("cue_frame", 10 + idx * 16) if isinstance(raw_c, dict) else raw_c)
            cf = max(8, min(max_cue, cf))
            timed.append({"text": p, "cue_frame": cf})
        return timed

    n = len(pills)
    raw_cues: List[int] = []
    for idx, p in enumerate(pills):
        p_tokens = _tokenize_for_cue(p)
        best_start: Optional[int] = None
        best_score = 0
        if p_tokens and subtitles:
            for seg in subtitles:
                seg_tokens = _tokenize_for_cue(seg.get("text", ""))
                score = len(p_tokens & seg_tokens)
                if score > best_score:
                    best_score = score
                    best_start = int(seg.get("start", 0))
        if best_start is None or best_score == 0:
            # Spread evenly across the spoken narration window (starting after frame 12)
            span = max(24, max_cue - 12)
            best_start = 12 + int(round((idx / max(1, n)) * span))
        raw_cues.append(max(8, min(max_cue, best_start)))

    # Ensure distinct, non-simultaneous appearance (>= 18 frames apart when possible)
    # while preserving order if cues collided
    min_gap = min(18, max(6, (max_cue - 8) // max(1, n)))
    resolved: List[int] = []
    for idx, cf in enumerate(raw_cues):
        if idx > 0 and cf < resolved[-1] + min_gap:
            cf = min(max_cue, resolved[-1] + min_gap)
        resolved.append(cf)

    return [{"text": p, "cue_frame": cf} for p, cf in zip(pills, resolved)]


MAX_SUBTITLE_CHARS = 68  # Guarantees max 2 lines at 42px bold inside 896px container


def _wrap_phrase_to_max_chars(text: str, max_chars: int = MAX_SUBTITLE_CHARS) -> List[str]:
    """Splits a long phrase at word boundaries into balanced chunks <= max_chars."""
    text = text.strip()
    if len(text) <= max_chars:
        return [text] if text else []

    words = text.split()
    num_chunks = max(2, (len(text) + max_chars - 1) // max_chars)
    target_len = min(max_chars, (len(text) + num_chunks - 1) // num_chunks + 4)

    chunks: List[str] = []
    curr = ""
    for w in words:
        candidate = f"{curr} {w}".strip() if curr else w
        if len(candidate) <= target_len or (not curr and len(w) <= max_chars):
            curr = candidate
        elif curr and len(f"{curr} {w}") <= max_chars and len(chunks) == num_chunks - 1:
            curr = f"{curr} {w}"
        else:
            if curr:
                chunks.append(curr)
            curr = w
    if curr:
        chunks.append(curr)
    return chunks


def build_subtitle_segments(narration: str, total_audio_frames: int, beat_duration: int) -> List[Dict[str, Any]]:
    """
    Segments narration into short <=2-line phrases (<=68 chars) and assigns proportional frame ranges.
    Prevents giant static blocks of text and synchronizes subtitles with audio.
    """
    if not narration:
        return []

    # Strip any quotation marks (strict Sundiall rule)
    clean = narration.replace('"', '').replace('“', '').replace('”', '').replace("'", "").strip()

    # Split by strong sentence boundaries (. ! ?)
    raw_sentences = re.split(r'(?<=[.!?])\s+', clean)
    phrases: List[str] = []

    for s in raw_sentences:
        s = s.strip()
        if not s:
            continue
        if len(s) <= MAX_SUBTITLE_CHARS:
            phrases.append(s)
            continue

        # Split long sentences at natural commas or dashes first
        parts = re.split(r'(?<=[,;])\s+|(?<=\s—\s)|(?<=\s-\s)', s)
        curr = ""
        for p in parts:
            p = p.strip()
            if not p:
                continue
            if curr and len(curr) + len(p) + 1 <= MAX_SUBTITLE_CHARS:
                curr = f"{curr} {p}".strip()
            else:
                if curr:
                    phrases.extend(_wrap_phrase_to_max_chars(curr))
                curr = p
        if curr:
            phrases.extend(_wrap_phrase_to_max_chars(curr))

    if not phrases:
        phrases = _wrap_phrase_to_max_chars(clean) or [clean]

    # Calculate proportional frames based on character count
    total_chars = max(1, sum(len(p) for p in phrases))
    segments = []
    current_f = 0

    for idx, p in enumerate(phrases):
        if idx == len(phrases) - 1:
            end_f = beat_duration
        else:
            seg_len = max(18, int(round((len(p) / total_chars) * total_audio_frames)))
            end_f = min(current_f + seg_len, beat_duration - 15)

        segments.append({
            "text": p,
            "start": current_f,
            "end": end_f
        })
        current_f = end_f

    return segments


def compile_project_data(slug: str) -> Dict[str, Any]:
    """
    Compiles full project data and outputs tools/vox-styled-reels/remotion/active_project_data.json.
    """
    project_dir = PROJECTS_DIR / slug
    if not project_dir.exists():
        raise FileNotFoundError(f"Project directory not found: {project_dir}")

    beats_file = project_dir / "beats.json"
    if not beats_file.exists():
        raise FileNotFoundError(f"beats.json not found in {project_dir}")

    with open(beats_file, "r", encoding="utf-8") as f:
        beats_data = json.load(f)

    script_file = project_dir / "script.md"
    script_text = script_file.read_text(encoding="utf-8") if script_file.exists() else ""

    meta_sources = extract_footer_and_sources(slug, beats_data, script_text)

    # Date formatted (supports beats_data["creation_date"] YYYY-MM-DD or text, else YYMMDD_ slug prefix, else today)
    is_spanish_proj = "es" in beats_data.get("language", "").lower() or "-es" in slug or "-mx" in slug or "/es_mx" in slug
    is_english_proj = "en" in beats_data.get("language", "").lower() or "-en" in slug or "-us" in slug or "/en_us" in slug
    if is_spanish_proj:
        months_abbr = ["ENE", "FEB", "MAR", "ABR", "MAY", "JUN", "JUL", "AGO", "SEP", "OCT", "NOV", "DIC"]
    elif is_english_proj:
        months_abbr = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
    else:
        months_abbr = ["JAN", "FEV", "MAR", "ABR", "MAI", "JUN", "JUL", "AGO", "SET", "OUT", "NOV", "DEZ"]

    def _fmt_date(d: datetime.date) -> str:
        if is_english_proj:
            return f"{months_abbr[d.month - 1]} {d.day:02d}, {d.year}"
        return f"{d.day:02d} {months_abbr[d.month - 1]} {d.year}"

    raw_cdate = str(beats_data.get("creation_date") or "").strip()
    date_badge = ""
    if raw_cdate:
        try:
            parsed_d = datetime.date.fromisoformat(raw_cdate)
            date_badge = _fmt_date(parsed_d)
        except ValueError:
            date_badge = raw_cdate
    if not date_badge:
        slug_base = slug.split("/")[0]
        m_slug_date = re.match(r"^(\d{2})(\d{2})(\d{2})_", slug_base)
        if m_slug_date:
            try:
                parsed_d = datetime.date(2000 + int(m_slug_date.group(1)), int(m_slug_date.group(2)), int(m_slug_date.group(3)))
                date_badge = _fmt_date(parsed_d)
            except ValueError:
                pass
    if not date_badge:
        date_badge = _fmt_date(datetime.date.today())
    editorial_timestamp = str(beats_data.get("editorial_timestamp") or "SUNDIALL EDITORIAL").strip()

    camera_types = ["zoom-in", "pan-up", "diagonal-drift", "zoom-out", "slow-ascend"]
    if is_spanish_proj:
        default_tags = ["CONTEXTO", "MECANISMO", "DATOS Y ESCALA", "IMPACTO", "CONCLUSIÓN"]
    elif is_english_proj:
        default_tags = ["CONTEXT", "MECHANISM", "DATA & SCALE", "IMPACT", "CONCLUSION"]
    else:
        default_tags = ["CONTEXTO", "MECANISMO", "DADOS E ESCALA", "IMPACTO", "CONCLUSÃO"]

    compiled_beats = []
    current_start = 0
    audio_dir = project_dir / "audio"

    raw_beats = beats_data.get("beats", [])
    for idx, b in enumerate(raw_beats):
        bid = b.get("id", f"beat-{idx+1:02d}")
        audio_file = audio_dir / f"{bid}.mp3"
        dur_sec = get_audio_duration_seconds(audio_file)

        # Buffer: 35 frames (~1.17s) to guarantee voiceover is NEVER cut off
        audio_frames = int(round(dur_sec * 30))
        buffer_frames = 35
        beat_duration = audio_frames + buffer_frames

        tag = b.get("tag") or (default_tags[idx] if idx < len(default_tags) else default_tags[-1])
        title = b.get("title", f"BEAT {idx+1}")
        subtitle = b.get("subtitle", "")
        narration = b.get("narration", "")
        subtitles = build_subtitle_segments(narration, audio_frames, beat_duration)
        raw_pills = extract_concept_pills(b)
        pills = build_timed_pills(b, raw_pills, subtitles, audio_frames, beat_duration)
        cam = b.get("camera_type") or camera_types[idx % len(camera_types)]
        bg_color = b.get("bg_color", "#EDE7D8")

        # Sundiall Motion Rhythm: 3-Phase Timing Parameters
        # Phase 1: Entry Hold (45-60 frames = 1.5s-2.0s)
        # Phase 2: MiniMax Motion (155 frames at 1.0x, or 310 frames at 0.5x)
        # Phase 3: Editorial Hold & Continuous Subtle Punch-In until end of beat
        init_hold = 60 if (dur_sec >= 17.0 and idx > 0) else 45
        motion_frames = 310 if (dur_sec > 10.0 and idx > 0) else 155
        punch_scale = 1.06 if (dur_sec > 10.0 and idx > 0) else 1.05
        video_file = f"clips/{bid}_ramped.mp4"
        last_frame_file = f"clips/{bid}_last.png"

        beat_entry = {
            "id": bid,
            "start": current_start,
            "duration": beat_duration,
            "audio_frames": audio_frames,
            "tag": tag,
            "title": title,
            "subtitle": subtitle,
            "narration": narration,
            "subtitles": subtitles,
            "pills": pills,
            "bg_color": bg_color,
            "cameraType": cam,
            "initial_hold_frames": init_hold,
            "motion_frames": motion_frames,
            "punch_in_scale": punch_scale,
            "video_file": video_file,
            "last_frame_file": last_frame_file,
            "is_silent_outro": False
        }
        for opt_key in ("header_top", "framing_y_offset", "object_position"):
            if opt_key in b and b[opt_key] is not None:
                beat_entry[opt_key] = b[opt_key]
        compiled_beats.append(beat_entry)
        current_start += beat_duration

    # Add Beat 06: 5.0-Second Silent Black Screen Outro
    outro_duration = 150  # 5.0s @ 30fps
    outro_cfg = beats_data.get("outro", {})
    lang_val = beats_data.get("language", "").lower()
    slug_l = slug.lower()
    is_spanish = "es" in lang_val or "-es" in slug_l or "-mx" in slug_l or "/es_mx" in slug_l
    is_english = "en" in lang_val or "-en" in slug_l or "-us" in slug_l or "/en_us" in slug_l

    if is_spanish:
        default_tag, default_title, default_sub = "DOCUMENTACIÓN Y BIBLIOGRAFÍA", "FUENTES COMPLETAS", "Referencias oficiales y documentación técnica"
    elif is_english:
        default_tag, default_title, default_sub = "DOCUMENTATION & REFERENCES", "FULL SOURCES", "Official references and technical documentation"
    else:
        default_tag, default_title, default_sub = "DOCUMENTAÇÃO & BIBLIOGRAFIA", "FONTES COMPLETAS", "Referências oficiais e documentação técnica"

    outro_tag = outro_cfg.get("tag", default_tag)
    outro_title = outro_cfg.get("title", default_title)
    outro_subtitle = outro_cfg.get("subtitle", default_sub)

    compiled_beats.append({
        "id": f"beat-{len(raw_beats)+1:02d}",
        "start": current_start,
        "duration": outro_duration,
        "tag": outro_tag,
        "title": outro_title,
        "subtitle": outro_subtitle,
        "sources": meta_sources["sources"],
        "editorial_timestamp": editorial_timestamp,
        "is_silent_outro": True
    })
    total_frames = current_start + outro_duration

    project_payload = {
        "slug": slug,
        "title": beats_data.get("title", slug),
        "total_frames": total_frames,
        "total_seconds": round(total_frames / 30.0, 2),
        "fps": 30,
        "width": 1080,
        "height": 1920,
        "creation_date": date_badge,
        "footer_sources": meta_sources["footer"],
        "editorial_timestamp": editorial_timestamp,
        "beats": compiled_beats
    }

    # Write to tools/vox-styled-reels/remotion/active_project_data.json
    remotion_active_json = REMOTION_DIR / "remotion" / "active_project_data.json"
    remotion_active_json.parent.mkdir(parents=True, exist_ok=True)
    with open(remotion_active_json, "w", encoding="utf-8") as f:
        json.dump(project_payload, f, indent=2, ensure_ascii=False)

    # Also sync into public/active_project/
    public_active = REMOTION_DIR / "public" / "active_project"
    public_active.mkdir(parents=True, exist_ok=True)
    with open(public_active / "project.json", "w", encoding="utf-8") as f:
        json.dump(project_payload, f, indent=2, ensure_ascii=False)

    logger.info(f"Successfully compiled project '{slug}' -> {total_frames} frames ({project_payload['total_seconds']}s).")
    return project_payload


if __name__ == "__main__":
    import sys
    slug_arg = sys.argv[1] if len(sys.argv) > 1 else "sci-spacex-datacenters-orbita"
    data = compile_project_data(slug_arg)
    print(f"Compiled {slug_arg}: {data['total_frames']} frames ({data['total_seconds']}s). Beats: {len(data['beats'])}")
