"""The four use cases, each driven by its own actor (docs/USE_CASES.md)."""
import io
import json
import re
from pathlib import Path

import pytest

import stack
from wcf import audit, intake, radar, runs, summary

DEMO = Path(__file__).resolve().parents[1] / "backend" / "demo"
SME = "SYN-SME-0540"
ORDER = f"tet_order_{SME}_1.pdf"


@pytest.fixture
def owner(client, monkeypatch):
    """A second browser with no RM cookie: the business owner's phone."""
    monkeypatch.setenv("VNPT_MODE", "mock")
    from flask.testing import FlaskClient
    return FlaskClient(stack.app, stack.app.response_class)


def link(rm, sme=SME):
    rm.post(f"/case/{sme}/intake", data={})
    return "/ho-so/" + audit.get_state(sme)["intake"]["token"]


def agree(o, url):
    return o.post(url + "/dong-y", data={"face": "on", "data": "on", "cic": "on"})


def photo(name, folder="ekyc"):
    return io.BytesIO((DEMO / folder / name).read_bytes()), name, "application/pdf" if name.endswith("pdf") else "image/png"


def identify(o, url, front="front.png", selfie="selfie.png", reg=f"registration_{SME}.pdf"):
    return o.post(url + "/xac-thuc", data={"front": photo(front), "back": photo("back.png"), "selfie": photo(selfie), "registration": photo(reg)}, content_type="multipart/form-data")


def send_paper(o, url, name=ORDER, due="2027-01-09"):
    return o.post(url + "/giay-to", data={"kind": "invoice", "due": due, "file": photo(name, "documents")}, content_type="multipart/form-data")


# ---------------------------------------------------------------- UC1: the owner sends the file
def test_owner_sends_a_file_and_the_consent_counts_after_the_identity_check(client, owner):
    url = link(client)
    assert "Gửi hồ sơ" in owner.get(url).get_data(as_text=True)
    assert agree(owner, url).status_code == 302 and not audit.has_consent(SME)  # a tick by an unidentified person is not consent yet
    assert identify(owner, url).status_code == 302
    assert send_paper(owner, url).status_code == 302
    p = audit.get_state(SME)["proposals"][0]
    assert p["kind"] == "payable" and p["date"] == "2027-01-09" and p["by"] == intake.OWNER
    assert owner.post(url + "/gui").status_code == 302
    c = audit.get_state(SME)["consent"]
    assert audit.has_consent(SME) and c["by"] == intake.OWNER and "identity check" in c["note"]
    assert not (audit.get_scenario(SME).get("facts"))  # nothing the owner sent reaches the forecast by itself
    html = client.get(f"/case/{SME}").get_data(as_text=True)
    assert 'value="2027-01-09"' in html and "sent by the customer" in html
    assert summary.inbox()["files"][0]["sme_id"] == SME and "Given by the owner" in client.get("/inbox").get_data(as_text=True)


@pytest.mark.parametrize("bad", [{"front": "front_fake.png"}, {"selfie": "selfie_notlive.png"}, {"selfie": "selfie_nomatch.png"}, {"reg": f"registration_{SME}_other.pdf"}])
def test_a_failed_identity_check_leaves_the_consent_to_the_rm(client, owner, bad):
    url = link(client)
    agree(owner, url)
    identify(owner, url, **bad)
    send_paper(owner, url)
    owner.post(url + "/gui")
    assert audit.get_state(SME)["intake"]["submitted"] and not audit.has_consent(SME)
    assert "Record after you check the identity" in client.get("/inbox").get_data(as_text=True)
    assert "Data consent" in client.get(f"/case/{SME}").get_data(as_text=True)  # the analysis stays closed


def test_steps_cannot_be_skipped(client, owner):
    url = link(client)
    assert identify(owner, url).status_code == 409 and send_paper(owner, url).status_code == 409 and owner.post(url + "/gui").status_code == 409
    assert owner.post(url + "/dong-y", data={"data": "on", "cic": "on"}).status_code == 422
    agree(owner, url)
    assert send_paper(owner, url).status_code == 409 and not audit.get_state(SME).get("proposals")


