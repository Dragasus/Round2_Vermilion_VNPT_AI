"""VERMILION backend: the engine behind a JSON API. Run: python -m api.app  (http://127.0.0.1:8001)

It never renders HTML. Two kinds of answers:
  /api/...         plain JSON (docs/API.md)
  every page path  a page model: {"template": "case.html", "context": {...}} with the X-Page-Model header,
                   which the frontend (frontend/web) renders. Forms are posted to the same paths.
Who acts: the RM code in the X-RM header, sent by the frontend after it checked the browser's signed cookie.
With BACKEND_SERVICE_TOKEN set (always on Render), every call must carry it in X-Service-Token, so only the
frontend can speak for an RM.

Four use cases, each with its own actor and screens (docs/USE_CASES.md): the owner sends a file (/ho-so), the background
calculation (wcf/runs.py), the RM's questions (/summary), the owner's answer (/khach). Inside a case the RM's journey is:
morning radar -> choose case -> record consent (CIC + data, optional eKYC of the owner) -> Analyze /
Forecast / Evaluate / Recommend -> AI drafts (guarded) -> RM review and approval -> customer view.
The app never disburses, signs or transacts, and never states that a loan is approved.
"""
import csv
import hmac
import io
import json
import os
import time
import uuid
from collections import OrderedDict
import sys
from datetime import date, timedelta
from functools import lru_cache, wraps
from pathlib import Path

from flask import Flask, Response, abort, g, jsonify, redirect, request, url_for
from urllib.parse import urlsplit


sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from wcf import audit, feedback, fmt, identity, pii, radar, runs, review as rm_review, summary  # noqa: E402
from wcf import prefs as PR  # noqa: E402
from wcf.agent.agent import read_constraints, run_portfolio, run_task  # noqa: E402
from wcf.agent.llm import settings as llm_settings  # noqa: E402
from wcf.agent.prompts import DISCLAIMER  # noqa: E402
from wcf.customer import customer_page, page_text  # noqa: E402
from wcf.data import DatasetMissing, repo  # noqa: E402
from wcf.forecast import STRESS_LIMITS, clean_stress, week_dates, week_of  # noqa: E402
from wcf.params import P, eval_date  # noqa: E402
from wcf.pipeline import parse_as_of, run_case  # noqa: E402
from wcf.privacy import alias  # noqa: E402

from . import view, wire  # noqa: E402

app = Flask(__name__)


SERVICE_TOKEN = os.environ.get("BACKEND_SERVICE_TOKEN") or None
app.config["MAX_CONTENT_LENGTH"] = 12 * 1024 * 1024  # uploads (ID photos, invoices, voice notes) up to 10 MB; JSON bodies are checked again below
JSON_MAX = 256 * 1024
DEMO = [
    {"id": "SYN-SME-0540", "title": "The account looks fine until two orders are read", "scope": "Bank A", "note": "Electronics retailer, only its Bank A account is known"},
    {"id": "SYN-SME-0040", "title": "Short of cash before Tet, many options", "scope": "Bank A", "note": "Pharmaceutical distributor stocking up before Tet"},
    {"id": "SYN-SME-0104", "title": "Advice within Bank A", "scope": "Bank A", "note": "Consumer goods distributor, joint-stock company"},
    {"id": "SYN-SME-0014", "title": "Borrowing not advised", "scope": "Bank A", "note": "Gross margin does not cover operating costs"},
    {"id": "SYN-SME-0036", "title": "Verify the figures first", "scope": "Bank A", "note": "Reported revenue far above what flows through the account"},
    {"id": "SYN-SME-0130", "title": "Household business", "scope": "Bank A", "note": "Pharma distributor household, self-declared records"},
]
RADAR_LIMIT = 10
GROUP_NAMES = {"goi_ngay": "Call today", "hen_lich": "Book a meeting", "hoi_giay_to": "Ask for papers", "xac_minh": "Verify first", "theo_doi": "Monitor", "khong_can": "No funding need"}


@lru_cache(maxsize=128)
def _cached(sme_id, scenario_json):
    return run_case(sme_id, json.loads(scenario_json) or None)


def result_for(sme_id, scenario=None):
    sc = audit.get_scenario(sme_id) if scenario is None else scenario
    return _cached(sme_id, json.dumps(sc, sort_keys=True))


def _case_or_404(sme_id):
    try:
        return repo().case(sme_id)
    except KeyError:
        abort(404, description=f"No case {sme_id}")


def needs_consent(view):
    """Every route that reads or changes one customer's analysis goes through this gate."""
    @wraps(view)
    def inner(sme_id, *a, **k):
        _case_or_404(sme_id)
        if not audit.has_consent(sme_id):
            abort(409, description="The customer's consent to the CIC check and data sharing has not been recorded")
        return view(sme_id, *a, **k)
    return inner


def llm_label():
    return ""


# ---------------------------------------------------------------- who is acting: the RM named by the frontend
PUBLIC = (None, "customer_public", "intake_page", "intake_step", "owner_reply", "healthz", "api_meta", "api_new_rm")


def current_rm():
    return getattr(g, "rm", None)


def _local(url, default="/"):
    """Only a path on this site: no scheme or host, no backslash, no control characters (browsers drop tabs and
    newlines, so '/\t/evil.com' would become '//evil.com')."""
    if not url or not url.startswith("/") or "\\" in url or any(ord(ch) < 32 or ord(ch) == 127 for ch in url):
        return default
    parts = urlsplit(url)
    return default if parts.scheme or parts.netloc or url.startswith("//") else url


@app.before_request
def _who():
    """Only the frontend may call (service token), and it names the RM; nothing in the body can change who acts."""
    audit.STARTED.set(time.time())
    if request.endpoint in ("intake_step", "vnpt_ekyc"):
        request.max_content_length = 42 * 1024 * 1024  # four files of up to 10 MB each
    if SERVICE_TOKEN and request.endpoint != "healthz":
        if not hmac.compare_digest(request.headers.get("X-Service-Token", "").encode(), SERVICE_TOKEN.encode()):
            return _err(401, "Unknown caller: this API only answers the VERMILION frontend")
    rm = request.headers.get("X-RM") or None
    rm = rm if identity.valid(rm) else None
    g.rm = rm
    audit.ACTOR.set(rm)
    if request.endpoint in PUBLIC:
        return None
    if not rm:
        return _err(401, "RM sign-in required")
    if request.is_json and (request.content_length or 0) > JSON_MAX:
        return _err(413, "Request too large")
    if request.path.startswith("/api/") and request.method == "POST" and not request.is_json and request.endpoint not in UPLOADS:
        return _err(415, "Send the data as JSON")
    return None


