import os
import sys
import time
import urllib.request
from pathlib import Path

MODEL_URL = "https://huggingface.co/city96/FLUX.1-schnell-gguf/resolve/main/flux1-schnell-Q4_0.gguf"
TARGET_DIR = Path(r"C:\Users\franc\AppData\Local\Comfy-Desktop\ComfyUI-Shared\models\unet")
TARGET_FILE = TARGET_DIR / "flux1-schnell-Q4_0.gguf"
TEMP_FILE = TARGET_DIR / "flux1-schnell-Q4_0.gguf.part"

def download():
    TARGET_DIR.mkdir(parents=True, exist_ok=True)
    if TARGET_FILE.exists():
        size_gb = TARGET_FILE.stat().st_size / (1024**3)
        print(f"[✓] FLUX.1 schnell GGUF already exists: {TARGET_FILE} ({size_gb:.2f} GB)")
        return True

    downloaded = 0
    if TEMP_FILE.exists():
        downloaded = TEMP_FILE.stat().st_size

    headers = {"User-Agent": "Mozilla/5.0"}
    if downloaded > 0:
        headers["Range"] = f"bytes={downloaded}-"
        print(f"[+] Resuming download from {downloaded / (1024**2):.1f} MB...")
    else:
        print(f"[+] Starting download: {MODEL_URL}")

    req = urllib.request.Request(MODEL_URL, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            total_size = downloaded
            content_length = resp.headers.get("Content-Length")
            if content_length:
                total_size += int(content_length)

            total_gb = total_size / (1024**3)
            print(f"[+] Total file size: {total_gb:.2f} GB")

            mode = "ab" if downloaded > 0 else "wb"
            start_time = time.time()
            last_report = start_time
            bytes_since_report = 0

            with open(TEMP_FILE, mode) as f:
                while True:
                    chunk = resp.read(1024 * 1024 * 4)  # 4MB chunks
                    if not chunk:
                        break
                    f.write(chunk)
                    downloaded += len(chunk)
                    bytes_since_report += len(chunk)

                    now = time.time()
                    if now - last_report >= 5.0:
                        speed_mb = (bytes_since_report / (now - last_report)) / (1024**2)
                        percent = (downloaded / total_size) * 100 if total_size else 0
                        print(f"[{percent:5.1f}%] {downloaded / (1024**3):.2f}/{total_gb:.2f} GB @ {speed_mb:.1f} MB/s", flush=True)
                        last_report = now
                        bytes_since_report = 0

            # Move temp file to final destination
            if TEMP_FILE.exists() and TEMP_FILE.stat().st_size >= total_size:
                TEMP_FILE.rename(TARGET_FILE)
                print(f"[✓] Successfully downloaded: {TARGET_FILE}", flush=True)
                return True

    except Exception as e:
        print(f"[✗] Download error: {e}", flush=True)
        return False

if __name__ == "__main__":
    download()
