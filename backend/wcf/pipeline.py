"""End-to-end deterministic pipeline: Analyze -> Forecast -> Evaluate -> Recommend.
Returns one JSON-serialisable dict per case. The AI layer only reads this dict."""
from datetime import date

from . import debt as DEBT
from .analyze import analyze
from .data import repo as default_repo
from . import evidence as EV
from .evaluate import evaluate_products, non_credit_options, open_bills, timing
from .forecast import cash_position, clean_stress, stress_forecast, week_dates
from .params import P, eval_date
from .planner import build_plan
from .prefs import clean, describe
from .story import money_gap
from .recommend import conditional_advice, decide, revenue_mismatch
from .suppliers import negotiation
from .trace import TraceBook
from .unlock import price_documents


def _register_forecast(tb, pos, tm, stress=None):
    if stress and "buffer" in stress:
        tb.add("buffer", "Safety buffer (set by the RM in the scenario)", pos["buffer"], source="RM assumption in the scenario")
    else:
        tb.add("buffer", "Safety buffer", pos["buffer"], formula="max(14/30 × monthly operating costs; 30,000,000), rounded to the thousand", inputs=["opex_month"])
    tb.add("opening_balance", "Opening balance B(0)", pos["opening_balance"], source="working_capital_cases.tien_kha_dung_vnd")
    tb.add("min_balance", f"Lowest balance (week {pos['min_week']})", pos["min_balance"],
           formula="min B(k), B(k) = B(k-1) + thu_ky_vong_vnd - chi_ky_vong_vnd", source="weekly_cashflow_forecast")
    tb.add("min_week", "Week of the lowest balance", pos["min_week"], unit="week")
    gap = money_gap(pos)
    until = f"from now to the end of week {pos['min_week']}"
    tb.add("inflow_to_min", f"Receipts {until}", gap["in"], formula="Σ thu_ky_vong_vnd", source="weekly_cashflow_forecast")
    tb.add("outflow_to_min", f"Payments {until}", gap["out"], formula="Σ chi_ky_vong_vnd", source="weekly_cashflow_forecast")
    tb.add("funds_to_min", f"Cash on hand plus receipts {until}", gap["funds"], formula="opening balance + receipts", inputs=["opening_balance", "inflow_to_min"])
    tb.add("factual_deficit", "Actual shortfall", pos["factual_deficit"], formula="max(0; -lowest balance)", inputs=["min_balance"])
    tb.add("need", "Funding need (incl. safety buffer)", pos["need"], formula="max(0; safety buffer - lowest balance), rounded up to the million", inputs=["buffer", "min_balance"])
    tb.add("need_13w", "Need within 13 weeks", pos["need_13w"], formula="as above, weeks 1-13 only")
    tb.add("buffer_part", "Safety buffer part of the need", max(0, pos["need"] - pos["factual_deficit"]) if pos["need"] else 0,
           formula="need - actual shortfall", inputs=["need", "factual_deficit"])
    if pos["first_negative_week"]:
        s, e = week_dates(pos["first_negative_week"])
        tb.add("first_negative_week", f"Week the balance turns negative ({s:%d/%m}-{e:%d/%m/%Y})", pos["first_negative_week"], unit="week")
    if pos["first_below_buffer_week"]:
        tb.add("first_below_buffer_week", "First week below the safety buffer", pos["first_below_buffer_week"], unit="week")
    if pos["recovery_week"]:
        s, e = week_dates(pos["recovery_week"])
        tb.add("recovery_week", f"Week the balance is back above the safety buffer ({s:%d/%m}-{e:%d/%m/%Y})", pos["recovery_week"], unit="week")
    tb.add("weeks_below_buffer", "Weeks below the safety buffer", pos["weeks_below_buffer"], unit="weeks")
    tb.add("closing_balance", "Closing balance, week 26", pos["closing_balance"])
    if tm["needed_by"]:
        tb.add("needed_by", "Date the money is needed", tm["needed_by"], unit="date", source=tm["needed_by_basis"])
        tb.add("days_available", "Days left (incl. days the customer can bridge)", tm["days_available"], unit="days",
               formula=f"date needed - {tm['as_of']:%d/%m/%Y} + days the customer can bridge", source="working_capital_cases.so_ngay_co_the_tu_xoay")