@app.after_request
def _no_store(resp):
    resp.headers.setdefault("Cache-Control", "no-store")
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    return resp


def stale(sme_id, ver):
    """None when the page the RM decided on is still current, else a message naming who changed it and when."""
    try:
        seen = int(ver)
    except (TypeError, ValueError):
        return None  # API or old page: no version sent, no check
    now, last = audit.version(sme_id)
    if now == seen:
        return None
    if not last:
        return "The case changed after you opened the page. The page now shows the new figures: review them, then decide."
    return (f"{identity.display(last['by'])} updated the case at {last['ts'][11:16]} on {fmt.d(last['ts'])} ({last['what']}) "
            "after you opened the page. The page now shows the new figures: review them, then decide.")


def _inject():
    """What every page shows around its content."""
    return {"current_rm": current_rm(), "llm": llm_settings(), "llm_label": llm_label(), "open_flags": rm_review.flags()["open"],
            "DISCLAIMER": DISCLAIMER, "vnpt": vnpt_status(), "inbox_n": summary.inbox()["waiting"] if current_rm() else 0}


def _meta():
    s, _ = week_dates(1)
    return {"as_of": eval_date(), "week1": s, "horizon": P("horizon_weeks"), "rm_names": identity._sso_names()}


def page_model(template, **ctx):
    """A page model for the frontend to render (see the module docstring)."""
    ctx.update(_inject())
    ctx["_meta"] = _meta()
    sid = ctx.get("sme_id")
    note = ((audit.get_state(sid).get("review") or {}).get("note") if sid and audit.has_consent(sid) else None)
    ctx["_revealed"] = {note: pii.reveal(sid, note)} if note else {}
    body = wire.dumps({"template": template, "context": ctx})
    return Response(body, mimetype="application/json", headers={wire.PAGE_MODEL_HEADER: "1"})


# ---------------------------------------------------------------- pages
@app.get("/")
def index():
    a = request.args
    q, scope = a.get("q", "").strip(), a.get("scope", "")
    seg, group, industry, show_all = a.get("seg", ""), a.get("group", ""), a.get("industry", ""), a.get("all") == "1"
    rows = repo().list_cases(scope or None, q or None, limit=60).to_dict("records") if (q or scope) else None
    plain = not (seg or group or industry or show_all)  # the page an RM opens in the morning
    found = radar.scan(seg or None, group or None, industry or None, limit=None if show_all or plain else RADAR_LIMIT)
    going = summary.in_progress()
    if plain:  # someone is already on these customers: they are listed as work in progress, not as people to call
        done = {x["sme_id"] for x in going} | {s for s, st in audit.all_states().items() if (st.get("review") or {}).get("status")}
        found["rows"] = [r for r in found["rows"] if r["sme_id"] not in done][:RADAR_LIMIT]
    bulk = _bulk_results.get(a.get("bulk", ""))
    state = audit.all_states()
    marks = {sid: st["review"] for sid, st in state.items() if (st.get("review") or {}).get("status")}
    vers = {sid: int(st.get("ver") or 0) for sid, st in state.items()}
    return page_model("index.html", demo=DEMO, rows=rows, q=q, scope=scope, radar=found, seg=seg, group=group, industry=industry, going=going if plain else [],
                           industries=radar.industries(), show_all=show_all, names=GROUP_NAMES,
                           options=rm_review.options(), bulk=bulk, marks=marks, vers=vers, consents={sid for sid, st in state.items() if st.get("consent")},
                           back=request.full_path.split("bulk=")[0].rstrip("?&"))


def engine_base(sme_id, res):
    """The engine's own proposal for this customer, before any RM assumption or customer constraint. The date and the
    confirmed facts stay: a paper is data, not an adjustment by the RM."""
    return result_for(sme_id, {k: v for k, v in res["scenario"].items() if k in ("as_of", "facts")})


def _what_changed(sme_id, res):
    """Before / after line when the RM applied a what-if or the customer's constraints."""
    if not (res["scenario"].get("moves") or res["prefs"] or res["scenario"].get("stress")):
        return None
    base = engine_base(sme_id, res)  # confirmed papers are on both sides; the evidence step shows what they changed

    def short(r):
        rec = r["recommendation"]
        out = {"label": rec["label"], "need": r["forecast"]["need"], "code": None, "cost": None, "needed_by": r["timing"]["needed_by"]}
        if rec["lending"]:
            out.update(code=rec["codes"], cost=rec["benefit"]["cost"])
        return out
    return {"before": short(base), "after": short(res)}


def _mil(v):
    """The buffer slider moves in whole millions: the case's own buffer, rounded the same way, counts as unchanged."""
    return int(round(v / 1e6)) * 1_000_000


def _stress_default(res):
    """Slider start values: the saved assumption, else none, with the case's own safety buffer."""
    st = res["scenario"].get("stress") or {}
    return {"delay_days": st.get("delay_days", 0), "revenue_drop": st.get("revenue_drop", 0), "buffer": st.get("buffer", _mil(res["forecast"]["buffer"]))}


def _sens(sme_id, res):
    """Scenario panel content: the saved base against the saved stress (equal when no stress is saved)."""
    stress = res["scenario"].get("stress") or {}
    base = result_for(sme_id, {k: v for k, v in res["scenario"].items() if k != "stress"}) if stress else res
    return {"base": base, "new": res, "x": view.explain_change(base, res, stress), "sc": view.sens_chart(base, res), "rows": view.sens_rows(base, res)}


def _history(sme_id):
    keep = {"rm_review", "rm_draft_saved", "evidence_confirmed", "rm_draft_cleared", "review_reset", "rm_review_blocked", "consent_recorded", "consent_withdrawn"}
    return [audit_row(x) for x in audit.read_log(sme_id) if x["event"] in keep][:8]


