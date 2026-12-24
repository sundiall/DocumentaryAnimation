import asyncio
import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Union
import httpx

logger = logging.getLogger("telegram_client")

TELEGRAM_CALLBACK_MAX_BYTES = 64


def make_callback_data(
    action: str,
    slug: str,
    *extra: Any,
    aliases: Optional[Dict[str, str]] = None,
) -> str:
    """Builds Telegram callback_data guaranteed <= 64 UTF-8 bytes by aliasing long slugs."""
    tail = [str(x) for x in extra]
    raw = ":".join([action, slug, *tail])
    if len(raw.encode("utf-8")) <= TELEGRAM_CALLBACK_MAX_BYTES:
        return raw
    token = "s_" + hashlib.sha1(slug.encode("utf-8")).hexdigest()[:10]
    if aliases is not None:
        aliases[token] = slug
    compact = ":".join([action, token, *tail])
    if len(compact.encode("utf-8")) > TELEGRAM_CALLBACK_MAX_BYTES:
        raise ValueError(f"callback_data exceeds {TELEGRAM_CALLBACK_MAX_BYTES} bytes even with alias: {compact}")
    return compact


def resolve_callback_slug(
    token: str,
    aliases: Optional[Dict[str, str]] = None,
    projects_dir: Optional[Path] = None,
) -> str:
    """Resolves a potentially aliased slug token back to the full project slug."""
    if not token.startswith("s_"):
        return token
    if aliases and token in aliases:
        return aliases[token]
    if projects_dir and projects_dir.exists():
        for entry in projects_dir.iterdir():
            if entry.is_dir():
                digest = "s_" + hashlib.sha1(entry.name.encode("utf-8")).hexdigest()[:10]
                if digest == token:
                    if aliases is not None:
                        aliases[token] = entry.name
                    return entry.name
    return token

def split_text_chunks(text: str, max_chunk_size: int = 3800) -> List[str]:
    """Splits text into chunks respecting newlines whenever possible."""
    if len(text) <= max_chunk_size:
        return [text]

    chunks = []
    lines = text.split("\n")
    current_chunk = []
    current_len = 0

    for line in lines:
        line_len = len(line) + 1
        if current_len + line_len > max_chunk_size and current_chunk:
            chunks.append("\n".join(current_chunk))
            current_chunk = [line]
            current_len = line_len
        else:
            current_chunk.append(line)
            current_len += line_len

    if current_chunk:
        chunks.append("\n".join(current_chunk))

    return chunks

