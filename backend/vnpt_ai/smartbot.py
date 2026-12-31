"""VNPT SmartBot conversation API (streaming, server-sent events).

Unlike an OpenAI-style LLM API (DeepSeek and similar), SmartBot is a *bot*:
- you send one `text` per call plus a `session_id`; the bot keeps the
  conversation on its side, so there is no `messages` history to resend;
- what the bot does is configured on console-smartbot.vnpt.vn (scenarios,
  knowledge base, GenAI template) and identified by `bot_id`;
- a system prompt is passed in `settings.system_prompt`, and only works when
  "tri thức nâng cao" is switched on for that bot;
- extra facts go in `metadata.button_variables` (all values are strings) and
  must exist as variables in the bot's scenario;
- the answer is a list of cards (`card_data`), streamed; card_data_info.status
  0 = final, no streaming; 1 = more coming; 2 = final after streaming.

VERMILION never shows a streamed answer directly: `ask()` collects the whole
answer so that the output guard can check it before anyone sees it.
"""
from __future__ import annotations

import json
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx

from .base import VNPTError, is_ok
from .config import Creds, bearer, load_creds, smartbot_bot_id, smartbot_url

TEXT_CARDS = {"text", "quickreply"}
HANDOFF = "chuyen_gdv"


@dataclass
class BotReply:
    text: str
    cards: list[dict] = field(default_factory=list)
    handoff: bool = False
    events: int = 0
    text_id: str | None = None


def card_text(cards: list[dict]) -> str:
    return "\n".join(str(c.get("text")) for c in cards if c.get("type") in TEXT_CARDS and c.get("text"))


class SmartBot:
    service = "SMARTBOT"

    def __init__(self, bot_id: str | None = None, creds: Creds | None = None, *, url: str | None = None,
                 http: httpx.AsyncClient | None = None, timeout: float = 90.0, max_retries: int = 1):
        self.creds = creds or load_creds(self.service)
        if not self.creds.access_token:
            raise VNPTError(self.service, "/v1/conversation", None, None, "SmartBot needs SMARTBOT_ACCESS_TOKEN (or VNPT_ACCESS_TOKEN)")
        self.bot_id = bot_id or smartbot_bot_id()
        self.url = url or smartbot_url()
        self._http = http
        self._own_http = http is None
        self.timeout = timeout
        self.max_retries = max_retries

    @property
    def http(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(timeout=self.timeout)
        return self._http

    async def aclose(self) -> None:
        if self._own_http and self._http is not None:
            await self._http.aclose()
            self._http = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.aclose()

    def body(self, text: str, *, session_id: str, sender_id: str, variables: dict[str, Any] | None = None,
             system_prompt: str | None = None, advance_prompt: str | None = None, input_channel: str = "livechat",
             tts: dict | None = None) -> dict:
        b: dict[str, Any] = {
            "bot_id": self.bot_id, "sender_id": sender_id, "text": text, "input_channel": input_channel,
            "session_id": session_id,
            "metadata": {"button_variables": [{"variableName": k, "value": "" if v is None else str(v)} for k, v in (variables or {}).items()]},
        }
        if system_prompt is not None or advance_prompt is not None:
            b["settings"] = {"system_prompt": system_prompt or "", "advance_prompt": advance_prompt or ""}
        if tts:
            b["tts_config"] = tts
        return b

    def _headers(self) -> dict[str, str]:
        return {"Authorization": bearer(self.creds.access_token or ""), "Token-id": self.creds.token_id,
                "Token-key": self.creds.token_key, "Content-Type": "application/json",
                "Accept": "text/event-stream", "Cache-Control": "no-cache"}

    async def stream(self, text: str, **kw: Any) -> AsyncIterator[dict]:
        """Yields each `object.sb` as it arrives."""
        payload = self.body(text, **kw)
        async with self.http.stream("POST", self.url, headers=self._headers(), json=payload, timeout=self.timeout) as resp:
            if resp.status_code >= 400:
                raw = await resp.aread()
                try:
                    data = json.loads(raw)
                except ValueError:
                    data = {}
                raise VNPTError(self.service, "/v1/conversation", resp.status_code, data.get("message"), str(data.get("errors") or data.get("error") or "")[:300])
            if "text/event-stream" not in resp.headers.get("content-type", ""):
                yield self._sb(json.loads(await resp.aread()))
                return
            buf: list[str] = []
            async for line in resp.aiter_lines():
                if line.startswith(":"):
                    continue
                if line.startswith("data:"):
                    buf.append(line[5:].lstrip())
                    continue
                if line.strip() == "" and buf:
                    data_str, buf = "\n".join(buf), []
                    if data_str.strip() == "[DONE]":
                        return
                    yield self._sb(json.loads(data_str))
            if buf and "\n".join(buf).strip() not in ("", "[DONE]"):
                yield self._sb(json.loads("\n".join(buf)))

    def _sb(self, event: dict) -> dict:
        if not is_ok(event):
            raise VNPTError(self.service, "/v1/conversation", 200, event.get("message"), str(event.get("errors") or "")[:300], event.get("logID"))
        return ((event.get("object") or {}).get("sb")) or {}

    async def ask(self, text: str, *, session_id: str | None = None, sender_id: str = "vermilion-rm", **kw: Any) -> BotReply:
        """Collects the whole streamed answer. Works whether chunks carry the full text so far or only the new part."""
        session_id = session_id or uuid.uuid4().hex
        attempt, start = 0, time.monotonic()
        late = lambda: time.monotonic() - start > self.timeout / 3  # noqa: E731 - a slow failure is not tried again: the RM is waiting
        while True:
            try:
                return await self._collect(text, session_id=session_id, sender_id=sender_id, **kw)
            except (httpx.TimeoutException, httpx.TransportError) as e:
                if attempt >= self.max_retries or late():
                    raise VNPTError(self.service, "/v1/conversation", None, None, type(e).__name__) from e
            except VNPTError as e:
                if not e.retryable or attempt >= self.max_retries or late():
                    raise
            attempt += 1

    async def _collect(self, text: str, **kw: Any) -> BotReply:
        acc, cards, handoff, n, text_id = "", [], False, 0, None
        async for sb in self.stream(text, **kw):
            n += 1
            cd = sb.get("card_data") or []
            text_id = sb.get("text_id") or text_id
            handoff = handoff or any(c.get("type") == HANDOFF for c in cd)
            new = card_text(cd)
            if new:
                acc = new if new.startswith(acc) else acc + new
            if cd:
                cards = cd
            status = (sb.get("card_data_info") or {}).get("status")
            if status in (0, 2):  # final message; with no status we read to the end of the stream
                break
        return BotReply(text=acc.strip(), cards=cards, handoff=handoff, events=n, text_id=text_id)
