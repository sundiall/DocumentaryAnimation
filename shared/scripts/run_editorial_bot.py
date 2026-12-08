#!/usr/bin/env python3
"""
Entrypoint to run the Editorial Telegram Bot daemon with auto-restart resilience.
Usage:
    python shared/scripts/run_editorial_bot.py
"""

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

# Ensure root directory is in sys.path
root_dir = Path(__file__).resolve().parent.parent.parent
if str(root_dir) not in sys.path:
    sys.path.insert(0, str(root_dir))

from shared.editorial_bot.bot import EditorialBotDaemon


def kill_duplicate_bot_instances():
    """Ensures only ONE run_editorial_bot.py instance runs at a time (prevents 409 Conflict & duplicate replies)."""
    my_pid = os.getpid()
    if os.name != "nt":
        return
    try:
        out = subprocess.check_output(
            [
                "powershell", "-NoProfile", "-Command",
                "Get-CimInstance Win32_Process | Where-Object { $_.Name -like '*python*' -and $_.CommandLine -like '*run_editorial_bot.py*' } | Select-Object -ExpandProperty ProcessId"
            ],
            stderr=subprocess.DEVNULL,
            timeout=8,
        ).decode("utf-8", errors="ignore")
        for line in out.splitlines():
            line = line.strip()
            if line.isdigit():
                pid = int(line)
                if pid != my_pid:
                    print(f"[!] Stopping duplicate bot instance PID {pid}...")
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
    except Exception as e:
        print(f"[!] Duplicate check warning: {e}")


if __name__ == "__main__":
    kill_duplicate_bot_instances()
    print(f"[+] Starting Editorial Telegram Bot for DocumentaryAnimation (PID: {os.getpid()})...")
    while True:
        try:
            daemon = EditorialBotDaemon()
            asyncio.run(daemon.run())
        except KeyboardInterrupt:
            print("\n[+] Bot stopped cleanly by user.")
            break
        except Exception as e:
            print(f"[!] Bot encountered unhandled error: {e}. Auto-restarting in 4s...", file=sys.stderr)
            time.sleep(4)
