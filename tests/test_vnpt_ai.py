"""Offline tests: every VNPT call is answered by a fake server (httpx.MockTransport).

Response bodies are copied from the BTC documents, so these tests check our
request shapes and parsing against the documented contract. They do not prove
the real gateway accepts them: scripts/smoke_vnpt.py does that with real keys.
"""
from __future__ import annotations

import json

import httpx
import pytest

from vnpt_ai import EKYC, SmartBot, SmartReader, SmartVoice, VNPTError, invoice_to_record, load_creds, parse_vn_date, parse_vnd
from vnpt_ai.config import Creds, MissingCredentials

CREDS = Creds(token_id="tid-secret-123", token_key="tkey-secret-456", access_token="acc-secret-789")
OK = "IDG-00000000"


def mock(handler):
    calls = []

    def wrapped(request: httpx.Request):
        calls.append(request)
        return handler(request, len(calls))

    return httpx.AsyncClient(transport=httpx.MockTransport(wrapped)), calls


def upload_resp(file_type="pdf"):
    return httpx.Response(200, json={"message": OK, "object": {"hash": "idg/HASH-1", "fileType": file_type, "fileName": "x"}})


# -- config ----------------------------------------------------------------
def test_missing_creds_names_variables_not_values(monkeypatch):
    for k in ("SMARTREADER_TOKEN_ID", "VNPT_TOKEN_ID", "SMARTREADER_TOKEN_KEY", "VNPT_TOKEN_KEY",
              "SMARTREADER_ACCESS_TOKEN", "VNPT_ACCESS_TOKEN", "SMARTREADER_USERNAME", "VNPT_USERNAME"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("VNPT_TOKEN_ID", "value-should-not-appear")
    with pytest.raises(MissingCredentials) as e:
        load_creds("SMARTREADER")
    assert "SMARTREADER_TOKEN_KEY" in str(e.value) and "value-should-not-appear" not in str(e.value)


def test_service_specific_overrides_shared(monkeypatch):
    monkeypatch.setenv("VNPT_TOKEN_ID", "shared")
    monkeypatch.setenv("VNPT_TOKEN_KEY", "shared")
    monkeypatch.setenv("VNPT_ACCESS_TOKEN", "shared")
    monkeypatch.setenv("EKYC_TOKEN_ID", "ekyc-own")
    c = load_creds("EKYC")
    assert c.token_id == "ekyc-own" and c.token_key == "shared"
    assert "shared" not in repr(c) and "ekyc-own" not in repr(c)


# -- SmartReader -------------------------------------------------------------
INVOICE_OBJ = {  # the example response in the VAT invoice document
    "buyer_company_name": "", "num_of_pages": 1, "buyer_address": "TẦNG 4, SỐ 113 NGUYỄN TRÃI",
    "buyer_tax_code": "", "warning_messages": [], "rates": "", "grand_total_after_tax": "66.336.289 VND",
    "warnings": [], "buyer_name": "CÔNG TY TNHH SX VÀ ĐẦU TƯ MINH PHONG", "general_tax_rates": "8",
    "type": "HÓA ĐƠN GIÁ TRỊ GIA TĂNG", "grand_total_before_tax": "", "seller_address": "",
    "seller_tax_code": "3700319982", "issued_date": "28/07/2022", "seller_name": "CÔNG TY TNHH DUNLOPILLO (VIỆT NAM)",
    "signed_by": "CÔNG TY TNHH DUNLOPILLO (VIỆT NAM)", "serial": "1C22TAA", "signed_date": "28/07/2022",
    "total_tax_amount": "4.913.799 VND",
    "details": {"tax_amount": [], "amount": ["32.879.780"], "Description": ["NỆM DUN AUDREY NB 200X180X25CM VN"],
                "total_amount": [], "tax_percentage": [], "Description_note": [], "Quantity": ["5"],
                "Unit_price": ["6.575.956"], "Unit": ["PCS"]},
    "invoice_number": "00000899", "payment_method": "TM/CK",
}


async def test_vat_invoice_uploads_then_extracts_with_hash_and_headers():
    def handler(req, n):
        if req.url.path.endswith("/addFile"):
            return upload_resp("pdf")
        return httpx.Response(200, json={"message": OK, "status": "OK", "statusCode": 200, "object": INVOICE_OBJ, "logID": "L1"})

    http, calls = mock(handler)
    async with SmartReader(CREDS, http=http) as sr:
        ex = await sr.vat_invoice(("hoa-don.pdf", b"%PDF-1.4"))
    assert [c.url.path for c in calls] == ["/file-service/v1/addFile", "/rpa-service/aidigdoc/v1/ocr/hoa-don-gtgt"]
    for c in calls:
        assert c.headers["Authorization"] == "Bearer acc-secret-789"
        assert c.headers["Token-id"] == "tid-secret-123" and c.headers["Token-key"] == "tkey-secret-456"
    body = json.loads(calls[1].content)
    assert body["file_hash"] == "idg/HASH-1" and body["file_type"] == "pdf" and body["details"] is False
    assert body["token"] and body["client_session"]
    assert ex.fields["invoice_number"] == "00000899" and ex.num_of_pages == 1 and "warnings" not in ex.fields


def test_invoice_to_record_parses_vietnamese_numbers_and_dates():
    rec = invoice_to_record({k: v for k, v in INVOICE_OBJ.items() if k not in ("warnings", "warning_messages", "num_of_pages")})
    assert rec["total_vnd"] == 66336289 and rec["vat_vnd"] == 4913799
    assert rec["subtotal_vnd"] == 66336289 - 4913799 and rec["vat_rate"] == pytest.approx(0.08)
    assert rec["issue_date"] == "2022-07-28" and rec["seller_tax_code"] == "3700319982"
    assert rec["buyer_name"] == "CÔNG TY TNHH SX VÀ ĐẦU TƯ MINH PHONG"
    assert rec["lines"][0] == {"name": "NỆM DUN AUDREY NB 200X180X25CM VN", "unit": "PCS", "qty": 5, "unit_price": 6575956, "amount": 32879780}
    # the example shows one of several lines, so the lines do not add up to the subtotal: flagged for the RM
    assert rec["sum_check_ok"] is False and "lines_do_not_add_up" in rec["needs_review"]


def test_details_true_low_confidence_goes_to_review():
    rec = invoice_to_record({"invoice_number": {"text": "0001", "confidence_score": 0.99},
                             "issued_date": {"text": "01/12/2026", "confidence_score": 0.55},
                             "seller_tax_code": {"text": "0101", "confidence_score": 0.97},
                             "grand_total_after_tax": {"text": "1.100.000 VND", "confidence_score": 0.9}})
    assert rec["issue_date"] == "2026-12-01" and rec["total_vnd"] == 1100000
    assert rec["needs_review"] == ["issued_date"]


@pytest.mark.parametrize("text,expected", [
    ("66.336.289 VND", 66336289), ("1,234,567", 1234567), ("12,5", 12.5), ("0.08", 0.08), ("8", 8),
    ("-2.500.000 đ", -2500000), ("", None), (None, None), ("VND", None), ("1.234.567,89", 1234567.89),
])
def test_parse_vnd(text, expected):
    got = parse_vnd(text)
    assert got == (pytest.approx(expected) if expected is not None else None)


def test_parse_vn_date():
    assert parse_vn_date("28/07/2022").isoformat() == "2022-07-28"
    assert parse_vn_date("Ngày 05 tháng 1 năm 2027").isoformat() == "2027-01-05"
    assert parse_vn_date("31/02/2026") is None and parse_vn_date("") is None


async def test_image_upload_passes_its_file_type():
    def handler(req, n):
        if req.url.path.endswith("/addFile"):
            return upload_resp("png")
        return httpx.Response(200, json={"message": OK, "object": {"ten_ho_kinh_doanh": "HỘ KD A"}})

    http, calls = mock(handler)
    async with SmartReader(CREDS, http=http) as sr:
        ex = await sr.household_registration(("hkd.png", b"\x89PNG"))
    assert json.loads(calls[1].content)["file_type"] == "png"
    assert calls[1].url.path.endswith("/v1/ocr/dang-ky-ho-kinh-doanh") and ex.fields["ten_ho_kinh_doanh"] == "HỘ KD A"


async def test_business_registration_images_use_page_hashes():
    def handler(req, n):
        if req.url.path.endswith("/addFile"):
            return httpx.Response(200, json={"message": OK, "object": {"hash": f"h{n}", "fileType": "jpg"}})
        return httpx.Response(200, json={"message": OK, "object": {"MA_SO_DOANH_NGHIEP": "0400453269"}})

    http, calls = mock(handler)
    async with SmartReader(CREDS, http=http) as sr:
        await sr.business_registration([("p1.jpg", b"1"), ("p2.jpg", b"2")])
    body = json.loads(calls[-1].content)
    assert body["page_hashes"] == ["h1", "h2"] and body["file_type"] == "images" and "file_hash" not in body


async def test_scan_table_async_polls_until_link():
    def handler(req, n):
        p = req.url.path
        if p.endswith("/addFile"):
            return upload_resp()
        if p.endswith("/integration/ocr/scan-table"):
            return httpx.Response(200, json={"message": OK, "object": {"session_id": "S1"}})
        if p.endswith("/result") and n < 5:
            return httpx.Response(200, json={"message": OK, "object": {"warning": ["request_dang_trong_qua_trinh_xu_ly"], "num_of_processed_page": 1}})
        return httpx.Response(200, json={"message": OK, "object": {"num_of_pages": 3, "link": "https://s3.example/result.json?sig=x"}})

    http, calls = mock(handler)
    async with SmartReader(CREDS, http=http) as sr:
        res = await sr.scan_table_async(("saoke.pdf", b"%PDF"), poll_every=0)
    assert res["link"].startswith("https://") and res["session_id"] == "S1"
    assert json.loads(calls[1].content)["exporter"] == "json"
    assert sum(1 for c in calls if c.url.path.endswith("/result")) == 3


# -- errors and retries --------------------------------------------------------
async def test_auth_error_is_not_retried_and_hides_keys():
    def handler(req, n):
        return httpx.Response(401, json={"message": "IDG-00000401", "errors": ["ACCESS TOKEN IS INVALID"]})

    http, calls = mock(handler)
    async with SmartReader(CREDS, http=http) as sr:
        with pytest.raises(VNPTError) as e:
            await sr.upload(("a.pdf", b"x"))
    assert len(calls) == 1 and e.value.code == "IDG-00000401" and e.value.is_auth
    for secret in ("acc-secret-789", "tid-secret-123", "tkey-secret-456"):
        assert secret not in str(e.value)


async def test_429_then_success_is_retried(monkeypatch):
    monkeypatch.setattr("vnpt_ai.base.asyncio.sleep", _nosleep)

    def handler(req, n):
        if n == 1:
            return httpx.Response(429, json={"message": "IDG-00000429"})
        return upload_resp()

    http, calls = mock(handler)
    async with SmartReader(CREDS, http=http) as sr:
        obj = await sr.upload(("a.pdf", b"x"))
    assert obj["hash"] == "idg/HASH-1" and len(calls) == 2


async def test_http_200_with_error_code_is_an_error():
    def handler(req, n):
        return httpx.Response(200, json={"message": "IDG-00010452", "errors": ["Dữ liệu truyền vào không đúng định dạng"]})

    http, _ = mock(handler)
    async with SmartReader(CREDS, http=http) as sr:
        with pytest.raises(VNPTError) as e:
            await sr.upload(("a.pdf", b"x"))
    assert e.value.code == "IDG-00010452"


async def test_oauth_login_when_no_access_token():
    creds = Creds(token_id="tid", token_key="tkey", username="team@example.com", password="pw")

    def handler(req, n):
        if req.url.path == "/auth/oauth/token":
            assert json.loads(req.content)["grant_type"] == "password"
            return httpx.Response(200, json={"access_token": "fresh-token", "token_type": "bearer", "expires_in": "28800"})
        assert req.headers["Authorization"] == "Bearer fresh-token"
        return upload_resp()

    http, calls = mock(handler)
    async with SmartReader(creds, http=http) as sr:
        await sr.upload(("a.pdf", b"x"))
        await sr.upload(("b.pdf", b"x"))
    assert [c.url.path for c in calls].count("/auth/oauth/token") == 1


# -- eKYC ----------------------------------------------------------------------
async def test_verify_owner_flow():
    def handler(req, n):
        p = req.url.path
        if p.endswith("/addFile"):
            return httpx.Response(200, json={"message": OK, "object": {"hash": f"h{n}", "fileType": "jpg"}})
        if p == "/ai/v1/ocr/id":
            b = json.loads(req.content)
            assert (b["img_front"], b["img_back"], b["type"]) == ("h1", "h2", -1)
            return httpx.Response(200, json={"message": OK, "object": {"name": "NGUYỄN VĂN A", "id": "001090000001", "card_type": "CĂN CƯỚC CÔNG DÂN", "general_warning": []}})
        if p == "/ai/v1/card/liveness":
            return httpx.Response(200, json={"message": OK, "object": {"liveness": "success", "liveness_msg": "Giấy tờ thật"}})
        if p == "/ai/v1/face/liveness":
            return httpx.Response(200, json={"message": OK, "object": {"liveness": "success"}})
        if p == "/ai/v1/face/compare":
            assert json.loads(req.content)["img_face"] == "h3"
            return httpx.Response(200, json={"message": OK, "object": {"msg": "MATCH", "prob": 97.5, "result": "Khuôn mặt khớp 97.5%"}})
        raise AssertionError(p)

    http, calls = mock(handler)
    async with EKYC(CREDS, http=http) as ek:
        r = await ek.verify_owner(("f.jpg", b"1"), ("b.jpg", b"2"), ("s.jpg", b"3"))
    assert r.passed and r.face_match and r.face_prob == "97.5" and r.id_number == "001090000001"
    assert "NGUYỄN" not in repr(r) and "001090000001" not in repr(r)
    assert all(c.headers["mac-address"] for c in calls)


# -- SmartVoice ----------------------------------------------------------------
async def test_transcribe_parses_results():
    def handler(req, n):
        assert req.url.path == "/stt-service/v1/grpc/standard" and b"clientSession" in req.content
        return httpx.Response(200, json={"message": OK, "object": {"results": [
            {"alternatives": [{"transcript": "khách hàng không có tài sản đảm bảo", "confidence": 0.9}], "channelTag": 1.0},
            {"alternatives": [{"transcript": "cần tiền trong 9 ngày", "confidence": 0.8}], "channelTag": 1.0}],
            "status": "OK", "audio_duration": 6.2}})

    http, _ = mock(handler)
    async with SmartVoice(CREDS, http=http) as sv:
        t = await sv.transcribe(("note.wav", b"RIFF"))
    assert t.text == "khách hàng không có tài sản đảm bảo cần tiền trong 9 ngày"
    assert t.audio_seconds == pytest.approx(6.2) and t.confidence == pytest.approx(0.85)


# -- SmartBot ------------------------------------------------------------------
def sse(*events) -> bytes:
    return "".join(f"data: {json.dumps(e, ensure_ascii=False)}\n\n" for e in events).encode()


def ev(text, status, typ="text"):
    return {"message": "IDG-00000200", "object": {"sb": {"text_id": "T1", "card_data": [{"type": typ, "text": text, "buttons": [], "play_type": "text"}],
                                                          "card_data_info": {"totals": 1, "current": 1, "status": status}}, "type": "normal"}}


@pytest.mark.parametrize("events", [
    [ev("Doanh nghiệp", 1), ev("Doanh nghiệp thiếu 1,1 tỷ", 1), ev("Doanh nghiệp thiếu 1,1 tỷ vào tuần 3.", 2)],  # cumulative
    [ev("Doanh nghiệp", 1), ev(" thiếu 1,1 tỷ", 1), ev(" vào tuần 3.", 2)],  # delta
])
async def test_smartbot_collects_stream(events):
    def handler(req, n):
        b = json.loads(req.content)
        assert b["bot_id"] == "BOT-1" and b["session_id"] == "s-1" and b["input_channel"] == "livechat"
        assert b["metadata"]["button_variables"] == [{"variableName": "shortfall_vnd", "value": "1104568000"}]
        assert b["settings"]["system_prompt"].startswith("Bạn là")
        assert req.headers["Accept"] == "text/event-stream" and req.headers["Token-key"] == "tkey-secret-456"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse(*events))

    http, _ = mock(handler)
    async with SmartBot("BOT-1", CREDS, http=http, url="https://assistant-stream.vnpt.vn/v1/conversation") as bot:
        r = await bot.ask("Giải thích nhu cầu vốn", session_id="s-1", variables={"shortfall_vnd": 1104568000},
                          system_prompt="Bạn là trợ lý cho RM.")
    assert r.text == "Doanh nghiệp thiếu 1,1 tỷ vào tuần 3." and r.events == 3 and not r.handoff


async def test_smartbot_handoff_and_plain_json():
    body = {"message": "IDG-00000000", "object": {"sb": {"card_data": [
        {"type": "text", "text": "Em xin phép kết nối giao dịch viên.", "buttons": []}, {"type": "chuyen_gdv", "text": ""}]}}}

    http, _ = mock(lambda req, n: httpx.Response(200, json=body))
    async with SmartBot("BOT-1", CREDS, http=http) as bot:
        r = await bot.ask("abc")
    assert r.handoff and r.text == "Em xin phép kết nối giao dịch viên."


async def test_smartbot_error_event_raises():
    http, _ = mock(lambda req, n: httpx.Response(200, headers={"content-type": "text/event-stream"},
                                                 content=sse({"message": "IDG-00000401", "errors": ["TOKEN INVALID"]})))
    async with SmartBot("BOT-1", CREDS, http=http) as bot:
        with pytest.raises(VNPTError) as e:
            await bot.ask("abc")
    assert e.value.code == "IDG-00000401"


async def _nosleep(*a, **k):
    return None
