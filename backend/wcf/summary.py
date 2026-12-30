"""UC3, one question from the RM or the manager, one short answer: is customer A eligible, who is eligible this week, how is this month.

Everything is read from what UC2 calculated and from the log. No figure is made here and no language model is used; the
assistant (wcf/agent/portfolio.py) only puts these answers into words. "Eligible" means the file can be submitted for
assessment under the engine's conditions. It is never a credit decision.
CIC and product need the customer's consent, so a customer without it only gets a pre-screening from the radar."""
from datetime import date, datetime, timedelta

from . import audit, fmt, insight, radar
from .intake import OWNER
from .params import eval_date
from .privacy import alias

STATUS = {"eligible": "Eligible to submit", "not_eligible": "Not eligible now", "no_need": "No funding need", "need_papers": "Not enough information yet",
          "no_consent": "Cannot say yet: no consent"}
PRESCREEN = ("goi_ngay", "hen_lich")
WEEK = 7


def verdict(sme_id, result_for, row=None):
    """{"status", "label", "why", "next", ...} for one customer."""
    row = row or next((r for r in radar.scan()["rows"] if r["sme_id"] == sme_id), None)
    out = {"sme_id": sme_id, "alias": alias(sme_id), "industry": row and row["nganh"]}
    if not audit.has_consent(sme_id):
        k = audit.get_state(sme_id).get("intake") or {}
        nxt = ("The customer has sent the file: check the identity and record the consent" if k.get("submitted") else
               "The customer has the submission link and has not finished yet" if k else "Send the customer the submission link")
        return {**out, "status": "no_consent", "label": STATUS["no_consent"], "why": row["reason"] if row else "Not in the Bank A portfolio", "next": nxt}
    r = result_for(sme_id)
    rec, need = r["recommendation"], r["forecast"]["need"]
    why = (rec["reasons"] or [rec["label"]])[0]
    if rec["decision"] in ("can_hoi_giay_to", "can_xac_minh_so_lieu"):
        ask = "; ".join(w["title"] for w in r["evidence"]["wanted"])
        return {**out, "status": "need_papers", "label": STATUS["need_papers"], "why": why, "next": f"Ask for: {ask}" if ask else rec["label"]}
    if rec["lending"]:
        plan, open_points = rec["plan"], insight.quality(r)["bad"]
        by = date.fromisoformat(str(plan["submit_by"])[:10]) if plan.get("submit_by") else None
        return {**out, "status": "eligible", "label": STATUS["eligible"], "why": why, "product": plan["name"], "amount": r["facts"]["rec_amount"]["value"], "need": need,
                "submit_by": by, "start_by": date.fromisoformat(str(plan["start_by"])[:10]) if plan.get("start_by") else by, "open_points": open_points,
                "next": (f"Clear {fmt.count(open_points, 'data contradiction')} first, then submit" if open_points else "Submit")
                        + ("" if not by else f" by {fmt.d(by)}" if by >= eval_date() else f" now: the on-time date {fmt.d(by)} has passed")}
    if not need or rec["decision"] == "khong_vay_dung_dem_ncc":
        return {**out, "status": "no_need", "label": STATUS["no_need"], "why": why, "next": rec["label"]}
    return {**out, "status": "not_eligible", "label": STATUS["not_eligible"], "why": why, "next": rec["label"]}


def eligible(result_for, limit=10):
    """Who can be submitted: first those whose paperwork must start within a week to be on time, then the others; then who
    looks promising but has not consented. The week counts from the data date, like every other deadline in the app."""
    rows = {r["sme_id"]: r for r in radar.scan()["rows"]}
    seen = [verdict(s, result_for, rows.get(s)) for s in audit.all_states() if audit.has_consent(s)]
    ok = sorted((v for v in seen if v["status"] == "eligible"), key=lambda v: (v["submit_by"] or eval_date() + timedelta(days=999)))
    end = eval_date() + timedelta(days=WEEK)
    pre = [r for r in rows.values() if r["group"] in PRESCREEN and not audit.has_consent(r["sme_id"])]
    return {"until": end, "week": [v for v in ok if v["start_by"] and v["start_by"] <= end], "later": [v for v in ok if not v["start_by"] or v["start_by"] > end],
            "blocked": [v for v in seen if v["status"] in ("not_eligible", "need_papers")], "prescreen": pre[:limit], "prescreen_n": len(pre),
            "prescreen_need": sum(r["need"] for r in pre)}


