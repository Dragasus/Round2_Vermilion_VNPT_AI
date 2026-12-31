"""Shared plumbing for the VNPT IDG gateway (api.idg.vnpt.vn).

Every IDG service (eKYC, SmartReader, SmartVoice) works the same way:
- three headers: Authorization (Bearer access_token), Token-id, Token-key;
- files go up first to /file-service/v1/addFile, which returns a hash that the
  AI endpoint takes instead of the file;
- success is the body's "message" code IDG-00000000, not only HTTP 200.
"""
from __future__ import annotations

import asyncio
import logging
import mimetypes
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

from .config import Creds, bearer, idg_base_url, load_creds

log = logging.getLogger("vnpt_ai")

OK_CODES = {"IDG-00000000", "IDG-00000200"}
RETRY_HTTP = {429, 500, 502, 503, 504}
RETRY_CODES = {"IDG-00010004"}  # gateway busy, response took more than 60 s

FileLike = str | Path | bytes | tuple[str, bytes]


class VNPTError(RuntimeError):
    """A call that did not succeed. Carries codes, never keys."""

    def __init__(self, service: str, path: str, http_status: int | None, code: str | None, detail: str, log_id: str | None = None):
        self.service, self.path, self.http_status, self.code, self.detail, self.log_id = service, path, http_status, code, detail, log_id
        parts = [f"{service} {path}:", f"HTTP {http_status}" if http_status else "no response", code or "", detail]
        super().__init__(" ".join(p for p in parts if p))

    @property
    def retryable(self) -> bool:
        return self.http_status is None or self.http_status in RETRY_HTTP or self.code in RETRY_CODES

    @property
    def is_auth(self) -> bool:
        return self.http_status == 401 or (self.code or "").startswith("IDG-00000401")

    @property
    def is_outage(self) -> bool:
        """The service or our keys failed, not the file: a new photo would not help."""
        return self.retryable or self.is_auth or self.code == "IDG-00000404"


def new_token() -> str:
    """The body field "token": any string, used by VNPT to trace logs."""
    return uuid.uuid4().hex


def new_client_session(prefix: str = "VERMILION_WEB") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}_{int(time.time() * 1000)}"


def read_file(file: FileLike) -> tuple[str, bytes]:
    if isinstance(file, tuple):
        return file
    if isinstance(file, bytes):
        return ("upload.bin", file)
    p = Path(file)
    return (p.name, p.read_bytes())


def is_ok(body: Any) -> bool:
    if not isinstance(body, dict):
        return False
    msg = body.get("message")
    if msg:
        return msg in OK_CODES
    return str(body.get("status", "")).upper() == "OK"


def error_from(service: str, path: str, status: int | None, body: Any) -> VNPTError:
    if isinstance(body, dict):
        code = body.get("message") or None
        errs = body.get("errors") or body.get("error") or body.get("status") or ""
        if isinstance(errs, list):
            errs = "; ".join(str(e) for e in errs)
        return VNPTError(service, path, status, code, str(errs)[:300], body.get("logID"))
    return VNPTError(service, path, status, None, "response was not JSON")


async def together(*calls):
    """Run calls at the same time. All of them finish before the first error is raised, so none is left running on a closed client."""
    got = await asyncio.gather(*calls, return_exceptions=True)
    for x in got:
        if isinstance(x, BaseException):
            raise x
    return got


class IDGClient:
    """Base client. Subclasses set `service` to one of config.SERVICES."""

    service = ""

    def __init__(self, creds: Creds | None = None, *, base_url: str | None = None, http: httpx.AsyncClient | None = None,
                 timeout: float = 70.0, max_retries: int = 2, budget: float = 75.0, mac_address: str = "VERMILION-API"):
        self.creds = creds or load_creds(self.service)
        self.base_url = (base_url or idg_base_url()).rstrip("/")
        self._http = http
        self._own_http = http is None
        self.timeout = timeout
        self.max_retries = max_retries
        self.deadline = time.monotonic() + budget  # for all calls of this client: the frontend stops waiting at 90 s
        self._login_lock = asyncio.Lock()
        self.mac_address = mac_address
        self._access_token = self.creds.access_token
        self._token_expiry = float("inf") if self._access_token else 0.0

    # -- lifecycle ---------------------------------------------------------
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

    # -- auth --------------------------------------------------------------
    async def _login(self) -> None:
        if not self.creds.can_login:
            raise VNPTError(self.service, "/auth/oauth/token", None, None, "no access token and no username/password set")
        payload = {"username": self.creds.username, "password": self.creds.password, "client_id": self.creds.client_id,
                   "grant_type": "password", "client_secret": self.creds.client_secret}
        resp = await self.http.post(f"{self.base_url}/auth/oauth/token", json=payload, timeout=self.timeout)
        try:
            body = resp.json()
        except ValueError:
            body = None
        if resp.status_code >= 400 or not isinstance(body, dict) or not body.get("access_token"):
            raise error_from(self.service, "/auth/oauth/token", resp.status_code, body)
        self._access_token = body["access_token"]
        try:
            ttl = float(body.get("expires_in") or 3600)
        except (TypeError, ValueError):
            ttl = 3600.0
        self._token_expiry = time.time() + max(ttl - 60, 30)

    async def _auth_headers(self) -> dict[str, str]:
        async with self._login_lock:  # calls made together share one login
            if not self._access_token or time.time() >= self._token_expiry:
                await self._login()
        return {"Authorization": bearer(self._access_token), "Token-id": self.creds.token_id, "Token-key": self.creds.token_key}

    # -- requests ----------------------------------------------------------
    async def request(self, method: str, path: str, *, json: Any = None, files: Any = None, data: Any = None) -> dict:
        url = path if path.startswith("http") else f"{self.base_url}{path}"
        relogged = False
        attempt = 0
        while True:
            headers = await self._auth_headers()
            headers["mac-address"] = self.mac_address
            if json is not None:
                headers["Content-Type"] = "application/json"
            try:
                resp = await self.http.request(method, url, headers=headers, json=json, files=files, data=data,
                                               timeout=max(5.0, min(self.timeout, self.deadline - time.monotonic())))
            except (httpx.TimeoutException, httpx.TransportError) as e:
                err = VNPTError(self.service, path, None, None, type(e).__name__)
            else:
                try:
                    body = resp.json()
                except ValueError:
                    body = None
                if resp.status_code < 400 and is_ok(body):
                    return body
                err = error_from(self.service, path, resp.status_code, body)
            if err.is_auth and self.creds.can_login and not relogged:
                relogged = True
                self._token_expiry = 0.0  # fetch a new token and try once more
                continue
            if not err.retryable or attempt >= self.max_retries or time.monotonic() + min(2 ** (attempt + 1), 8) >= self.deadline:
                log.warning("VNPT call failed: %s", err)  # holds codes only, no keys
                raise err
            attempt += 1
            await asyncio.sleep(min(2 ** attempt, 8))

    async def upload(self, file: FileLike, *, title: str = "VERMILION", description: str = "VERMILION upload") -> dict:
        """POST /file-service/v1/addFile. Returns the object with "hash" and "fileType"."""
        name, content = read_file(file)
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        body = await self.request("POST", "/file-service/v1/addFile", files={"file": (name, content, mime)},
                                  data={"title": title, "description": description})
        obj = body.get("object") or {}
        if not obj.get("hash"):
            raise VNPTError(self.service, "/file-service/v1/addFile", 200, body.get("message"), "upload returned no hash")
        if not obj.get("fileType"):
            obj["fileType"] = Path(name).suffix.lstrip(".").lower() or "pdf"
        return obj
