"""Minimal Telegram Bot API client over httpx (long polling only)."""
from __future__ import annotations

import logging

import httpx

# httpx logs full request URLs at INFO, and the bot token is part of the URL.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


class TelegramError(Exception):
    pass


class TelegramAPI:
    def __init__(self, token: str, base_url: str = "https://api.telegram.org",
                 proxy: str | None = None, timeout: float = 15.0):
        if not token:
            raise TelegramError("TELEGRAM_BOT_TOKEN is not set in .env")
        self._token = token
        self._base = f"{base_url.rstrip('/')}/bot{token}/"
        self._files = f"{base_url.rstrip('/')}/file/bot{token}/"
        self._http = httpx.Client(timeout=timeout, proxy=proxy or None)

    def _scrub(self, text: str) -> str:
        return str(text).replace(self._token, "<token>")

    def call(self, method: str, http_timeout: float | None = None, files: dict | None = None, **params):
        params = {k: v for k, v in params.items() if v is not None}
        body = {"data": params, "files": files} if files else {"json": params}
        try:
            r = self._http.post(self._base + method, **body,
                                timeout=http_timeout if http_timeout is not None else httpx.USE_CLIENT_DEFAULT)
            data = r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise TelegramError(self._scrub(f"{method}: {type(e).__name__}: {e}")) from None
        if not data.get("ok"):
            raise TelegramError(self._scrub(f"{method}: {data.get('error_code')} {data.get('description')}"))
        return data["result"]

    # --- the few methods the bot uses ---
    def get_me(self) -> dict:
        return self.call("getMe")

    def delete_webhook(self) -> None:
        self.call("deleteWebhook", drop_pending_updates=False)

    def get_updates(self, offset: int | None, poll_timeout: int = 30) -> list[dict]:
        return self.call("getUpdates", http_timeout=poll_timeout + 10, offset=offset,
                         timeout=poll_timeout, allowed_updates=["message", "callback_query"])

    def send_message(self, chat_id: int, text: str, reply_markup: dict | None = None,
                     reply_to: int | None = None) -> dict:
        return self.call("sendMessage", chat_id=chat_id, text=text, reply_markup=reply_markup,
                         reply_parameters={"message_id": reply_to, "allow_sending_without_reply": True}
                         if reply_to else None,
                         link_preview_options={"is_disabled": True})

    def edit_text(self, chat_id: int, message_id: int, text: str) -> dict:
        return self.call("editMessageText", chat_id=chat_id, message_id=message_id, text=text,
                         reply_markup={"inline_keyboard": []})

    def answer_callback(self, callback_id: str, text: str | None = None) -> None:
        self.call("answerCallbackQuery", callback_query_id=callback_id, text=text)

    def send_typing(self, chat_id: int, action: str = "typing") -> None:
        self.call("sendChatAction", chat_id=chat_id, action=action)

    def send_voice(self, chat_id: int, ogg: bytes) -> dict:
        return self.call("sendVoice", http_timeout=60, chat_id=chat_id,
                         files={"voice": ("loji.ogg", ogg, "audio/ogg")})

    def download(self, file_id: str) -> bytes:
        """A file someone sent to the bot (Telegram allows bots up to 20 MB)."""
        path = self.call("getFile", file_id=file_id)["file_path"]
        try:
            r = self._http.get(self._files + path, timeout=60)
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise TelegramError(self._scrub(f"download: {type(e).__name__}: {e}")) from None
        return r.content

    def set_commands(self, commands: list[tuple[str, str]]) -> None:
        self.call("setMyCommands", commands=[{"command": c, "description": d} for c, d in commands])

    def close(self) -> None:
        self._http.close()
