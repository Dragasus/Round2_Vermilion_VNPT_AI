"""VERMILION SynthSME v1: a synthetic dataset of Vietnamese SMEs for working-capital advisory.

Written from scratch by team VERMILION for the VNPT AI Hackathon 2026 (Track 1, topic 01 BFSI).
No record comes from a real company, a real bank or another competition's dataset. Names, tax codes
and account numbers use a "SYN" format that cannot match a real identifier.

Usage: python generate.py <out_dir> [--seed 2026] [--n 600]
"""
import argparse
import json
import math
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

AS_OF = date(2026, 12, 21)          # Monday; data cut-off
TET = date(2027, 2, 6)              # Lunar New Year 2027
HIST_WEEKS, HORIZON = 52, 26

INDUSTRIES = {
    # name: margin, opex_ratio, dso, dpo, tet_amp (sales uplift before Tet), stock_build (weeks of COGS bought early)
    "FMCG distribution":        (0.14, 0.09, 45, 30, 0.55, 5),
    "Pharmaceutical distribution": (0.18, 0.11, 60, 45, 0.15, 3),
    "Food and beverage":        (0.38, 0.30, 5, 20, 0.40, 1),
    "Construction materials":   (0.16, 0.10, 75, 45, -0.20, 1),
    "Garment and textile":      (0.17, 0.12, 60, 40, 0.10, 4),
    "Agricultural products":    (0.12, 0.07, 30, 15, 0.30, 4),
    "Electronics retail":       (0.15, 0.10, 20, 35, 0.45, 4),
    "Logistics services":       (0.20, 0.16, 50, 25, 0.10, 0),
}
PROVINCES = ["Ha Noi", "Ho Chi Minh City", "Da Nang", "Hai Phong", "Can Tho", "Binh Duong", "Dong Nai", "Bac Ninh",
             "Nghe An", "Khanh Hoa"]
SCENARIOS = {  # share of the population
    "no_need": 0.28, "seasonal_gap": 0.22, "late_buyer": 0.12, "structural_loss": 0.09,
    "over_leveraged": 0.08, "data_conflict": 0.09, "household_records": 0.12,
}
SYL = ["An", "Bao", "Binh", "Chau", "Dai", "Duc", "Gia", "Ha", "Hai", "Hoa", "Hung", "Khang", "Kim", "Lam", "Long",
       "Minh", "Nam", "Ngoc", "Nhat", "Phat", "Phu", "Quang", "Sao", "Son", "Tan", "Thanh", "Thien", "Tien", "Trung",
       "Viet", "Vinh", "Xuan"]


def monday(d):
    return d - timedelta(days=d.weekday())


def week_index(d):
    """Horizon week 1 starts on AS_OF."""
    return (d - AS_OF).days // 7 + 1


