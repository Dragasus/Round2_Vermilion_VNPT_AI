"""The answers the real VNPT services gave on 31/12/2026 for the sample papers, shortened: the shapes the examples in the documents do not show."""
import json

import httpx
import pytest

from api.vnpt_routes import _representative
from test_vnpt_ai import CREDS, OK, mock, upload_resp
from vnpt_ai import SmartReader, invoice_to_record, parse_vnd
from vnpt_ai.smartvoice import _transcript
from wcf.evidence import note as NOTE
from wcf.evidence import statement as STMT


def f(text, conf=0.99):
    return {"text": text, "confidence_score": conf, "bboxes": {}, "type": "Field"}


def lines(*texts):
    return {"lines": [{"type": "List", "cells": [f(t) for t in texts]}], "total_page_num": 1}


INVOICE = {"invoice_number": f("", 1), "total_tax_amount": f("", 1), "serial": f("", 1), "seller_name": f("", 1), "buyer_name": f("", 1), "buyer_company_name": f("", 1),
           "general_tax_rates": f("đ"), "issued_date": f("05/12/2026"), "seller_tax_code": f("SYN338682892"), "buyer_tax_code": f("SYN639839991"),
           "grand_total_before_tax": f("1.211.045.000 đ"),
           "grand_total_after_tax": f("1.307.928.600 đ Dữ liệu do nhóm VERMILION tự sinh (VERMILION SynthSME v1). Không phải hóa đơn thật"),
           "details": {"type": "Table", "rows": [{"cells": [{"name": n, **f(t)} for n, t in zip(("Description", "Unit", "Quantity", "Unit_price", "amount"), r)]}
                                                 for r in (("1 Loa bluetooth", "vị", "491", "1.023.627", "502.601.000"),
                                                           ("2 Sạc dự phòng 20.000mAh", "vị", "606", "1.169.050", "708.444.000"))]}}
PAGE = ("Ký hiệu: 1C26SYN Số: 00057820 Ngày 05 tháng 12 năm 2026", "Đơn vị bán hàng: Nhà cung cấp 01 (SYN)", "Người mua: Cong ty Long Viet (SYN)",
        "Mã số thuế người mua: SYN639839991", "Thuế suất GTGT 8% - Tiền thuế: 96.883.600 đ", "Tổng cộng tiền thanh toán: 1.307.928.600 đ")


def answer(obj):
    return httpx.Response(200, json={"message": OK, "status": "OK", "statusCode": 200, "object": json.loads(json.dumps(obj))})


@pytest.mark.parametrize("text,expected", [
    (INVOICE["grand_total_after_tax"]["text"], 1307928600), ("1.307.928.600 100", 1307928600), ("1 307 928 600 đ", 1307928600), ("VND -5.000", -5000), ("1.000.", 1000), ("đ", None)])
def test_a_line_glued_to_an_amount_does_not_add_digits(text, expected):
    assert parse_vnd(text) == expected


async def test_gaps_in_the_invoice_are_filled_from_the_text_of_the_page():
    http, calls = mock(lambda req, n: upload_resp("pdf") if req.url.path.endswith("/addFile") else answer(lines(*PAGE) if req.url.path.endswith("/scan") else INVOICE))
    async with SmartReader(CREDS, http=http) as sr:
        rec = invoice_to_record((await sr.read_invoice(("a.pdf", b"%PDF-1.4"))).fields)
    assert [c.url.path.rsplit("/", 1)[-1] for c in calls] == ["addFile", "hoa-don-gtgt", "scan"]  # the file is sent once
    assert (rec["invoice_number"], rec["serial"], rec["vat_vnd"], rec["total_vnd"], rec["vat_rate"]) == ("00057820", "1C26SYN", 96883600, 1307928600, 0.08)
    assert rec["seller_name"] == "Nhà cung cấp 01 (SYN)" and rec["buyer_name"] == "Cong ty Long Viet (SYN)"
    assert [x["amount"] for x in rec["lines"]] == [502601000, 708444000] and rec["sum_check_ok"] and rec["needs_review"] == []


