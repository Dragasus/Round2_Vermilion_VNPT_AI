"""VNPT AI services on the case:

  eKYC        consent step: the owner's ID card (front, back) and a selfie -> real card, live face, same person
  SmartReader a VAT invoice (PDF or photo) -> fields -> matched against the customer's receivables or payables
  SmartVoice  the customer's voice note -> text -> the same constraint reader as the typed box
  SmartBot    the language model behind the assistant (wcf/agent/llm.py, WCF_LLM_PROVIDER=smartbot)

Keys come from the environment only (docs/VNPT_API.md). With a service's keys missing, its form says so and
nothing is called. VNPT_MODE=mock answers from canned results, labelled MOCK on screen, for rehearsals when
the quota is used up: never for a real customer.

Personal data: ID images, selfies and audio are read into memory, sent to VNPT and dropped; nothing is written
to disk. Only a masked summary (name and ID number partly hidden, pass/fail flags) is kept on the case.
"""
from __future__ import annotations

import asyncio
import json
import os
from datetime import date

from flask import request

from vnpt_ai import EKYC, SmartReader, SmartVoice
from vnpt_ai.base import VNPTError
from vnpt_ai.config import MissingCredentials, load_creds, smartbot_bot_id
from vnpt_ai.parsers import invoice_to_record
from wcf import audit, fmt, pii
from wcf import prefs as PR
from wcf.agent.agent import read_constraints
from wcf.data import repo
from wcf.params import ROOT

UPLOADS = {"vnpt_ekyc", "vnpt_document", "vnpt_voice"}
MAX_FILE = 10 * 1024 * 1024
IMAGE = {"image/jpeg", "image/png", "image/heic", "image/heif", "image/webp"}
DOC = IMAGE | {"application/pdf"}
AUDIO_EXT = (".wav", ".mp3", ".m4a", ".ogg", ".webm", ".flac", ".aac")
SERVICE_NAMES = {"ekyc": "eKYC", "smartreader": "SmartReader", "smartvoice": "SmartVoice", "smartbot": "SmartBot"}


def mode():
    return "mock" if os.environ.get("VNPT_MODE", "").lower() == "mock" else "live"


def _configured(service):
    try:
        load_creds(service)
    except (MissingCredentials, ValueError):
        return False
    if service == "SMARTBOT":
        try:
            return bool(smartbot_bot_id())
        except Exception:  # noqa: BLE001 - a missing bot id only means "not configured"
            return False
    return True


def vnpt_status():
    """Which services can be used now. Names only, never a key."""
    m = mode()
    out = {k: (m == "mock" or _configured(k.upper())) for k in SERVICE_NAMES}
    out["smartbot"] = os.environ.get("WCF_LLM_PROVIDER", "offline").lower() == "smartbot" and _configured("SMARTBOT")
    return {"mode": m, "services": out, "names": SERVICE_NAMES}


def _call(cls, method, *args, **kw):
    async def go():
        async with cls() as client:
            return await getattr(client, method)(*args, **kw)
    return asyncio.run(go())


def _file(field, allowed, label):
    f = request.files.get(field)
    if not f or not f.filename:
        raise ValueError(f"Choose the {label}")
    data = f.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise ValueError(f"The {label} is larger than 10 MB")
    ctype = (f.mimetype or "").lower()
    name = os.path.basename(f.filename)[:120]
    if allowed is AUDIO_EXT:
        if not name.lower().endswith(AUDIO_EXT):
            raise ValueError("Upload the voice note as WAV, MP3, M4A, OGG, WEBM, FLAC or AAC")
    elif ctype not in allowed and not name.lower().endswith((".pdf", ".jpg", ".jpeg", ".png", ".heic")):
        raise ValueError(f"The {label} must be a PDF or a photo (JPG, PNG, HEIC)")
    return name, data


def _mask_name(name):
    parts = str(name or "").split()
    if not parts:
        return None
    return " ".join([parts[0]] + [p[0] + "*" * (len(p) - 1) for p in parts[1:-1]] + ([parts[-1]] if len(parts) > 1 else []))


def _mask_id(x):
    s = str(x or "")
    return (s[:3] + "*" * max(0, len(s) - 6) + s[-3:]) if len(s) > 6 else ("*" * len(s) if s else None)


def _error(e):
    """What the RM reads when a VNPT call fails: the service, the code, what to do. Never a key."""
    if isinstance(e, MissingCredentials):
        return "This VNPT service is not configured on the server (keys missing). Ask the admin to add them to the backend settings."
    if isinstance(e, VNPTError):
        if e.is_auth:
            return f"VNPT {e.service} refused the keys or the quota is used up ({e.code or e.http_status}). Ask the admin to renew the access token."
        return f"VNPT {e.service} could not read this file ({e.code or e.http_status}). Try a sharper photo or a PDF."
    return str(e)


