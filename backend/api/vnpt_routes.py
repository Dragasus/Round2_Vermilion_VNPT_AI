"""VNPT AI services on the case:

  eKYC        consent step: the owner's ID card (front, back) and a selfie -> real card, live face, same person; with the
              business registration (SmartReader), also whether this person is the legal representative
  SmartReader a supplier or sales invoice, or another bank's statement -> a proposed fact for the forecast
  SmartVoice  the RM's voice note after a visit -> text -> proposed payment dates and loan wishes
  SmartBot    the language model behind the assistant (wcf/agent/llm.py, WCF_LLM_PROVIDER=smartbot)

Keys come from the environment only (docs/VNPT_API.md). With a service's keys missing, its form says so and
nothing is called. VNPT_MODE=mock answers from canned results, labelled MOCK on screen, for rehearsals when
the quota is used up: never for a real customer.

What is read stays a proposal until the RM confirms it (api/evidence_routes.py): no VNPT answer changes a figure by itself.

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
from wcf.i18n_data import HOUSEHOLD
from wcf.data import repo
from wcf.evidence import statement as STMT
from wcf.params import ROOT

from . import evidence_routes as ER

UPLOADS = {"vnpt_ekyc", "vnpt_document", "vnpt_voice"}
MOCK_NOTE = "Nhà cung cấp đồng ý cho lùi 15 ngày. Anh chủ cần có tiền trong vòng 9 ngày."
READ_ERRORS = (ValueError, MissingCredentials, VNPTError)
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


def _sniff(data):
    """What a file really is, from its first bytes. The name and the type the browser sends can say anything."""
    if data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n" or (data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
        return "image"
    if data[4:8] == b"ftyp" and data[8:12] in (b"heic", b"heix", b"hevc", b"heim", b"heis", b"mif1", b"msf1", b"heif"):
        return "image"
    return "pdf" if b"%PDF" in data[:1024] else None


def _file(field, allowed, label):
    f = request.files.get(field)
    if not f or not f.filename:
        raise ValueError(f"Choose the {label}")
    data = f.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise ValueError(f"The {label} is larger than 10 MB")
    name = os.path.basename(f.filename)[:120]
    if allowed is AUDIO_EXT:
        if not name.lower().endswith(AUDIO_EXT):
            raise ValueError("Upload the voice note as WAV, MP3, M4A, OGG, WEBM, FLAC or AAC")
    elif _sniff(data) not in (("image",) if allowed is IMAGE else ("image", "pdf")):
        raise ValueError(f"The {label} must be a photo (JPG, PNG, HEIC)" if allowed is IMAGE else f"The {label} must be a PDF or a photo (JPG, PNG, HEIC)")
    return name, data


def _mask_name(name):
    parts = str(name or "").split()
    if not parts:
        return None
    return " ".join([parts[0]] + [p[0] + "*" * (len(p) - 1) for p in parts[1:-1]] + ([parts[-1]] if len(parts) > 1 else []))


def _mask_id(x):
    s = str(x or "")
    return (s[:3] + "*" * max(0, len(s) - 6) + s[-3:]) if len(s) > 6 else ("*" * len(s) if s else None)


def outage(e):
    """True when the service or its keys failed, not the file that was sent."""
    return isinstance(e, MissingCredentials) or (isinstance(e, VNPTError) and e.is_outage)


def _error(e):
    """What the RM reads when a VNPT call fails: the service, the code, what to do. Never a key."""
    if isinstance(e, MissingCredentials):
        return "This VNPT service is not configured on the server (keys missing). Ask the admin to add them to the backend settings."
    if isinstance(e, VNPTError):
        if e.is_auth:
            return f"VNPT {e.service} refused the keys or the quota is used up ({e.code or e.http_status}). Ask the admin to renew the access token."
        if e.is_outage:
            return f"VNPT {e.service} is not answering ({e.code or e.http_status or 'no response'}). Nothing changed on the case. Try again in a few minutes."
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
        raise ValueError("MOCK mode only knows the sample invoices in demo/documents (e.g. tet_order_SYN-SME-0540_1.pdf)")
    vnd = lambda x: f"{x:,.0f}".replace(",", ".") + " VND"  # noqa: E731 - SmartReader writes amounts this way
    return {"invoice_number": d["number"], "serial": "1C26TSY", "issued_date": date.fromisoformat(d["date"]).strftime("%d/%m/%Y"),
            "seller_name": d["seller"], "seller_tax_code": d["seller_tax_code"], "buyer_company_name": d["buyer"],
            "buyer_tax_code": d["buyer_tax_code"], "grand_total_before_tax": vnd(d["subtotal"]), "general_tax_rates": f"{d['vat_rate'] * 100:g}%",
            "total_tax_amount": vnd(d["vat"]), "grand_total_after_tax": vnd(d["total"]), "payment_method": "TM/CK",
            "details": {"Description": [i["name"] for i in d["items"]], "Unit": [i["unit"] for i in d["items"]],
                        "Quantity": [str(i["qty"]) for i in d["items"]], "Unit_price": [vnd(i["price"]) for i in d["items"]],
                        "amount": [vnd(i["amount"]) for i in d["items"]]}}


def _mock_statement(name):
    d = _truth().get(name)
    if not d or d.get("type") != "other_bank_statement":
        raise ValueError("MOCK mode only knows the sample statement other_bank_SYN-SME-0036.pdf in demo/documents")
    vnd = lambda x: f"{x:,.0f}".replace(",", ".") if x else ""  # noqa: E731
    return {"tables": [{"rows": [["Ngày", "Nội dung", "Ghi nợ (VND)", "Ghi có (VND)"]] + [[r[0], r[1], vnd(r[2]), vnd(r[3])] for r in d["rows"]]}]}


def _representative(fields):
    """The legal representative's name on a business or household registration. The field name differs between the two layouts."""
    def walk(x, path=""):
        if isinstance(x, dict) and "text" in x:
            yield path, x["text"]
        elif isinstance(x, dict):
            for k, v in x.items():
                yield from walk(v, f"{path}.{k}")
        elif isinstance(x, list):
            for v in x:
                yield from walk(v, path)
        else:
            yield path, x
    for path, v in walk(fields):
        p = path.lower()
        if "dai_dien" in p and ("ten" in p.rsplit(".", 1)[-1] or "name" in p) and isinstance(v, str) and v.strip():
            return v.strip()
    below = False  # the page's own lines: the first "Họ và tên" after the heading "Người đại diện theo pháp luật"
    for line in fields.get("text_lines") or []:
        below = below or "nguoi dai dien" in STMT.plain(line)
        k, _, v = line.partition(":")
        if below and v.strip() and "ho va ten" in STMT.plain(k):
            return v.strip()
    return None


