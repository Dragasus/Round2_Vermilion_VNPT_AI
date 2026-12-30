"""VNPT SmartReader: document OCR and field extraction.

Flow for every endpoint: upload the file (hash) -> POST the endpoint with
file_hash, file_type, token, client_session, details.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any

from .base import FileLike, IDGClient, VNPTError, new_client_session, new_token

P = "/rpa-service/aidigdoc"


@dataclass
class Extraction:
    fields: dict[str, Any]
    file_hash: str
    warnings: list[str] = field(default_factory=list)
    warning_messages: list[str] = field(default_factory=list)
    num_of_pages: int | None = None
    log_id: str | None = None


def _extraction(res: dict, file_hash: str) -> Extraction:
    obj = dict(res.get("object") or {})
    warnings = obj.pop("warnings", None) or obj.pop("warning", None) or []
    msgs = obj.pop("warning_messages", None) or []
    pages = obj.pop("num_of_pages", None)
    return Extraction(fields=obj, file_hash=file_hash, warnings=list(warnings), warning_messages=list(msgs),
                      num_of_pages=pages, log_id=res.get("logID"))


class SmartReader(IDGClient):
    service = "SMARTREADER"

    async def _extract(self, endpoint: str, file: FileLike, *, details: bool = False, **extra: Any) -> Extraction:
        up = await self.upload(file)
        body = {"file_hash": up["hash"], "file_type": str(up["fileType"]).lower(), "token": new_token(),
                "client_session": new_client_session(), "details": details, **extra}
        res = await self.request("POST", f"{P}{endpoint}", json=body)
        return _extraction(res, up["hash"])

    # -- documents VERMILION uses --------------------------------------------
    async def vat_invoice(self, file: FileLike, *, details: bool = False) -> Extraction:
        """Hóa đơn GTGT -> invoice_number, issued_date, seller_*, buyer_*, totals, line items in `details`."""
        return await self._extract("/v1/ocr/hoa-don-gtgt", file, details=details)

    async def business_registration(self, file: FileLike | list[FileLike], *, details: bool = False) -> Extraction:
        """Giấy ĐKKD (công ty). A list of images is sent as page_hashes."""
        if isinstance(file, list):
            hashes = [(await self.upload(f))["hash"] for f in file]
            body = {"page_hashes": hashes, "file_type": "images", "token": new_token(),
                    "client_session": new_client_session(), "details": details}
            res = await self.request("POST", f"{P}/v1/ocr/dang-ky-kinh-doanh", json=body)
            return _extraction(res, hashes[0])
        return await self._extract("/v1/ocr/dang-ky-kinh-doanh", file, details=details)

    async def household_registration(self, file: FileLike, *, details: bool = False) -> Extraction:
        """Giấy ĐK hộ kinh doanh -> ten_ho_kinh_doanh, ten_nguoi_dai_dien, so_giay_phep_kinh_doanh, nganh_nghe..."""
        return await self._extract("/v1/ocr/dang-ky-ho-kinh-doanh", file, details=details)

    async def ocr_text(self, file: FileLike, *, details: bool = False) -> Extraction:
        """Plain typed text, no tables. Result in fields['phrases']."""
        return await self._extract("/v1/ocr/scan", file, details=details)

    async def scan_table(self, file: FileLike) -> Extraction:
        """Text with tables (bank statements, ledgers). details=true gives rows/columns/html per table."""
        return await self._extract("/v1/ocr/scan-table", file, details=True)

    async def template(self, file: FileLike, template_id: str) -> Extraction:
        """A template configured on console-smartreader.vnpt.vn (e.g. our statement layout)."""
        return await self._extract("/template/ocr", file, template_id=template_id)

    # -- long files: asynchronous scan-table ---------------------------------
    async def scan_table_async(self, file: FileLike, *, exporter: str = "json", poll_every: float = 3.0,
                               timeout: float = 300.0) -> dict:
        """Start a job, poll until the result link is ready. exporter: json | docx | xlsx | xlsx_nsheet.

        Returns the result object; object['link'] is a pre-signed download URL (no keys needed)."""
        up = await self.upload(file)
        body = {"file_hash": up["hash"], "file_type": str(up["fileType"]).lower(), "token": new_token(),
                "client_session": new_client_session(), "details": True, "exporter": exporter}
        start = await self.request("POST", f"{P}/v1/integration/ocr/scan-table", json=body)
        session_id = (start.get("object") or {}).get("session_id")
        if not session_id:
            raise VNPTError(self.service, "/integration/ocr/scan-table", 200, start.get("message"), "no session_id returned")
        deadline = time.monotonic() + timeout
        while True:
            res = await self.request("POST", f"{P}/v1/integration/ocr/scan-table/result", json={"session_id": session_id})
            obj = res.get("object") or {}
            if obj.get("link"):
                obj["session_id"] = session_id
                return obj
            if time.monotonic() >= deadline:
                try:
                    await self.request("POST", f"{P}/v1/integration/ocr/scan-table/cancel", json={"session_id": session_id})
                except VNPTError:
                    pass  # the timeout below is the error worth reporting
                raise VNPTError(self.service, "/integration/ocr/scan-table/result", 200, None,
                                f"not done after {timeout:.0f}s ({obj.get('num_of_processed_page')} pages done)")
            await asyncio.sleep(poll_every)

    async def fetch_export(self, link: str) -> Any:
        """Download the exported result. The link is pre-signed: no VNPT headers are sent."""
        resp = await self.http.get(link, timeout=self.timeout)
        resp.raise_for_status()
        return resp.json() if "json" in resp.headers.get("content-type", "") or link.split("?")[0].endswith(".json") else resp.content
