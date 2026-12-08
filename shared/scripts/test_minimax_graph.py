import asyncio
import sys
import time
from pathlib import Path
import httpx

# Ensure paths
root_dir = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(root_dir / "shared"))

from editorial_bot.comfyui_client import ComfyUIClient

async def check():
    client = ComfyUIClient()
    print("Ensuring ComfyUI is running...")
    ok = await client.ensure_running(timeout_sec=60)
    if not ok:
        print("Failed to start ComfyUI")
        return

    print("ComfyUI is running! Fetching object_info for MiniMax nodes...")
    async with httpx.AsyncClient(timeout=30.0) as http:
        resp = await http.get(f"{client.url}/object_info")
        data = resp.json()

        for node_name in ["MiniMaxH3ReferenceToVideo", "UNETLoader", "CLIPLoader", "VAELoader", "SaveAnimatedWEBP"]:
            if node_name in data:
                print(f"\n--- Node: {node_name} ---")
                info = data[node_name]
                print("Required inputs:", list(info.get("input", {}).get("required", {}).keys()))
                print("Optional inputs:", list(info.get("input", {}).get("optional", {}).keys()))
                print("Outputs:", info.get("output", []))
            else:
                print(f"MISSING: {node_name}")

if __name__ == "__main__":
    asyncio.run(check())
