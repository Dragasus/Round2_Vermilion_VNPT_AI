"""The five demonstration cases on the home page, and edge cases found in VERMILION SynthSME.
Expected values follow the engine's documented method; figures are checked against the data, not typed in."""
import math

import pytest

from wcf.data import repo
from wcf.pipeline import run_case

DEMO = ["SYN-SME-0040", "SYN-SME-0104", "SYN-SME-0014", "SYN-SME-0036", "SYN-SME-0130"]


@pytest.fixture(scope="module")
def res():
    return {s: run_case(s) for s in DEMO + ["SYN-SME-0424", "SYN-SME-0012", "SYN-SME-0225", "SYN-SME-0024"]}


def test_shortage_before_tet_with_several_alternatives(market):
    r = market("SYN-SME-0040")
    f, rec = r["forecast"], r["recommendation"]
    assert 1 <= f["first_negative_week"] <= f["min_week"] <= 13           # short of cash inside the 13-week window
    assert f["need"] == math.ceil((f["factual_deficit"] + f["buffer"]) / 1e6) * 1e6  # need = deficit + buffer, rounded up to VND 1m
    assert f["recovery_week"] and f["recovery_week"] > f["min_week"]
    assert len(rec["ranked"]) >= 3                                          # at least two alternatives compared
    assert rec["lending"] and rec["plan"]["code"] == rec["ranked"][0]["code"]
    alt = rec["hostbank_alt"]
    assert alt["status"] == "eligible" and alt["product"]["code"].startswith("P-A-")
    assert alt["cost_diff"] > 0 and alt["what_would_make_it_better"]
    assert rec["plan"]["repayment_source"] and r["facts"]["rec_amount"]["value"] >= 0.7 * f["need"]


def test_hostbank_scope_only(res):
    r = res["SYN-SME-0104"]
    rec = r["recommendation"]
    assert r["scope"] == "chi_ngan_hang"
    assert all(o["provider"] == "Bank A" for o in r["options"]["products"])
    assert rec["lending"] and rec["plan"]["code"].startswith("P-A-")
    assert {o["code"] for o in r["options"]["non_credit"]} >= {"NC-SUPPLIER", "NC-OWNER"}
    assert rec["hostbank_alt"] is None  # not needed in Bank A scope


def test_structural_loss_do_not_borrow(res, market):
    r = res["SYN-SME-0014"]
    rec = r["recommendation"]
    assert rec["decision"] == "khong_nen_vay_thieu_hut_co_cau"
    assert not rec["lending"]
    m = market("SYN-SME-0014")["recommendation"]
    assert m["bank_would_consider"] and m["decision"] == rec["decision"]  # a lender on the market could lend, the agent still advises against it
    assert r["facts"]["ebitda_avg_3m"]["value"] < 0
    assert r["forecast"]["recovery_week"] is None


def test_figures_that_do_not_reconcile_are_verified_first(res, market):
    """Reported revenue far above what buyers paid into the account: no lending proposal on unverified figures."""
    r = res["SYN-SME-0036"]
    rec = r["recommendation"]
    assert rec["decision"] == "can_xac_minh_so_lieu" and not rec["lending"]
    assert "D04" in {c["code"] for c in r["analysis"]["data_checks"]}
    assert "buyer receipts" in rec["reasons"][0].lower()
    m = market("SYN-SME-0036")["recommendation"]
    assert m["bank_would_consider"] and m["decision"] == rec["decision"]  # eligible on paper, still not proposed


def test_household_business(res):
    r = res["SYN-SME-0130"]
    rec = r["recommendation"]
    assert r["analysis"]["profile"]["household"]
    assert all(o["code"] != "P-A-REV" or not o["eligible"] for o in r["options"]["products"])
    assert rec["lending"] and rec["plan"]["code"] == "P-A-HKD"          # the household product
    household = next(o for o in r["options"]["products"] if o["code"] == "P-A-HKD")
    assert not any("financial statements" in d.lower() for d in household["missing_docs"])  # households have no financial statements


def test_loss_making_contract_is_never_financed(res):
    """SYN-SME-0424 signed an order priced below its cost: no order financing, and the RM is told first."""
    r = res["SYN-SME-0424"]
    rec = r["recommendation"]
    lo = [o for o in r["options"]["products"] if o.get("loss_order")]
    assert lo and all(o["code"] not in {x["code"] for x in rec["ranked"]} for o in lo)
    assert "loses" in rec["reasons"][0]


def test_overdue_debt_not_eligible(res):
    r = res["SYN-SME-0012"]  # CIC group 3: overdue debt
    assert all(not o["eligible"] for o in r["options"]["products"])
    assert not r["recommendation"]["lending"]


def test_no_shortage(res):
    r = res["SYN-SME-0225"]
    assert r["forecast"]["need"] == 0 and r["recommendation"]["decision"] == "khong_can_von"


def test_marketplace_pending_blocks_unsecured(market):
    r = market("SYN-SME-0024")
    nv = next(o for o in r["options"]["products"] if o["code"] == "P-D-FAST")
    assert not nv["eligible"] and nv["blocking_condition"] == 9


def test_factual_deficit_separate_from_buffer(res):
    for r in res.values():
        f = r["forecast"]
        if f["need"]:
            assert f["need"] >= f["factual_deficit"]
            assert r["facts"]["buffer_part"]["value"] == pytest.approx(f["need"] - f["factual_deficit"])


def test_what_if_supplier_extension_reduces_need():
    base = run_case("SYN-SME-0040")
    from datetime import date
    from wcf.forecast import week_of
    f = base["forecast"]
    inside = [i for i in base["analysis"]["payables"]["items"] if f["first_below_buffer_week"] <= week_of(date.fromisoformat(i["han"])) <= f["min_week"]]
    big = max(inside, key=lambda i: i["con_lai"])  # a bill due before the low point, paid after it instead
    mv = {"moves": [{"direction": "outflow", "amount": big["con_lai"], "from_week": week_of(date.fromisoformat(big["han"])),
                     "to_week": min(26, f["min_week"] + 2), "label": "test"}]}
    alt = run_case("SYN-SME-0040", mv)
    assert alt["forecast"]["need"] < base["forecast"]["need"]
    assert alt["forecast"]["scenario_applied"]


def test_every_recommendation_figure_is_traceable(res):
    for r in res.values():
        for k, f in r["facts"].items():
            assert f["source"] or f["formula"] or f["label"], k
