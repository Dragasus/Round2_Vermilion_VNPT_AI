"""Rule baseline on VERMILION SynthSME v1: what a careful spreadsheet does without AI.

Known items at their due dates, monthly costs and loan payments, and new business at the trailing
12-week run rate with lags estimated from payment history. No seasonality and no buyer-specific delay.
Scored against the hidden realised balances. Usage: python baseline.py <data_dir> <out_json>
"""
import json
import sys
from datetime import date, timedelta

import numpy as np
import pandas as pd

D = sys.argv[1]
AS_OF, H = date(2026, 12, 21), 26
S = pd.read_csv(f"{D}/smes.csv")
A = pd.read_csv(f"{D}/accounts.csv").set_index("sme_id")
W = pd.read_csv(f"{D}/bank_flows_weekly.csv")
AR = pd.read_csv(f"{D}/receivables.csv")
AP = pd.read_csv(f"{D}/payables.csv")
C = pd.read_csv(f"{D}/recurring_costs.csv")
LN = pd.read_csv(f"{D}/loans.csv").set_index("sme_id")
P = pd.read_csv(f"{D}/pnl_monthly.csv")
L = pd.read_csv(f"{D}/ground_truth/labels.csv").set_index("sme_id")
R = pd.read_csv(f"{D}/ground_truth/realized_balance_weekly.csv")


def wk(d):
    return max(1, (date.fromisoformat(d) - AS_OF).days // 7 + 1)


rows = []
series = {}
flows_err, flows_abs = 0.0, 0.0
real = {k: g.realized_balance_vnd.values for k, g in R.groupby("sme_id")}
for sid, g in W.groupby("sme_id"):
    f = np.zeros(H + 1)
    ar = AR[AR.sme_id == sid]
    paid = ar[ar.status == "paid"]
    dso_hat = (pd.to_datetime(paid.paid_date) - pd.to_datetime(paid.issue_date)).dt.days.mean()
    for _, x in ar[ar.status != "paid"].iterrows():
        k = wk(x.due_date)
        if k <= H:
            f[k] += x.amount_vnd
    ap = AP[AP.sme_id == sid]
    dpo_hat = (pd.to_datetime(ap.due_date) - pd.to_datetime(ap.issue_date)).dt.days.mean()
    for _, x in ap.iterrows():
        k = wk(x.due_date)
        if k <= H:
            f[k] -= x.amount_vnd
    cc = C[C.sme_id == sid]
    monthly = cc[cc.frequency == "monthly"].amount_vnd.sum()
    pay = LN.loc[sid].monthly_payment_vnd if sid in LN.index else 0.0
    for k in range(1, H + 1):
        ws = AS_OF + timedelta(weeks=k - 1)
        if ws.day <= 7:
            f[k] -= monthly + pay
    for _, x in cc[cc.frequency == "once"].iterrows():
        k = wk(x.day_of_month)
        if k <= H:
            f[k] -= x.amount_vnd
    last = g.tail(12)
    infl, outf = last.inflow_vnd.mean(), last.outflow_vnd.mean() - monthly * 12 / 52
    li, lo = int(round(dso_hat / 7)) + 1, int(round(dpo_hat / 7)) + 1
    for k in range(1, H + 1):
        if k >= li:
            f[k] += infl
        if k >= lo:
            f[k] -= max(outf, 0)
    bal0 = A.loc[sid].balance_vnd
    fc = bal0 + np.cumsum(f[1:])
    rl = real[sid]
    series[sid] = fc
    lab = L.loc[sid]
    buf = lab.safety_buffer_vnd
    pred_need = (buf - fc.min()) > 0
    true_need = lab.true_need_vnd > 0
    pf = next((i + 1 for i, v in enumerate(fc) if v < 0), None)
    tf = lab.true_first_negative_week
    tf = None if pd.isna(tf) else int(tf)
    net_f, net_r = np.diff(np.r_[bal0, fc]), np.diff(np.r_[bal0, rl])
    flows_err += np.abs(net_f - net_r).sum()
    flows_abs += np.abs(net_r).sum()
    decl = S.set_index("sme_id").loc[sid].declared_annual_revenue_vnd
    bank_in = g.inflow_vnd.sum()
    rows.append({"sme_id": sid, "pred_need": pred_need, "true_need": true_need, "pred_first": pf, "true_first": tf,
                 "conflict_flag": decl > 1.3 * bank_in, "scenario": lab.scenario})

df = pd.DataFrame(rows)
tp = int((df.pred_need & df.true_need).sum())
fp = int((df.pred_need & ~df.true_need).sum())
fn = int((~df.pred_need & df.true_need).sum())
both = df.dropna(subset=["true_first"])
both = both[both.pred_first.notna()]
week_ok = float((abs(both.pred_first - both.true_first) <= 1).mean())
cf = df.conflict_flag
is_c = df.scenario == "data_conflict"
res = {
    "n": len(df), "true_need_share": round(float(df.true_need.mean()), 3),
    "need_precision": round(tp / (tp + fp), 3), "need_recall": round(tp / (tp + fn), 3),
    "first_negative_week_within_1": round(week_ok, 3), "first_negative_pairs": int(len(both)),
    "missed_first_negative": int(df.true_first.notna().sum() - len(both)),
    "weekly_net_flow_wape": round(flows_err / flows_abs, 3),
    "conflict_rule_precision": round(float((cf & is_c).sum() / max(1, cf.sum())), 3),
    "conflict_rule_recall": round(float((cf & is_c).sum() / is_c.sum()), 3),
}
json.dump(res, open(sys.argv[2], "w"), indent=2)
np.savez_compressed(sys.argv[2].replace('.json', '_series.npz'), **series)
df.to_csv(sys.argv[2].replace('.json', '_cases.csv'), index=False)
print(json.dumps(res, indent=2))