# ---------------------------------------------------------------- matching a read invoice against the ledger
def match_invoice(sme_id, rec):
    """Which open receivable (the customer sold) or payable (the customer bought) this invoice is, if any.
    Same tax code on the right side, same issue date, amount within 0.5% or VND 1,000."""
    seen = ER.current_view(sme_id)
    case = seen.case(sme_id)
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
    rows = seen.rows(table, sme_id)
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


# ---------------------------------------------------------------- shared by the RM's screens and the owner's link (api/intake_routes.py)
def _mock_owner():
    """Canned identity answers. The file name picks a failing case, so every branch can be rehearsed without an ID card."""
    n = {k: (request.files[k].filename or "").lower() for k in ("front", "selfie", "registration") if k in request.files}
    real, live, match = "fake" not in n.get("front", ""), "notlive" not in n.get("selfie", ""), "nomatch" not in n.get("selfie", "")
    rep = (_truth().get(os.path.basename(request.files["registration"].filename)) or {}).get("representative", "NGUYEN VAN AN") if n.get("registration") else None
    return {"passed": real and live and match, "name": "NGUYEN VAN AN", "id_number": "079200001234", "card_type": "CCCD chip (MOCK)", "card_is_real": real,
            "face_is_live": live, "face_match": match, "face_prob": "0.97" if match else "0.21", "warnings": []}, rep


def check_owner(sme_id):
    """eKYC of the photos in this request, plus the representative's name on the registration. Keeps and returns a masked summary."""
    try:
        front = _file("front", IMAGE, "front of the ID card")
        back_ = _file("back", IMAGE, "back of the ID card")
        selfie = _file("selfie", IMAGE, "selfie")
        reg = _file("registration", DOC, "business registration") if request.files.get("registration") and request.files["registration"].filename else None
        checked_reg, rep = reg is not None, None
        if mode() == "mock":
            chk, rep = _mock_owner()
        else:
            r = _call(EKYC, "verify_owner", front, back_, selfie)
            chk = {k: getattr(r, k) for k in ("passed", "name", "id_number", "card_type", "card_is_real", "face_is_live", "face_match", "face_prob", "warnings")}
            if reg:
                hkd = repo().case(sme_id).loai_hinh == HOUSEHOLD
                rep = _representative(_call(SmartReader, "read_registration", reg, household=hkd).fields)
    except (ValueError, MissingCredentials, VNPTError) as e:
        audit.log("ekyc_failed", sme_id, {"why": type(e).__name__})
        raise
    finally:
        front = back_ = selfie = reg = None  # the images leave memory with the request
    kept = {"passed": bool(chk["passed"]), "name": _mask_name(chk["name"]), "id": _mask_id(chk["id_number"]),
            "card": chk.get("card_type"), "card_is_real": bool(chk["card_is_real"]), "face_is_live": bool(chk["face_is_live"]),
            "face_match": bool(chk["face_match"]), "face_prob": chk.get("face_prob"), "warnings": list(chk.get("warnings") or [])[:5],
            "representative": None if not checked_reg else "not_read" if not rep else "same" if STMT.plain(rep) == STMT.plain(chk["name"]) else "different",
            "mode": mode(), "by": audit.who(), "ts": audit._now()}
    audit.set_extra(sme_id, "ekyc", kept)
    audit.log("ekyc_checked", sme_id, {k: kept[k] for k in ("passed", "card_is_real", "face_is_live", "face_match", "representative", "mode")})
    return kept