def test_identity_attempts_are_limited(client, owner):
    url = link(client)
    agree(owner, url)
    for _ in range(intake.MAX_CHECKS):
        assert identify(owner, url, selfie="selfie_nomatch.png").status_code == 302
    assert identify(owner, url).status_code == 429 and not audit.get_state(SME)["ekyc"]["passed"]
    assert send_paper(owner, url).status_code == 302  # the papers can still be sent; the RM checks the person


def test_wrong_old_or_expired_links_open_nothing(client, owner):
    old = link(client)
    new = link(client)
    assert owner.get(old).status_code == 404 and owner.get(new).status_code == 200 and owner.get("/ho-so/" + "x" * 32).status_code == 404
    intake.update(SME, expires="2020-01-01T00:00:00")
    assert owner.get(new).status_code == 404


def test_the_owner_sees_no_result_before_the_rm_approves(client, owner):
    url = link(client)
    agree(owner, url)
    identify(owner, url)
    send_paper(owner, url)
    owner.post(url + "/gui")
    html = owner.get(url).get_data(as_text=True)
    assert "Đang chờ" in html and "/khach/" not in html
    for word in ("P-A-", "thấu chi", "overdraft", "2.25", "Shortfall", "CIC group"):
        assert word not in html
    assert owner.get("/api/cases").status_code == 401


def test_the_log_names_the_owner_but_never_the_link(client, owner):
    url = link(client)
    agree(owner, url)
    identify(owner, url)
    log = json.dumps(audit.read_log(SME))
    assert intake.OWNER in log and url.split("/")[-1] not in log and "NGUYEN VAN AN" not in log


# ---------------------------------------------------------------- UC2: the background calculation
def test_a_run_changes_nobody_until_a_paper_is_confirmed(client, owner):
    first, again = runs.run("nightly"), runs.run("nightly")
    assert first["first"] and first["customers"] == 600 and again["changed"] == 0 and first["rules"] == again["rules"]
    client.post(f"/api/cases/{SME}/consent", json={"cic": True, "data_sharing": True})
    for i, d in ((1, "2027-01-09"), (2, "2027-01-20")):
        client.post(f"/case/{SME}/document", data={"file": photo(f"tet_order_{SME}_{i}.pdf", "documents")}, content_type="multipart/form-data")
        client.post(f"/case/{SME}/evidence", data={"action": "confirm", "id": audit.get_state(SME)["proposals"][0]["id"], "date": d, "extra": "on", "stock": "on"})
    moved = [m for r in runs.history() if r["trigger"] == "paper" for m in r["moved"]]
    assert moved and moved[0]["sme_id"] == SME and moved[0]["from"] == "hoi_giay_to"
    assert "Paper confirmed or removed" in client.get("/summary").get_data(as_text=True)


# ---------------------------------------------------------------- UC3: one question, one answer
def test_is_this_customer_eligible(client):
    v = summary.verdict("SYN-SME-0040", stack.result_for)
    assert v["status"] == "no_consent" and "product" not in v  # no CIC, no product without consent
    for s in ("SYN-SME-0040", "SYN-SME-0014", SME, "SYN-SME-0036"):
        client.post(f"/api/cases/{s}/consent", json={"cic": True, "data_sharing": True})
    got = {s: summary.verdict(s, stack.result_for)["status"] for s in ("SYN-SME-0040", "SYN-SME-0014", SME, "SYN-SME-0036")}
    assert got == {"SYN-SME-0040": "eligible", "SYN-SME-0014": "not_eligible", SME: "need_papers", "SYN-SME-0036": "need_papers"}
    html = client.get("/summary?q=0040").get_data(as_text=True)
    assert "eligible to submit" in html and "not a credit decision" in html
    assert "No customer has the code" in client.get("/summary?q=SME-9999").get_data(as_text=True)


