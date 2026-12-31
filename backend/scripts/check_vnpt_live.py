"""Calls the real VNPT services on the team's own sample papers and writes what they got right and how long they took.

    python backend/scripts/check_vnpt_live.py                 SmartReader (sample invoices, statement, registration) + SmartBot
    python backend/scripts/check_vnpt_live.py --voice a.wav   also SmartVoice; put the exact words next to it in a.txt
    python backend/scripts/check_vnpt_live.py --invoices 4    fewer invoices (each one is a paid page)

Writes backend/reports/vnpt_live.json: the numbers for criteria 1.2 and 3.3. Only synthetic papers are sent; no key is printed.
eKYC is not run here: it needs a real person's ID card (scripts/smoke_vnpt.py ekyc, with the owner's agreement)."""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import wcf  # noqa: E402,F401 - loads backend/.env
from vnpt_ai import MissingCredentials, SmartBot, SmartReader, SmartVoice, VNPTError, invoice_to_record  # noqa: E402
from vnpt_ai.config import idg_base_url  # noqa: E402
from wcf.evidence import statement as STMT  # noqa: E402

DOCS = ROOT / "demo" / "documents"
FIELDS = {"number": "invoice_number", "date": "issue_date", "seller_tax_code": "seller_tax_code", "buyer_tax_code": "buyer_tax_code",
          "subtotal": "subtotal_vnd", "vat": "vat_vnd", "total": "total_vnd"}


def same(want, got):
    if isinstance(want, (int, float)):
        return got is not None and abs(float(got) - want) < 1
    return str(want).strip() == str(got or "").strip()


async def timed(call):
    t = time.perf_counter()
    try:
        return await call, None, time.perf_counter() - t
    except (VNPTError, MissingCredentials, ValueError) as e:
        return None, str(e)[:200], time.perf_counter() - t


async def invoices(truth, n):
    todo = [d for d in truth if d["type"] == "invoice" and (DOCS / d["file"]).exists()]
    todo.sort(key=lambda d: not d["file"].startswith("tet_order"))  # the demo papers first
    rows, secs = [], []
    async with SmartReader(budget=600) as sr:
        for d in todo[:n]:
            ex, err, s = await timed(sr.read_invoice(DOCS / d["file"]))
            secs.append(s)
            rec = invoice_to_record(ex.fields) if ex else {}
            wrong = [k for k, f in FIELDS.items() if not same(d[k], rec.get(f))]
            rows.append({"file": d["file"], "error": err, "wrong": wrong, "seconds": round(s, 1)})
            print("invoice", d["file"], "ERROR " + err if err else f"wrong: {wrong or 'none'}", f"{s:.1f}s", flush=True)
    total = len(rows) * len(FIELDS)
    return {"papers": len(rows), "fields": total, "fields_right": total - sum(len(r["wrong"]) for r in rows),
            "papers_all_right": sum(not r["wrong"] for r in rows), "median_s": round(statistics.median(secs), 1), "max_s": round(max(secs), 1), "rows": rows}


async def statement(truth):
    d = next(x for x in truth if x["type"] == "other_bank_statement")
    async with SmartReader(budget=120) as sr:
        ex, err, s = await timed(sr.scan_table(DOCS / d["file"]))
    out = {"file": d["file"], "error": err, "seconds": round(s, 1), "lines_on_paper": len(d["rows"])}
    if ex:
        try:
            want, got = STMT.read({"tables": [{"rows": [["Ngày", "Nội dung", "Ghi nợ (VND)", "Ghi có (VND)"]] + d["rows"]}]}), STMT.read(ex.fields)
            out.update(lines_read=got["lines"], receipts_expected=want["receipts"], receipts_read=got["receipts"])
        except ValueError as e:
            out.update(error=f"layout not understood: {e}", keys=sorted(ex.fields)[:12])  # adapt wcf/evidence/statement.py to these keys
    print("statement", {k: v for k, v in out.items() if k != "file"}, flush=True)
    return out


async def registration(truth):
    from api.vnpt_routes import _representative
    d = next(x for x in truth if x["type"] == "registration")
    async with SmartReader(budget=120) as sr:
        ex, err, s = await timed(sr.read_registration(ROOT / "demo" / "ekyc" / d["file"]))
    got = _representative(ex.fields) if ex else None
    out = {"error": err, "seconds": round(s, 1), "representative_right": bool(got) and STMT.plain(got) == STMT.plain(d["representative"])}
    if ex and not got:
        out["keys"] = sorted(ex.fields)[:20]
    print("registration", out, flush=True)
    return out


async def bot():
    from wcf.agent.agent import _generate
    from wcf.agent import narrator
    from wcf.agent.context import build_context
    from wcf.data import repo
    from wcf.pipeline import run_case
    rows = []
    for sme in ("SYN-SME-0040", "SYN-SME-0014"):
        ctx = build_context(run_case(sme))
        for task, q in (("rm_brief", None), ("customer_message", None), ("qa", "Khách cần bao nhiêu vốn và vì sao?")):
            t = time.perf_counter()
            r = await asyncio.to_thread(_generate, task, ctx, repo().case(sme), q,
                                        lambda task=task, q=q: narrator.qa(ctx, q) if task == "qa" else narrator.TEMPLATES[task](ctx), sme)
            rows.append({"case": sme, "task": task, "source": r["source"], "attempts": len(r["attempts"]), "error": r["error"],
                         "issues": [i for a in r["attempts"] for i in (a.get("guard") or {}).get("issues", [])][:6], "seconds": round(time.perf_counter() - t, 1)})
            print("smartbot", rows[-1], flush=True)
    return {"answers": len(rows), "passed_the_guard": sum(r["source"] == "model" for r in rows), "rows": rows}


async def voice(path):
    async with SmartVoice(budget=120) as sv:
        tr, err, s = await timed(sv.transcribe(path))
    out = {"error": err, "seconds": round(s, 1), "audio_seconds": tr and tr.audio_seconds}
    ref = Path(path).with_suffix(".txt")
    if tr and ref.exists():
        a, b = ref.read_text(encoding="utf-8").lower().replace(".", " ").replace(",", " ").split(), tr.text.lower().replace(".", " ").replace(",", " ").split()
        row = list(range(len(b) + 1))
        for i, x in enumerate(a, 1):  # word error rate
            prev, row[0] = row[0], i
            for j, y in enumerate(b, 1):
                prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (x != y))
        out["word_error_rate"] = round(row[-1] / max(1, len(a)), 3)
    print("voice", out, flush=True)
    return out


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice")
    ap.add_argument("--invoices", type=int, default=10)
    ap.add_argument("--out", default=str(ROOT / "reports" / "vnpt_live.json"))
    a = ap.parse_args()
    truth = json.loads((DOCS / "ground_truth.json").read_text(encoding="utf-8"))
    rep = {"when": datetime.now().isoformat(timespec="seconds"), "gateway": idg_base_url()}
    jobs = {"invoices": lambda: invoices(truth, a.invoices), "statement": lambda: statement(truth), "registration": lambda: registration(truth), "smartbot": bot}
    if a.voice:
        jobs["voice"] = lambda: voice(a.voice)
    for name, job in jobs.items():
        try:
            rep[name] = await job()
        except MissingCredentials as e:
            rep[name] = {"error": str(e)}
            print(name, "SKIPPED:", e, flush=True)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print("written", a.out)


if __name__ == "__main__":
    asyncio.run(main())
