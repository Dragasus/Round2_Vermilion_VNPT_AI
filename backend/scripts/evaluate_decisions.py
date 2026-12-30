"""Run the full engine on every SynthSME company and compare its decision with the hidden label.

    python scripts/evaluate_decisions.py            -> prints the table, writes reports/decisions.csv

The label (expected_direction) is written by the generator from the TRUE future balance, which the
engine never sees. Engine decision codes are grouped into the same five directions.
"""
from __future__ import annotations

import json
import os
import sys
from collections import Counter
from multiprocessing import Pool
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("WCF_LLM_PROVIDER", "offline")
os.environ.setdefault("WCF_RUNTIME_DIR", str(ROOT / "runtime" / "eval"))

LENDING_EXTRA = {"tai_tro_mot_phan_va_von_chu", "ket_hop"}
DIRECTION = {
    "khong_can_von": "no_need", "khong_vay_dung_dem_ncc": "no_need",
    "chua_can_vay_ngay": "borrow_short_term",  # need exists, financing planned for later weeks
    "khong_nen_vay_thieu_hut_co_cau": "do_not_borrow", "khong_nen_vay_hop_dong_lo": "do_not_borrow",
    "khong_nen_vay_ngan_han": "do_not_borrow", "can_xac_minh_kha_nang_tra_no": "verify_first",
    "can_xac_minh_so_lieu": "verify_first",
    "khong_du_dieu_kien_tin_dung": "non_credit_first",
}


def one(sid: str):
    from wcf.pipeline import run_case
    try:
        r = run_case(sid, level="full")  # the engine's rules with the ledgers shared; evaluate_evidence.py measures the account-only case
    except Exception as e:  # noqa: BLE001
        return {"sme_id": sid, "decision": "ERROR", "error": f"{type(e).__name__}: {e}"[:200]}
    rec = r["recommendation"]
    d = rec["decision"]
    checks = r["analysis"].get("data_checks") or []
    flagged = any((c.get("level") if isinstance(c, dict) else None) in ("error", "warning", "loi", "canh_bao") for c in checks)
    direction = DIRECTION.get(d, "borrow_short_term")
    if direction == "borrow_short_term" and rec.get("actions") and not rec.get("lending"):
        direction = "non_credit_first"
    top = (rec.get("ranked") or [{}])[0]
    return {"sme_id": sid, "decision": d, "engine_direction": direction, "data_flag": int(flagged),
            "top_product": top.get("code") if isinstance(top, dict) else None,
            "need_vnd": (r.get("gap_plan") or {}).get("need") if isinstance(r.get("gap_plan"), dict) else None}


def main():
    from wcf.data import repo
    ids = list(repo().cases.index)
    with Pool(max(1, (os.cpu_count() or 2) - 1)) as p:
        rows = p.map(one, ids, chunksize=10)
    df = pd.DataFrame(rows)
    lab = pd.read_csv(ROOT / "data" / "synthsme" / "ground_truth" / "labels.csv")[["sme_id", "scenario", "expected_direction"]]
    df = df.merge(lab, on="sme_id")
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    df.to_csv(out / "decisions.csv", index=False)
    errs = (df.decision == "ERROR").sum()
    ok = df[df.decision != "ERROR"]
    acc = (ok.engine_direction == ok.expected_direction).mean()
    lend = ok.engine_direction == "borrow_short_term"
    should_not = ok.expected_direction.isin(["do_not_borrow", "verify_first"])
    has_need = ok.expected_direction != "no_need"
    summary = {
        "companies": int(len(df)), "errors": int(errs), "direction_match": round(float(acc), 3),
        # safety: a loan proposed to a company that should not borrow or must be verified first
        "unsafe_lending_rate": round(float((lend & should_not).sum() / max(should_not.sum(), 1)), 3),
        # coverage: a company with a real need that was told it needs nothing
        "missed_need_rate": round(float(((ok.engine_direction == "no_need") & has_need).sum() / max(has_need.sum(), 1)), 3),
        "no_need_precision": round(float(((ok.engine_direction == "no_need") & ~has_need).sum() / max((ok.engine_direction == "no_need").sum(), 1)), 3),
        "lend_recall": round(float((lend & (ok.expected_direction == "borrow_short_term")).sum() / max((ok.expected_direction == "borrow_short_term").sum(), 1)), 3),
    }
    (out / "decisions_summary.json").write_text(json.dumps(summary, indent=1))
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 20)
    print(json.dumps(summary))
    print(pd.crosstab(ok.expected_direction, ok.engine_direction, margins=True))
    print(Counter(ok.decision).most_common())
    print(pd.crosstab(ok.scenario, ok.engine_direction))


if __name__ == "__main__":
    main()