def render_case(sme_id, error=None, draft=None, status=200, notice=None, edit_error=None, edit_draft=None, doc_error=None, voice_error=None):
    res = result_for(sme_id)
    pos, rec, gp = res["forecast"], res["recommendation"], res["gap_plan"]
    names = {o["code"]: f"{fmt.lc(o['name'])}" + ("" if o["provider"] in o["name"] else f" ({o['provider']})") for o in res["options"]["products"]}
    after = [w["B"] for w in rec["after"]["weeks"]] if rec["after"] else None
    plan = gp["after"] if gp and gp["worth_it"] else None
    st = audit.get_state(sme_id)
    draft_pg = rm_review.draft_page(res)
    html = page_model("case.html", r=res, sme_id=sme_id, tab="rm", st=st, options=rm_review.options(), facts=res["facts"], similar=feedback.similar(res),
                           editable=rm_review.EDITABLE, orig=rm_review.originals(customer_page(res)), cur=rm_review.originals(draft_pg),
                           edit_error=edit_error, edit_draft=edit_draft or {}, stress=res["scenario"].get("stress") or {}, limits=STRESS_LIMITS,
                           base_stress=_stress_default(res), history=_history(sme_id), **_sens(sme_id, res),
                           case=repo().case(sme_id), stage=view.stage(st, rm_review.options()), v=view.build(res), names=names, after=after, plan_line=plan,
                           scenario=res["scenario"], changed=_what_changed(sme_id, res), ev=evidence_routes.panel(sme_id, res, result_for),
                           error=error, draft=draft or {}, notice=notice, doc_error=doc_error, voice_error=voice_error,
                           date_min=eval_date(), date_max=week_dates(P("horizon_weeks"))[1])
    return html, status


@app.get("/case/<sme_id>")
def case_page(sme_id):
    _case_or_404(sme_id)
    if not audit.has_consent(sme_id):
        return page_model("consent.html", sme_id=sme_id, st=audit.get_state(sme_id))
    return render_case(sme_id, notice=request.args.get("notice"), doc_error=request.args.get("doc_error", "")[:300] or None,
                       voice_error=request.args.get("voice_error", "")[:300] or None)


@app.post("/case/<sme_id>/consent")
def consent(sme_id):
    _case_or_404(sme_id)
    if audit.has_consent(sme_id):  # an old consent page left open: it cannot undo a consent by accident
        return redirect(url_for("case_page", sme_id=sme_id))
    audit.record_consent(sme_id, request.form.get("cic") == "on", request.form.get("data") == "on")
    if not audit.has_consent(sme_id):
        return page_model("consent.html", sme_id=sme_id, st=audit.get_state(sme_id), error="Both consents are needed to continue."), 422
    return redirect(url_for("case_page", sme_id=sme_id))


def _withdraw(sme_id):
    if audit.get_scenario(sme_id).get("facts"):
        runs.ensure()  # a run to compare with, before the papers go
    out = audit.withdraw_consent(sme_id)
    if out and out["papers_in_forecast"]:  # the portfolio must stop counting the papers too
        runs.run("consent", sme_id)
    return out


@app.post("/case/<sme_id>/consent/withdraw")
def consent_withdraw(sme_id):
    """The RM records that the customer took the consent back. No version check: a withdrawal always goes through."""
    _case_or_404(sme_id)
    if request.form.get("sure") != "on":
        abort(422, description="Tick the box to confirm that the customer asked to withdraw consent")
    if not _withdraw(sme_id):
        abort(409, description="There is no consent to withdraw on this case")
    return redirect(url_for("case_page", sme_id=sme_id))


def _build_move(sme_id, kind, item_id, days):
    """Move one open bill or invoice; the item is always moved from its original date."""
    an = result_for(sme_id)["analysis"]
    supplier = kind == "supplier"
    it = next(i for i in an["payables" if supplier else "receivables"]["items"] if i["id"] == item_id)
    d0 = date.fromisoformat(it["han" if supplier else "du_kien"])
    d1 = d0 + timedelta(days=days)
    if supplier:
        text = f"Supplier allows paying {item_id} {days} days later" if days > 0 else f"Pay {item_id} {-days} days early"
    else:
        text = f"Buyer pays {item_id} {days} days late" if days > 0 else f"Buyer pays {item_id} {-days} days early"
    return {"direction": "outflow" if supplier else "inflow", "amount": it["con_lai"], "from_week": week_of(d0), "to_week": max(1, week_of(d1)),
            "to_date": d1.isoformat(), "item": item_id, "label": text}


MAX_MOVES = 20


def _save_scenario(sme_id, sc, reason):
    sc = {k: v for k, v in sc.items() if v}
    with audit._lock:  # one step: new numbers and the withdrawal of an approval are never split by a failure
        audit.set_scenario(sme_id, sc)
        audit.reset_review(sme_id, reason)


def _back(sme_id, anchor="top", **args):
    return redirect(url_for("case_page", sme_id=sme_id, **args) + "#" + anchor)


@app.post("/case/<sme_id>/whatif")
@needs_consent
def whatif(sme_id):
    sc = dict(audit.get_scenario(sme_id))
    if request.form.get("clear"):
        sc.pop("moves", None)
    else:
        try:
            days = int(request.form["days"])
            if not days or abs(days) > 120:
                raise ValueError
            mv = _build_move(sme_id, request.form["kind"], request.form["item"], days)
        except (KeyError, StopIteration, ValueError):
            abort(422, description="Invalid scenario: pick an invoice and a number of days from 1 to 120")
        if not 1 <= mv["from_week"] <= P("horizon_weeks"):
            abort(422, description="This item is outside the 26-week forecast")
        sc["moves"] = [m for m in sc.get("moves", []) if m.get("item") != mv["item"]] + [mv]
        if len(sc["moves"]) > MAX_MOVES:
            abort(422, description=f"At most {MAX_MOVES} date moves in one scenario")
    _save_scenario(sme_id, sc, "Forecast scenario changed")
    return _back(sme_id)


@app.post("/case/<sme_id>/today")
@needs_consent
def set_today(sme_id):
    sc = dict(audit.get_scenario(sme_id))
    try:
        d = parse_as_of(request.form.get("as_of"))
    except ValueError:
        abort(422, description="The date must be within the 26-week forecast")
    sc["as_of"] = d.isoformat() if d != eval_date() else None
    _save_scenario(sme_id, sc, "Review date changed")
    return _back(sme_id)


