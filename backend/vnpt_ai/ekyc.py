"""VNPT eKYC, used at the consent step: the owner's ID card + selfie.

App (server-to-server) endpoints are used; the /web/ ones are for the web SDK.
Results are personal data: do not log them, and delete the images after use.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .base import FileLike, IDGClient, new_client_session, new_token, together


@dataclass
class OwnerCheck:
    passed: bool
    name: str | None
    id_number: str | None
    birth_day: str | None
    valid_date: str | None
    card_type: str | None
    card_is_real: bool
    face_is_live: bool
    face_match: bool
    face_prob: str | None
    warnings: list[str] = field(default_factory=list)

    def __repr__(self) -> str:  # keep PII out of logs
        return f"OwnerCheck(passed={self.passed}, card_is_real={self.card_is_real}, face_is_live={self.face_is_live}, face_match={self.face_match})"


class EKYC(IDGClient):
    service = "EKYC"

    def _base(self) -> dict[str, Any]:
        return {"client_session": new_client_session("VERMILION_API"), "token": new_token()}

    async def ocr_id(self, front_hash: str, back_hash: str, *, card_type: int = -1, validate_postcode: bool = True,
                     crop_param: str = "0,0") -> dict:
        """CCCD/CMND/passport front + back. card_type -1 lets the model classify."""
        body = {**self._base(), "img_front": front_hash, "img_back": back_hash, "type": card_type,
                "validate_postcode": validate_postcode, "crop_param": crop_param}
        return (await self.request("POST", "/ai/v1/ocr/id", json=body)).get("object") or {}

    async def card_liveness(self, img_hash: str) -> dict:
        """Real card or a photo/print/swapped face. object.liveness: success | failure."""
        body = {**self._base(), "img": img_hash, "crop_param": "0,0"}
        return (await self.request("POST", "/ai/v1/card/liveness", json=body)).get("object") or {}

    async def face_liveness(self, img_hash: str) -> dict:
        """Live person in the selfie. object.liveness: success | failure."""
        body = {**self._base(), "img": img_hash}
        return (await self.request("POST", "/ai/v1/face/liveness", json=body)).get("object") or {}

    async def compare(self, front_hash: str, face_hash: str) -> dict:
        """Card portrait vs selfie. object.msg: MATCH | NOMATCH, object.prob."""
        body = {**self._base(), "img_front": front_hash, "img_face": face_hash}
        return (await self.request("POST", "/ai/v1/face/compare", json=body)).get("object") or {}

    async def verify_owner(self, front: FileLike, back: FileLike, selfie: FileLike) -> OwnerCheck:
        # three uploads together, then the four checks together: the owner waits for two calls, not seven
        f, b, s = (x["hash"] for x in await together(self.upload(front, title="ocr front"), self.upload(back, title="ocr back"),
                                                     self.upload(selfie, title="face")))
        ocr, card, face, cmp_ = await together(self.ocr_id(f, b), self.card_liveness(f), self.face_liveness(s), self.compare(f, s))
        warnings: list[str] = []
        for key in ("warning", "general_warning"):
            w = ocr.get(key)
            if isinstance(w, list):
                warnings += [str(x) for x in w]
            elif isinstance(w, dict):
                warnings += [str(x) for x in w.values()]
        card_real = str(card.get("liveness", "")).lower() == "success"
        face_live = str(face.get("liveness", "")).lower() == "success"
        match = str(cmp_.get("msg", "")).upper() == "MATCH"
        return OwnerCheck(passed=card_real and face_live and match, name=ocr.get("name"), id_number=ocr.get("id"),
                          birth_day=ocr.get("birth_day"), valid_date=ocr.get("valid_date"), card_type=ocr.get("card_type"),
                          card_is_real=card_real, face_is_live=face_live, face_match=match,
                          face_prob=None if cmp_.get("prob") is None else str(cmp_.get("prob")), warnings=warnings)