# ---------------------------------------------------------------- mock answers (rehearsal only, labelled on screen)
def _truth():
    out = {}
    for p in (ROOT / "demo" / "documents" / "ground_truth.json", ROOT / "data" / "synthsme" / "documents" / "ground_truth.json"):
        try:
            out.update({d["file"]: d for d in json.loads(p.read_text(encoding="utf-8"))})
        except (OSError, ValueError):
            continue
    return out


def _mock_invoice(name):
    d = _truth().get(name)
    if not d or d.get("type") != "invoice":
        raise ValueError("MOCK mode only knows the sample invoices in data/synthsme/documents (e.g. demo_SYN-SME-0040_1.pdf)")
    vnd = lambda x: f"{x:,.0f}".replace(",", ".") + " VND"  # noqa: E731 - SmartReader writes amounts this way
    return {"invoice_number": d["number"], "serial": "1C26TSY", "issued_date": date.fromisoformat(d["date"]).strftime("%d/%m/%Y"),
            "seller_name": d["seller"], "seller_tax_code": d["seller_tax_code"], "buyer_company_name": d["buyer"],
            "buyer_tax_code": d["buyer_tax_code"], "grand_total_before_tax": vnd(d["subtotal"]), "general_tax_rates": f"{d['vat_rate'] * 100:g}%",
            "total_tax_amount": vnd(d["vat"]), "grand_total_after_tax": vnd(d["total"]), "payment_method": "TM/CK",
            "details": {"Description": [i["name"] for i in d["items"]], "Unit": [i["unit"] for i in d["items"]],
                        "Quantity": [str(i["qty"]) for i in d["items"]], "Unit_price": [vnd(i["price"]) for i in d["items"]],
                        "amount": [vnd(i["amount"]) for i in d["items"]]}}


# ---------------------------------------------------------------- matching a read invoice against the ledger
def match_invoice(sme_id, rec):
    """Which open receivable (the customer sold) or payable (the customer bought) this invoice is, if any.
    Same tax code on the right side, same issue date, amount within 0.5% or VND 1,000."""
    case = repo().case(sme_id)
    tax = str(case.ma_so_thue_gia_lap)
    total, day = rec.get("total_vnd"), rec.get("issue_date")
    if total is None:
        return {"status": "unreadable", "text": "The total could not be read, so it cannot be matched"}
    if rec.get("seller_tax_code") == tax:
        table, side, col_date = "accounts_receivable", "sold by the customer", "ngay_hoa_don"
    elif rec.get("buyer_tax_code") == tax:
        table, side, col_date = "accounts_payable", "bought by the customer", "ngay_hoa_don"
    else:
        return {"status": "other_party", "text": "Neither the seller's nor the buyer's tax code is this customer's"}
    rows = repo().rows(table, sme_id)
    near = rows[(rows.gia_tri_vnd - total).abs() <= max(1000.0, 0.005 * total)]
    if day:
        near = near[near[col_date].astype(str).str[:10] == day]
    if near.empty:
        return {"status": "not_in_ledger", "side": side,
                "text": f"Invoice {side}, but no {'receivable' if table == 'accounts_receivable' else 'bill'} on file has this date and amount: ask the customer"}
    r = near.iloc[0]
    rid = r.invoice_id if table == "accounts_receivable" else r.bill_id
    who = r.ten_khach_hang if table == "accounts_receivable" else r.ten_nha_cung_cap
    return {"status": "matched", "side": side, "id": str(rid), "who": str(who), "open": float(r.con_lai_vnd),
            "text": f"Matches {rid} ({who}), {fmt.vnd(float(r.gia_tri_vnd))}, {'still open' if r.con_lai_vnd > 0 else 'settled'}"}


