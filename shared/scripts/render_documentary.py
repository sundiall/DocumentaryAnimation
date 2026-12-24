#!/usr/bin/env python3
"""
Render a Remotion documentary composition to MP4.
Usage:
    python shared/scripts/render_documentary.py <composition_id> <project_slug>
"""

import math
import os
import shutil
import subprocess
import sys
from pathlib import Path
from PIL import Image


def build_speed_curve(total_frames: int, n_src: int, t_cruise: float):
    """
    Builds a smooth trapezoidal speed curve with sinusoidal ramp up (0 to peak)
    and sinusoidal ramp down (peak to 0).
    """
    t_ramp = max(1.0, (total_frames - t_cruise) / 2.0)
    v_peak = (n_src - 1) / max(1.0, (total_frames - t_ramp))

    positions = []
    for f in range(total_frames):
        if f < t_ramp:
            pos = v_peak * 0.5 * (f - (t_ramp / math.pi) * math.sin(math.pi * f / t_ramp))
        elif f < total_frames - t_ramp:
            pos_ramp1 = v_peak * 0.5 * t_ramp
            pos = pos_ramp1 + v_peak * (f - t_ramp)
        else:
            tau = f - (total_frames - t_ramp)
            pos_ramp1 = v_peak * 0.5 * t_ramp
            pos_cruise = pos_ramp1 + v_peak * (total_frames - 2 * t_ramp)
            pos = pos_cruise + v_peak * 0.5 * (tau + (t_ramp / math.pi) * math.sin(math.pi * tau / t_ramp))
        pos = max(0.0, min(float(n_src - 1), pos))
        positions.append(pos)
    return positions