def test_who_is_eligible_this_week(client):
    assert not summary.eligible(stack.result_for)["week"]
    for s in ("SYN-SME-0104", "SYN-SME-0503", "SYN-SME-0111"):
        client.post(f"/api/cases/{s}/consent", json={"cic": True, "data_sharing": True})
    e = summary.eligible(stack.result_for)
    assert [v["sme_id"] for v in e["week"]] == ["SYN-SME-0111", "SYN-SME-0503"] and [v["sme_id"] for v in e["later"]] == ["SYN-SME-0104"]
    assert "has passed" in e["week"][0]["next"] and e["week"][1]["next"].endswith("by 24/12/2026")  # a past date is never given as a deadline
    assert all(v["start_by"] <= e["until"] for v in e["week"]) and e["prescreen_n"] > 100
    assert all(r["group"] in ("goi_ngay", "hen_lich") for r in e["prescreen"])


def test_month_figures_come_from_the_log(client):
    client.post("/api/cases/SYN-SME-0104/consent", json={"cic": True, "data_sharing": True})
    client.post("/api/cases/SYN-SME-0104/review", json={"status": "approved"})
    k = {x["label"]: x["n"] for x in summary.kpi()["rows"]}
    assert k["Advice released to customers"] == 1 and k["Customers with consent recorded"] == 1 and k["Cases flagged"] == 0
    assert summary.kpi()["need_approved"] == stack.result_for("SYN-SME-0104")["forecast"]["need"]
    assert {x["n"] for x in summary.kpi("RM999")["rows"]} == {0} and {x["n"] for x in summary.kpi(month="2020-01")["rows"]} == {0}


@pytest.mark.parametrize("q,want", [("Tuần này có ai đủ điều kiện?", "SYN-SME-0104"), ("SME-0104 có đủ điều kiện không?", "eligible to submit"),
                                    ("SME-0540 eligible?", "no consent"), ("KPI tháng này như thế nào?", "Advice released to customers: 0")])
def test_the_assistant_answers_the_managers_questions(client, q, want):
    client.post("/api/cases/SYN-SME-0104/consent", json={"cic": True, "data_sharing": True})
    j = client.post("/api/portfolio/ask", json={"question": q}).get_json()
    assert want in j["text"] and j["guard"]["ok"], j


# ---------------------------------------------------------------- UC4: the owner reads the advice and answers
def test_owner_reads_the_approved_advice_and_answers(client, owner):
    url = link(client, "SYN-SME-0104")
    agree(owner, url)
    identify(owner, url)
    owner.post(url + "/gui")
    assert client.post("/api/cases/SYN-SME-0104/review", json={"status": "approved"}).status_code == 200
    share = re.search(r'href="(/khach/[^"]+)"', owner.get(url).get_data(as_text=True)).group(1)
    assert "I want to go ahead" in owner.get(share).get_data(as_text=True)
    assert owner.post(share + "/phan-hoi", data={"answer": "maybe"}).status_code == 422
    assert owner.post(share + "/phan-hoi", data={"answer": "proceed"}).status_code == 302
    assert "Sent on" in owner.get(share).get_data(as_text=True)
    assert "Wants to go ahead" in client.get("/inbox").get_data(as_text=True)
    client.post("/case/SYN-SME-0104/reply-seen", data={})
    assert summary.inbox()["waiting"] == 0
    assert summary.kpi()["median_hours"] is not None


def test_no_answer_without_an_approved_advice(client, owner):
    assert owner.post("/khach/" + "x" * 32 + "/phan-hoi", data={"answer": "call"}).status_code == 403


def test_radar_rows_do_not_need_the_owner(client):
    assert radar.scan()["total"] == 600