async def test_a_complete_invoice_is_read_once_and_a_failed_second_reading_keeps_the_first():
    full = {**INVOICE, "invoice_number": f("7"), "total_tax_amount": f("96.883.600")}
    http, calls = mock(lambda req, n: upload_resp("pdf") if req.url.path.endswith("/addFile") else answer(full))
    async with SmartReader(CREDS, http=http) as sr:
        await sr.read_invoice(("a.pdf", b"%PDF-1.4"))
    assert len(calls) == 2
    http, _ = mock(lambda req, n: upload_resp("pdf") if req.url.path.endswith("/addFile") else httpx.Response(400, json={"message": "x"}) if req.url.path.endswith("/scan") else answer(INVOICE))
    async with SmartReader(CREDS, http=http) as sr:
        rec = invoice_to_record((await sr.read_invoice(("a.pdf", b"%PDF-1.4"))).fields)
    assert rec["total_vnd"] == 1307928600 and "invoice_number" in rec["needs_review"]


def test_a_total_with_a_digit_too_many_is_flagged():
    rec = invoice_to_record({**INVOICE, "total_tax_amount": f("96.883.600"), "grand_total_after_tax": f("13.079.286.001")})
    assert rec["sum_check_ok"] is False and "total_does_not_add_up" in rec["needs_review"]


def test_statement_table_given_as_html():
    row = "<tr><td>{}</td><td colspan=\"2\">{}</td><td>{}</td><td>{}</td></tr>"
    html = "<html><body><table border=\"1\"><tbody>" + row.format("Ngày", "Nội dung", "Ghi nợ (VND)", "Ghi có (VND)") + \
        row.format("10/11/2026", "Khách hàng 04 thanh toán tiền hàng", "", "112.900.000") + row.format("12/11/2026", "Thanh toán nhà cung cấp", "194.147.000", "") + \
        row.format("20/11/2026", "Chuyển khoản nội bộ từ tài khoản Bank A", "", "89.200.000") + "</tbody></table></body></html>"
    got = STMT.read({"phrases": [], "paragraphs": [{"type": "List", "cells": [f("SAO KÊ"), {"type": "Table", "text": "Not available", "html": html, "cells": [f("Ngày")]}]}]})
    assert (got["receipts"], got["left_out"], got["lines"], got["unread"]) == (112900000, 89200000, 2, 0)


def test_representative_from_the_lines_of_the_page():
    empty = {"THONG_TIN_NGUOI_DAI_DIEN_PHAP_LUAT_HO_VA_TEN": [], "MA_SO_DOANH_NGHIEP": "SYN1"}
    assert _representative(empty) is None
    page = ["Họ và tên: TRẦN THỊ B", "Người đại diện theo pháp luật", "Họ và tên: NGUYỄN VĂN AN", "Chức danh: Giám đốc"]
    assert _representative({**empty, "text_lines": page}) == "NGUYỄN VĂN AN"  # not the owner named above the heading


@pytest.mark.parametrize("text,expected", [  # SmartVoice writes no full stops
    ("Nhà cung cấp đồng ý cho lùi 15 ngày người mua hẹn ngày 20/1 mới trả tiền", [("supplier", 15), ("buyer", "2027-01-20")]),
    ("Người mua hẹn ngày 20/1 mới trả tiền nhà cung cấp đồng ý cho lùi 15 ngày", [("buyer", "2027-01-20"), ("supplier", 15)]),
    ("Nhà cung cấp đồng ý cho lùi 15 ngày khách muốn vay ngắn hạn và trả nợ sau tết", [("supplier", 15)]),
    ("khách nói nhà cung cấp đồng ý cho lùi 15 ngày", [("supplier", 15)]),
    ("khách báo chậm trả 15 ngày", [("buyer", 15)]),
    ("Nhà cung cấp cho khách lùi 15 ngày", [("supplier", 15)])])
def test_two_facts_in_one_breath(text, expected):
    got = NOTE.parse(text)
    assert [(r["side"], r.get("days") or r.get("date")) for r in got] == expected
    assert all(r["quote"] in text for r in got)


def test_a_log_score_is_not_shown_as_a_confidence():
    t = _transcript({"results": [{"alternatives": [{"transcript": "xin chào", "confidence": -1.59}]}], "audio_duration": 1.2})
    assert t.text == "xin chào" and t.confidence is None
