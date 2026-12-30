"""The evidence step: what AI read waits as a proposal, the RM confirms or rejects it, the engine recomputes.

Proposals live beside the case state ("proposals") and never reach the engine. Confirming one writes a fact into the case
scenario, which withdraws an earlier approval like any other change of figures (wcf/evidence, docs/ARCHITECTURE.md).
"""
from __future__ import annotations

import re
import uuid
from datetime import date

from flask import abort, request

from wcf import audit, evidence as EV, fmt, runs
from wcf import prefs as PR
from wcf.agent.agent import read_note
from wcf.data import repo
from wcf.evidence import note as NOTE
from wcf.evidence.apply import items, shift
from wcf.evidence.ask import stock_season
from wcf.params import P, eval_date

from . import view

MAX_PROPOSALS = 20


def current_view(sme_id):
    """The customer's tables with the papers confirmed so far: what a new document is checked against."""
    return EV.view(repo(), sme_id, audit.get_scenario(sme_id).get("facts"))[0]


def _proposals(sme_id):
    return list(audit.get_state(sme_id).get("proposals") or [])


def _keep(sme_id, rows):
    audit.set_extra(sme_id, "proposals", rows[-MAX_PROPOSALS:])


def _add(sme_id, new):
    ids = {p["id"] for p in new}
    stamp = {"by": audit.who(), "ts": audit._now()}
    _keep(sme_id, [p for p in _proposals(sme_id) if p["id"] not in ids] + [{**p, **stamp} for p in new])


def propose_invoice(sme_id, rec, match, source, mode, due=None):
    """An invoice that is not in the ledgers yet -> one bill to pay or one invoice to collect. A VAT invoice does not carry
    the due date: it is what the owner typed when sending the paper, or empty, and the RM checks it against the paper."""
    if match["status"] != "not_in_ledger":
        return
    kind = "payable" if match["side"].startswith("bought") else "receivable"
    v = current_view(sme_id)
    case, level = v.case(sme_id), EV.data_level(repo().case(sme_id))
    total, extra, why = float(rec["total_vnd"]), True, None
    if level == "account":  # the account pattern already holds the usual purchases and sales: only a larger one is new
        fc = repo().rows("account_cashflow_forecast", sme_id)
        usual = float(fc["chi_ky_vong_vnd" if kind == "payable" else "thu_ky_vong_vnd"].median())
        extra = total > usual
        why = f"{'Above' if extra else 'Below'} a usual week of {'payments' if kind == 'payable' else 'receipts'} on the account ({fmt.vnd(usual)})"
    number = str(rec.get("invoice_number") or "")
    _add(sme_id, [{"id": "DOC-" + (re.sub(r"[^A-Za-z0-9]", "", number)[:24] or uuid.uuid4().hex[:8]), "kind": kind, "amount": total, "date": due,
                   "issued": rec.get("issue_date"), "number": number, "party": f"{'Supplier' if kind == 'payable' else 'Buyer'} (invoice {number or 'without number'})",
                   "extra": extra, "why": why, "stock": kind == "payable" and extra and level == "account" and stock_season(case), "season": kind == "payable" and stock_season(case),
                   "review": rec.get("needs_review") or [], "source": source, "mode": mode}])


def propose_statement(sme_id, got, source, mode):
    _add(sme_id, [{"id": "OTHER-BANK", "kind": "other_receipts", "amount": got["receipts"], "left_out": got["left_out"], "lines": got["lines"], "unread": got["unread"],
                   "first": got["first"], "last": got["last"], "source": source, "mode": mode}])


def propose_note(sme_id, text, source, mode=None):
    """Payment dates and loan wishes in a note -> one proposal each. Returns what was found."""
    got, v = read_note(text, sme_id), current_view(sme_id)
    new = []
    for i, r in enumerate(got["dates"]):
        its = items(v, sme_id, r["side"])
        it = NOTE.pick(r, its)
        day = r.get("date") or (shift(max(it["date"], eval_date().isoformat()), r["days"]) if it else None)
        new.append({"id": f"NOTE-{uuid.uuid4().hex[:8]}", "kind": "move", "side": r["side"], "item": it["id"] if it else None, "date": day, "days": r.get("days"),
                    "quote": r["quote"], "source": source, "mode": mode})
    if got["constraints"]:
        new.append({"id": "WISHES", "kind": "prefs", "prefs": got["constraints"], "text": PR.describe(got["constraints"]), "source": source, "mode": mode})
    if new:
        _add(sme_id, new)
    return new


def describe(f, names=None):
    """One confirmed fact in a sentence."""
    if f["kind"] == "no_orders":
        return "The customer says there is no stock bought on credit for Tet"
    if f["kind"] == "other_receipts":
        return f"{fmt.vnd(f['amount'])} of buyer receipts at another bank, 12 months"
    if f["kind"] == "move":
        return f"{'Bill' if f['side'] == 'supplier' else 'Invoice'} {f['item']} is paid on {fmt.d(f['date'])}"
    what = f"{'Pay' if f['kind'] == 'payable' else 'Collect'} {fmt.vnd(f['amount'])} on {fmt.d(f['date'])}: {fmt.lc(f['party'])}"
    if not f["extra"]:
        return what + ". Part of the usual flow, so the forecast does not change"
    return what + (". Tet stock, its sales are expected before Tet" if f["stock"] else "")


