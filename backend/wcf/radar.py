"""Morning Radar: which Bank A customers should the RM call today?

Deterministic scan of the whole Bank A portfolio with the same forecast, safety buffer and
repayment-capacity rules as the case page. For a customer who shares receivables and bills it uses them;
for the others only the Bank A account, and it says when a paper is needed before the forecast can be trusted
(wcf/evidence). Papers the RM has confirmed are counted. It does not look at CIC and does not pick a
product: both need the customer's consent, so they stay behind the consent step of each case.
No language model is involved here. The portfolio assistant (wcf/agent/portfolio.py) may list several
customers in one prompt, but only by code with these same figures: no names, no CIC, no product.
"""
import json
from functools import lru_cache

from . import audit
from . import evidence as EV
from .capacity import is_structural_loss, repayment_capacity
from .data import repo as default_repo
from .fmt import vnd
from .forecast import cash_position, week_dates
from .params import P
from .privacy import alias
from .segment import is_focus

GROUPS = {
    "goi_ngay": ("Call today", "Balance falls below the safety buffer within 2 weeks"),
    "hen_lich": ("Book a meeting", "Short of cash in weeks 3-8; there is time to find a cheaper option"),
    "hoi_giay_to": ("Ask for papers", "Only the Bank A account is known and the trade buys stock on credit before Tet: one or two supplier orders show whether cash will run short"),
    "xac_minh": ("Verify first", "Profit does not cover interest, the gap comes from operating losses, or reported revenue does not match the account: do not offer a loan yet"),
    "theo_doi": ("Monitor", "Short of cash after week 8"),
    "khong_can": ("No funding need", "Forecast stays above the safety buffer"),
}


def _reason(case, pos, cap, structural, mismatch=None, ask=False):
    if ask:
        return "The account shows enough cash, but bills for Tet stock are not in it: ask for the one or two largest supplier orders"
    if mismatch:
        return f"Reported revenue is {mismatch:.0%} away from what buyers paid into the account: verify the figures before any offer"
    if structural:
        return "Selling at a loss: discuss prices and costs first, do not offer a loan yet"
    if cap["level"] == "khong_du":
        if cap["ebitda_12m"] < 0:
            return "Loss-making over 12 months while paying interest: ask how the customer will repay"
        return f"EBITDA covers interest only {cap['cover']:.2f}x: ask how the customer will repay"
    if pos["need"] == 0:
        return "Balance always above the safety buffer"
    day = f"{week_dates(pos['min_week'])[0]:%d/%m}"
    low = f"Short by up to {vnd(-pos['min_balance'])} in the week from {day}" if pos["min_balance"] < 0 else f"Only {vnd(pos['min_balance'])} left in the week from {day}"
    return low + (f", back to enough cash by {week_dates(pos['recovery_week'])[0]:%d/%m/%Y}" if pos["recovery_week"] else ", not back to enough cash within 26 weeks")


def _row(repo, case, interest, ebitda, receipts=None, facts=()):
    level = EV.data_level(case)
    repo, moves = EV.view(repo, case.sme_id, facts)
    case = repo.case(case.sme_id)
    receipts = (receipts or 0) + float(case.get("thu_ngan_hang_khac_vnd") or 0) or None
    ask = EV.needs_orders(case, level, facts)
    pos = cash_position(case, repo.rows("weekly_cashflow_forecast", case.sme_id), {"moves": moves})
    cap = repayment_capacity(ebitda, interest, float(case.du_no_hien_huu_vnd), float(case.doanh_thu_12_thang_vnd))
    need, first = pos["need"], pos["first_below_buffer_week"]
    structural = is_structural_loss(case, need)
    rev = float(case.doanh_thu_12_thang_vnd or 0)
    gap = abs(receipts - rev) / rev if (receipts and rev) else 0.0
    mismatch = gap if gap > P("revenue_mismatch_verify") else None
    if need == 0:
        group = "hoi_giay_to" if ask else "khong_can"
    elif structural or cap["level"] == "khong_du" or mismatch:
        group = "xac_minh"
    elif first <= P("radar_urgent_weeks"):
        group = "goi_ngay"
    else:
        group = "hen_lich" if first <= P("radar_plan_weeks") else "theo_doi"
    return {"sme_id": case.sme_id, "alias": alias(case.sme_id), "nganh": case.nganh, "ma_nganh": case.ma_nganh, "loai_hinh": case.loai_hinh,
            "focus": is_focus(case), "group": group, "need": need, "first_week": first, "first_date": week_dates(first)[0] if first else None,
            "min_balance": pos["min_balance"], "reason": _reason(case, pos, cap, structural, mismatch if need else None, ask and need == 0),
            "level": level, "mismatch": bool(mismatch and need)}


