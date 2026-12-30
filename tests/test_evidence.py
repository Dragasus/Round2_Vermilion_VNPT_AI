"""The evidence step: what AI reads waits for the RM; a confirmed paper changes the forecast and can be taken back."""
import io
import json
from pathlib import Path

import pytest

import stack
from wcf import audit, evidence as EV, insight, radar
from wcf.data import repo
from wcf.evidence import note as NOTE, statement as STMT
from wcf.pipeline import run_case

DOCS = Path(__file__).resolve().parents[1] / "backend" / "demo" / "documents"
SME = "SYN-SME-0540"  # electronics retailer, only its Bank A account is known
TRUTH = {d["file"]: d for d in json.loads((DOCS / "ground_truth.json").read_text(encoding="utf-8"))}
ORDERS = [f"tet_order_{SME}_1.pdf", f"tet_order_{SME}_2.pdf"]


@pytest.fixture
def desk(client, monkeypatch):
    monkeypatch.setenv("VNPT_MODE", "mock")
    for s in (SME, "SYN-SME-0036"):
        client.post(f"/api/cases/{s}/consent", json={"cic": True, "data_sharing": True})
    return client


def upload(c, sme, name, kind="invoice"):
    r = c.post(f"/case/{sme}/document", data={"kind": kind, "file": (io.BytesIO((DOCS / name).read_bytes()), name, "application/pdf")}, content_type="multipart/form-data")
    assert r.status_code == 302 and "doc_error" not in r.headers["Location"]


def props(sme=SME):
    return audit.get_state(sme).get("proposals") or []


def decide(c, sme=SME, **form):
    return c.post(f"/case/{sme}/evidence", data=form)


def confirm_orders(c):
    for name in ORDERS:
        upload(c, SME, name)
    for p, name in zip(props(), ORDERS):
        decide(c, action="confirm", id=p["id"], date=TRUTH[name]["due_date"], amount=f"{p['amount']:,.0f}", extra="on", stock="on")


def need():
    return stack.result_for(SME)["forecast"]["need"]


# ---------------------------------------------------------------- account-only customers
def test_account_only_customer_is_asked_for_orders_before_any_loan(desk):
    r = stack.result_for(SME)
    assert r["evidence"]["level"] == "account" and r["evidence"]["wanted"][0]["code"] == "orders"
    assert r["recommendation"]["decision"] == "can_hoi_giay_to" and not r["recommendation"]["lending"]
    assert not insight.quality(r)["ok"]
    assert desk.post(f"/api/cases/{SME}/review", json={"status": "approved"}).status_code == 422
    html = desk.get(f"/case/{SME}").get_data(as_text=True)
    assert "Ask for: Supplier invoices or orders for Tet stock" in html and "Bank A account only" in html


def test_the_unseen_ledgers_do_not_leak_into_an_account_only_case():
    r = run_case(SME)
    assert repo().rows("accounts_payable", SME).shape[0] > 0  # the data has bills the bank has not been given
    assert not r["analysis"]["payables"]["items"] and not r["analysis"]["receivables"]["items"]


# ---------------------------------------------------------------- propose, confirm, remove
def test_reading_changes_nothing_until_the_rm_confirms(desk):
    before = need()
    upload(desk, SME, ORDERS[0])
    p = props()[0]
    assert p["kind"] == "payable" and p["amount"] == pytest.approx(TRUTH[ORDERS[0]]["total"]) and p["date"] is None
    assert need() == before and "facts" not in audit.get_scenario(SME)
    r = decide(desk, action="confirm", id=p["id"], extra="on")  # the due date is not on a VAT invoice: the RM must give it
    assert "doc_error" in r.headers["Location"] and need() == before and props()


def test_two_confirmed_orders_reveal_the_shortfall_and_removing_them_hides_it_again(desk):
    before = stack.result_for(SME)
    confirm_orders(desk)
    r = stack.result_for(SME)
    assert before["forecast"]["first_negative_week"] is None and r["forecast"]["first_negative_week"] == 3
    assert r["recommendation"]["lending"] and r["recommendation"]["plan"]["code"].startswith("P-A-")
    assert "Before the papers" in desk.get(f"/case/{SME}").get_data(as_text=True)
    events = [x["event"] for x in audit.read_log(SME)]
    assert events.count("evidence_confirmed") == 2
    for f in audit.get_scenario(SME)["facts"]:
        decide(desk, action="remove", id=f["id"])
    after = stack.result_for(SME)
    assert after["forecast"]["need"] == before["forecast"]["need"] and after["recommendation"]["decision"] == "can_hoi_giay_to"


def test_the_same_invoice_is_never_counted_twice(desk):
    confirm_orders(desk)
    n = need()
    upload(desk, SME, ORDERS[0])
    assert not props() and need() == n


