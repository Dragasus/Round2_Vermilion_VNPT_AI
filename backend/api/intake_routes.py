"""UC1 (the owner sends the file), UC3 (one question, one answer) and UC4 (the owner replies). docs/USE_CASES.md.

  RM      POST /case/<id>/intake        open a submission link for this customer
  owner   GET  /ho-so/<token>           progress; POST /ho-so/<token>/<step>: dong-y, xac-thuc, giay-to, gui
  owner   POST /khach/<token>/phan-hoi  reply to the approved advice
  RM      GET  /inbox, /summary; POST /runs

The two owner addresses are public and carry a random token; everything else needs an RM. The owner's pages are in
Vietnamese and never show a forecast, an eligibility result or another party's name before an RM has approved the advice."""
from __future__ import annotations

import re
from datetime import date

from flask import abort, redirect, request, url_for

from vnpt_ai.base import VNPTError
from vnpt_ai.config import MissingCredentials
from wcf import audit, intake as IN, radar, runs, summary
from wcf.data import find_codes, repo
from wcf.params import eval_date
from wcf.privacy import alias

from . import vnpt_routes as VR

PUBLIC = ("intake_page", "intake_step", "owner_reply")
UPLOADS = {"intake_step"}
STEPS = ("dong-y", "xac-thuc", "giay-to", "gui")
REPLIES = {"proceed": "Wants to go ahead", "call": "Asks for a call", "not_now": "Not now"}


def _vi(e):
    """What went wrong, for the owner: plain Vietnamese, no service name or key."""
    if isinstance(e, MissingCredentials):
        return "Hệ thống đọc giấy tờ đang tạm dừng. Bạn thử lại sau, hoặc mang giấy tờ tới ngân hàng."
    if VR.outage(e):
        return "Hệ thống của ngân hàng đang bận, không phải do ảnh hay tệp của bạn. Bạn thử lại sau ít phút, hoặc làm tiếp các bước còn lại."
    if isinstance(e, VNPTError):
        return "Chưa đọc được tệp này. Bạn chụp lại rõ hơn, đủ bốn góc, không lóa, rồi gửi lại."
    s = str(e)
    if "larger than" in s:
        return "Tệp quá lớn. Mỗi tệp tối đa 10 MB."
    if s.startswith("Choose"):
        return "Bạn chưa chọn đủ tệp."
    if "MOCK" in s:
        return "Bản giả lập chỉ đọc được các tệp mẫu trong thư mục demo/documents."
    if "must be a photo" in s:
        return "Ảnh căn cước và ảnh khuôn mặt phải là tệp ảnh (JPG, PNG, HEIC)."
    if "must be a PDF" in s:
        return "Chỉ nhận tệp PDF hoặc ảnh (JPG, PNG, HEIC)."
    return "Tệp này không có nội dung hệ thống cần. Bạn kiểm tra lại loại giấy tờ đã chọn."


def wanted(sme_id):
    """Which paper to ask the owner for before any analysis is opened: from the radar row only."""
    row = next((r for r in radar.scan()["rows"] if r["sme_id"] == sme_id), None) or {}
    return "invoice" if row.get("group") == "hoi_giay_to" else "statement" if row.get("mismatch") else None


