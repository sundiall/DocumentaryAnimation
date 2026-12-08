import os
from pathlib import Path
from dotenv import load_dotenv

# Find workspace root
ROOT_DIR = Path(__file__).resolve().parent.parent.parent
ENV_PATH = ROOT_DIR / ".env"

if ENV_PATH.exists():
    load_dotenv(ENV_PATH)

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_ALLOWED_USER_ID = os.getenv("TELEGRAM_ALLOWED_USER_ID", "").strip()

COMFYUI_DIR = Path(os.getenv("COMFYUI_DIR", r"C:\Users\franc\AppData\Local\Comfy-Desktop\ComfyUI-Installs\ComfyUI\ComfyUI"))
COMFYUI_PYTHON = Path(os.getenv("COMFYUI_PYTHON", r"C:\Users\franc\AppData\Local\Comfy-Desktop\ComfyUI-Installs\ComfyUI\ComfyUI\.venv\Scripts\python.exe"))
COMFYUI_URL = os.getenv("COMFYUI_URL", "http://127.0.0.1:8188").rstrip("/")

CREDIT_AUTO_APPROVE_UNDER_USD = float(os.getenv("CREDIT_AUTO_APPROVE_UNDER_USD", "0.00"))
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-4-hydrogen").strip()

PROJECTS_DIR = ROOT_DIR / "projects"
SHARED_SCRIPTS_DIR = ROOT_DIR / "shared" / "scripts"
TOOLS_DIR = ROOT_DIR / "tools"
CREDENTIALS_DIR = ROOT_DIR / "shared" / "credentials"