def _hours(a, b):
    return (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() / 3600


def kpi(rm=None, month=None):
    """This month's work, counted from the log. rm = only the cases this RM has touched. No target is shown: the bank sets it."""
    month = month or audit._now()[:7]
    ev = [e for e in audit.iter_log(month) if str(e.get("case", "")).startswith("DN-SYN-SME-")]
    if rm:
        mine = {e["case"] for e in ev if e.get("by") == rm}
        ev = [e for e in ev if e["case"] in mine]
    n = lambda name, test=lambda d: True: len({e["case"] for e in ev if e["event"] == name and test(e["details"])})  # noqa: E731
    first, waits = {}, []
    for e in ev:
        if e["event"] == "intake_submitted":
            first.setdefault(e["case"], e["ts"])
        elif e["event"] == "rm_review" and e["case"] in first:
            waits.append(_hours(first.pop(e["case"]), e["ts"]))
    st = audit.all_states()
    ids = {e["case"][3:] for e in ev if e["event"] == "rm_review" and e["details"].get("status") == "approved"}
    now_ok = [st[s]["review"] for s in ids if (st.get(s, {}).get("review") or {}).get("status") == "approved"]
    waits.sort()
    return {"month": month, "scope": rm,
            "rows": [{"label": "Submission links sent", "n": n("intake_created")}, {"label": "Files sent by customers", "n": n("intake_submitted")},
                     {"label": "Identity checks passed", "n": n("ekyc_checked", lambda d: d.get("passed"))},
                     {"label": "Customers with consent recorded", "n": n("consent_recorded")},
                     {"label": "Customers with a paper confirmed", "n": n("evidence_confirmed")},
                     {"label": "Advice released to customers", "n": n("rm_review", lambda d: d.get("status") == "approved")},
                     {"label": "Cases flagged", "n": n("rm_review", lambda d: d.get("status") == "flagged")},
                     {"label": "Customers who replied", "n": n("owner_replied")},
                     {"label": "of which want to go ahead", "n": n("owner_replied", lambda d: d.get("answer") == "proceed")}],
            "need_approved": sum((v.get("feedback") or {}).get("final", {}).get("need") or 0 for v in now_ok if ((v.get("feedback") or {}).get("final") or {}).get("product")),
            "median_hours": round(waits[len(waits) // 2], 1) if waits else None, "timed": len(waits)}


def in_progress():
    """Customers someone is already working on and who have no decision yet, the most recent first."""
    out = []
    for sid, s in audit.all_states().items():
        k, c = s.get("intake") or {}, s.get("consent")
        if (s.get("review") or {}).get("status") or not (k or c):
            continue
        wait = len(s.get("proposals") or [])
        if k.get("submitted") and not c:
            step = "File received: check the identity and record the consent"
        elif c:
            step = f"Confirm {fmt.count(wait, 'paper')}" if wait else "Read the advice, then approve or flag"
        else:
            step = "Customer has started" if k.get("consent") else "Waiting for the customer to open the link"
        ts = max(x for x in (k.get("ts"), k.get("submitted"), (c or {}).get("ts")) if x)
        by = k.get("by") or c["by"]
        out.append({"sme_id": sid, "alias": alias(sid), "step": step, "ts": ts, "by": by, "you": bool(c or k.get("submitted"))})
    return sorted(out, key=lambda x: (x["you"], x["ts"]), reverse=True)


def inbox():
    """What customers have sent and nobody has dealt with yet: files (UC1) and replies (UC4)."""
    files, replies, open_links = [], [], []
    for sid, s in audit.all_states().items():
        k, rv, rp = s.get("intake") or {}, s.get("review") or {}, s.get("reply")
        if k.get("submitted") and not (rv.get("ts") or "") >= k["submitted"]:
            files.append({"sme_id": sid, "alias": alias(sid), "ts": k["submitted"], "papers": len(k.get("papers") or []), "waiting": len(s.get("proposals") or []),
                          "identity": bool((s.get("ekyc") or {}).get("passed")), "representative": (s.get("ekyc") or {}).get("representative"),
                          "consent": bool(s.get("consent")), "by": k["by"]})
        elif k and not k.get("submitted"):
            open_links.append({"sme_id": sid, "alias": alias(sid), "ts": k["ts"], "expires": k["expires"], "by": k["by"], "consent": bool(k.get("consent"))})
        if rp and not rp.get("seen"):
            replies.append({"sme_id": sid, "alias": alias(sid), "ts": rp["ts"], "answer": rp["answer"]})
    old = lambda x: x["ts"]  # noqa: E731
    return {"files": sorted(files, key=old), "replies": sorted(replies, key=old), "links": sorted(open_links, key=old), "waiting": len(files) + len(replies)}


__all__ = ["OWNER", "eligible", "in_progress", "inbox", "kpi", "verdict"]
