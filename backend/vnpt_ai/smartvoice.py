"""VNPT SmartVoice: RM voice notes -> text, and short summaries.

STT works best on WAV, PCM 16-bit mono, 3-10 s per clip, file <= 10 MB
(the async endpoint takes up to 250 MB / 2 hours).
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

from .base import FileLike, IDGClient, VNPTError, new_client_session, read_file


@dataclass
class Transcript:
    text: str
    confidence: float | None
    audio_seconds: float | None


def _transcript(obj: dict) -> Transcript:
    results = obj.get("results") or obj.get("result") or []
    parts, confs = [], []
    for r in results:
        alts = r.get("alternatives") or []
        if alts:
            parts.append(str(alts[0].get("transcript", "")).strip())
            if 0 <= float(alts[0].get("confidence") or -1) <= 1:  # the live service can give a log score (-1.59): not a share, so left out
                confs.append(float(alts[0]["confidence"]))
    dur = obj.get("audio_duration")
    return Transcript(text=" ".join(p for p in parts if p), confidence=(sum(confs) / len(confs)) if confs else None,
                      audio_seconds=float(dur) if dur is not None else None)


class SmartVoice(IDGClient):
    service = "SMARTVOICE"

    async def transcribe(self, audio: FileLike) -> Transcript:
        name, content = read_file(audio)
        res = await self.request("POST", "/stt-service/v1/grpc/standard",
                                 files={"audioFile": (name, content, "audio/wav" if name.lower().endswith(".wav") else "application/octet-stream")},
                                 data={"clientSession": new_client_session("VERMILION_VOICE")})
        return _transcript(res.get("object") or {})

    async def transcribe_long(self, audio: FileLike, *, poll_every: float = 3.0, timeout: float = 600.0) -> Transcript:
        """Async STT: first call sends the file; later calls send only the same clientSession until status OK."""
        self.deadline = time.monotonic() + timeout + self.timeout  # a long job: not bound by the page's waiting time
        name, content = read_file(audio)
        session = new_client_session("VERMILION_VOICE")
        path = "/stt-service/v1/grpc/async/standard"
        res = await self.request("POST", path, files={"audioFile": (name, content, "application/octet-stream")},
                                 data={"clientSession": session})
        deadline = time.monotonic() + timeout
        while str((res.get("object") or {}).get("status", res.get("status", ""))).upper() == "ACCEPTED":
            if time.monotonic() >= deadline:
                raise VNPTError(self.service, path, 200, None, f"not done after {timeout:.0f}s")
            await asyncio.sleep(poll_every)
            res = await self.request("POST", path, files={"clientSession": (None, session)})
        return _transcript(res.get("object") or {})

    async def summarize(self, text: str, *, language: str = "vi-VN") -> str:
        res = await self.request("POST", "/eval-emotion-service/v1/conversation/summary",
                                 json={"text": text, "languageCode": language, "endMeeting": True})
        return str((res.get("object") or {}).get("summary", "")).strip()
