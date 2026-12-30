#!/usr/bin/env python3
"""
Generate TTS voiceover narration for all beats in a project using edge-tts.
Usage:
    python shared/scripts/generate_voiceover.py <project_slug_or_path>
"""

import asyncio
import json
import os
import sys
from pathlib import Path
import edge_tts

FALLBACK_VOICES = {
    "en-US": ["en-US-BrianNeural", "en-US-GuyNeural"],
    "es-MX": ["es-MX-JorgeNeural", "es-ES-AlvaroNeural"],
    "pt-BR": ["pt-BR-AntonioNeural", "pt-BR-FabioNeural"],
}


async def synthesize_beat(narration: str, voice: str, rate: str, pitch: str, output_file: Path):
    last_err = None
    candidates = [voice]
    for prefix, fallbacks in FALLBACK_VOICES.items():
        if voice.startswith(prefix):
            candidates.extend(fb for fb in fallbacks if fb != voice)
            break

    for v_candidate in candidates:
        for attempt in range(3):
            try:
                communicate = edge_tts.Communicate(narration, v_candidate, rate=rate, pitch=pitch)
                await communicate.save(str(output_file))
                if output_file.exists() and output_file.stat().st_size > 0:
                    return
                output_file.unlink(missing_ok=True)
            except Exception as e:
                last_err = e
                output_file.unlink(missing_ok=True)
                if attempt < 2:
                    await asyncio.sleep(1.0 * (attempt + 1))
    raise last_err or RuntimeError(f"Failed to synthesize audio for {output_file}")


async def synthesize_all_beats(beats: list, voice: str, rate: str, pitch: str, audio_dir: Path):
    for i, beat in enumerate(beats):
        bid = beat.get("id", f"beat-{i+1:02d}")
        text = beat.get("narration", "").strip()
        if not text:
            print(f"  Skipping {bid}: empty narration")
            continue

        out_mp3 = audio_dir / f"{bid}.mp3"
        print(f"  [{i+1}/{len(beats)}] Generating {out_mp3.name}: \"{text[:45]}...\"")
        await synthesize_beat(text, voice, rate, pitch, out_mp3)

async def main():
    if len(sys.argv) < 2:
        print("Usage: python generate_voiceover.py <project_slug_or_path>")
        sys.exit(1)
        
    arg = sys.argv[1]
    path_arg = Path(arg)
    if path_arg.exists() and path_arg.is_dir():
        project_dir = path_arg
    else:
        root = Path(__file__).resolve().parent.parent.parent
        project_dir = root / "projects" / arg
        
    beats_file = project_dir / "beats.json"
    if not beats_file.exists():
        print(f"Error: {beats_file} not found.")
        sys.exit(1)
        
    with open(beats_file, "r", encoding="utf-8") as f:
        data = json.load(f)
        
    voice_config = data.get("voice", {})
    voice = voice_config.get("voice_id", "es-ES-AlvaroNeural")
    rate = voice_config.get("rate", "+0%")
    pitch = voice_config.get("pitch", "+0Hz")
    
    audio_dir = project_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    
    beats = data.get("beats", [])
    locale_prefix = "-".join(voice.split("-")[:2])
    candidates = [voice] + [v for v in FALLBACK_VOICES.get(locale_prefix, []) if v != voice]

    for candidate_voice in candidates:
        print(f"Synthesizing narration for {len(beats)} beats using voice: {candidate_voice}...")
        try:
            await synthesize_all_beats(beats, candidate_voice, rate, pitch, audio_dir)
            break
        except Exception as e:
            print(f"  Warning: {candidate_voice} failed ({e}). Trying fallback voice...", file=sys.stderr)
    else:
        print(f"Error: All candidate voices failed for {voice}.", file=sys.stderr)
        sys.exit(1)

    print("\nVoiceover generation complete!")
    print(f"Audio files saved to: {audio_dir}")

if __name__ == "__main__":
    asyncio.run(main())
