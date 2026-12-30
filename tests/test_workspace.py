"""Decision workspace: scenario analysis, gap nature, evidence chain, data-quality gate, decision matrix, RM edits (HITL)."""
from webutil import khach
import math

import pytest

from api import view
from wcf import audit, insight
from wcf.data import repo
from wcf.forecast import clean_stress, stress_forecast
from wcf.pipeline import run_case


def _buf(sme):
    """The case's own safety buffer as the slider sends it (whole millions): counts as 'unchanged'."""
    return str(int(round(run_case(sme)["forecast"]["buffer"] / 1e6)) * 1_000_000)


def _consent(c, sme):
    c.post(f"/api/cases/{sme}/consent", json={"cic": True, "data_sharing": True})


# ---------------------------------------------------------------- scenario analysis (engine)
def test_stress_inputs_are_clipped_and_unknown_keys_dropped():
    assert clean_stress({"delay_days": 99, "revenue_drop": -1, "buffer": 9e9, "x": 1}) == {"delay_days": 30, "buffer": 500_000_000}
    assert clean_stress({"delay_days": "abc", "revenue_drop": "0.2"}) == {"revenue_drop": 0.2}
    assert clean_stress({"delay_days": float("nan")}) == {}
    assert clean_stress(None) == {}


def test_late_payment_moves_receipts_and_never_adds_money():
    fc = repo().rows("weekly_cashflow_forecast", "SYN-SME-0040").sort_values("tuan")
    same = stress_forecast(fc, {})
    assert same is fc
    late = stress_forecast(fc, {"delay_days": 10})
    assert late.thu_ky_vong_vnd.sum() <= fc.thu_ky_vong_vnd.sum() + 1
    assert list(late.chi_ky_vong_vnd) == list(fc.chi_ky_vong_vnd)  # costs untouched
    assert late.thu_ky_vong_vnd.iloc[0] < fc.thu_ky_vong_vnd.iloc[0]
    drop = stress_forecast(fc, {"revenue_drop": 0.25})
    assert math.isclose(drop.thu_ky_vong_vnd.sum(), fc.thu_ky_vong_vnd.sum() * 0.75, rel_tol=1e-9)


def test_stress_makes_the_gap_worse_and_buffer_only_moves_the_need():
    base = run_case("SYN-SME-0040")
    late = run_case("SYN-SME-0040", {"stress": {"delay_days": 15}})
    assert late["forecast"]["need"] >= base["forecast"]["need"]
    assert late["forecast"]["first_negative_week"] <= base["forecast"]["first_negative_week"]
    buf = run_case("SYN-SME-0040", {"stress": {"buffer": 500_000_000}})
    assert buf["forecast"]["factual_deficit"] == base["forecast"]["factual_deficit"]  # the actual deficit does not depend on the buffer
    assert buf["forecast"]["buffer"] == 500_000_000
    assert buf["forecast"]["need"] == math.ceil((500_000_000 - buf["forecast"]["min_balance"]) / 1e6) * 1_000_000
    assert "RM" in buf["facts"]["buffer"]["label"]


def test_explanation_names_what_changed():
    base = run_case("SYN-SME-0040")
    new = run_case("SYN-SME-0040", {"stress": {"revenue_drop": 0.2}})
    x = view.explain_change(base, new, new["scenario"]["stress"])
    assert x["text"].startswith("With receipts down 20%") and "the need rises" in x["text"]
    assert x["warn"]  # the advice changes: no short-term loan any more
    assert view.explain_change(base, base, {})["text"].startswith("No changes yet")


# ---------------------------------------------------------------- temporary gap or structural burn, evidence, data quality
@pytest.mark.parametrize("sme,kind", [("SYN-SME-0040", "tam_thoi"), ("SYN-SME-0104", "tam_thoi"), ("SYN-SME-0014", "co_cau"),
                                      ("SYN-SME-0012", "tra_no_chua_ro"), ("SYN-SME-0003", "khong_thieu"), ("SYN-SME-0036", "so_lieu_lech")])
def test_nature_of_the_gap(sme, kind):
    n = insight.nature(run_case(sme))
    assert n["kind"] == kind
    assert n["insight"] and "approv" not in n["insight"].lower()


def test_structural_case_never_reads_as_a_financing_opportunity():
    n = insight.nature(run_case("SYN-SME-0014"))
    assert any(r["side"] == "co_cau" for r in n["rows"]) and n["role"] == "Prevent an unsuitable loan"