@app.post("/case/<sme_id>/constraints")
@needs_consent
def constraints(sme_id):
    sc = dict(audit.get_scenario(sme_id))
    if request.form.get("clear"):
        sc.pop("prefs", None)
    else:
        got = read_constraints(request.form.get("text", "")[:500], sme_id, repo().case(sme_id))
        if not got["constraints"]:
            return _back(sme_id, notice="constraints")
        sc["prefs"] = {**(sc.get("prefs") or {}), **got["constraints"]}
    _save_scenario(sme_id, sc, "Customer constraints changed")
    return _back(sme_id)


@app.post("/case/<sme_id>/draft")
@needs_consent
def save_draft(sme_id):
    """RM edits the customer text (HITL step 4): original, edit and reason go to the audit trail."""
    f = request.form
    if f.get("clear"):
        audit.clear_draft(sme_id)
        return _back(sme_id, "approve")
    fields = {k: f.get(k, "") for k in rm_review.EDITABLE}
    try:
        rm_review.save_draft(result_for(sme_id), repo().case(sme_id), fields, f.get("edit_reason"))
    except rm_review.ReviewError as e:
        return render_case(sme_id, edit_error=e.issues, edit_draft={**fields, "edit_reason": f.get("edit_reason", "")}, status=422)
    return _back(sme_id, "approve")


@app.post("/case/<sme_id>/stress")
@needs_consent
def save_stress(sme_id):
    """Keep the slider assumptions as the case scenario: the recommendation and the customer page then use them."""
    sc = dict(audit.get_scenario(sme_id))
    if request.form.get("clear"):
        sc.pop("stress", None)
    else:
        st = clean_stress({k: request.form.get(k) for k in STRESS_LIMITS})
        if st.get("buffer") == _mil(result_for(sme_id, {k: v for k, v in sc.items() if k != "stress"})["forecast"]["buffer"]):
            st.pop("buffer")
        sc["stress"] = st or None
    _save_scenario(sme_id, sc, "Scenario assumptions changed")
    return _back(sme_id, "forecast")


# ---------------------------------------------------------------- several customers at once, from the portfolio list
BULK_MAX = 400
_bulk_results = OrderedDict()  # last few outcomes, shown once after the redirect


def bulk_review(ids, status, reason="", next_step="", note="", read_ack=False, actor=None, seen=None):
    """Flag or approve several customers with the same rules as one at a time.

    Flag: customers with consent get the full snapshot (wcf/review.py submit); the others are flagged from the
    portfolio figures only. Approve: only customers with consent, no open data contradiction and a customer page
    that passes the checks; everyone else is skipped and listed with the reason, never approved silently."""
    rows = {r["sme_id"]: r for r in radar.scan()["rows"]}
    ids = [i for i in dict.fromkeys(ids) if i in rows][:BULK_MAX]
    if not ids:
        raise rm_review.ReviewError(["No customers selected"])
    if status == "flagged":
        issues = rm_review.check_flag(reason, next_step, note)
    elif status == "approved":
        issues = [] if read_ack else ["Confirm you have read the recommendation and the customer page for every selected customer"]
    else:
        issues = ["Choose Flag or Approve"]
    if issues:
        raise rm_review.ReviewError(issues)
    done, skipped = [], []
    for sid in ids:
        msg = stale(sid, (seen or {}).get(sid))
        if msg:
            skipped.append({"sme_id": sid, "why": msg.replace("The page now shows the new figures: review them, then decide.", "Open the case, review it and decide on it separately.")})
            continue
        consent = audit.has_consent(sid)
        try:
            if status == "flagged":
                if consent:
                    res = result_for(sid)
                    rm_review.submit(res, repo().case(sid), "flagged", reason, next_step, note, actor, base=engine_base(sid, res))
                else:
                    rm_review.flag_from_radar(rows[sid], reason, next_step, note, actor)
            else:
                cur = audit.get_state(sid).get("review") or {}
                if cur.get("status") == "approved":
                    skipped.append({"sme_id": sid, "why": "Already approved"})
                    continue
                if not consent:
                    skipped.append({"sme_id": sid, "why": "No consent to the CIC check and data sharing yet: open the case to record it"})
                    continue
                res = result_for(sid)
                if rm_review.blockers(res):
                    skipped.append({"sme_id": sid, "why": "Data contradictions remain: open the case, verify with the customer, then approve it separately"})
                    continue
                if rm_review.differs(rm_review.plan_of(engine_base(sid, res)), rm_review.plan_of(res)):
                    skipped.append({"sme_id": sid, "why": "The plan was changed from the system's recommendation: open the case to approve it with an adjustment reason"})
                    continue
                rm_review.submit(res, repo().case(sid), "approved", note=note, actor=actor, base=res)
            done.append(sid)
        except rm_review.ReviewError as e:
            skipped.append({"sme_id": sid, "why": "; ".join(e.issues)})
    audit.log("bulk_review", "PORTFOLIO", {"status": status, "reason": reason or None, "next_step": next_step or None,
                                           "selected": len(ids), "done": len(done), "skipped": len(skipped)})
    return {"status": status, "selected": len(ids), "done": done, "skipped": skipped}


@app.post("/bulk/review")
def bulk_review_form():
    f = request.form
    try:
        st = f.get("status")
        out = bulk_review(f.getlist("ids"), st, f.get("reason") if st == "flagged" else "", f.get("next_step") if st == "flagged" else "",
                          f.get(f"note_{st}", f.get("note", "")), f.get("read_ack") == "1",
                          seen={k[2:]: v for k, v in f.items() if k.startswith("v_")})
    except rm_review.ReviewError as e:
        out = {"error": e.issues, "status": f.get("status"), "keep": f.getlist("ids")}
    key = uuid.uuid4().hex[:12]
    _bulk_results[key] = out
    while len(_bulk_results) > 50:
        _bulk_results.popitem(last=False)
    back = _local(request.form.get("back"), url_for("index"))
    sep = "&" if "?" in back else "?"
    return redirect(f"{back.split('#')[0]}{sep}bulk={key}#calls")