def render_ramped_clip(src_video: Path, out_video: Path, total_frames: int, t_cruise: float, tmp_dir: Path):
    """
    Applies the trapezoidal sinusoidal speed ramp to src_video and encodes out_video at 30fps.
    """
    tmp_dir.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run(
            ["ffmpeg", "-i", str(src_video), "-q:v", "2", str(tmp_dir / "frame_%04d.png"), "-y"],
            capture_output=True, check=True
        )
        frame_files = sorted(list(tmp_dir.glob("*.png")))
        if not frame_files:
            return False
        images = [Image.open(f).convert("RGB") for f in frame_files]
        n_src = len(images)
        w, h = images[0].size
        curve = build_speed_curve(total_frames, n_src, t_cruise)

        cmd_encode = [
            "ffmpeg", "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{w}x{h}", "-r", "30", "-i", "-",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-preset", "fast", "-crf", "18", "-movflags", "+faststart",
            str(out_video), "-y"
        ]
        p = subprocess.Popen(cmd_encode, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for pos in curve:
            i = int(math.floor(pos))
            j = min(n_src - 1, i + 1)
            alpha = pos - i
            if alpha <= 0.001 or i == j:
                frame_img = images[i]
            elif alpha >= 0.999:
                frame_img = images[j]
            else:
                frame_img = Image.blend(images[i], images[j], alpha)
            p.stdin.write(frame_img.tobytes())
        p.stdin.close()
        p.wait()
        return out_video.exists()
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

def sync_project_assets(project_dir: Path, remotion_dir: Path, project_slug: str):
    """
    Syncs keyframes, audio, and beats.json from projects/<slug> into
    tools/vox-styled-reels/assets/active_project/ (and public/) so Remotion can resolve staticFile().
    """
    for base_folder in ["assets", "public"]:
        base_dir = remotion_dir / base_folder
        active_proj_dir = base_dir / "active_project"
        slug_proj_dir = base_dir / project_slug

        for target in [active_proj_dir, slug_proj_dir]:
            target.mkdir(parents=True, exist_ok=True)
            for sub_name in ["keyframes", "clips", "audio"]:
                sub_dir = target / sub_name
                sub_dir.mkdir(parents=True, exist_ok=True)
                # Remove stale files inside each subdir without rmtree (avoids OneDrive WinError 5 dir locks)
                for old_file in sub_dir.iterdir():
                    if old_file.is_file():
                        try:
                            old_file.unlink()
                        except Exception as e:
                            print(f"Warning: could not remove {old_file}: {e}")

            # Copy keyframes (fallback to base project keyframes if inside locales/<loc>)
            src_kf = project_dir / "keyframes"
            if not src_kf.exists() and project_dir.parent.name == "locales":
                src_kf = project_dir.parent.parent / "keyframes"
            if src_kf.exists():
                for img in src_kf.glob("*.png"):
                    shutil.copy2(img, target / "keyframes" / img.name)

            # Copy clips
            src_clips = project_dir / "clips"
            if src_clips.exists():
                for clip in src_clips.glob("*.*"):
                    shutil.copy2(clip, target / "clips" / clip.name)

            # Copy audio
            src_audio = project_dir / "audio"
            if src_audio.exists():
                for mp3 in src_audio.glob("*.mp3"):
                    shutil.copy2(mp3, target / "audio" / mp3.name)

            # Copy beats.json
            src_beats = project_dir / "beats.json"
            if src_beats.exists():
                shutil.copy2(src_beats, target / "beats.json")

    print(f"Synced project assets to Remotion assets/active_project and public/active_project")

def main():
    if len(sys.argv) < 3:
        print("Usage: python render_documentary.py <composition_id> <project_slug>")
        sys.exit(1)

    comp_id = sys.argv[1]
    project_slug = sys.argv[2]

    root = Path(__file__).resolve().parent.parent.parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

    project_dir = root / "projects" / project_slug
    remotion_dir = root / "tools" / "vox-styled-reels"
    renders_dir = project_dir / "renders"
    renders_dir.mkdir(parents=True, exist_ok=True)

    output_mp4 = renders_dir / "final.mp4"

    # Compile dynamic project data first (computes exact beat durations & guarantees zero bleed)
    compiled_data = None
    try:
        from shared.editorial_bot.project_compiler import compile_project_data
        compiled_data = compile_project_data(project_slug)
        print(f"Compiled dynamic project '{project_slug}': {compiled_data['total_frames']} frames ({compiled_data['total_seconds']}s).")
    except Exception as e:
        print(f"Warning: Project compiler error: {e}")

    # Apply trapezoidal sinusoidal speed ramp to each MiniMax clip before syncing
    if compiled_data:
        clips_dir = project_dir / "clips"
        clips_dir.mkdir(parents=True, exist_ok=True)
        base_clips_dir = (
            project_dir.parent.parent / "clips"
            if project_dir.parent.name == "locales"
            else clips_dir
        )
        for b in compiled_data.get("beats", []):
            if b.get("is_silent_outro"):
                continue
            bid = b["id"]
            src_clip = clips_dir / f"{bid}.mp4"
            if not src_clip.exists() and base_clips_dir != clips_dir:
                src_clip = base_clips_dir / f"{bid}.mp4"
            ramped_clip = clips_dir / f"{bid}_ramped.mp4"
            if src_clip.exists():
                total_frames = int(b["duration"])
                t_cruise = 310.0 if total_frames > 350 else min(206.0, total_frames * 0.65)
                print(f"Generating trapezoidal ramped clip for {bid} ({total_frames} frames, cruise={t_cruise:.1f})...")
                render_ramped_clip(src_clip, ramped_clip, total_frames, t_cruise, project_dir / "temp_extract")

    # Sync assets cleanly into Remotion (wiping previous project files first)
    sync_project_assets(project_dir, remotion_dir, project_slug)

    print(f"Rendering Remotion composition '{comp_id}' to:\n  {output_mp4}")
    
    # Run npx remotion render inside tools/vox-styled-reels with dynamic props
    cmd = [
        "npx", "remotion", "render",
        "remotion/index.ts",
        comp_id,
        str(output_mp4.resolve()),
        "--props=./remotion/active_project_data.json",
        "--concurrency=4"
    ]

    try:
        subprocess.run(cmd, cwd=str(remotion_dir), shell=True, check=True)
    except subprocess.CalledProcessError:
        print("Warning: Remotion render failed with concurrency=4, retrying with concurrency=2...")
        retry_cmd = cmd[:-1] + ["--concurrency=2"]
        subprocess.run(retry_cmd, cwd=str(remotion_dir), shell=True, check=True)
    print(f"\nRender completed successfully!\nFile: {output_mp4}")

if __name__ == "__main__":
    main()