@lru_cache(maxsize=1)
def _scan():
    return _rank(_scan_row(sme, ()) for sme in _customers())


@lru_cache(maxsize=512)
def _row_with(sme, facts_json):
    return _scan_row(sme, EV.clean(json.loads(facts_json)))


def _current():
    """The portfolio with the papers confirmed so far: only those customers are recalculated."""
    seen = {sid: s["scenario"]["facts"] for sid, s in audit.all_states().items() if (s.get("scenario") or {}).get("facts")}
    if not seen:
        return _scan()
    return _rank(_row_with(r["sme_id"], json.dumps(seen[r["sme_id"]], sort_keys=True)) if r["sme_id"] in seen else r for r in _scan())


def _rank(rows):
    order = list(GROUPS)
    return sorted(rows, key=lambda r: (order.index(r["group"]), r["first_week"] or 99, -r["need"]))


def _customers():
    c = default_repo().cases
    return c[c.ngan_hang_chinh == "Bank A"].index  # every business customer with its account at Bank A


def _scan_row(sme, facts):
    R = default_repo()
    case = R.case(sme)
    mf = R.rows("monthly_financials", sme)
    tx = R.transactions(sme)
    paid = tx[(tx.huong == "ghi_no") & (tx.loai == "chi_lai_vay")].so_tien_vnd.astype(float).sum() if len(tx) else 0.0
    if not paid:
        rx = R.rows("recurring_expenses", sme)
        paid = 12 * float(rx[rx.loai == "lai_vay"].so_tien_moi_ky_vnd.sum())
    receipts = float(tx[(tx.huong == "ghi_co") & (tx.loai == "thu_khach_hang")].so_tien_vnd.astype(float).sum()) if len(tx) else None
    return _row(R, case, float(paid), float(mf.ebitda_vnd.sum()) if len(mf) else None, receipts, facts)


def scan(segment=None, group=None, industry=None, limit=None):
    """segment='focus' keeps the team's chosen industries. Returns rows plus totals per group."""
    rows = [r for r in _current() if (segment != "focus" or r["focus"]) and (not industry or r["ma_nganh"] == industry)]
    summary = [{"group": g, "title": t, "hint": h, "count": sum(r["group"] == g for r in rows),
                "need": sum(r["need"] for r in rows if r["group"] == g)} for g, (t, h) in GROUPS.items()]
    shown = [r for r in rows if not group or r["group"] == group]
    by_week = []
    for k in range(1, P("horizon_weeks") + 1):
        hit = [r for r in shown if r["first_week"] == k]
        by_week.append({"week": k, "start": week_dates(k)[0].isoformat(), "count": len(hit), "need": sum(r["need"] for r in hit),
                        "groups": {g: n for g in GROUPS if (n := sum(r["group"] == g for r in hit))}})
    return {"by_week": by_week, "total": len(rows), "with_need": sum(r["need"] > 0 for r in rows), "need": sum(r["need"] for r in rows),
            "summary": summary, "matched": len(shown), "rows": shown[:limit] if limit else shown}


def industries():
    return sorted({(r["ma_nganh"], r["nganh"]) for r in _scan()}, key=lambda x: x[1])