@app.post("/api/bulk/review")
def api_bulk_review():
    b = _body()
    try:
        return jsonify(bulk_review(b.get("ids") or [], b.get("status"), b.get("reason"), b.get("next_step"), b.get("note"),
                                   b.get("read_ack") is True, current_rm()))
    except rm_review.ReviewError as e:
        return jsonify({"error": str(e), "issues": e.issues}), 422


@app.post("/case/<sme_id>/review")
@needs_consent
def review(sme_id):
    f = request.form
    view = {"customer": render_preview, "profile": render_profile}.get(f.get("from"), render_case)
    msg = stale(sme_id, f.get("ver"))
    if msg:
        audit.log("rm_review_conflict", sme_id, {"seen": f.get("ver"), "now": audit.version(sme_id)[0]})
        return view(sme_id, error=[msg], draft={k: f.get(k, "") for k in ("reason", "next_step", "note", "status")}, status=409)
    try:
        res = result_for(sme_id)
        rm_review.submit(res, repo().case(sme_id), f.get("status"), f.get("reason"), f.get("next_step"), f.get("note"), ack=f.get("ack") == "1",
                         base=engine_base(sme_id, res), adjust_reason=f.get("adjust_reason"))
    except rm_review.ReviewError as e:
        return view(sme_id, error=e.issues, draft={k: f.get(k, "") for k in ("reason", "next_step", "note", "status")}, status=422)
    if f.get("from") == "customer":
        return redirect(url_for("customer_preview", sme_id=sme_id) + "#review")
    if f.get("from") == "profile":
        return redirect(url_for("customer_profile", sme_id=sme_id))
    return _back(sme_id, "review")


def render_preview(sme_id, error=None, draft=None, status=200):
    st = audit.get_state(sme_id)
    res = result_for(sme_id)
    rv = st.get("review") or {}
    page = rv.get("page") if rv.get("status") == "approved" else rm_review.draft_page(res)
    return page_model("customer_preview.html", sme_id=sme_id, tab="customer", st=st, page=page, options=rm_review.options(), changed=_what_changed(sme_id, res),
                           r=res, v=view.build(res), facts=res["facts"], case=repo().case(sme_id), stage=view.stage(st, rm_review.options()),
                           error=error, draft=draft or {}), status


def render_profile(sme_id, error=None, draft=None, status=200):
    res = result_for(sme_id)
    st = audit.get_state(sme_id)
    accounts = repo().rows("bank_accounts", sme_id).to_dict("records")
    return page_model("profile.html", r=res, sme_id=sme_id, tab="profile", st=st, options=rm_review.options(), facts=res["facts"], changed=_what_changed(sme_id, res),
                           similar=feedback.similar(res),
                           v=view.build(res), p=view.profile(res, accounts, st, rm_review.options()), case=repo().case(sme_id),
                           error=error, draft=draft or {}), status


@app.get("/case/<sme_id>/profile")
@needs_consent
def customer_profile(sme_id):
    """The analyst's view of who the customer is: identity, business, credit, counterparties, what to verify."""
    return render_profile(sme_id)


@app.get("/case/<sme_id>/customer")
@needs_consent
def customer_preview(sme_id):
    """The RM's preview of the customer page; the customer's own address is /khach/<id>."""
    return render_preview(sme_id)


@app.get("/khach/<token>")
def customer_public(token):
    """The customer's own page. The address carries a random token made at approval (not the guessable case code);
    a new approval makes a new token, a withdrawn approval closes the page. Unknown and not-yet-approved look the same."""
    sme_id, rv = audit.find_share(token)
    if not rv:
        return page_model("blocked.html"), 403
    rp = audit.get_state(sme_id).get("reply")
    return page_model("customer.html", page=rv["page"], ts=rv["ts"], token=token, reply=rp if rp and rp["review_ts"] == rv["ts"] else None)


@app.get("/flags")
def flags_page():
    a = {k: request.args.get(k) or None for k in ("reason", "next_step", "state")}
    seed = None if request.args.get("mau") != "0" else False
    return page_model("flags.html", f=rm_review.flags(**a), options=rm_review.options(), fb=feedback.weekly(seed),
                           seed_file=feedback.SEED.exists(), mau=request.args.get("mau"), **a)


@app.get("/api/feedback")
def api_feedback():
    """Decisions per week: kept as proposed, adjusted, flagged, and the reasons. ?mau=0 leaves the sample data out."""
    return jsonify(feedback.weekly(None if request.args.get("mau") != "0" else False))


