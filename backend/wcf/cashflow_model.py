"""26-week cash-flow forecast built from the bank's own data (VERMILION SynthSME layout).

Two methods, scored against the realised balances that the agent never sees (scripts/evaluate_forecast.py):

rule     what a careful spreadsheet does: known receivables and bills at their due dates, monthly
         costs and loan payments at the start of each month, new business at the trailing 12-week
         run rate after an average lag. No seasonality, no buyer-specific behaviour.
learned  the same known items, plus what the history shows:
         - each buyer's own payment delay (paid date - due date, shrunk toward the SME average)
           moves its open invoices; overdue invoices land when that buyer usually pays;
         - new sales follow last year's pattern for the same weeks (seasonal index), and are
           collected after the observed issue-to-cash lag;
         - stock bought ahead of Tet (bills marked pre-Tet) is expected to come back as sales,
           at the observed gross margin, in the weeks before Tet;
         - new purchases follow the season three weeks ahead and are paid after the observed lag.

Output per SME: opening balance and weekly inflow / outflow, which the engine reads as the
weekly_cashflow_forecast table (thu_ky_vong_vnd / chi_ky_vong_vnd). Interval estimates come from
the spread of last year's weekly flows around their seasonal level (P10/P50/P90 of the balance).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
import pandas as pd

H = 26
# 1.2816 (the normal P10/P90) x 1.4, calibrated on the even-numbered SMEs to give about 80% coverage;
# the odd-numbered SMEs are the hold-out (scripts/evaluate_forecast.py reports both).
BAND_Z = 1.79


@dataclass
class Forecast:
    opening: float
    inflow: np.ndarray
    outflow: np.ndarray
    p10: np.ndarray = field(default=None)
    p90: np.ndarray = field(default=None)

    @property
    def balance(self) -> np.ndarray:
        return self.opening + np.cumsum(self.inflow - self.outflow)


def _wk(d, as_of: date) -> int:
    d = d if isinstance(d, date) else date.fromisoformat(str(d)[:10])
    return (d - as_of).days // 7 + 1


class Tables:
    """SynthSME tables grouped by SME once, so 600 forecasts take seconds."""

    def __init__(self, d: str, as_of: date):
        self.as_of = as_of
        rd = lambda n: pd.read_csv(f"{d}/{n}.csv")  # noqa: E731
        self.acc = rd("accounts").set_index("sme_id")
        self.loans = rd("loans").groupby("sme_id")
        self.W = {k: g.sort_values("week_start") for k, g in rd("bank_flows_weekly").groupby("sme_id")}
        self.AR = {k: g for k, g in rd("receivables").groupby("sme_id")}
        self.AP = {k: g for k, g in rd("payables").groupby("sme_id")}
        self.C = {k: g for k, g in rd("recurring_costs").groupby("sme_id")}
        self.PL = {k: g for k, g in rd("pnl_monthly").groupby("sme_id")}
        self.ids = sorted(self.W)

    def loan_payment(self, sid) -> float:
        try:
            return float(self.loans.get_group(sid).monthly_payment_vnd.sum())
        except KeyError:
            return 0.0


def _month_starts(as_of: date):
    """Week numbers (1..H) whose Monday falls on day 1-7 of a month."""
    return [k for k in range(1, H + 1) if (as_of + timedelta(weeks=k - 1)).day <= 7]


def buyer_delays(ar: pd.DataFrame) -> tuple[dict, float, float]:
    """Mean days late per buyer (shrunk), SME mean days late, mean issue-to-cash days."""
    paid = ar[ar.status == "paid"]
    if paid.empty:
        return {}, 0.0, 30.0
    late = (pd.to_datetime(paid.paid_date) - pd.to_datetime(paid.due_date)).dt.days.clip(lower=0)
    cash = (pd.to_datetime(paid.paid_date) - pd.to_datetime(paid.issue_date)).dt.days
    sme_mean = float(late.mean())
    # Weight of the SME average, in invoices. 0.5 keeps a new buyer near the average and lets two or three paid invoices
    # speak for a known one; 3.0 pulled known buyers back too far (delay error 3.8 days instead of 3.2 on held-out invoices).
    # SynthSME buyers are regular: set it again on real pilot data.
    k = 0.5
    per = {}
    for b, g in late.groupby(paid.buyer_id):
        per[b] = (g.sum() + k * sme_mean) / (len(g) + k)
    return per, sme_mean, float(cash.mean())


def account_forecast(T: Tables, sid: str, host: str = "Bank A") -> Forecast:
    """What Bank A can say when the customer has shared nothing: its own account only.

    Same calendar weeks of last year (three-week mean) plus the payments of Bank A's own loans. It cannot see
    receivables, supplier bills or loans elsewhere, so a stock order placed on credit is invisible here until the
    customer shows the paper (wcf/evidence)."""
    hist = T.W[sid]
    infl, outf = hist.inflow_vnd.to_numpy(float), hist.outflow_vnd.to_numpy(float)
    start = date.fromisoformat(hist.week_start.iloc[0])
    try:
        loans = T.loans.get_group(sid)
        pay = float(loans[loans.lender == host].monthly_payment_vnd.sum())
    except KeyError:
        pay = 0.0
    fin, fout = np.zeros(H), np.zeros(H)
    for k in range(H):
        i = (T.as_of + timedelta(weeks=k) - timedelta(days=364) - start).days // 7
        i = min(len(infl) - 1, max(0, i))
        lo, hi = max(0, i - 1), min(len(infl), i + 2)
        fin[k], fout[k] = infl[lo:hi].mean(), outf[lo:hi].mean()
    for k in _month_starts(T.as_of):
        fout[k - 1] += pay
    f = Forecast(float(T.acc.loc[sid].balance_vnd), fin, fout)
    sd = [float(np.std((x - pd.Series(x).rolling(5, center=True, min_periods=1).mean().to_numpy()) / max(float(np.mean(x)), 1))) for x in (infl, outf)]
    band = BAND_Z * np.sqrt(np.cumsum((sd[0] * fin) ** 2 + (sd[1] * fout) ** 2))
    f.p10, f.p90 = f.balance - band, f.balance + band
    return f


def forecast(T: Tables, sid: str, method: str = "learned") -> Forecast:
    as_of = T.as_of
    fin, fout = np.zeros(H + 1), np.zeros(H + 1)
    ar, ap = T.AR.get(sid, pd.DataFrame()), T.AP.get(sid, pd.DataFrame())
    costs, hist = T.C.get(sid, pd.DataFrame()), T.W[sid]
    opening = float(T.acc.loc[sid].balance_vnd)
    pay = T.loan_payment(sid)
    per_buyer, sme_late, cash_days = buyer_delays(ar)
    dpo = float((pd.to_datetime(ap.due_date) - pd.to_datetime(ap.issue_date)).dt.days.mean()) if len(ap) else 30.0

    # known receivables
    for x in ar[ar.status != "paid"].itertuples():
        due = date.fromisoformat(x.due_date)
        if method == "learned":
            when = due + timedelta(days=round(per_buyer.get(x.buyer_id, sme_late)))
            if when <= as_of:  # overdue past its usual delay: expect it within two weeks
                when = as_of + timedelta(days=10)
        else:
            when = due
        k = max(1, _wk(when, as_of))
        if k <= H:
            fin[k] += x.amount_vnd
    # known bills
    for x in ap.itertuples():
        k = max(1, _wk(x.due_date, as_of))
        if k <= H:
            fout[k] += x.amount_vnd
    # monthly costs and loan payments, one-off costs
    monthly = float(costs[costs.frequency == "monthly"].amount_vnd.sum()) if len(costs) else 0.0
    for k in _month_starts(as_of):
        fout[k] += monthly + pay
    for x in costs[costs.frequency == "once"].itertuples() if len(costs) else []:
        k = _wk(x.day_of_month, as_of)
        if 1 <= k <= H:
            fout[k] += x.amount_vnd

    # new business
    infl_hist, outf_hist = hist.inflow_vnd.to_numpy(float), hist.outflow_vnd.to_numpy(float)
    purchases_hist = np.maximum(outf_hist - monthly * 12 / 52, 0)
    lag_in = int(round(cash_days / 7)) + (0 if method == "learned" else 1)
    lag_out = int(round(dpo / 7)) + (0 if method == "learned" else 1)
    if method == "rule":
        base_in, base_out = infl_hist[-12:].mean(), purchases_hist[-12:].mean()
        for k in range(1, H + 1):
            if k >= lag_in:
                fin[k] += base_in
            if k >= lag_out:
                fout[k] += base_out
        return Forecast(opening, fin[1:], fout[1:])

    hist_start = date.fromisoformat(hist.week_start.iloc[0])
    level_in = np.median(infl_hist)
    level_out = np.median(purchases_hist)

    def season(series, level, d):
        """Last year's flow in the week that holds the same calendar date, relative to the usual level."""
        i = (d - timedelta(days=364) - hist_start).days // 7
        if 0 <= i < len(series) and level > 0:
            lo, hi = max(0, i - 1), min(len(series), i + 2)
            return float(np.mean(series[lo:hi]) / level)
        return 1.0

    pl = T.PL.get(sid)
    margin = float(1 - pl.cogs_vnd.sum() / pl.revenue_vnd.sum()) if pl is not None and pl.revenue_vnd.sum() > 0 else 0.2
    stock = float(ap[ap.purpose == "pre-Tet stock"].amount_vnd.sum()) if len(ap) and "purpose" in ap else 0.0
    tet = date(2027, 2, 6)
    resid = []
    for k in range(1, H + 1):
        ws = as_of + timedelta(weeks=k - 1)
        s_in = season(infl_hist, level_in, ws)
        sales = level_in * s_in
        if stock and 0 < (tet - ws).days / 7 <= 4:
            sales += stock / max(1 - margin, 0.05) * 0.95 / 4
        if k + lag_in <= H:
            fin[k + lag_in] += sales
        buy = level_out * season(purchases_hist, level_out, ws + timedelta(days=21))
        if k + lag_out <= H:
            fout[k + lag_out] += buy
    # spread: last year's weekly flows around their rolling level
    for series in (infl_hist, purchases_hist):
        roll = pd.Series(series).rolling(5, center=True, min_periods=1).mean().to_numpy()
        resid.append((series - roll) / np.maximum(roll, 1))
    sd_in, sd_out = float(np.std(resid[0])), float(np.std(resid[1]))
    f = Forecast(opening, fin[1:], fout[1:])
    # balance band: independent weekly errors on the new-business part accumulate over time
    var = np.cumsum((sd_in * fin[1:]) ** 2 + (sd_out * fout[1:]) ** 2)
    band = BAND_Z * np.sqrt(var)
    f.p10, f.p90 = f.balance - band, f.balance + band
    return f
