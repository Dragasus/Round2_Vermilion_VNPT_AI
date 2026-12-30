"""What does reading two supplier orders add? The same customers seen three ways, against the TRUE future balance.

    python scripts/evaluate_evidence.py      -> prints the table, writes reports/evidence_summary.json

  account   only the Bank A account (what a bank sees on its own)
  orders    the account plus the customer's two largest pre-Tet stock purchases, as if read and confirmed by the RM
  full      receivables and bills shared (the upper bound)
Every company is run at every level, whatever level the demo data gives it. The orders come from the generator's own bill
table, so this measures the value of the information, not the reading accuracy of SmartReader.
"""
from __future__ import annotations

import json
import os
import sys
from multiprocessing import Pool
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("WCF_LLM_PROVIDER", "offline")
os.environ.setdefault("WCF_RUNTIME_DIR", str(ROOT / "runtime" / "eval"))


def one(job):
    from wcf.pipeline import run_case
    sid, bills = job
    facts = [{"id": f"DOC-{i}", "kind": "payable", "amount": b["amount_vnd"], "date": b["due_date"], "issued": b["issue_date"],
              "party": f"Supplier (invoice {i})", "stock": True} for i, b in enumerate(bills, 1)]
    out = {"sme_id": sid, "orders": len(bills)}
    for name, scenario, level in (("account", None, "account"), ("orders", {"facts": facts} if facts else None, "account"), ("full", None, "full")):
        f = run_case(sid, scenario, extras=False, level=level)["forecast"]
        out[f"{name}_week"], out[f"{name}_deficit"] = f["first_negative_week"], f["factual_deficit"]
    return out


def score(df, name):
    short, flagged = df.true_first_negative_week.notna(), df[f"{name}_week"].notna()
    both = df[short & flagged]
    return {"companies": len(df), "short_of_cash": int(short.sum()),
            "found": round(float((short & flagged).sum() / max(short.sum(), 1)), 3),
            "false_alarms": round(float((~short & flagged).sum() / max((~short).sum(), 1)), 3), "not_short": int((~short).sum()),
            "week_within_1": round(float(((both[f"{name}_week"] - both.true_first_negative_week).abs() <= 1).mean()), 3) if len(both) else None,
            "median_share_of_true_shortfall": round(float((both[f"{name}_deficit"] / -both.true_min_balance_vnd).median()), 3) if len(both) else None}


def main():
    data = ROOT / "data" / "synthsme"
    lab = pd.read_csv(data / "ground_truth" / "labels.csv")
    ap = pd.read_csv(data / "payables.csv")
    ap = ap[ap.purpose == "pre-Tet stock"].sort_values("amount_vnd", ascending=False).groupby("sme_id").head(2)
    bills = {k: g[["amount_vnd", "due_date", "issue_date"]].to_dict("records") for k, g in ap.groupby("sme_id")}
    with Pool(max(1, (os.cpu_count() or 2) - 1)) as p:
        rows = p.map(one, [(s, bills.get(s, [])) for s in lab.sme_id], chunksize=10)
    df = pd.DataFrame(rows).merge(lab[["sme_id", "true_first_negative_week", "true_min_balance_vnd"]], on="sme_id")
    groups = {"all": df, "with_tet_orders": df[df.orders > 0], "without_tet_orders": df[df.orders == 0]}
    res = {g: {n: score(d, n) for n in ("account", "orders", "full")} for g, d in groups.items()}
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / "evidence_summary.json").write_text(json.dumps(res, indent=1))
    for g, r in res.items():
        print(g)
        print(pd.DataFrame(r).T.to_string())


if __name__ == "__main__":
    main()