def test_evidence_chain_links_records_and_flags_what_to_verify():
    ev = insight.evidence(run_case("SYN-SME-0040"))
    assert [e["n"] for e in ev] == ["01", "02", "03", "04"]
    assert ev[0]["records"] and ev[1]["verify"]  # repayment source inferred from the forecast: to verify
    assert "B(k)" in ev[2]["formula"]
    ev = insight.evidence(run_case("SYN-SME-0104"))
    assert ev[0]["records"][0]["label"].startswith("SYN-BILL-0104-") and ev[1]["verify"]  # the bill that opens the gap
    assert insight.evidence(run_case("SYN-SME-0003")) == []


def test_quality_gate():
    q = insight.quality(run_case("SYN-SME-0023"))  # CIC authorisation missing from the file
    assert q["bad"] >= 1 and not q["ok"]
    assert any("D16" in c["codes"] for c in q["checks"])
    q = insight.quality(run_case("SYN-SME-0001"))
    fix = next(c["fix"] for c in q["checks"] if c["fix"])
    assert fix["item"].startswith("SYN-INV-0001-") and fix["days"] == 120


# ---------------------------------------------------------------- decision matrix
def test_matrix_has_hostbank_noncredit_and_do_nothing(market):
    r = market("SYN-SME-0008")  # market case with a Bank A product and a non-credit action
    m = view.matrix(r)
    keys = [c["key"] for c in m["cols"]]
    assert keys[0] == r["recommendation"]["plan"]["code"] and any(k.startswith("P-A-") for k in keys) and keys[-1] == "none"
    assert any(c["tag"] == "Non-credit" for c in m["cols"])
    assert "× (" in m["cols"][0]["cells"]["cost"]["tip"]
    assert m["why"]["better"]  # what would make the Bank A option the better choice


def test_matrix_for_do_not_borrow_proposes_not_borrowing():
    m = view.matrix(run_case("SYN-SME-0014"))
    none = m["cols"][-1]
    assert none["key"] == "none" and none["tag"] == "Proposed"
    assert all(c["tag"] != "Proposed" for c in m["cols"][:-1])


# ---------------------------------------------------------------- web: scenario panel and RM edits
def test_sensitivity_api_does_not_save(agreed):
    r = agreed.get(f"/api/cases/SYN-SME-0040/sensitivity?delay_days=15&revenue_drop=0&buffer={_buf('SYN-SME-0040')}")
    j = r.get_json()
    assert r.status_code == 200 and j["stress"] == {"delay_days": 15}
    assert j["scenario"]["need"] > j["base"]["need"]
    assert audit.get_scenario("SYN-SME-0040") == {}
    html = agreed.get("/api/cases/SYN-SME-0040/sensitivity?delay_days=15&format=html").get_data(as_text=True)
    assert "With your changes" in html and "<script" in html  # chart data for the hover layer


def test_sensitivity_needs_consent(client):
    assert client.get("/api/cases/SYN-SME-0040/sensitivity?delay_days=5").status_code == 409


def test_saving_a_scenario_withdraws_the_approval(agreed):
    assert agreed.post("/api/cases/SYN-SME-0040/review", json={"status": "approved"}).status_code == 200
    agreed.post("/case/SYN-SME-0040/stress", data={"delay_days": "7", "revenue_drop": "0", "buffer": _buf("SYN-SME-0040")})
    assert audit.get_scenario("SYN-SME-0040") == {"stress": {"delay_days": 7}}
    assert agreed.get(khach("SYN-SME-0040")).status_code == 403
    agreed.post("/case/SYN-SME-0040/stress", data={"clear": "1"})
    assert audit.get_scenario("SYN-SME-0040") == {}


def test_rm_edit_needs_a_reason_and_passes_the_guard(agreed):
    r = agreed.post("/api/cases/SYN-SME-0040/draft", json={"rm_note": "I will call you to prepare the application."})
    assert r.status_code == 422 and "reason" in r.get_json()["error"]
    r = agreed.post("/api/cases/SYN-SME-0040/draft", json={"rm_note": "Your loan has been approved.", "reason": "test"})
    assert r.status_code == 422
    r = agreed.post("/api/cases/SYN-SME-0040/draft", json={"rm_note": "You can borrow VND 9bn.", "reason": "test"})
    assert r.status_code == 422  # a figure the engine did not compute


def test_rm_edit_is_approved_with_its_audit_trail(agreed):
    note = "I will call you to prepare the application together."
    r = agreed.post("/api/cases/SYN-SME-0040/draft", json={"rm_note": note, "reason": "Added a message for the customer"})
    assert r.status_code == 200 and r.get_json()["saved"]
    d = audit.get_draft("SYN-SME-0040")
    assert d["edits"] == {"rm_note": note} and d["original"] == {"rm_note": ""} and d["reason"]
    assert note in agreed.get("/case/SYN-SME-0040/customer").get_data(as_text=True)  # preview shows the edit
    rv = agreed.post("/api/cases/SYN-SME-0040/review", json={"status": "approved"}).get_json()
    assert rv["edits"]["edits"] == {"rm_note": note}
    assert note in agreed.get(khach("SYN-SME-0040")).get_data(as_text=True)
    events = [x["event"] for x in audit.read_log("SYN-SME-0040")]
    assert "rm_draft_saved" in events
    log = agreed.get("/audit?case=SYN-SME-0040").get_data(as_text=True)
    assert "RM edited draft" in log and "Added a message for the customer" in log