def read_paper(sme_id, kind, due=None):
    """SmartReader on the file in this request -> a proposal for the RM. Returns what was read, in short. The forecast does not change here."""
    try:
        name, data = _file("file", DOC, "statement" if kind == "statement" else "invoice")
        if kind == "statement":
            fields = _mock_statement(name) if mode() == "mock" else _call(SmartReader, "scan_table", (name, data)).fields
            got = STMT.read(fields)
        else:
            fields = _mock_invoice(name) if mode() == "mock" else _call(SmartReader, "read_invoice", (name, data)).fields
            rec = invoice_to_record(fields)
    except (ValueError, MissingCredentials, VNPTError) as e:
        audit.log("document_failed", sme_id, {"why": type(e).__name__})
        raise
    if kind == "statement":
        ER.propose_statement(sme_id, got, name, mode())
        audit.log("document_read", sme_id, {"kind": "statement", "lines": got["lines"], "unread": got["unread"], "mode": mode()})
        return {"kind": kind, "file": name, "amount": got["receipts"], "lines": got["lines"], "mode": mode(), "ts": audit._now()}
    m = match_invoice(sme_id, rec)
    ER.propose_invoice(sme_id, rec, m, name, mode(), due)
    st = audit.get_state(sme_id)
    docs = [d for d in (st.get("documents") or []) if d.get("number") != rec.get("invoice_number")][-19:]
    docs.append({"file": name, "number": rec.get("invoice_number"), "date": rec.get("issue_date"), "total": rec.get("total_vnd"),
                 "vat": rec.get("vat_vnd"), "seller": pii.Masker(sme_id).mask(rec.get("seller_name") or "") or None,
                 "buyer": pii.Masker(sme_id).mask(rec.get("buyer_name") or "") or None, "lines": len(rec.get("lines") or []),
                 "needs_review": rec.get("needs_review") or [], "sum_ok": rec.get("sum_check_ok"), "match": m,
                 "mode": mode(), "by": audit.who(), "ts": audit._now()})
    audit.set_extra(sme_id, "documents", docs)
    audit.log("document_read", sme_id, {"number": rec.get("invoice_number"), "match": m["status"], "mode": mode()})
    return {"kind": "invoice", "file": name, "number": rec.get("invoice_number"), "date": rec.get("issue_date"), "amount": rec.get("total_vnd"), "due": due,
            "match": m["status"], "mode": mode(), "ts": audit._now()}


def register(app, *, page_model, case_or_404, needs_consent, back):
    """Adds the VNPT routes to the backend app (called from api/app.py)."""

    @app.get("/api/vnpt/status")
    def api_vnpt_status():
        return vnpt_status()

    @app.post("/case/<sme_id>/ekyc", endpoint="vnpt_ekyc")
    def ekyc(sme_id):
        """Owner check at the consent step. The result helps the RM; consent is still recorded by the RM."""
        case_or_404(sme_id)
        try:
            check_owner(sme_id)
        except READ_ERRORS as e:
            return page_model("consent.html", sme_id=sme_id, st=audit.get_state(sme_id), ekyc_error=_error(e)), 422
        return back_to_consent(sme_id)

    def back_to_consent(sme_id):
        from flask import redirect, url_for
        return redirect(url_for("case_page", sme_id=sme_id) + "#ekyc")

    @app.post("/case/<sme_id>/document", endpoint="vnpt_document")
    @needs_consent
    def document(sme_id):
        """Read an invoice or another bank's statement. The result waits for the RM; the forecast is not changed here."""
        try:
            read_paper(sme_id, "statement" if request.form.get("kind") == "statement" else "invoice")
        except READ_ERRORS as e:
            return back(sme_id, "papers", doc_error=_error(e)[:300])
        return back(sme_id, "papers")

    @app.post("/case/<sme_id>/voice", endpoint="vnpt_voice")
    @needs_consent
    def voice(sme_id):
        """The RM's note after a visit, as audio -> text -> proposed payment dates and loan wishes, each confirmed by the RM."""
        try:
            name, data = _file("audio", AUDIO_EXT, "voice note")
            if mode() == "mock":
                text, conf = MOCK_NOTE, 0.93
            else:
                t = _call(SmartVoice, "transcribe", (name, data))
                text, conf = t.text, t.confidence
        except (ValueError, MissingCredentials, VNPTError) as e:
            audit.log("voice_failed", sme_id, {"why": type(e).__name__})
            return back(sme_id, "papers", voice_error=_error(e)[:300])
        finally:
            data = None
        text = (text or "").strip()[:1000]
        if not text:
            return back(sme_id, "papers", voice_error="No speech was recognised in the recording")
        found = ER.propose_note(sme_id, text, "voice note", mode())
        audit.set_extra(sme_id, "voice", {"text": pii.Masker(sme_id).mask(text), "confidence": conf, "found": len(found),
                                          "mode": mode(), "by": audit.who(), "ts": audit._now()})
        return back(sme_id, "papers", **({} if found else {"notice": "note"}))

    return app