# ---------------------------------------------------------------- everyday use and safety of the owner's link
def test_a_file_is_judged_by_its_content_not_its_name(client, owner):
    url = link(client)
    agree(owner, url)
    fake = lambda n: (io.BytesIO(b"<script>alert(1)</script>"), n, "image/png")  # noqa: E731
    r = owner.post(url + "/xac-thuc", data={"front": fake("front.png"), "back": fake("back.png"), "selfie": fake("selfie.png"), "registration": fake("r.pdf")}, content_type="multipart/form-data")
    assert r.status_code == 422 and "phải là tệp ảnh" in r.get_data(as_text=True) and not audit.get_state(SME).get("ekyc")
    r = owner.post(url + "/xac-thuc", data={"front": photo(f"registration_{SME}.pdf"), "back": photo("back.png"), "selfie": photo("selfie.png"), "registration": photo(f"registration_{SME}.pdf")}, content_type="multipart/form-data")
    assert r.status_code == 422  # a PDF is not a photo of the card


def test_four_photos_from_a_phone_fit(client, owner):
    url = link(client)
    agree(owner, url)
    big = lambda n: (io.BytesIO(b"\xff\xd8\xff" + b"0" * (4 * 1024 * 1024)), n, "image/jpeg")  # noqa: E731
    r = owner.post(url + "/xac-thuc", data={k: big(k + ".jpg") for k in ("front", "back", "selfie", "registration")}, content_type="multipart/form-data")
    assert r.status_code == 302 and audit.get_state(SME)["ekyc"]["passed"]
    r = owner.post(url + "/giay-to", data={"kind": "invoice", "file": (io.BytesIO(b"%PDF" + b"0" * (11 * 1024 * 1024)), "x.pdf", "application/pdf")}, content_type="multipart/form-data")
    assert r.status_code == 422 and "10 MB" in r.get_data(as_text=True)


def test_the_owners_error_page_has_no_rm_menu(owner):
    r = owner.get("/ho-so/" + "x" * 32)
    html = r.get_data(as_text=True)
    assert r.status_code == 404 and "hết hạn" in html and 'lang="vi"' in html
    for word in ('href="/inbox"', 'href="/audit"', "Back to the portfolio", "Ask the AI"):
        assert word not in html
    assert "Back to the portfolio" in owner.get("/case/SYN-SME-9999", follow_redirects=True).get_data(as_text=True)


def test_started_customers_leave_the_call_list(client):
    calls = lambda: re.search(r'id="calls">(.*?)id="search"', client.get("/").get_data(as_text=True), re.S).group(1)  # noqa: E731
    first = re.search(r'href="/case/(SYN-SME-\d+)"', calls()).group(1)
    client.post(f"/case/{first}/intake", data={})
    assert first not in calls() and calls().count('name="ids"') == 10
    html = client.get("/").get_data(as_text=True)
    assert "Cases in progress" in html and "Waiting for the customer to open the link" in html
    client.post(f"/api/cases/{first}/consent", json={"cic": True, "data_sharing": True})
    assert summary.in_progress()[0]["step"].startswith("Read the advice")
    client.post(f"/api/cases/{first}/review", json={"status": "approved"})
    assert first not in [x["sme_id"] for x in summary.in_progress()] and first not in calls()


def test_behind_https_the_customers_link_is_https():
    import os
    import subprocess
    import sys
    code = ("import sys; sys.path.insert(0, 'frontend'); from web.app import app\n"
            "from flask import url_for\n"
            "@app.get('/_t')\ndef t(): return url_for('intake_page', token='x', _external=True)\n"
            "import web.app as w; w.PUBLIC += ('t',)\n"
            "r = app.test_client().get('/_t', headers={'X-Forwarded-Proto': 'https'}); print(r.get_data(as_text=True), r.headers.get('Strict-Transport-Security'))")
    out = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1], env={**os.environ, "WCF_COOKIE_SECURE": "1", "BACKEND_URL": "http://127.0.0.1:9"}, capture_output=True, text=True)
    assert out.stdout.startswith("https://") and "max-age" in out.stdout and "WCF_ACCESS_CODE is not set" in out.stderr, out.stderr
