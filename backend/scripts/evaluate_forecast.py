"""How good is the 26-week forecast? Compared with the TRUE future balance that the SynthSME generator kept aside.

    python scripts/evaluate_forecast.py      -> prints the table, writes reports/forecast_summary.json

Two methods (wcf/cashflow_model.py):
  rule     what a simple rule gives: open invoices on their due dates, bills on theirs, costs by calendar
  learned  our model: each buyer's own payment delay, last year's seasonality, the purchasing cycle, a P10-P90 band
Measures:
  WAPE                 weekly net cash flow error / total actual movement (lower is better)
  first negative ±1    the week the balance first turns negative, right within one week
  need precision/recall does the forecast flag a funding need when there truly is one
  P10-P90 coverage     share of actual weekly balances inside the band (target about 80%)
The band width was set on the even-numbered companies; the odd-numbered ones are the hold-out.
"""
import json
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from wcf.cashflow_model import Tables, forecast  # noqa: E402

AS_OF = date(2026, 12, 21)


def score(T, L, R, ids, method):
    err = absr = 0.0
    tp = fp = fn = 0
    ok = pairs = 0
    cover = n_cov = 0
    for sid in ids:
        f = forecast(T, sid, method)
        b, r, lab = f.balance, R[sid], L.loc[sid]
        net_f, net_r = np.diff(np.r_[f.opening, b]), np.diff(np.r_[f.opening, r])
        err += np.abs(net_f - net_r).sum()
        absr += np.abs(net_r).sum()
        pn, tn = (lab.safety_buffer_vnd - b.min()) > 0, lab.true_need_vnd > 0
        tp += pn and tn
        fp += pn and not tn
        fn += tn and not pn
        pf = next((i + 1 for i, v in enumerate(b) if v < 0), None)
        if not pd.isna(lab.true_first_negative_week) and pf is not None:
            pairs += 1
            ok += abs(pf - lab.true_first_negative_week) <= 1
        if f.p10 is not None:
            cover += int(((r >= f.p10) & (r <= f.p90)).sum())
            n_cov += len(r)
    return {"companies": len(ids), "wape": round(float(err / absr), 3), "first_negative_within_1_week": round(float(ok / pairs), 3), "pairs": pairs,
            "need_precision": round(float(tp / max(tp + fp, 1)), 3), "need_recall": round(float(tp / max(tp + fn, 1)), 3),
            "p10_p90_coverage": round(cover / n_cov, 3) if n_cov else None}


def main(src=ROOT / "data" / "synthsme"):
    T = Tables(str(src), AS_OF)
    L = pd.read_csv(src / "ground_truth" / "labels.csv").set_index("sme_id")
    R = {k: g.sort_values("week").realized_balance_vnd.to_numpy()
         for k, g in pd.read_csv(src / "ground_truth" / "realized_balance_weekly.csv").groupby("sme_id")}
    ids = list(T.ids)
    out = {m: score(T, L, R, ids, m) for m in ("rule", "learned")}
    out["learned_train_even"] = score(T, L, R, [s for s in ids if int(s[-4:]) % 2 == 0], "learned")
    out["learned_holdout_odd"] = score(T, L, R, [s for s in ids if int(s[-4:]) % 2 == 1], "learned")
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / "forecast_summary.json").write_text(json.dumps(out, indent=1))
    for k, v in out.items():
        print(f"{k:22s}", v)


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "synthsme")
