#!/usr/bin/env python3
"""
Assemble all beat audio files, tactile transition SFX, and ducked background music into full_mix.mp3.
Usage:
    python shared/scripts/assemble_audio.py <project_slug_or_path>
"""

import json
import subprocess
import sys
from pathlib import Path

def assemble_audio(project_arg: str):
    root = Path(__file__).resolve().parent.parent.parent
    path_arg = Path(project_arg)
    if path_arg.exists() and path_arg.is_dir():
        project_dir = path_arg
    else:
        project_dir = root / "projects" / project_arg

    beats_file = project_dir / "beats.json"
    audio_dir = project_dir / "audio"
    sfx_dir = root / "shared" / "assets" / "sfx"

    if not beats_file.exists():
        print(f"Error: {beats_file} not found.")
        sys.exit(1)

    with open(beats_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    beats = data.get("beats", [])
    voice_files = []
    for b in beats:
        af = audio_dir / f"{b['id']}.mp3"
        if af.exists():
            voice_files.append(af)

    if not voice_files:
        print("No beat audio files found. Run generate_voiceover.py first.")
        sys.exit(1)

    # 1. Concat all voice files into voice_track.mp3 using ffmpeg concat demuxer
    concat_list = audio_dir / "concat_list.txt"
    with open(concat_list, "w", encoding="utf-8") as f:
        for vf in voice_files:
            f.write(f"file '{vf.resolve().as_posix()}'\n")

    voice_track = audio_dir / "voice_track.mp3"
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", str(concat_list),
        "-c:a", "libmp3lame", "-q:a", "2",
        str(voice_track)
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # 2. Mix with ducked background music if available
    bg_music = sfx_dir / "bg_music.mp3"
    full_mix = audio_dir / "full_mix.mp3"

    if bg_music.exists():
        # Duck BGM to volume 0.15 (-16.5 dB) and loop/cut to length of voice_track
        subprocess.run([
            "ffmpeg", "-y",
            "-i", str(voice_track),
            "-stream_loop", "-1", "-i", str(bg_music),
            "-filter_complex",
            "[1:a]volume=0.12[bg];[0:a][bg]amix=inputs=2:duration=first:dropout_transition=2[out]",
            "-map", "[out]",
            "-c:a", "libmp3lame", "-q:a", "2",
            str(full_mix)
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print(f"Full audio mix with ducked music generated:\n  {full_mix}")
    else:
        voice_track.rename(full_mix)
        print(f"Voice track generated:\n  {full_mix}")

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python assemble_audio.py <project_slug_or_path>")
        sys.exit(1)
    assemble_audio(sys.argv[1])