@app.get("/feedback.csv")
def feedback_csv():
    """One row per decision (no free text), for analysis in a spreadsheet."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["ho_so", "thoi_diem", "nguoi_quyet_dinh", "nganh", "quyet_dinh", "giu_nguyen", "khuyen_nghi_he_thong", "san_pham_he_thong",
                "san_pham_chot", "nhu_cau_he_thong_vnd", "nhu_cau_chot_vnd", "ly_do_dieu_chinh", "ly_do_gan_co", "phien_ban_luat", "du_lieu_mau"])
    for d in feedback.rows(None if request.args.get("mau") != "0" else False):
        e, f = d.get("engine") or {}, d.get("final") or {}
        w.writerow([d["alias"], d["ts"], d.get("by"), d["nganh"], d["status"], d.get("agreed"), e.get("label"), e.get("product") or "",
                    f.get("product") or "", e.get("need"), f.get("need"), d.get("adjust_reason"), d.get("flag_reason"), d.get("rules"),
                    "co" if d["synthetic"] else "khong"])
    return Response(buf.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=phan_hoi_rm.csv"})


@app.get("/api/cases/<sme_id>/similar")
@needs_consent
def api_similar(sme_id):
    """What RMs decided on cases like this one (same industry and proposal). Reference only: the advice does not change."""
    return jsonify(feedback.similar(result_for(sme_id)) or {"count": 0, "text": None})


@app.get("/flags.csv")
def flags_csv():
    return Response(rm_review.flags_csv(rm_review.flags()["rows"]), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=ho_so_gan_co.csv"})


EVENTS = {"consent_recorded": "Consent recorded", "consent_withdrawn": "Consent withdrawn", "agent_call": "AI answer", "constraints_read": "Customer constraints read", "document_read": "Document read", "note_read": "RM note read",
          "intake_created": "Submission link created", "intake_consent": "Owner agreed on the link", "intake_submitted": "Owner sent the file", "owner_replied": "Owner replied",
          "ekyc_checked": "Identity checked", "ekyc_failed": "Identity check failed", "document_failed": "Document not read",
          "evidence_confirmed": "Evidence confirmed", "evidence_rejected": "Evidence rejected", "scenario_set": "Forecast recalculated",
          "review_reset": "Approval withdrawn: figures changed", "rm_review": "RM decision", "rm_review_blocked": "Approval blocked",
          "rm_draft_saved": "RM edited draft", "rm_draft_cleared": "RM discarded edits", "pii_revealed": "RM viewed real details",
          "bulk_review": "Bulk action", "rm_first_visit": "New RM browser", "rm_review_conflict": "Overwrite blocked"}
TASK_NAMES = {"rm_brief": "RM brief", "credit_memo": "draft credit memo", "owner_explain": "owner version", "customer_message": "customer message",
              "data_review": "data questions", "negotiation": "supplier talking points", "qa": "Q&A",
          "portfolio_qa": "portfolio Q&A"}
REVIEW_NAMES = {"approved": "Approved, shown to customer", "flagged": "Flagged"}


def audit_row(x):
    """One log line in plain English; the raw record stays available underneath."""
    d, ev = x["details"], x["event"]
    if ev == "agent_call":
        s = f"{TASK_NAMES.get(d.get('task'), d.get('task'))}: " + ("passed checks" if d.get("guard_ok") else "failed, blocked")
        if d.get("question"):
            s += f". Question: {d['question']}"
        if d.get("rate_limited"):
            s += ". Model not called: " + ("RM" if d["rate_limited"] == "rm" else "system") + " per-minute limit reached"
        if d.get("masked"):
            s += f". {fmt.count(len(d['masked']), 'item')} masked before sending"
    elif ev == "rm_review":
        o = rm_review.options()
        s = REVIEW_NAMES.get(d.get("status"), "")
        s += f": {o['reason'].get(d['reason'])}. Next: {o['step'].get(d['next_step'])}" if d.get("reason") else ""
        s += (f". Note: {d['note']}" if d.get("note") else "")
        if d.get("edits"):
            s += f". Approved with {fmt.count(len(d['edits'].get('edits') or {}), 'section')} edited by the RM (reason: {d['edits'].get('reason')})"
        if d.get("blockers_confirmed"):
            s += f". RM confirmed verifying {fmt.count(len(d['blockers_confirmed']), 'data contradiction')}: {'; '.join(map(fmt.lc, d['blockers_confirmed']))}"
    elif ev == "rm_draft_saved":
        names = rm_review.EDITABLE
        s = "Edited " + ", ".join(names.get(k, k).lower() for k in d.get("fields") or []) + (f". Reason: {d['reason']}" if d.get("reason") else "")
    elif ev in ("evidence_confirmed", "evidence_rejected"):
        s = f"{evidence_routes.EV.KINDS.get(d.get('kind'), 'Loan wishes')} ({d.get('id')})"
        if d.get("confirmed") and d.get("read") and d["confirmed"] != d["read"]:
            s += f". The RM corrected the amount from {fmt.vnd(d['read'])} to {fmt.vnd(d['confirmed'])}"
    elif ev == "intake_submitted":
        s = f"{fmt.count(d.get('papers', 0), 'document')} sent; representative {'confirmed' if d.get('identity') else 'to check'}"
    elif ev == "owner_replied":
        s = intake_routes.REPLIES.get(d.get("answer"), "")
    elif ev == "ekyc_checked":
        s = ("Passed" if d.get("passed") else "Not passed") + {"same": "; is the legal representative", "different": "; not the representative on the registration", "not_read": "; registration not read"}.get(d.get("representative"), "")
    elif ev == "consent_recorded":
        s = f"CIC check: {'yes' if d.get('cic') else 'no'}; financial data use: {'yes' if d.get('data_sharing') else 'no'}"
    elif ev == "consent_withdrawn":
        n = d.get("papers_in_forecast") or 0
        s = "; ".join(x for x in ("the customer's data on the case was deleted", "approved advice closed" if d.get("advice_closed") else "",
                                  "submission link closed" if d.get("link_closed") else "", f"{fmt.count(n, 'confirmed paper')} taken out of the forecast" if n else "") if x)
    elif ev == "pii_revealed":
        s = f"Viewed {fmt.count(d.get('count', 0), 'real detail')}: {', '.join(d.get('tokens') or [])}"
    elif ev == "bulk_review":
        s = f"{REVIEW_NAMES.get(d.get('status'), d.get('status'))}: {d.get('selected')} selected, {d.get('done')} done, {d.get('skipped')} skipped"
    elif ev == "rm_first_visit":
        s = f"Code {d.get('rm')} issued to a new browser"
    elif ev == "rm_review_conflict":
        s = "Decision made on an outdated page after someone else had updated the case; nothing was overwritten"
    elif ev == "rm_review_blocked":
        s = "; ".join(d.get("issues") or [])
    elif ev == "scenario_set":
        sc = d.get("scenario") or d
        parts = [m.get("label") or m.get("direction", "") for m in sc.get("moves") or []]
        stv = sc.get("stress") or {}
        if stv:
            parts.append("Scenario: " + ", ".join(x for x in (f"buyers pay {stv['delay_days']} days late" if stv.get("delay_days") else "",
                                                              f"receipts down {fmt.pct(stv['revenue_drop'], 0)}" if stv.get("revenue_drop") else "",
                                                              f"safety buffer {fmt.vnd(stv['buffer'])}" if "buffer" in stv else "") if x))
        n = len(sc.get("facts") or [])
        if n:
            parts.append(f"{fmt.count(n, 'confirmed paper')} in the forecast")
        s = "; ".join(parts) or "No assumptions left"
    else:
        s = d.get("text") or d.get("reason") or ""
    summary = s[:1].upper() + s[1:]
    sme = x["case"][3:] if str(x.get("case", "")).startswith("DN-SYN-SME-") else None
    return {**x, "label": EVENTS.get(ev, ev), "summary": summary, "raw": json.dumps({k: v for k, v in d.items() if k != "model"}, ensure_ascii=False, indent=1),
            "sme": sme, "tokens": bool(pii.TOKEN.search(summary.replace(x.get("case", "") or "", "")))}


@app.get("/audit")
def audit_page():
    sme = request.args.get("case")
    rows = [audit_row(x) for x in audit.read_log(sme)]
    head = {}
    if sme and sme in set(repo().cases.sme_id) and audit.has_consent(sme):  # the case header shows figures, so only after the customer agreed
        res, st = result_for(sme), audit.get_state(sme)
        head = dict(r=res, v=view.build(res), facts=res["facts"], st=st, options=rm_review.options(), case=repo().case(sme),
                    stage=view.stage(st, rm_review.options()), sme_id=sme, tab="audit")
    return page_model("audit.html", rows=rows, log_case=sme, **head)



# ---------------------------------------------------------------- JSON API (docs/API.md)
def _err(code, msg):
    return jsonify({"error": msg}), code


def _body():
    b = request.get_json(silent=True)
    return b if isinstance(b, dict) else {}


@app.get("/api/cases")
def api_cases():
    limit = min(200, max(1, request.args.get("limit", 50, type=int)))
    df = repo().list_cases(request.args.get("scope"), request.args.get("q"), limit)
    return jsonify([{**r, "alias": alias(r["sme_id"])} for r in df.to_dict("records")])


@app.get("/api/radar")
def api_radar():
    a = request.args
    out = radar.scan(a.get("segment"), a.get("group"), a.get("industry"), max(1, a.get("limit", 50, type=int)))
    rows = [{**r, "first_date": r["first_date"].isoformat() if r["first_date"] else None} for r in out["rows"]]
    return jsonify({**out, "rows": rows})


@app.post("/api/cases/<sme_id>/consent")
def api_consent(sme_id):
    _case_or_404(sme_id)
    b = _body()
    if b.get("cic") is False or b.get("data_sharing") is False:
        out = _withdraw(sme_id)
        if out:
            return jsonify({"withdrawn": True, **out})
    if audit.has_consent(sme_id) and not (b.get("cic") is True and b.get("data_sharing") is True):
        return _err(422, "Send cic and data_sharing: both true to record consent, false to withdraw it")
    c = audit.record_consent(sme_id, b.get("cic") is True, b.get("data_sharing") is True, current_rm())
    return jsonify(c), (200 if audit.has_consent(sme_id) else 422)


@app.get("/api/cases/<sme_id>/result")
@needs_consent
def api_result(sme_id):
    return jsonify(result_for(sme_id))


@app.post("/api/cases/<sme_id>/scenario")
@needs_consent
def api_scenario(sme_id):
    b = _body()
    raw = b.get("moves") or []
    if not isinstance(raw, list) or len(raw) > MAX_MOVES:
        return _err(422, f"Invalid scenario: moves must be a list of at most {MAX_MOVES} items")
    try:
        # each move is rebuilt from the open bill or invoice it names, as on the page: no amount, week or label
        # comes from the caller, so no free text reaches the model or the log through a scenario
        moves = []
        for m in raw:
            days = int(m["days"])
            if not days or abs(days) > 120 or m["kind"] not in ("supplier", "customer"):
                raise ValueError("days from 1 to 120, kind = supplier | customer")
            mv = _build_move(sme_id, m["kind"], str(m["item"]), days)
            if not 1 <= mv["from_week"] <= P("horizon_weeks"):
                raise ValueError(f"{mv['item']} is outside the 26-week forecast")
            moves = [x for x in moves if x["item"] != mv["item"]] + [mv]
        sc = {"moves": moves, "as_of": b.get("as_of"), "prefs": PR.clean(b.get("prefs")), "stress": clean_stress(b.get("stress")),
              "facts": audit.get_scenario(sme_id).get("facts")}  # confirmed papers stay: only the evidence step removes them
        sc = {k: v for k, v in sc.items() if v}
        run_case(sme_id, sc, extras=False)  # validate before saving
    except StopIteration:
        return _err(422, "Invalid scenario: no open invoice with this code")
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        return _err(422, f"Invalid scenario: {e}")
    _save_scenario(sme_id, sc, "Forecast scenario changed")
    return jsonify(result_for(sme_id)["forecast"])


@app.get("/api/cases/<sme_id>/sensitivity")
@needs_consent
def api_sensitivity(sme_id):
    """Recompute under the RM's assumptions without saving anything (docs/API.md). ?delay_days=0-30&revenue_drop=0-0.4&buffer=0-500000000"""
    a = request.args
    stress = clean_stress({k: a.get(k) for k in STRESS_LIMITS})
    saved = {k: v for k, v in audit.get_scenario(sme_id).items() if k != "stress"}
    base = result_for(sme_id, saved)
    if stress.get("buffer") == _mil(base["forecast"]["buffer"]):
        stress.pop("buffer")
    new = result_for(sme_id, {**saved, "stress": stress}) if stress else base
    if request.args.get("format") == "html":
        return page_model("_sensitivity.html", base=base, new=new, stress=stress, x=view.explain_change(base, new, stress),
                               sc=view.sens_chart(base, new), rows=view.sens_rows(base, new))
    pick = lambda r: {"first_short_week": r["forecast"]["first_negative_week"] or r["forecast"]["first_below_buffer_week"], "weeks_negative": r["forecast"]["weeks_negative"],
                      "factual_deficit": r["forecast"]["factual_deficit"], "need": r["forecast"]["need"], "buffer": r["forecast"]["buffer"],
                      "decision": r["recommendation"]["decision"], "label": r["recommendation"]["label"],
                      "product": r["recommendation"]["plan"]["code"] if r["recommendation"]["lending"] else None,
                      "cost": r["recommendation"]["plan"]["cost"] if r["recommendation"]["lending"] else None,
                      "repayment_date": r["recommendation"]["plan"].get("repayment_date") if r["recommendation"]["lending"] else None,
                      "balances": [w["B"] for w in r["forecast"]["weeks"]]}
    return jsonify({"stress": stress, "base": pick(base), "scenario": pick(new), "explanation": view.explain_change(base, new, stress)})