def season(d, amp):
    """Sales index: uplift in the 5 weeks before Tet, dip in the 2 weeks after."""
    k = (TET - d).days / 7
    if 0 < k <= 5:
        return 1 + amp * (1 - (k - 1) / 5)
    if -2 <= k <= 0:
        return max(0.35, 1 - abs(amp) * 0.9)
    return 1.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--n", type=int, default=600)
    a = ap.parse_args()
    rng = np.random.default_rng(a.seed)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    smes, accounts, weekly, ar, apb, costs, loans, pnl, labels, realized = ([] for _ in range(10))
    names_used = set()
    scen_names = list(SCENARIOS)
    scen_p = np.array(list(SCENARIOS.values()))
    scen_p = scen_p / scen_p.sum()
    hist_start = monday(AS_OF) - timedelta(weeks=HIST_WEEKS)

    for i in range(1, a.n + 1):
        sid = f"SYN-SME-{i:04d}"
        scen = rng.choice(scen_names, p=scen_p)
        household = scen == "household_records" or (scen == "no_need" and rng.random() < 0.10)
        ind = rng.choice(list(INDUSTRIES)) if not household else rng.choice(
            ["Food and beverage", "Pharmaceutical distribution", "Agricultural products", "Electronics retail"])
        margin, opex_r, dso, dpo, amp, build = INDUSTRIES[ind]
        margin = float(np.clip(rng.normal(margin, 0.02), 0.05, 0.6))
        opex_r = float(np.clip(rng.normal(opex_r, 0.015), 0.03, 0.5))
        if scen == "structural_loss":
            opex_r = margin + float(rng.uniform(0.04, 0.10))
        elif scen in ("seasonal_gap", "household_records", "no_need"):
            opex_r = min(opex_r, margin - float(rng.uniform(0.06, 0.10)))   # sound underlying business
        rev = float(np.exp(rng.normal(math.log(2.5e9 if household else 30e9), 0.55 if household else 0.8)))
        rev = float(np.clip(rev, 0.6e9, 6e9) if household else np.clip(rev, 5e9, 300e9))
        while True:
            nm = f"{rng.choice(SYL)} {rng.choice(SYL)}"
            if nm not in names_used:
                names_used.add(nm)
                break
        legal = "Household business" if household else rng.choice(["LLC", "Joint stock company"], p=[0.75, 0.25])
        alias = (f"Ho kinh doanh {nm} (SYN)" if household else f"Cong ty {nm} (SYN)")
        cic = int(rng.choice([1, 1, 1, 1, 2])) if scen not in ("over_leveraged",) else int(rng.choice([1, 2, 2, 3]))
        smes.append({
            "sme_id": sid, "company_alias": alias, "legal_form": legal, "industry": ind,
            "province": rng.choice(PROVINCES), "years_operating": int(rng.integers(1, 4) if household else rng.integers(2, 25)),
            "employees": int(rng.integers(2, 12) if household else rng.integers(10, 250)),
            "declared_annual_revenue_vnd": round(rev * (1.6 if scen == "data_conflict" else 1.0), -6),
            "cic_group": cic, "has_audited_statements": (not household) and rng.random() < 0.55,
            "has_collateral": rng.random() < (0.25 if household else 0.55),
            "tax_code": f"SYN{rng.integers(10**8, 10**9)}", "consent_recorded": False,
        })

        wk_sales = rev / 52
        cogs_wk = wk_sales * (1 - margin)
        opex_month = rev * opex_r / 12
        # ---------------- history: weekly bank flows and monthly P&L
        for w in range(HIST_WEEKS):
            ws = hist_start + timedelta(weeks=w)
            s = season(ws + timedelta(days=365), amp) * rng.normal(1, 0.12)  # last year's Tet pattern
            infl = wk_sales * s * (0.62 if scen == "data_conflict" else 1.0)
            outf = (cogs_wk * s + opex_month * 12 / 52) * rng.normal(1, 0.08)
            weekly.append({"sme_id": sid, "week_start": ws.isoformat(), "inflow_vnd": round(max(infl, 0), -3),
                           "outflow_vnd": round(max(outf, 0), -3), "transactions": int(rng.integers(5, 60))})
        for m in range(12):
            mdate = date(2025 + (11 + m) // 12, (11 + m) % 12 + 1, 1)
            r_m = rev / 12 * rng.normal(1, 0.08) * (1.6 if scen == "data_conflict" else 1.0)
            pnl.append({"sme_id": sid, "month": mdate.strftime("%Y-%m"), "revenue_vnd": round(r_m, -3),
                        "cogs_vnd": round(r_m * (1 - margin), -3), "opex_vnd": round(opex_month * rng.normal(1, 0.05), -3),
                        "reported_by": "self-declared" if household else rng.choice(["accounting system", "self-declared"])})

        # ---------------- buyers, receivables (paid history + open) and their true behaviour
        n_buy = int(rng.integers(2, 5) if household else rng.integers(4, 12))
        shares = rng.dirichlet(np.ones(n_buy))
        delay_mu = rng.gamma(2.0, 4.0, n_buy)                     # typical days late per buyer
        if scen == "late_buyer":
            big = int(np.argmax(shares))
            shares = shares * 0.6
            shares[big] += 0.4
            delay_mu[big] = rng.uniform(35, 60)
        open_ar_target = wk_sales * dso / 7
        k = 0
        for b in range(n_buy):
            bid = f"SYN-BUY-{i:04d}-{b + 1:02d}"
            # paid history: 6 invoices per buyer with observed delays
            for h in range(6):
                iss = AS_OF - timedelta(days=int(rng.integers(dso + 10, dso + 180)))
                due = iss + timedelta(days=dso)
                late = max(0, int(rng.normal(delay_mu[b], 4)))
                k += 1
                ar.append({"invoice_id": f"SYN-INV-{i:04d}-{k:04d}", "sme_id": sid, "buyer_id": bid,
                           "issue_date": iss.isoformat(), "due_date": due.isoformat(),
                           "amount_vnd": round(wk_sales * shares[b] * rng.uniform(1.5, 3.0), -3), "status": "paid",
                           "paid_date": (due + timedelta(days=late)).isoformat(), "e_invoice": not household,
                           "_true_pay": None})
            n_open = int(rng.integers(2, 6))
            for o in range(n_open):
                iss = AS_OF - timedelta(days=int(rng.integers(1, max(2, dso + 25))))
                due = iss + timedelta(days=dso)
                amt = open_ar_target * shares[b] / n_open * rng.uniform(0.7, 1.3)
                true_pay = max(due + timedelta(days=max(0, int(rng.normal(delay_mu[b], 5)))),
                               AS_OF + timedelta(days=int(rng.integers(1, 11))))
                k += 1
                ar.append({"invoice_id": f"SYN-INV-{i:04d}-{k:04d}", "sme_id": sid, "buyer_id": bid,
                           "issue_date": iss.isoformat(), "due_date": due.isoformat(), "amount_vnd": round(amt, -3),
                           "status": "overdue" if due < AS_OF else "open", "paid_date": None,
                           "e_invoice": not household, "_true_pay": true_pay})

        # ---------------- payables (open bills, incl. pre-Tet stock build)
        n_sup = int(rng.integers(2, 6))
        j = 0
        open_ap_target = cogs_wk * dpo / 7
        for s_ in range(n_sup):
            for o in range(int(rng.integers(2, 5))):
                iss = AS_OF - timedelta(days=int(rng.integers(1, max(2, dpo))))
                due = iss + timedelta(days=dpo)
                j += 1
                apb.append({"bill_id": f"SYN-BILL-{i:04d}-{j:04d}", "sme_id": sid, "supplier_id": f"SYN-SUP-{i:04d}-{s_ + 1:02d}",
                            "issue_date": iss.isoformat(), "due_date": due.isoformat(),
                            "amount_vnd": round(open_ap_target / n_sup / 3 * rng.uniform(0.7, 1.3), -3),
                            "extension_negotiable": bool(rng.random() < 0.35), "purpose": "regular purchase"})
        extra_stock = 0.0
        if scen == "seasonal_gap" or (build and rng.random() < 0.25 and scen == "no_need"):
            weeks_build = build or 3
            for t in range(2):
                due = AS_OF + timedelta(days=int(rng.integers(7, 35)))
                j += 1
                apb.append({"bill_id": f"SYN-BILL-{i:04d}-{j:04d}", "sme_id": sid, "supplier_id": f"SYN-SUP-{i:04d}-01",
                            "issue_date": (due - timedelta(days=dpo)).isoformat(), "due_date": due.isoformat(),
                            "amount_vnd": round(cogs_wk * weeks_build / 2 * rng.uniform(0.9, 1.3), -3),
                            "extension_negotiable": bool(rng.random() < 0.3), "purpose": "pre-Tet stock"})
                extra_stock += apb[-1]["amount_vnd"]

        # ---------------- recurring costs and loans
        costs.append({"sme_id": sid, "cost_type": "payroll", "amount_vnd": round(opex_month * 0.55, -3), "frequency": "monthly", "day_of_month": 5})
        costs.append({"sme_id": sid, "cost_type": "rent and utilities", "amount_vnd": round(opex_month * 0.25, -3), "frequency": "monthly", "day_of_month": 10})
        costs.append({"sme_id": sid, "cost_type": "other operating", "amount_vnd": round(opex_month * 0.20, -3), "frequency": "monthly", "day_of_month": 20})
        costs.append({"sme_id": sid, "cost_type": "Tet bonus", "amount_vnd": round(opex_month * 0.55, -3), "frequency": "once",
                      "day_of_month": (TET - timedelta(days=12)).isoformat()})
        debt_mult = rng.uniform(1.2, 2.2) if scen == "over_leveraged" else (
            rng.uniform(0, 0.15) if scen in ("seasonal_gap", "household_records") else rng.uniform(0, 0.35))
        if debt_mult > 0.05:
            out_vnd = rev * debt_mult * 0.25
            rate = float(rng.uniform(0.085, 0.13))
            months = int(rng.integers(12, 48))
            pay = out_vnd / months + out_vnd * rate / 12
            loans.append({"loan_id": f"SYN-LN-{i:04d}", "sme_id": sid, "lender": rng.choice(["Bank A", "Bank B", "Bank C"]),
                          "type": rng.choice(["term", "revolving"]), "outstanding_vnd": round(out_vnd, -6),
                          "rate_pa": round(rate, 4), "monthly_payment_vnd": round(pay, -3),
                          "maturity_date": (AS_OF + timedelta(days=30 * months)).isoformat(), "secured": bool(rng.random() < 0.6)})
        else:
            pay = 0.0

        # ---------------- account, opening balance
        buffer_days = {"no_need": rng.uniform(25, 60), "household_records": rng.uniform(8, 30)}.get(scen, rng.uniform(12, 30))
        healthy = scen == "no_need" or (scen == "household_records" and rng.random() < 0.45)
        bal = opex_month / 30 * buffer_days + (cogs_wk * rng.uniform(3.5, 7.0) if healthy else 0)
        od = round(rev * rng.uniform(0.02, 0.06), -6) if not household else 0
        accounts.append({"account_id": f"SYN-ACC-{i:04d}", "sme_id": sid, "bank": "Bank A", "balance_vnd": round(bal, -3),
                         "overdraft_limit_vnd": od, "overdraft_used_vnd": round(od * rng.uniform(0, 0.9 if scen == "over_leveraged" else 0.4), -6)})

        # ---------------- ground truth: realised weekly balance over the horizon (not visible to the agent)
        flows = np.zeros(HORIZON + 1)
        for inv in [x for x in ar if x["sme_id"] == sid and x["_true_pay"]]:
            wi = week_index(inv["_true_pay"])
            if 1 <= wi <= HORIZON:
                flows[wi] += inv["amount_vnd"]
        for b_ in [x for x in apb if x["sme_id"] == sid]:
            wi = max(1, week_index(date.fromisoformat(b_["due_date"])))
            if wi <= HORIZON:
                flows[wi] -= b_["amount_vnd"]
        for w in range(1, HORIZON + 1):
            ws = AS_OF + timedelta(weeks=w - 1)
            sales_now = wk_sales * season(ws, amp) * rng.normal(1, 0.10)
            # sales invoiced in the horizon are collected after dso + buyer delay (mean)
            lag = int(round((dso + float(np.average(delay_mu, weights=shares))) / 7))
            if 0 < (TET - ws).days / 7 <= 4:   # pre-Tet stock is sold at margin, ~95% sell-through
                sales_now += extra_stock / (1 - margin) * 0.95 / 4
            if w + lag <= HORIZON:
                flows[w + lag] += sales_now
            buy = cogs_wk * season(ws + timedelta(days=21), amp) * rng.normal(1, 0.06)
            lagp = int(round(dpo / 7))
            if w + lagp <= HORIZON:
                flows[w + lagp] -= buy
            if (ws.day <= 7):
                flows[w] -= opex_month + pay
            if ws <= TET - timedelta(days=12) < ws + timedelta(days=7):
                flows[w] -= opex_month * 0.55
        balance = bal + np.cumsum(flows[1:])
        buf = opex_month * 12 / 365 * 14
        deficit = max(0.0, -balance.min())
        need = max(0.0, buf - balance.min())
        first_neg = next((w + 1 for w, v in enumerate(balance) if v < 0), None)
        interest_cover = (rev * (margin - opex_r)) / max(1.0, pay * 12 * 0.5) if pay else None
        if need <= 0:
            direction = "no_need"
        elif scen == "structural_loss":
            direction = "do_not_borrow"
        elif scen in ("over_leveraged", "data_conflict"):
            direction = "verify_first"
        elif scen == "late_buyer":
            direction = "non_credit_first"
        else:
            direction = "borrow_short_term"
        labels.append({"sme_id": sid, "scenario": scen, "true_first_negative_week": first_neg,
                       "true_min_balance_vnd": round(float(balance.min()), -3), "true_deficit_vnd": round(deficit, -3),
                       "safety_buffer_vnd": round(buf, -3), "true_need_vnd": round(need, -3),
                       "interest_cover": None if interest_cover is None else round(interest_cover, 2),
                       "recovers_by_week_26": bool(balance[-1] >= buf), "expected_direction": direction})
        for w, v in enumerate(balance, 1):
            realized.append({"sme_id": sid, "week": w, "week_start": (AS_OF + timedelta(weeks=w - 1)).isoformat(),
                             "realized_balance_vnd": round(float(v), -3)})

    for x in ar:
        x.pop("_true_pay")
    products = [
        ("SYN-P-OD", "Bank A", "Overdraft", 50e6, 3e9, 0.105, 0.0, 2, 90, "no", 1, "Existing account, 6+ months of inflows"),
        ("SYN-P-REV", "Bank A", "Revolving working-capital line", 500e6, 30e9, 0.092, 0.002, 7, 180, "yes", 1, "Collateral or inventory; audited statements"),
        ("SYN-P-INV", "Bank A", "Invoice financing (e-invoice)", 100e6, 10e9, 0.110, 0.003, 3, 120, "no", 2, "Confirmed e-invoices from rated buyers, up to 80%"),
        ("SYN-P-FACT", "Bank B", "Factoring with recourse", 200e6, 20e9, 0.125, 0.005, 4, 150, "no", 2, "Buyer acknowledgment of receivable"),
        ("SYN-P-SCF", "Bank A", "Supply-chain finance (anchor programme)", 100e6, 15e9, 0.085, 0.001, 2, 90, "no", 1, "Supplier of an enrolled anchor buyer"),
        ("SYN-P-HKD", "Bank A", "Household business loan", 30e6, 1e9, 0.120, 0.0, 3, 365, "no", 1, "6+ months operating; records verified"),
        ("SYN-P-TERM", "Bank C", "Short-term secured loan", 300e6, 20e9, 0.098, 0.003, 10, 270, "yes", 2, "Real-estate collateral"),
        ("SYN-P-FIN", "Fintech D", "Unsecured digital loan", 20e6, 500e6, 0.180, 0.01, 1, 90, "no", 1, "E-commerce or POS data"),
    ]
    prod = pd.DataFrame(products, columns=["product_id", "provider", "product_type", "min_amount_vnd", "max_amount_vnd",
                                           "rate_pa_illustrative", "upfront_fee_rate", "disbursement_days", "max_tenor_days",
                                           "collateral_required", "max_cic_group", "key_condition"])
    noncredit = pd.DataFrame([
        ("SYN-N-EXT", "Negotiate supplier extension", "Bills flagged extension_negotiable", 0.0),
        ("SYN-N-COL", "Collect overdue receivables", "Overdue invoices from buyers with good payment history", 0.0),
        ("SYN-N-DISC", "Early-payment discount to buyers", "Offer up to 1.5% for payment within 10 days", 0.015),
        ("SYN-N-STOCK", "Phase stock purchases", "Split pre-Tet orders into two deliveries", 0.0),
    ], columns=["option_id", "action", "condition", "cost_rate"])

    tables = {"smes": smes, "accounts": accounts, "bank_flows_weekly": weekly, "receivables": ar, "payables": apb,
              "recurring_costs": costs, "loans": loans, "pnl_monthly": pnl}
    for name, rows in tables.items():
        pd.DataFrame(rows).to_csv(out / f"{name}.csv", index=False)
    prod.to_csv(out / "products.csv", index=False)
    noncredit.to_csv(out / "non_credit_options.csv", index=False)
    gt = out / "ground_truth"
    gt.mkdir(exist_ok=True)
    pd.DataFrame(labels).to_csv(gt / "labels.csv", index=False)
    pd.DataFrame(realized).to_csv(gt / "realized_balance_weekly.csv", index=False)
    meta = {"name": "VERMILION SynthSME v1", "as_of": AS_OF.isoformat(), "horizon_weeks": HORIZON, "history_weeks": HIST_WEEKS,
            "seed": a.seed, "n_smes": a.n, "scenario_shares": SCENARIOS, "tet_2027": TET.isoformat(),
            "note": "Fully synthetic. Not real companies, banks, products or rates. Ground truth is for evaluation only."}
    (out / "metadata.json").write_text(json.dumps(meta, indent=2))
    print(json.dumps({k: len(v) for k, v in tables.items()} | {"labels": len(labels)}))


if __name__ == "__main__":
    main()