def _jsonable(x):
    if isinstance(x, dict):
        return {k: _jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    if isinstance(x, date):
        return x.isoformat()
    if hasattr(x, "item"):
        return x.item()
    if x != x:  # NaN
        return None
    return x


def parse_as_of(value):
    """'Today' used by the deadline countdown. Must fall inside the forecast horizon."""
    if not value:
        return eval_date()
    d = date.fromisoformat(str(value)[:10])
    if not eval_date() <= d <= week_dates(P("horizon_weeks"))[1]:
        raise ValueError("as_of outside the forecast horizon")
    return d


def _register_plan(tb, g):
    tb.add("gap_cost", "Total cost of the gap plan", g["total_cost"], formula="Σ amount × (rate × days / 365 + fee) for each part")
    tb.add("gap_saving", "Saving against a single loan", g["saving"], formula="cost of the proposed option - cost of the plan", inputs=["rec_cost", "gap_cost"])
    tb.add("gap_financed", "Amount borrowed in the plan", g["financed"], formula="need recalculated after moving supplier due dates")
    tb.add("gap_min_after", "Lowest balance after the plan", g["min_after"], formula="min B(k) after moving due dates, drawing and repaying")


def run_case(sme_id, scenario=None, repo=None, extras=True, level=None):
    """scenario = {"moves": [...], "facts": [...], "as_of": "YYYY-MM-DD", "prefs": {...}}, all optional.
    facts are what the RM confirmed from papers and notes (wcf/evidence); moves are the RM's what-if tries.
    extras=False skips the closing plan and document pricing (faster for portfolio scans).
    level="full" reads the shared ledgers whatever the customer's data level (accuracy checks only)."""
    base = repo or default_repo()
    scenario = scenario or {}
    given = scenario
    facts = EV.clean(scenario.get("facts"))
    level = level or EV.data_level(base.case(sme_id))
    repo, agreed = EV.view(base, sme_id, facts, level)
    if agreed:  # a what-if on the same bill replaces the confirmed date
        tried = {m.get("item") for m in scenario.get("moves") or []}
        scenario = {**scenario, "moves": [m for m in agreed if m["item"] not in tried] + list(scenario.get("moves") or [])}
    as_of, prefs = parse_as_of(scenario.get("as_of")), clean(scenario.get("prefs"))
    case = repo.case(sme_id)
    tb = TraceBook(sme_id)
    fc = repo.rows("weekly_cashflow_forecast", sme_id)
    stress = clean_stress(scenario.get("stress"))
    if stress:  # the RM's sensitivity test: same rows, other assumptions (forecast.stress_forecast)
        fc = stress_forecast(fc, stress)
        if "buffer" in stress:
            case = case.copy()
            case["buffer_override"] = stress["buffer"]
        scenario, given = {**scenario, "stress": stress}, {**given, "stress": stress}
    pos = cash_position(case, fc, scenario)
    base_pos = cash_position(case, fc) if scenario.get("moves") else pos
    tm = timing(case, pos, as_of, base_pos, open_bills(repo, case.sme_id))
    analysis = analyze(repo, case, tb, pos, tm["needed_by"])
    ask_orders = EV.needs_orders(case, level, facts)
    if level == "account":
        analysis["data_checks"].append({"code": "D18" if ask_orders else "D19", "severity": "high" if ask_orders else "medium", "facts": [], "text":
            "The customer has not shared receivables and supplier bills. The forecast repeats last year's pattern of the Bank A account"
            + (", so bills for Tet stock are missing: ask for the largest orders before relying on it" if ask_orders
               else (" plus the papers you confirmed" if facts else "") + ", so other credit purchases may be missing")})
    _register_forecast(tb, pos, tm, stress)
    analysis["negotiation"] = negotiation(repo, case, tm["needed_by"]) if pos["need"] else None
    products = evaluate_products(repo, case, pos, tm, prefs)
    ncs = non_credit_options(repo, case, pos, tm, fc, analysis)
    rec = decide(repo, case, tb, pos, tm, products, ncs, analysis, prefs, ask_orders=ask_orders)
    # banking views the reference forecast does not give: principal of existing loans, value for the bank (wcf/debt.py)
    analysis["debt_service"] = DEBT.rollover_stress(case, pos, rec, analysis, tb)
    rec["bank_value"] = DEBT.bank_value(case, rec, tb)
    plan = rec["plan"]
    unlocks, gap_plan = [], None
    if extras and (rec["lending"] or rec["decision"] == "khong_du_dieu_kien_tin_dung"):
        unlocks = price_documents(repo, case, pos, tm, prefs, products, plan if rec["lending"] else None)
        rec["conditional"] = conditional_advice(unlocks)
        for i, u in enumerate(unlocks):
            if u["value"]:
                tb.add(f"doc_value_{i}", "Value of a document: " + u["title"], u["value"], formula=f"cost of {plan['code']} - cost of {u['product']} when rerun with this document")
    if extras and rec["lending"]:
        gap_plan = build_plan(repo, case, fc, base_pos, scenario, as_of, prefs, analysis,
                              {"code": plan["code"], "name": plan["name"], "cost": rec["combo"]["cost"] if rec["combo"] else plan["cost"],
                               "submit_by": plan["submit_by"], "start_by": plan["start_by"]})
        if gap_plan:
            _register_plan(tb, gap_plan)
    mismatch = revenue_mismatch(case, analysis)
    evidence = {"level": level, "facts": facts, "wanted": EV.wanted(case, level, facts, mismatch[2] if mismatch else None)}
    result = {
        "sme_id": sme_id, "case_alias": f"DN-{sme_id}",
        "scope": case.pham_vi_tu_van, "scenario": {**given, "facts": facts} if facts else given, "evidence": evidence, "prefs": prefs, "prefs_text": describe(prefs), "as_of": as_of,
        "analysis": analysis, "forecast": pos, "timing": tm,
        "options": {"products": products, "non_credit": ncs},
        "recommendation": rec, "gap_plan": gap_plan, "unlocks": unlocks,
        "documents": plan["documents"] if plan and rec["lending"] else [],
        "facts": tb.to_dict(),
    }
    return _jsonable(result)