def test_case_page_shows_the_workspace(agreed):
    html = agreed.get("/case/SYN-SME-0040").get_data(as_text=True)
    for s in ("Next steps", "AI assistant’s view", "Financing options", "Scenario simulation", "Draft advice",
              "Evidence and reasoning", "Before sending to the customer", "Conditional recommendation", "Scope: Bank A only",
              "not a credit decision", "Data as of 21/12/2026", "Papers and notes"):
        assert s in html, s
    for old in ("analyze", "forecast", "evaluate", "recommend", "approve"):  # old deep links land on the tab that holds them
        assert f'id="{old}" class="anchor"' in html, old
    html = agreed.get("/case/SYN-SME-0104").get_data(as_text=True)
    assert "Scope: Bank A only" in html
    html = agreed.get("/case/SYN-SME-0040/profile").get_data(as_text=True)
    assert "Verify first" in html and 'id="kpi"' in html


# ---------------------------------------------------------------- P0 fixes from the UX review
def test_financing_rows_lead_with_the_date_that_pays_on_time():
    """SYN-SME-0009 can bridge 7 days alone: the row leads with the date that is on time without it, then the latest date."""
    r = run_case("SYN-SME-0009")
    p = r["recommendation"]["plan"]
    rows = view.financing_rows(r)
    w = rows[0]["when"]
    assert w["head"] == f"Submit by {p['on_time_by'][8:10]}/{p['on_time_by'][5:7]}" and f"{p['submit_by'][8:10]}/{p['submit_by'][5:7]}" in w["sub"] and "7 days" in w["sub"]
    kinds = [x["fit"] for x in rows]
    assert kinds[-1] == "none" and "nc" in kinds and "part" in kinds


def test_market_scope_compares_the_bank_a_option(agreed, market):
    html = agreed.get("/case/SYN-SME-0040").get_data(as_text=True)
    assert "Scope: market" in html and "Bank A option" in html


def test_cost_is_split_into_interest_and_fee(market):
    v = view.build(market("SYN-SME-0006"))  # a loan with an arrangement fee
    s = v["split"]
    assert abs(s["interest"] + s["fee"] - s["total"]) < 1 and s["fee"] > 0
    assert v["repay_ok"] is False  # repaid by goods not yet sold: the advice is conditional


def test_owner_page_calls_the_cost_a_total_not_interest():
    from wcf.customer import customer_page
    page = customer_page(run_case("SYN-SME-0040"))
    labels = [f["label"] for f in page["facts"]]
    assert "Estimated total cost" in labels and "Estimated interest" not in labels


def test_data_contradiction_blocks_approval_until_confirmed(agreed):
    from wcf import audit
    _consent(agreed, "SYN-SME-0023")
    assert agreed.post("/api/cases/SYN-SME-0023/review", json={"status": "approved"}).status_code == 422
    assert agreed.post("/api/cases/SYN-SME-0023/review", json={"status": "approved", "ack_blockers": True}).status_code == 422  # needs a note
    assert agreed.get(khach("SYN-SME-0023")).status_code == 403
    assert any(x["event"] == "rm_review_blocked" and x["details"].get("blockers") for x in audit.read_log("SYN-SME-0023"))
    rv = agreed.post("/api/cases/SYN-SME-0023/review", json={"status": "approved", "ack_blockers": True, "note": "Called the owner and checked the books"}).get_json()
    assert rv["status"] == "approved" and rv["blockers_confirmed"]
    html = agreed.get("/case/SYN-SME-0023").get_data(as_text=True)
    assert "Advice approved" in html


def test_web_form_shows_the_confirmation_for_blocked_cases(agreed):
    _consent(agreed, "SYN-SME-0023")
    html = agreed.get("/case/SYN-SME-0023").get_data(as_text=True)
    assert 'name="ack"' in html and "Approval blocked by" in html
    r = agreed.post("/case/SYN-SME-0023/review", data={"status": "approved", "from": "rm"})
    assert r.status_code == 422 and "data contradiction" in r.get_data(as_text=True)
    html = agreed.get("/case/SYN-SME-0040").get_data(as_text=True)
    assert 'name="ack"' not in html  # no contradiction, one-click approval
