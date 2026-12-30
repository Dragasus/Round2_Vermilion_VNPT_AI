"""Credentials for VNPT AI services, read from environment variables only.

Each service can have its own key set (the portal may issue one per service).
If a service-specific variable is missing, the shared VNPT_* variable is used:

    SMARTREADER_TOKEN_ID  ->  falls back to  VNPT_TOKEN_ID

The access token can be given directly (ACCESS_TOKEN) or fetched from
/auth/oauth/token with USERNAME and PASSWORD (it then refreshes itself).
Values are never printed: Creds has no readable repr.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

SERVICES = ("EKYC", "SMARTREADER", "SMARTVOICE", "SMARTBOT")


def idg_base_url() -> str:
    return os.getenv("VNPT_IDG_BASE_URL", "https://api.idg.vnpt.vn").rstrip("/")


def smartbot_url() -> str:
    return os.getenv("SMARTBOT_URL", "https://assistant-stream.vnpt.vn/v1/conversation")


class MissingCredentials(RuntimeError):
    """Raised when a key is not set. Names the variables, never their values."""


@dataclass(frozen=True)
class Creds:
    token_id: str = field(repr=False)
    token_key: str = field(repr=False)
    access_token: str | None = field(default=None, repr=False)
    # Only used when access_token is not given.
    username: str | None = field(default=None, repr=False)
    password: str | None = field(default=None, repr=False)
    client_id: str = field(default="clientapp", repr=False)
    client_secret: str = field(default="password", repr=False)

    @property
    def can_login(self) -> bool:
        return bool(self.username and self.password)

    def __repr__(self) -> str:  # never leak secrets in logs or tracebacks
        return "Creds(<hidden>)"


def bearer(token: str) -> str:
    tok = token.strip()
    return tok if tok.lower().startswith("bearer ") else f"Bearer {tok}"


def _get(service: str, name: str) -> tuple[str | None, str]:
    keys = (f"{service}_{name}", f"VNPT_{name}")
    for k in keys:
        v = os.getenv(k)
        if v:
            return v.strip(), k
    return None, " or ".join(keys)


def load_creds(service: str) -> Creds:
    service = service.upper()
    if service not in SERVICES:
        raise ValueError(f"unknown service {service}; expected one of {SERVICES}")
    token_id, tid_name = _get(service, "TOKEN_ID")
    token_key, tkey_name = _get(service, "TOKEN_KEY")
    access, acc_name = _get(service, "ACCESS_TOKEN")
    user, _ = _get(service, "USERNAME")
    pwd, _ = _get(service, "PASSWORD")
    missing = [n for v, n in ((token_id, tid_name), (token_key, tkey_name)) if not v]
    if not access and not (user and pwd):
        missing.append(f"{acc_name} (or {service}_USERNAME + {service}_PASSWORD)")
    if missing:
        raise MissingCredentials(f"{service}: set {', '.join(missing)} in .env")
    extra = {}
    cid, _ = _get(service, "CLIENT_ID")
    csec, _ = _get(service, "CLIENT_SECRET")
    if cid:
        extra["client_id"] = cid
    if csec:
        extra["client_secret"] = csec
    return Creds(token_id=token_id, token_key=token_key, access_token=access, username=user, password=pwd, **extra)


def smartbot_bot_id() -> str:
    v = os.getenv("SMARTBOT_BOT_ID")
    if not v:
        raise MissingCredentials("SMARTBOT: set SMARTBOT_BOT_ID in .env (the bot id from console-smartbot.vnpt.vn)")
    return v.strip()