class TelegramClient:
    def __init__(self, token: str):
        self.token = token
        self.base_url = f"https://api.telegram.org/bot{token}"
        self.client = httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=15.0))

    async def close(self):
        await self.client.aclose()

    async def get_me(self) -> Dict[str, Any]:
        resp = await self.client.get(f"{self.base_url}/getMe")
        resp.raise_for_status()
        return resp.json().get("result", {})

    async def set_my_commands(self, commands: List[Dict[str, str]]) -> bool:
        """Registers the slash commands list with Telegram so it pops up when typing '/'."""
        try:
            resp = await self.client.post(f"{self.base_url}/setMyCommands", json={"commands": commands})
            return resp.status_code == 200
        except Exception as e:
            logger.error(f"Error in set_my_commands: {e}")
            return False

    async def get_updates(self, offset: Optional[int] = None, timeout: int = 20) -> List[Dict[str, Any]]:
        params: Dict[str, Any] = {"timeout": timeout}
        if offset is not None:
            params["offset"] = offset
        try:
            resp = await self.client.get(f"{self.base_url}/getUpdates", params=params, timeout=timeout + 10)
            if resp.status_code == 200:
                data = resp.json()
                if data.get("ok"):
                    return data.get("result", [])
            else:
                logger.warning(f"getUpdates returned status {resp.status_code}")
                await asyncio.sleep(3.0)
        except httpx.TimeoutException:
            pass
        except Exception as e:
            logger.error(f"Error in get_updates: {e}")
            await asyncio.sleep(3.0)
        return []

    async def _send_single_message(
        self,
        chat_id: Union[int, str],
        text: str,
        reply_markup: Optional[Dict[str, Any]] = None,
        parse_mode: Optional[str] = "HTML"
    ) -> Optional[Dict[str, Any]]:
        payload: Dict[str, Any] = {
            "chat_id": chat_id,
            "text": text
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup:
            payload["reply_markup"] = reply_markup

        for attempt in range(4):
            try:
                resp = await self.client.post(f"{self.base_url}/sendMessage", json=payload)
                if resp.status_code == 200:
                    return resp.json().get("result")
                if resp.status_code == 400 and "BUTTON_DATA_INVALID" in resp.text and "reply_markup" in payload:
                    logger.warning("sendMessage hit BUTTON_DATA_INVALID; retrying without reply_markup.")
                    payload.pop("reply_markup", None)
                    resp_retry = await self.client.post(f"{self.base_url}/sendMessage", json=payload)
                    if resp_retry.status_code == 200:
                        return resp_retry.json().get("result")
                if resp.status_code == 400 and parse_mode:
                    payload.pop("parse_mode", None)
                    resp_retry = await self.client.post(f"{self.base_url}/sendMessage", json=payload)
                    if resp_retry.status_code == 200:
                        return resp_retry.json().get("result")
                    logger.error(f"Retry without parse_mode failed: {resp_retry.status_code} - {resp_retry.text}")
                else:
                    logger.error(f"Failed sendMessage: {resp.status_code} - {resp.text}")
                return None
            except (httpx.TimeoutException, httpx.TransportError) as e:
                logger.warning(f"Transient error in send_message (attempt {attempt + 1}/4, {type(e).__name__}): {e!r}")
                if attempt < 3:
                    await asyncio.sleep(1.5 * (2 ** attempt))
            except Exception as e:
                logger.error(f"Exception in send_message ({type(e).__name__}): {e!r}")
                return None
        return None

    async def send_message(
        self,
        chat_id: Union[int, str],
        text: str,
        reply_markup: Optional[Dict[str, Any]] = None,
        parse_mode: Optional[str] = "HTML"
    ) -> Optional[Dict[str, Any]]:
        chunks = split_text_chunks(text, max_chunk_size=3800)
        last_result = None

        for idx, chunk in enumerate(chunks):
            markup_to_send = reply_markup if idx == len(chunks) - 1 else None
            last_result = await self._send_single_message(
                chat_id=chat_id,
                text=chunk,
                reply_markup=markup_to_send,
                parse_mode=parse_mode
            )

        return last_result

    async def edit_message_text(
        self,
        chat_id: Union[int, str],
        message_id: int,
        text: str,
        reply_markup: Optional[Dict[str, Any]] = None,
        parse_mode: Optional[str] = "HTML"
    ) -> bool:
        payload: Dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text[:3900]
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        try:
            resp = await self.client.post(f"{self.base_url}/editMessageText", json=payload)
            if resp.status_code == 200:
                return True
            elif resp.status_code == 400 and parse_mode:
                payload.pop("parse_mode", None)
                resp_retry = await self.client.post(f"{self.base_url}/editMessageText", json=payload)
                return resp_retry.status_code == 200
            else:
                logger.error(f"editMessageText failed: {resp.status_code} - {resp.text}")
        except Exception as e:
            logger.error(f"Exception in edit_message_text ({type(e).__name__}): {e!r}")
        return False

    async def answer_callback_query(
        self,
        callback_query_id: str,
        text: Optional[str] = None,
        show_alert: bool = False
    ) -> bool:
        payload: Dict[str, Any] = {"callback_query_id": callback_query_id, "show_alert": show_alert}
        if text:
            payload["text"] = text
        try:
            resp = await self.client.post(f"{self.base_url}/answerCallbackQuery", json=payload)
            return resp.status_code == 200
        except Exception as e:
            logger.error(f"Exception in answer_callback_query ({type(e).__name__}): {e!r}")
            return False

    async def send_photo(
        self,
        chat_id: Union[int, str],
        photo_path: Path,
        caption: Optional[str] = None,
        reply_markup: Optional[Dict[str, Any]] = None,
        parse_mode: str = "HTML"
    ) -> Optional[Dict[str, Any]]:
        data = {"chat_id": str(chat_id), "parse_mode": parse_mode}
        if caption:
            data["caption"] = caption[:1024]
        if reply_markup:
            data["reply_markup"] = json.dumps(reply_markup)

        for attempt in range(3):
            try:
                with open(photo_path, "rb") as f:
                    files = {"photo": (photo_path.name, f, "image/png")}
                    resp = await self.client.post(f"{self.base_url}/sendPhoto", data=data, files=files, timeout=60.0)
                    if resp.status_code == 200:
                        body = resp.json()
                        if body.get("ok"):
                            return body.get("result")
                        logger.error(f"sendPhoto returned 200 with ok=false: {resp.text}")
                        return None
                    if resp.status_code == 429:
                        retry_after = 2.0
                        try:
                            retry_after = float(resp.json().get("parameters", {}).get("retry_after", 2.0))
                        except Exception:
                            pass
                        wait_s = max(1.0, min(retry_after, 15.0))
                        logger.warning(f"sendPhoto rate-limited (429); retrying in {wait_s}s (attempt {attempt + 1}/3)")
                        await asyncio.sleep(wait_s)
                        continue
                    if resp.status_code >= 500 and attempt < 2:
                        wait_s = 1.5 * (attempt + 1)
                        logger.warning(f"sendPhoto server error {resp.status_code}; retrying in {wait_s}s (attempt {attempt + 1}/3)")
                        await asyncio.sleep(wait_s)
                        continue
                    if resp.status_code == 400 and "BUTTON_DATA_INVALID" in resp.text and "reply_markup" in data:
                        logger.warning("sendPhoto hit BUTTON_DATA_INVALID; retrying without reply_markup.")
                        data.pop("reply_markup", None)
                        f.seek(0)
                        resp_retry = await self.client.post(f"{self.base_url}/sendPhoto", data=data, files=files, timeout=60.0)
                        if resp_retry.status_code == 200 and resp_retry.json().get("ok"):
                            return resp_retry.json().get("result")
                    elif resp.status_code == 400 and parse_mode:
                        data.pop("parse_mode", None)
                        f.seek(0)
                        resp_retry = await self.client.post(f"{self.base_url}/sendPhoto", data=data, files=files, timeout=60.0)
                        if resp_retry.status_code == 200 and resp_retry.json().get("ok"):
                            return resp_retry.json().get("result")
                    logger.error(f"sendPhoto failed: {resp.status_code} - {resp.text}")
                    return None
            except (httpx.TimeoutException, httpx.TransportError) as e:
                logger.warning(f"Transient error in send_photo (attempt {attempt + 1}/3, {type(e).__name__}): {e!r}")
                if attempt < 2:
                    await asyncio.sleep(1.5 * (attempt + 1))
            except Exception as e:
                logger.error(f"Exception in send_photo ({type(e).__name__}): {e!r}")
                return None
        return None

    async def send_video(
        self,
        chat_id: Union[int, str],
        video_path: Path,
        caption: Optional[str] = None,
        reply_markup: Optional[Dict[str, Any]] = None,
        supports_streaming: bool = True,
        parse_mode: str = "HTML"
    ) -> Optional[Dict[str, Any]]:
        data = {
            "chat_id": str(chat_id),
            "supports_streaming": str(supports_streaming).lower(),
            "parse_mode": parse_mode
        }
        if caption:
            data["caption"] = caption[:1024]
        if reply_markup:
            data["reply_markup"] = json.dumps(reply_markup)

        try:
            upload_timeout = httpx.Timeout(300.0, connect=30.0, write=300.0, read=300.0)
            async with httpx.AsyncClient(timeout=upload_timeout) as upload_client:
                with open(video_path, "rb") as f:
                    files = {"video": (video_path.name, f, "video/mp4")}
                    resp = await upload_client.post(f"{self.base_url}/sendVideo", data=data, files=files)
                    if resp.status_code == 200:
                        return resp.json().get("result")
                    logger.error(f"sendVideo failed: {resp.status_code} - {resp.text}")
        except Exception as e:
            logger.error(f"Exception in send_video ({type(e).__name__}): {e!r}")
        return None

    async def send_audio(
        self,
        chat_id: Union[int, str],
        audio_path: Path,
        caption: Optional[str] = None,
        title: Optional[str] = None,
        performer: Optional[str] = None,
        reply_markup: Optional[Dict[str, Any]] = None,
        parse_mode: str = "HTML"
    ) -> Optional[Dict[str, Any]]:
        data: Dict[str, Any] = {"chat_id": str(chat_id), "parse_mode": parse_mode}
        if caption:
            data["caption"] = caption[:1024]
        if title:
            data["title"] = title[:128]
        if performer:
            data["performer"] = performer[:128]
        if reply_markup:
            data["reply_markup"] = json.dumps(reply_markup)

        try:
            with open(audio_path, "rb") as f:
                files = {"audio": (audio_path.name, f, "audio/mpeg")}
                resp = await self.client.post(f"{self.base_url}/sendAudio", data=data, files=files, timeout=120.0)
                if resp.status_code == 200:
                    return resp.json().get("result")
                if resp.status_code == 400 and "BUTTON_DATA_INVALID" in resp.text and "reply_markup" in data:
                    logger.warning("sendAudio hit BUTTON_DATA_INVALID; retrying without reply_markup.")
                    data.pop("reply_markup", None)
                    f.seek(0)
                    resp_retry = await self.client.post(f"{self.base_url}/sendAudio", data=data, files=files, timeout=120.0)
                    if resp_retry.status_code == 200:
                        return resp_retry.json().get("result")
                elif resp.status_code == 400 and parse_mode:
                    data.pop("parse_mode", None)
                    f.seek(0)
                    resp_retry = await self.client.post(f"{self.base_url}/sendAudio", data=data, files=files, timeout=120.0)
                    if resp_retry.status_code == 200:
                        return resp_retry.json().get("result")
                logger.error(f"sendAudio failed: {resp.status_code} - {resp.text}")
        except Exception as e:
            logger.error(f"Exception in send_audio: {e}")
        return None

    async def download_file_bytes(self, file_id: str) -> Optional[bytes]:
        """Downloads a Telegram file (e.g. user-sent photo) by file_id and returns raw bytes."""
        try:
            resp = await self.client.get(f"{self.base_url}/getFile", params={"file_id": file_id}, timeout=20.0)
            resp.raise_for_status()
            file_path = resp.json().get("result", {}).get("file_path")
            if not file_path:
                return None
            file_url = f"https://api.telegram.org/file/bot{self.token}/{file_path}"
            dl = await self.client.get(file_url, timeout=30.0)
            dl.raise_for_status()
            return dl.content
        except Exception as e:
            logger.error(f"Exception in download_file_bytes: {e}")
            return None