def register(app, *, page_model, case_or_404, result_for, back, current_rm):
    def _open(token):
        audit.ACTOR.set(IN.OWNER)
        sme_id, link = IN.find(token)
        if not sme_id:
            abort(404, description="Liên kết không đúng hoặc đã hết hạn. Bạn liên hệ chuyên viên ngân hàng để nhận liên kết mới.")
        return sme_id, link

    def _page(sme_id, link, error=None, at=None, status=200):
        st = audit.get_state(sme_id)
        rv = st.get("review") or {}
        ok = rv.get("status") == "approved"
        return page_model("submit.html", token=link["token"], code=alias(sme_id), link=link, ek=st.get("ekyc"), error=error, at=at, ask=wanted(sme_id),
                          tries=IN.MAX_CHECKS - link["checks"], date_min=eval_date(), share=rv.get("share") if ok else None,
                          reviewed=bool(rv) and (rv.get("ts") or "") >= (link.get("submitted") or "9")), status

    # ------------------------------------------------------------ UC1
    @app.post("/case/<sme_id>/intake", endpoint="intake_create")
    def create(sme_id):
        case_or_404(sme_id)
        IN.create(sme_id)
        return back(sme_id, "intake")

    @app.get("/ho-so/<token>", endpoint="intake_page")
    def page(token):
        return _page(*_open(token))

    @app.post("/ho-so/<token>/<step>", endpoint="intake_step")
    def step(token, step):
        sme_id, link = _open(token)
        if step not in STEPS:
            abort(404, description="Không có bước này.")
        f = request.form
        if step == "dong-y":
            if not (f.get("data") == "on" and f.get("cic") == "on" and f.get("face") == "on"):
                return _page(sme_id, link, "Bạn cần đồng ý cả ba mục thì mới gửi hồ sơ trực tuyến được. Nếu không đồng ý, bạn có thể làm việc trực tiếp với chuyên viên.", "dong-y", 422)
            IN.update(sme_id, consent=audit._now())
            audit.log("intake_consent", sme_id, {"cic": True, "data_sharing": True, "biometric": True})
        elif not link["consent"]:
            return _page(sme_id, link, "Bạn đọc và đồng ý ở bước 1 trước.", "dong-y", 409)
        elif step == "xac-thuc":
            if link["checks"] >= IN.MAX_CHECKS:
                return _page(sme_id, link, "Bạn đã thử hết số lần cho phép. Bạn vẫn gửi được giấy tờ; chuyên viên sẽ xác thực trực tiếp.", "xac-thuc", 429)
            if not (request.files.get("registration") and request.files["registration"].filename):
                return _page(sme_id, link, "Bạn gửi kèm giấy chứng nhận đăng ký kinh doanh để đối chiếu người đại diện.", "xac-thuc", 422)
            IN.update(sme_id, checks=link["checks"] + 1)
            try:
                VR.check_owner(sme_id)
            except VR.READ_ERRORS as e:
                if VR.outage(e):  # not the owner's fault: the try is given back, and papers can be sent meanwhile
                    IN.update(sme_id, checks=link["checks"], id_down=True)
                return _page(sme_id, audit.get_state(sme_id)["intake"], _vi(e), "xac-thuc", 422)
        elif not audit.get_state(sme_id).get("ekyc") and not link.get("id_down") and link["checks"] < IN.MAX_CHECKS and VR.vnpt_status()["services"]["ekyc"]:
            return _page(sme_id, link, "Bạn xác thực người đại diện ở bước 2 trước.", "xac-thuc", 409)
        elif step == "giay-to":
            if len(link["papers"]) >= IN.MAX_PAPERS:
                return _page(sme_id, link, f"Mỗi liên kết nhận tối đa {IN.MAX_PAPERS} giấy tờ.", "giay-to", 429)
            kind = "statement" if f.get("kind") == "statement" else "invoice"
            try:
                due = date.fromisoformat(f.get("due") or "").isoformat()
            except ValueError:
                due = None
            try:
                got = VR.read_paper(sme_id, kind, due)
            except VR.READ_ERRORS as e:
                return _page(sme_id, link, _vi(e), "giay-to", 422)
            same = lambda x: x["kind"] == got["kind"] and x.get("number") == got.get("number")  # noqa: E731
            IN.update(sme_id, papers=[x for x in link["papers"] if not same(x)] + [got])
        else:
            IN.submit(sme_id)
        return redirect(url_for("intake_page", token=token) + "#" + {"dong-y": "xac-thuc", "xac-thuc": "giay-to", "giay-to": "giay-to", "gui": "top"}[step])

    # ------------------------------------------------------------ UC4
    @app.post("/khach/<token>/phan-hoi", endpoint="owner_reply")
    def reply(token):
        audit.ACTOR.set(IN.OWNER)
        sme_id, rv = audit.find_share(token)
        if not rv:
            return page_model("blocked.html"), 403
        if request.form.get("answer") not in REPLIES:
            abort(422, description="Choose one of the answers")
        IN.reply(sme_id, request.form["answer"], rv["ts"])
        return redirect(url_for("customer_public", token=token) + "#reply")

    @app.post("/case/<sme_id>/reply-seen", endpoint="reply_seen")
    def seen(sme_id):
        rp = audit.get_state(sme_id).get("reply")
        if rp:
            audit.set_extra(sme_id, "reply", {**rp, "seen": {"by": audit.who(), "ts": audit._now()}})
        return redirect(url_for("inbox_page"))

    @app.get("/inbox", endpoint="inbox_page")
    def inbox():
        return page_model("inbox.html", box=summary.inbox(), replies=REPLIES)

    # ------------------------------------------------------------ UC2 on demand, UC3
    @app.post("/runs", endpoint="run_now")
    def run_now():
        runs.run("rm")
        return redirect(url_for("summary_page") + "#runs")

    @app.get("/summary", endpoint="summary_page")
    def summary_page():
        q, mine = request.args.get("q", "").strip()[:80], request.args.get("who") == "mine"
        runs.ensure()
        codes = find_codes(q) or ([f"SYN-SME-{int(q):04d}"] if re.fullmatch(r"\d{1,4}", q) else [])
        one = summary.verdict(codes[0], result_for) if codes and codes[0] in set(repo().cases.index) else None
        return page_model("summary.html", q=q, one=one, el=summary.eligible(result_for), kpi=summary.kpi(current_rm() if mine else None), mine=mine,
                          runs=runs.history()[:8], names=radar.GROUPS)