def register(app, *, page_model, result_for, case_or_404, needs_consent, save_scenario, back, err):
    """Adds the VNPT routes to the backend app (called from api/app.py)."""

    @app.get("/api/vnpt/status")
    def api_vnpt_status():
        return vnpt_status()

    @app.post("/case/<sme_id>/ekyc", endpoint="vnpt_ekyc")
    def ekyc(sme_id):
        """Owner check at the consent step. The result helps the RM; consent is still recorded by the RM."""
        case_or_404(sme_id)
        try:
            front = _file("front", IMAGE, "front of the ID card")
            back_ = _file("back", IMAGE, "back of the ID card")
            selfie = _file("selfie", IMAGE, "selfie")
            if mode() == "mock":
                chk = {"passed": True, "name": "NGUYEN VAN AN", "id_number": "079200001234", "card_type": "CCCD chip (MOCK)",
                       "card_is_real": True, "face_is_live": True, "face_match": True, "face_prob": "0.97", "warnings": []}
            else:
                r = _call(EKYC, "verify_owner", front, back_, selfie)
                chk = {k: getattr(r, k) for k in ("passed", "name", "id_number", "card_type", "card_is_real", "face_is_live",
                                                  "face_match", "face_prob", "warnings")}
        except (ValueError, MissingCredentials, VNPTError) as e:
            audit.log("ekyc_failed", sme_id, {"why": type(e).__name__})
            return page_model("consent.html", sme_id=sme_id, st=audit.get_state(sme_id), ekyc_error=_error(e)), 422
        finally:
            front = back_ = selfie = None  # the images leave memory with the request
        kept = {"passed": bool(chk["passed"]), "name": _mask_name(chk["name"]), "id": _mask_id(chk["id_number"]),
                "card": chk.get("card_type"), "card_is_real": bool(chk["card_is_real"]), "face_is_live": bool(chk["face_is_live"]),
                "face_match": bool(chk["face_match"]), "face_prob": chk.get("face_prob"), "warnings": list(chk.get("warnings") or [])[:5],
                "mode": mode(), "by": audit.who(), "ts": audit._now()}
        audit.set_extra(sme_id, "ekyc", kept)
        audit.log("ekyc_checked", sme_id, {k: kept[k] for k in ("passed", "card_is_real", "face_is_live", "face_match", "mode")})
        return back_to_consent(sme_id)

    def back_to_consent(sme_id):
        from flask import redirect, url_for
        return redirect(url_for("case_page", sme_id=sme_id) + "#ekyc")

    @app.post("/case/<sme_id>/document", endpoint="vnpt_document")
    @needs_consent
    def document(sme_id):
        """Read a VAT invoice and match it against the ledger. Evidence for the RM; the forecast is not changed."""
        try:
            name, data = _file("file", DOC, "invoice")
            fields = _mock_invoice(name) if mode() == "mock" else _call(SmartReader, "vat_invoice", (name, data), details=True).fields
            rec = invoice_to_record(fields)
        except (ValueError, MissingCredentials, VNPTError) as e:
            audit.log("document_failed", sme_id, {"why": type(e).__name__})
            return back(sme_id, "documents", doc_error=_error(e)[:300])
        m = match_invoice(sme_id, rec)
        st = audit.get_state(sme_id)
        docs = [d for d in (st.get("documents") or []) if d.get("number") != rec.get("invoice_number")][-19:]
        docs.append({"file": name, "number": rec.get("invoice_number"), "date": rec.get("issue_date"), "total": rec.get("total_vnd"),
                     "vat": rec.get("vat_vnd"), "seller": pii.Masker(sme_id).mask(rec.get("seller_name") or "") or None,
                     "buyer": pii.Masker(sme_id).mask(rec.get("buyer_name") or "") or None, "lines": len(rec.get("lines") or []),
                     "needs_review": rec.get("needs_review") or [], "sum_ok": rec.get("sum_check_ok"), "match": m,
                     "mode": mode(), "by": audit.who(), "ts": audit._now()})
        audit.set_extra(sme_id, "documents", docs)
        audit.log("document_read", sme_id, {"number": rec.get("invoice_number"), "match": m["status"], "mode": mode()})
        return back(sme_id, "documents")

    @app.post("/case/<sme_id>/voice", endpoint="vnpt_voice")
    @needs_consent
    def voice(sme_id):
        """The customer's own words as audio -> text -> the constraint reader used by the typed box."""
        try:
            name, data = _file("audio", AUDIO_EXT, "voice note")
            if mode() == "mock":
                text, conf = "Tôi không muốn thế chấp nhà, cần có tiền trong vòng 9 ngày.", 0.93
            else:
                t = _call(SmartVoice, "transcribe", (name, data))
                text, conf = t.text, t.confidence
        except (ValueError, MissingCredentials, VNPTError) as e:
            audit.log("voice_failed", sme_id, {"why": type(e).__name__})
            return back(sme_id, "top", voice_error=_error(e)[:300])
        finally:
            data = None
        text = (text or "").strip()[:500]
        if not text:
            return back(sme_id, "top", voice_error="No speech was recognised in the recording")
        got = read_constraints(text, sme_id, repo().case(sme_id))
        audit.set_extra(sme_id, "voice", {"text": pii.Masker(sme_id).mask(text), "confidence": conf, "found": PR.describe(got["constraints"]),
                                          "mode": mode(), "by": audit.who(), "ts": audit._now()})
        if not got["constraints"]:
            return back(sme_id, "top", notice="constraints")
        sc = dict(audit.get_scenario(sme_id))
        sc["prefs"] = {**(sc.get("prefs") or {}), **got["constraints"]}
        save_scenario(sme_id, sc, "Customer constraints changed (voice note)")
        return back(sme_id, "top")

    return app