def test_new_evidence_withdraws_an_approval(desk):
    confirm_orders(desk)
    assert desk.post(f"/api/cases/{SME}/review", json={"status": "approved"}).status_code == 200
    f = audit.get_scenario(SME)["facts"][0]
    decide(desk, action="remove", id=f["id"])
    assert (audit.get_state(SME).get("review") or {}).get("status") != "approved"


def test_rejected_proposal_is_gone_and_logged(desk):
    upload(desk, SME, ORDERS[0])
    decide(desk, action="reject", id=props()[0]["id"])
    assert not props() and audit.read_log(SME)[0]["event"] == "evidence_rejected"


def test_customer_without_stock_orders_is_an_answer_too(desk):
    decide(desk, action="no_orders")
    r = stack.result_for(SME)
    assert not r["evidence"]["wanted"] and r["recommendation"]["decision"] != "can_hoi_giay_to"


def test_evidence_needs_consent(client):
    assert client.post(f"/case/{SME}/evidence", data={"action": "no_orders"}).status_code == 409
    assert client.post(f"/case/{SME}/note", data={"text": "lùi 15 ngày"}).status_code == 409


def test_radar_moves_the_customer_once_papers_are_confirmed(desk):
    group = lambda: next(r["group"] for r in radar.scan()["rows"] if r["sme_id"] == SME)  # noqa: E731
    assert group() == "hoi_giay_to"
    confirm_orders(desk)
    assert group() != "hoi_giay_to"


# ---------------------------------------------------------------- notes
def test_note_moves_a_bill_after_confirmation(desk):
    confirm_orders(desk)
    before = stack.result_for(SME)["forecast"]["first_negative_week"]
    desk.post(f"/case/{SME}/note", data={"text": "Nhà cung cấp đồng ý cho lùi 15 ngày"})
    p = props()[0]
    assert p["kind"] == "move" and p["side"] == "supplier" and p["item"] and stack.result_for(SME)["forecast"]["first_negative_week"] == before
    decide(desk, action="confirm", id=p["id"])
    assert stack.result_for(SME)["forecast"]["first_negative_week"] > before


def test_note_without_a_date_or_wish_says_so(desk):
    r = desk.post(f"/case/{SME}/note", data={"text": "Khách vui vẻ, trời đẹp"})
    assert "notice=note" in r.headers["Location"] and not props()


def test_model_answer_with_an_invented_date_is_dropped():
    text = "Nhà cung cấp cho lùi 15 ngày"
    assert NOTE.check([{"side": "supplier", "days": 15, "quote": "cho lùi 15 ngày"}], text)
    assert not NOTE.check([{"side": "supplier", "days": 45, "quote": "cho lùi 15 ngày"}], text)
    assert not NOTE.check([{"side": "supplier", "days": 15, "quote": "đã hứa trả sớm"}], text)


# ---------------------------------------------------------------- statement of another bank
def test_other_bank_statement_leaves_out_own_transfers_and_still_refuses(desk):
    s, name = "SYN-SME-0036", "other_bank_SYN-SME-0036.pdf"
    upload(desk, s, name, "statement")
    p = props(s)[0]
    assert p["left_out"] == pytest.approx(TRUTH[name]["own_transfers"]) and p["amount"] <= TRUTH[name]["buyer_receipts"]
    decide(desk, s, action="confirm", id=p["id"], amount=f"{p['amount']:,.0f}")
    r = stack.result_for(s)
    assert r["recommendation"]["decision"] == "can_xac_minh_so_lieu"  # smaller gap, still above the threshold
    assert r["evidence"]["wanted"][0]["title"].startswith("Tax returns")


def test_statement_without_a_table_is_an_error_not_a_zero():
    with pytest.raises(ValueError):
        STMT.read({"text": "không có bảng"})


def test_facts_from_the_client_are_cleaned():
    assert EV.clean([{"id": "x", "kind": "payable", "amount": -5, "date": "2027-01-09"}, {"kind": "hack"}, "text"]) == []


# ---------------------------------------------------------------- eKYC against the business registration
def test_ekyc_compares_the_legal_representative(client, monkeypatch):
    monkeypatch.setenv("VNPT_MODE", "mock")
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 64
    photo = lambda n: (io.BytesIO(png), n, "image/png")  # noqa: E731
    client.post(f"/case/{SME}/ekyc", data={k: photo(k + ".png") for k in ("front", "back", "selfie", "registration")}, content_type="multipart/form-data")
    assert audit.get_state(SME)["ekyc"]["representative"] == "same"
    assert "NGUYEN VAN AN" not in json.dumps(audit.read_log(SME))
    client.post(f"/case/{SME}/ekyc", data={k: photo(k + ".png") for k in ("front", "back", "selfie")}, content_type="multipart/form-data")
    assert audit.get_state(SME)["ekyc"]["representative"] is None
