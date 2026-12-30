"""The customer takes the consent back: the RM records it, both links close, what the customer sent is deleted."""
import time

from test_use_cases import ORDER, SME, agree, identify, link, owner, send_paper  # noqa: F401 (owner is a fixture)
from wcf import audit, radar, runs, summary

URL = f"/case/{SME}/consent/withdraw"
YES = {"sure": "on"}


def group():
    return next(r["group"] for r in radar.scan()["rows"] if r["sme_id"] == SME)


def full_case(rm, o):
    """From the submission link to an approved advice, with one paper in the forecast."""
    url = link(rm)
    agree(o, url), identify(o, url), send_paper(o, url), o.post(url + "/gui")
    p = audit.get_state(SME)["proposals"][0]
    rm.post(f"/case/{SME}/evidence", data={"action": "confirm", "id": p["id"], "date": p["date"], "amount": str(int(p["amount"])), "extra": "on", "stock": "on"})
    r = rm.post(f"/api/cases/{SME}/review", json={"status": "approved"})
    assert r.status_code == 200, r.get_data(as_text=True)
    return url, "/khach/" + audit.get_state(SME)["review"]["share"]


def test_withdrawal_closes_both_links_and_deletes_what_the_customer_sent(client, owner):  # noqa: F811
    before = group()
    sub, advice = full_case(client, owner)
    assert owner.get(advice).status_code == 200 and group() != before
    r = client.post(URL, data=YES)
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/case/{SME}")
    st = audit.get_state(SME)
    assert not audit.has_consent(SME) and st["review"] is None and st["withdrawn"]["by"] == "RM001"
    assert not [k for k in audit.GIVEN if st.get(k)]
    assert owner.get(advice).status_code == 403 and owner.get(sub).status_code == 404
    assert client.get(f"/case/{SME}/profile").status_code == 409 and client.get(f"/api/cases/{SME}/result").status_code == 409
    assert group() == before and runs.history()[0]["trigger"] == "consent"  # the paper no longer counts in the portfolio
    assert not summary.inbox()["files"] and SME not in {x["sme_id"] for x in summary.in_progress()}
    html = client.get(f"/case/{SME}").get_data(as_text=True)
    assert "The customer withdrew consent" in html and "Withdraw consent and delete" not in html
    log = client.get(f"/audit?case={SME}").get_data(as_text=True)
    assert "Consent withdrawn" in log and "approved advice closed" in log
    assert all(client.get(u).status_code == 200 for u in ("/", "/inbox", "/summary", "/flags"))


def test_the_button_needs_the_tick_and_a_consent(client):
    assert client.post(URL, data=YES).status_code == 409
    client.post(f"/api/cases/{SME}/consent", json={"cic": True, "data_sharing": True})
    assert "Withdraw consent and delete the data" in client.get(f"/case/{SME}/profile").get_data(as_text=True)
    assert "/profile#consent" in client.get(f"/case/{SME}").get_data(as_text=True)
    assert client.post(URL, data={}).status_code == 422 and audit.has_consent(SME)
    assert client.post(URL, data=YES).status_code == 302 and not audit.has_consent(SME)


def test_consent_given_on_the_link_can_be_withdrawn_before_the_rm_records_it(client, owner):  # noqa: F811
    url = link(client)
    agree(owner, url), identify(owner, url, selfie="selfie_nomatch.png")
    assert not audit.has_consent(SME) and "Withdraw consent and delete" in client.get(f"/case/{SME}").get_data(as_text=True)
    client.post(URL, data=YES)
    assert not audit.get_state(SME).get("ekyc") and owner.get(url).status_code == 404


def test_the_customer_can_agree_again_and_starts_clean(client, owner):  # noqa: F811
    full_case(client, owner)
    client.post(URL, data=YES)
    full_case(client, owner)
    assert audit.has_consent(SME) and "withdrew consent" not in client.get(f"/case/{SME}").get_data(as_text=True)


def test_an_upload_in_flight_leaves_nothing_after_the_withdrawal(client, owner, monkeypatch):  # noqa: F811
    from api import vnpt_routes as VR
    url = link(client)
    agree(owner, url), identify(owner, url)
    real = VR.read_paper

    def slow(*a, **k):
        audit.withdraw_consent(SME, "RM001")  # the RM withdraws while VNPT is still reading the paper
        time.sleep(0.02)
        return real(*a, **k)
    monkeypatch.setattr(VR, "read_paper", slow)
    send_paper(owner, url)
    assert not [k for k in audit.GIVEN if audit.get_state(SME).get(k)]
    assert client.get("/").status_code == 200 and client.get("/inbox").status_code == 200


def test_a_flag_stays_as_the_banks_record(client):
    client.post(f"/api/cases/{SME}/consent", json={"cic": True, "data_sharing": True})
    client.post(f"/api/cases/{SME}/review", json={"status": "flagged", "reason": "nguon_tra_no", "next_step": "xac_nhan_nguoi_mua"})
    client.post(URL, data=YES)
    st = audit.get_state(SME)
    assert st["review"]["status"] == "flagged" and st["flags"] and client.get("/flags").status_code == 200
    assert client.get("/").status_code == 200


def test_the_api_withdraws_too_and_an_old_page_cannot(client):
    api = f"/api/cases/{SME}/consent"
    client.post(api, json={"cic": True, "data_sharing": True})
    assert client.post(api, json={}).status_code == 422 and audit.has_consent(SME)
    assert client.post(f"/case/{SME}/consent", data={}).status_code == 302 and audit.has_consent(SME)
    r = client.post(api, json={"cic": False, "data_sharing": False})
    assert r.status_code == 200 and r.get_json()["withdrawn"] and not audit.has_consent(SME)
