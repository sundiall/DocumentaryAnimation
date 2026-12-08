import sys
import time
from pathlib import Path
from huggingface_hub import hf_hub_download

TARGET_DIR = Path(r"C:\Users\franc\AppData\Local\Comfy-Desktop\ComfyUI-Shared\models\diffusion_models")
FILENAME = "minimax_h3_tiny_17b_fewstep_ref2va_int8_convrot.safetensors"
TARGET_FILE = TARGET_DIR / FILENAME

def main():
    if TARGET_FILE.exists() and TARGET_FILE.stat().st_size > 16 * 1024 * 1024 * 1024:
        print(f"ALREADY EXISTS: {TARGET_FILE} ({TARGET_FILE.stat().st_size / (1024**3):.2f} GB)")
        return

    print(f"Downloading {FILENAME} from H3-Tiny/MiniMax-H3-Tiny-ComfyUI...")
    print(f"Destination: {TARGET_DIR}")
    t0 = time.time()

    downloaded_path = hf_hub_download(
        repo_id="H3-Tiny/MiniMax-H3-Tiny-ComfyUI",
        filename=FILENAME,
        local_dir=str(TARGET_DIR),
        local_dir_use_symlinks=False
    )

    elapsed = time.time() - t0
    fpath = Path(downloaded_path)
    size_gb = fpath.stat().st_size / (1024**3)
    speed_mb = (fpath.stat().st_size / (1024*1024)) / max(1, elapsed)
    print(f"\nDOWNLOAD COMPLETE in {elapsed:.1f}s ({elapsed/60:.2f} min)!")
    print(f"File: {fpath} ({size_gb:.2f} GB, avg speed: {speed_mb:.1f} MB/s)")

if __name__ == "__main__":
    main()