@app.post("/api/cases/<sme_id>/draft")
@needs_consent
def api_draft(sme_id):
    b = _body()
    try:
        d = rm_review.save_draft(result_for(sme_id), repo().case(sme_id), {**((audit.get_draft(sme_id) or {}).get("edits") or {}), **{k: b[k] for k in rm_review.EDITABLE if k in b}}, b.get("reason"), current_rm())
    except rm_review.ReviewError as e:
        return jsonify({"error": str(e), "issues": e.issues}), 422
    return jsonify({"saved": bool(d), "draft": d})


@app.post("/api/cases/<sme_id>/constraints")
@needs_consent
def api_constraints(sme_id):
    """Read the customer's words, apply the constraints found and return the new recommendation."""
    got = read_constraints(str(_body().get("text", ""))[:500], sme_id, repo().case(sme_id))
    if not got["constraints"]:
        return jsonify({**got, "applied": False})
    sc = dict(audit.get_scenario(sme_id))
    sc["prefs"] = {**(sc.get("prefs") or {}), **got["constraints"]}
    _save_scenario(sme_id, sc, "Customer constraints changed")
    rec = result_for(sme_id)["recommendation"]
    return jsonify({**got, "applied": True, "decision": rec["decision"], "label": rec["label"], "product": rec["plan"]["code"] if rec["lending"] else None})


