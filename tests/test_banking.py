"""Banking views added on top of the reference forecast (wcf/debt.py): principal of existing loans, value for the bank."""
import re

import pytest

from wcf.data import repo
from wcf.pipeline import run_case


@pytest.fixture(scope="module")
def cases():
    return {s: run_case(s) for s in ("SYN-SME-0040", "SYN-SME-0104", "SYN-SME-0014", "SYN-SME-0036", "SYN-SME-0009", "SYN-SME-0089")}


def test_rollover_stress_never_changes_the_reference_figures(cases):
    from wcf.forecast import cash_position
    r = cases["SYN-SME-0040"]
    ref = cash_position(repo().case("SYN-SME-0040"), repo().rows("weekly_cashflow_forecast", "SYN-SME-0040"))
    assert r["forecast"]["need"] == ref["need"] and r["forecast"]["factual_deficit"] == ref["factual_deficit"]  # the forecast table alone
    assert r["recommendation"]["plan"]["code"] == r["recommendation"]["ranked"][0]["code"]
    ds = r["analysis"]["debt_service"]
    debt = float(repo().case("SYN-SME-0040").du_no_hien_huu_vnd)
    assert ds["principal_26w"] == pytest.approx(debt * 26 / 52)
    assert ds["after_loan"] and ds["min_after"] < r["recommendation"]["after"]["min_after"]
    assert r["facts"]["debt_principal_26w"]["formula"]  # traceable


def test_rollover_warning_names_the_assumption_and_the_question(cases):
    w = [x for x in cases["SYN-SME-0040"]["recommendation"]["warnings"] if x["code"] == "R10"]
    assert w and "assumed" in w[0]["text"] and "repayment schedule" in w[0]["text"]
    # CIC group 1 and EBITDA above 1.2x interest: the line is likely renewed, so not a high-level warning
    assert not cases["SYN-SME-0040"]["analysis"]["debt_service"]["renewal_at_risk"] and w[0]["level"] == "medium"


def test_rollover_warning_is_high_only_when_renewal_is_at_risk(cases):
    r = cases["SYN-SME-0009"]  # CIC group 2
    ds = r["analysis"]["debt_service"]
    w = [x for x in r["recommendation"]["warnings"] if x["code"] == "R10"]
    assert ds["renewal_at_risk"] and w and w[0]["level"] == ("high" if ds["first_negative_week"] and min(x["B"] for x in r["recommendation"]["after"]["weeks"]) >= 0 else "medium")


def test_assumed_dscr_is_lower_than_interest_cover(cases):
    for s in ("SYN-SME-0040", "SYN-SME-0104"):
        r = cases[s]
        assert r["analysis"]["debt_service"]["dscr"] < r["analysis"]["capacity"]["cover"]


def test_bank_value_for_a_recommended_hostbank_product(cases):
    b = cases["SYN-SME-0089"]["recommendation"]["bank_value"]  # Bank A factoring, CIC group 2
    assert b["basis"] == "proposed plan" and b["code"] == "P-A-FACT"
    assert b["profit"] == pytest.approx(b["income"] - b["funding"] - b["expected_loss"] - b["opex"])
    assert b["parts"][0]["lgd"] == 0.20 and b["parts"][0]["pd"] == 0.10  # receivable-backed, CIC group 2


def test_bank_value_shows_the_hostbank_alternative_but_never_changes_the_ranking(market):
    r = market("SYN-SME-0040")
    b = r["recommendation"]["bank_value"]
    assert b["code"].startswith("P-A-") and "alternative" in b["basis"]
    assert not r["recommendation"]["ranked"][0]["code"].startswith("P-A-")  # the market product stays first


def test_no_bank_value_when_borrowing_is_not_advised(cases):
    assert cases["SYN-SME-0014"]["recommendation"]["bank_value"] is None
    assert cases["SYN-SME-0036"]["recommendation"]["bank_value"] is None  # figures to verify first


def test_bank_value_stays_off_the_customer_page(cases):
    from wcf.customer import customer_page, page_text
    text = page_text(customer_page(cases["SYN-SME-0104"]))
    assert not re.search(r"expected loss|cost of funds|Value to Bank A", text, re.I)


# ---------------------------------------------------------------- second business review
def test_hostbank_comparison_states_direction_and_coverage(market):
    from wcf.agent.context import build_context
    from wcf.agent import narrator
    txt = narrator._hostbank(build_context(market("SYN-SME-0024")))
    assert "proposed plan -" not in txt and "cheaper" in txt and "covers only" in txt


def test_hostbank_alternative_prefers_coverage_and_always_names_a_condition(market):
    a = market("SYN-SME-0024")["recommendation"]["hostbank_alt"]
    assert a["what_would_make_it_better"] and a.get("main_blocked")


def test_recommended_plan_is_rank_one():
    for s in ("SYN-SME-0040", "SYN-SME-0104", "SYN-SME-0009", "SYN-SME-0089", "SYN-SME-0111", "SYN-SME-0119"):
        rec = run_case(s)["recommendation"]
        if rec.get("plan") and not rec.get("combo"):
            assert rec["plan"]["rank"] == 1, s


def test_missing_papers_that_cannot_be_ready_in_time_are_flagged(market):
    w = {x["code"]: x for x in market("SYN-SME-0006")["recommendation"]["warnings"]}
    assert w["R11"]["level"] == "high"


def test_not_borrowing_still_sizes_the_cash_hole():
    acts = run_case("SYN-SME-0014")["recommendation"]["actions"]
    hole = next(a for a in acts if a["title"].startswith("Line up funds to cover"))
    assert hole["amount"] == pytest.approx(run_case("SYN-SME-0014")["forecast"]["factual_deficit"]) and hole["amount"] > 0


def test_supplier_extension_replaces_a_loan_when_cash_never_goes_negative():
    for s in ("SYN-SME-0458", "SYN-SME-0554"):
        r = run_case(s)
        rec = r["recommendation"]
        assert rec["decision"] == "khong_vay_dung_dem_ncc" and not rec["lending"]
        assert r["facts"]["factual_deficit"]["value"] == 0
        full = [o for o in rec["ranked"] if o["coverage"] >= 0.7]
        fallback = any(a["kind"] == "dieu_kien" and a["title"].startswith("Fallback loan") for a in rec["actions"])
        assert fallback == bool(full)  # a fallback loan is named only when one would cover the need
        assert any(a["title"].startswith("Negotiate") for a in rec["actions"])


def _row(code, amount, cost, cap=None, src="khac"):
    return {"code": code, "amount": amount, "cost": cost, "capacity": cap, "source_type": src}


def test_combination_rules_on_built_rows():
    from wcf.recommend import try_combo, try_two
    lim = _row("P-EXIST", 400, 4, src="han_muc_hien_huu")
    loan = _row("P-X", 1000, 30, cap=1000)
    c = try_combo([loan, lim], 1000)
    assert [p["code"] for p in c["parts"]] == ["P-EXIST", "P-X"] and c["parts"][1]["amount"] == 600 and c["cost"] == 4 + 18
    assert try_combo([loan], 1000) is None                                 # no existing limit
    two = try_two([_row("P-A", 600, 12), _row("P-B", 800, 16, cap=300)], 1000)
    assert two["amount"] == 900 and abs(two["coverage"] - 0.9) < 1e-9 and two["cost"] == 12 + 6