def panel(sme_id, res, result_for):
    """Everything the evidence step shows on the case page."""
    st, ev = audit.get_state(sme_id), res["evidence"]
    v = current_view(sme_id)
    out = {**ev, "facts": [{**f, "text": describe(f)} for f in ev["facts"]], "proposals": st.get("proposals") or [],
           "items": {s: items(v, sme_id, s) for s in ("supplier", "buyer")}, "chart": None, "rows": None,
           "min": eval_date().isoformat()}
    if ev["facts"]:
        keep = {k: x for k, x in res["scenario"].items() if k == "as_of"}
        a, b = result_for(sme_id, keep), result_for(sme_id, {**keep, "facts": ev["facts"]})
        ch = view.sens_chart(a, b)
        if ch["plan"]:
            out["chart"] = {**ch, "names": {"now": "With the confirmed papers", "plan": "Before the papers"}}
        out["rows"] = [r for r in view.sens_rows(a, b) if r["label"] in ("Shortfall starts", "Actual shortfall", "Need (incl. buffer)", "Recommendation", "Plan, cost")]
    return out


def _amount(text, default):
    s = re.sub(r"[^\d]", "", str(text or ""))
    return float(s) if s else default


def register(app, *, needs_consent, save_scenario, back):
    @app.post("/case/<sme_id>/note", endpoint="evidence_note")
    @needs_consent
    def note(sme_id):
        text = request.form.get("text", "").strip()[:1000]
        if not text or not propose_note(sme_id, text, "RM note"):
            return back(sme_id, "papers", notice="note")
        return back(sme_id, "papers")

    @app.post("/case/<sme_id>/evidence", endpoint="evidence_decide")
    @needs_consent
    def decide(sme_id):
        f, act = request.form, request.form.get("action")
        runs.ensure()
        sc = dict(audit.get_scenario(sme_id))
        facts = EV.clean(sc.get("facts"))
        if act == "no_orders":
            sc["facts"] = facts + [{"id": "NO-ORDERS", "kind": "no_orders", "source": "the customer, asked by the RM"}]
            save_scenario(sme_id, sc, "Customer confirmed there are no stock orders")
            runs.run("paper", sme_id)
            return back(sme_id, "papers")
        if act == "remove":
            gone = f.get("id")
            sc["facts"] = [x for x in facts if x["id"] != gone and x.get("item") != gone]
            if len(sc["facts"]) == len(facts):
                abort(404, description="This paper is not on the case")
            save_scenario(sme_id, sc, "Confirmed paper removed")
            runs.run("paper", sme_id)
            return back(sme_id, "papers")
        rows = _proposals(sme_id)
        p = next((x for x in rows if x["id"] == f.get("id")), None)
        if p is None:
            abort(404, description="This proposal is no longer on the case")
        rest = [x for x in rows if x is not p]
        if act == "reject":
            _keep(sme_id, rest)
            audit.log("evidence_rejected", sme_id, {"kind": p["kind"], "id": p["id"]})
            return back(sme_id, "papers")
        if act != "confirm":
            abort(422, description="Choose Confirm or Reject")
        if p["kind"] == "prefs":
            sc["prefs"] = {**(sc.get("prefs") or {}), **PR.clean(p["prefs"])}
        else:
            amount = _amount(f.get("amount"), p.get("amount"))
            raw = {**p, "amount": amount, "date": f.get("date") or p.get("date"), "item": f.get("item") or p.get("item"),
                   "extra": f.get("extra") == "on", "stock": f.get("extra") == "on" and f.get("stock") == "on"}
            fact = EV.clean([raw])
            if not fact:
                return back(sme_id, "papers", doc_error="Choose the payment date and check the amount before confirming")
            d = fact[0].get("date")
            if d and not eval_date() <= date.fromisoformat(d) <= shift_end():
                return back(sme_id, "papers", doc_error="The payment date must be inside the 26-week forecast")
            if p["kind"] == "move" and fact[0]["item"] not in {i["id"] for i in items(current_view(sme_id), sme_id, p["side"])}:
                return back(sme_id, "papers", doc_error="Choose the bill or invoice this date is about")
            same = lambda x: x["id"] == fact[0]["id"] or (x["kind"] == "move" and x["item"] == fact[0].get("item"))  # noqa: E731
            sc["facts"] = [x for x in facts if not same(x)] + fact
        # the figures first: if this fails, the proposal is still there to confirm again
        save_scenario(sme_id, sc, "Evidence confirmed by the RM")
        _keep(sme_id, rest)
        if p["kind"] != "prefs":
            runs.run("paper", sme_id)
        audit.log("evidence_confirmed", sme_id, {"kind": p["kind"], "id": p["id"], "read": p.get("amount"),
                                                 "confirmed": None if p["kind"] in ("prefs", "move") else amount, "mode": p.get("mode")})
        return back(sme_id, "papers")

    def shift_end():
        from wcf.forecast import week_dates
        return week_dates(P("horizon_weeks"))[1]