@app.post("/api/cases/<sme_id>/agent/<task>")
@needs_consent
def api_agent(sme_id, task):
    question = str(_body().get("question") or "")[:500] or None
    try:
        return jsonify(run_task(task, result_for(sme_id), repo().case(sme_id), question))
    except ValueError as e:
        return _err(400, str(e))


@app.post("/api/portfolio/ask")
def api_portfolio_ask():
    """The assistant on pages without a case: answers from the portfolio figures shown on the main page."""
    try:
        return jsonify(run_portfolio(str(_body().get("question") or ""), result_for, current_rm()))
    except ValueError as e:
        return _err(400, str(e))


@app.post("/api/cases/<sme_id>/review")
@needs_consent
def api_review(sme_id):
    b = _body()
    try:
        res = result_for(sme_id)
        return jsonify(rm_review.submit(res, repo().case(sme_id), b.get("status"), b.get("reason"), b.get("next_step"),
                                        b.get("note"), current_rm(), ack=b.get("ack_blockers") is True,
                                        base=engine_base(sme_id, res), adjust_reason=b.get("adjust_reason")))
    except rm_review.ReviewError as e:
        return jsonify({"error": str(e), "issues": e.issues}), 422


@app.get("/api/cases/<sme_id>/customer-view")
@needs_consent
def api_customer(sme_id):
    rv = audit.get_state(sme_id).get("review")
    if not rv or rv["status"] != "approved":
        return _err(403, "The recommendation has not been approved by an RM")
    return jsonify({"case": alias(sme_id), "page": rv["page"], "text": page_text(rv["page"]), "approved_by": rv["by"], "ts": rv["ts"],
                    "url": url_for("customer_public", token=rv["share"]) if rv.get("share") else None, "disclaimer": DISCLAIMER})


@app.post("/api/cases/<sme_id>/reveal")
@needs_consent
def api_reveal(sme_id):
    """Put the real values back into a masked log line, for an RM only, after the customer agreed. Only this customer's
    own tokens are mapped back: another company's code (DN-SYN-SME-....) stays a code. Each reveal is itself logged."""
    text = str(_body().get("text") or "")[:4000]
    tokens = sorted(set(pii.TOKEN.findall(text)))
    audit.log("pii_revealed", sme_id, {"tokens": tokens, "count": len(tokens)})
    return jsonify({"text": pii.reveal(sme_id, text), "tokens": tokens})


@app.get("/api/flags")
def api_flags():
    return jsonify(rm_review.flags(*(request.args.get(k) or None for k in ("reason", "next_step", "state"))))


@app.get("/api/audit")
def api_audit():
    return jsonify(audit.read_log(request.args.get("case")))


def _handler(code):
    def handle(e):
        msg = getattr(e, "description", "")
        if request.path.startswith("/api/"):
            return _err(code, msg)
        return page_model("error.html", code=code, msg=msg), code
    return handle


for _code in (400, 401, 403, 404, 409, 413, 415, 422, 429):
    app.register_error_handler(_code, _handler(_code))


SETUP_HINT = "python scripts/setup_data.py"


@app.errorhandler(DatasetMissing)
def dataset_missing(e):
    # the exception text names a folder on the server; the page only says what to run
    msg = f"The dataset is not installed. Run: {SETUP_HINT}, then reload this page."
    if request.path.startswith("/api/"):
        return _err(503, msg)
    return page_model("error.html", code=503, msg=msg), 503


@app.get("/healthz")
def healthz():
    """For Render's health check: answers once the data is loaded."""
    repo()
    return jsonify({"ok": True, "as_of": eval_date().isoformat(), "customers": int(len(repo().cases))})


@app.get("/api/meta")
def api_meta():
    return Response(wire.dumps({**_meta(), "llm": llm_settings(), "DISCLAIMER": DISCLAIMER, "vnpt": vnpt_status()}), mimetype="application/json")


@app.post("/api/rm/new")
def api_new_rm():
    """The next RM code for a new browser (demo sign-in; the real system takes it from the bank's SSO)."""
    rm = identity.new_rm()
    audit.ACTOR.set(rm)
    audit.log("rm_first_visit", "PORTFOLIO", {"rm": rm})
    return jsonify({"rm": rm})


from .vnpt_routes import UPLOADS, register as _register_vnpt, vnpt_status  # noqa: E402

from . import evidence_routes, intake_routes  # noqa: E402

_register_vnpt(app, page_model=page_model, case_or_404=_case_or_404, needs_consent=needs_consent, back=_back)
evidence_routes.register(app, needs_consent=needs_consent, save_scenario=_save_scenario, back=_back)
intake_routes.register(app, page_model=page_model, case_or_404=_case_or_404, result_for=result_for, back=_back, current_rm=current_rm)


if __name__ == "__main__":
    try:
        radar.scan()  # load the data and prepare the portfolio scan before the first request
    except DatasetMissing as e:
        print(f"{e}\nThe server will start anyway; pages answer 503 until the dataset is installed.")
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", 8001)), debug=False)
