"""VERMILION frontend: the RM's web pages. Run: python -m web.app  (http://127.0.0.1:8000)

It holds no data and runs no engine. For every page it asks the backend (BACKEND_URL) for a page model
and renders it with the templates in web/templates. It owns what belongs to the browser:
  - who is signed in: a signed cookie with the RM code (demo sign-in; the real system uses the bank's SSO)
  - form tokens (CSRF), security headers, the optional shared access code (WCF_ACCESS_CODE)
  - static files: CSS, fonts, the small script for charts and the assistant
JSON calls from the browser (/api/...) are passed through to the backend with the RM's code added.
"""
import base64
import hashlib
import hmac
import os
import re
import secrets
import time
from urllib.parse import urlsplit

from flask import Flask, Response, abort, g, redirect, render_template, request, url_for
from itsdangerous import BadSignature, URLSafeTimedSerializer
from markupsafe import Markup
from werkzeug.middleware.proxy_fix import ProxyFix

from . import charts, present, wire
from .client import BackendDown, from_env

app = Flask(__name__)
app.secret_key = os.environ.get("WCF_SECRET_KEY") or secrets.token_urlsafe(32)  # set it in production, or cookies reset on restart
app.config["MAX_CONTENT_LENGTH"] = 12 * 1024 * 1024
FOUR_PHOTOS = {"intake_step": 42 * 1024 * 1024, "vnpt_ekyc": 42 * 1024 * 1024}  # the identity step sends four files of up to 10 MB each
HTTPS = os.environ.get("WCF_COOKIE_SECURE") == "1"
if HTTPS:  # behind one proxy that ends TLS (Render): links sent to customers must say https, and the sign-in delay counts the real visitor
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
    if not os.environ.get("WCF_ACCESS_CODE"):
        app.logger.warning("WCF_ACCESS_CODE is not set: anyone with the address enters as an RM")
_signer = URLSafeTimedSerializer(app.secret_key, salt="wcf-rm")
COOKIE_DAYS = 30
RM_CODE = re.compile(r"^RM\d{3,6}$")
INLINE_JS = 'document.documentElement.className = "js"'  # the one inline script (base.html), allowed by its hash
CSP = ("default-src 'self'; script-src 'self' 'sha256-" + base64.b64encode(hashlib.sha256(INLINE_JS.encode()).digest()).decode() + "'; "
       "style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; media-src 'self' blob:; "
       "frame-ancestors 'none'; form-action 'self'; base-uri 'self'; object-src 'none'")
backend = None


def get_backend():
    global backend
    if backend is None:
        backend = from_env()
    return backend


for k, f in present.FILTERS.items():
    app.add_template_filter(f, k)
app.jinja_env.globals.update(present.GLOBALS)
app.jinja_env.globals.update(balance_chart=charts.balance_chart, flows_chart=charts.flows_chart, starts_chart=charts.starts_chart)


# ---------------------------------------------------------------- who is using the web
def rm_cookie(code):
    return _signer.dumps(code)


def _cookie_rm(raw):
    try:
        rm, ts = _signer.loads(raw or "", max_age=COOKIE_DAYS * 86400, return_timestamp=True)
    except BadSignature:
        return None, None
    if not (isinstance(rm, str) and RM_CODE.match(rm)):
        return None, None
    return rm, time.time() - ts.timestamp()


def current_rm():
    return getattr(g, "new_rm", None) or _cookie_rm(request.cookies.get("rm"))[0]


def csrf_token(cookie=None):
    cookie = cookie or getattr(g, "new_cookie", None) or request.cookies.get("rm")
    return hmac.new(app.secret_key.encode(), f"csrf:{cookie}".encode(), hashlib.sha256).hexdigest()[:40] if cookie else ""


def csrf_field():
    return Markup(f'<input type="hidden" name="csrf_token" value="{csrf_token()}">')


app.jinja_env.globals["csrf_field"] = csrf_field


def access_code():
    return os.environ.get("WCF_ACCESS_CODE") or None


def _local(url, default="/"):
    if not url or not url.startswith("/") or "\\" in url or any(ord(ch) < 32 or ord(ch) == 127 for ch in url):
        return default
    parts = urlsplit(url)
    return default if parts.scheme or parts.netloc or url.startswith("//") else url


def _give_rm():
    a = get_backend().call("POST", "/api/rm/new", json_body={})
    if a.status != 200:
        abort(503, description="The backend could not issue an RM code")
    rm = wire.loads(a.body)["rm"]
    g.new_rm, g.new_cookie = rm, rm_cookie(rm)
    return rm


PUBLIC = (None, "static", "customer_public", "intake_page", "intake_step", "owner_reply", "login", "healthz")


@app.before_request
def _who():
    """Who acts: the RM in the signed cookie, never a name sent in the request body."""
    if request.endpoint in FOUR_PHOTOS:
        request.max_content_length = FOUR_PHOTOS[request.endpoint]
    rm, age = _cookie_rm(request.cookies.get("rm"))
    if rm and age > 86400 and request.method == "GET" and not request.path.startswith("/api/"):
        g.new_cookie = rm_cookie(rm)  # renewed once a day: 30 days count from the last use
    if request.endpoint in PUBLIC:
        return None
    if request.path.startswith("/api/"):
        if not rm:
            return {"error": "RM sign-in required"}, 401
        if request.method == "POST" and not request.is_json:
            return {"error": "Send the data as JSON"}, 415
        return None
    if not rm:
        if access_code():
            return redirect(url_for("login", next=request.full_path if request.method == "GET" else "/"))
        if request.method != "GET":
            abort(400, description="Invalid session: reload the page and try again")
        _give_rm()
    if request.method == "POST" and not hmac.compare_digest(request.form.get("csrf_token", ""), csrf_token(request.cookies.get("rm"))):
        abort(400, description="The form expired or was not sent from this app: reload the page and try again")
    return None


_login_fails = {}


@app.route("/login", methods=["GET", "POST"])
def login():
    """Only used when WCF_ACCESS_CODE is set: the shared code gives this browser the next RM code."""
    nxt = _local(request.values.get("next"), url_for("index"))
    if not access_code() or current_rm():
        return redirect(nxt)
    error = None
    if request.method == "POST":
        who = request.remote_addr or "?"
        n, last = _login_fails.get(who, (0, 0))
        wait = 0 if n < 5 else int(min(900, 30 * 2 ** (n - 5)) - (time.time() - last)) + 1
        if wait > 0:
            return render_template("login.html", next=nxt, error=f"Too many wrong attempts. Try again in {wait} seconds."), 429
        if hmac.compare_digest(request.form.get("code", "").encode(), access_code().encode()):
            _login_fails.pop(who, None)
            _give_rm()
            return redirect(nxt)
        _login_fails[who] = (n + 1, time.time())
        if len(_login_fails) > 10000:
            _login_fails.clear()
        error = "Wrong access code"
    return render_template("login.html", next=nxt, error=error), (401 if error else 200)


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.context_processor
def _defaults():
    """Pages the frontend renders by itself (sign-in, errors) have no page model: neutral values for the frame.
    A page model from the backend overrides all of them."""
    return {"current_rm": current_rm(), "llm": {"provider": "offline"}, "llm_label": "", "open_flags": 0, "DISCLAIMER": "",
            "inbox_n": 0, "vnpt": {"mode": "live", "services": {}, "names": {}}, "_meta": {}, "_revealed": {}}


def _path_only(loc):
    """A redirect from the backend, as a path on this site (the backend may send an absolute URL with its own host)."""
    if not loc:
        return "/"
    p = urlsplit(loc)
    out = p.path + (("?" + p.query) if p.query else "") + (("#" + p.fragment) if p.fragment else "")
    return _local(out, "/")


# ---------------------------------------------------------------- every page and form goes to the backend
PAGES = [  # (rule, endpoint, methods): the same paths and endpoint names as the backend, so url_for() works in templates
    ("/", "index", ["GET"]),
    ("/case/<sme_id>", "case_page", ["GET"]),
    ("/case/<sme_id>/consent", "consent", ["POST"]),
    ("/case/<sme_id>/consent/withdraw", "consent_withdraw", ["POST"]),
    ("/case/<sme_id>/ekyc", "vnpt_ekyc", ["POST"]),
    ("/case/<sme_id>/document", "vnpt_document", ["POST"]),
    ("/case/<sme_id>/voice", "vnpt_voice", ["POST"]),
    ("/case/<sme_id>/note", "evidence_note", ["POST"]),
    ("/case/<sme_id>/evidence", "evidence_decide", ["POST"]),
    ("/case/<sme_id>/whatif", "whatif", ["POST"]),
    ("/case/<sme_id>/today", "set_today", ["POST"]),
    ("/case/<sme_id>/constraints", "constraints", ["POST"]),
    ("/case/<sme_id>/draft", "save_draft", ["POST"]),
    ("/case/<sme_id>/stress", "save_stress", ["POST"]),
    ("/case/<sme_id>/review", "review", ["POST"]),
    ("/case/<sme_id>/profile", "customer_profile", ["GET"]),
    ("/case/<sme_id>/customer", "customer_preview", ["GET"]),
    ("/bulk/review", "bulk_review_form", ["POST"]),
    ("/khach/<token>", "customer_public", ["GET"]),
    ("/khach/<token>/phan-hoi", "owner_reply", ["POST"]),
    ("/ho-so/<token>", "intake_page", ["GET"]),
    ("/ho-so/<token>/<step>", "intake_step", ["POST"]),
    ("/case/<sme_id>/intake", "intake_create", ["POST"]),
    ("/case/<sme_id>/reply-seen", "reply_seen", ["POST"]),
    ("/inbox", "inbox_page", ["GET"]),
    ("/summary", "summary_page", ["GET"]),
    ("/runs", "run_now", ["POST"]),
    ("/flags", "flags_page", ["GET"]),
    ("/flags.csv", "flags_csv", ["GET"]),
    ("/feedback.csv", "feedback_csv", ["GET"]),
    ("/audit", "audit_page", ["GET"]),
    ("/api/cases/<sme_id>/sensitivity", "api_sensitivity", ["GET"]),
    ("/api/<path:rest>", "api_proxy", ["GET", "POST"]),
]
PASS_HEADERS = ("Content-Disposition",)


def forward(**_):
    rm = current_rm()
    files = None
    form = None
    json_body = None
    if request.method == "POST":
        if request.is_json:
            json_body = request.get_json(silent=True)
            if json_body is None:
                return {"error": "Invalid JSON"}, 400
        else:
            form = [(k, v) for k, vs in request.form.lists() for v in vs if k != "csrf_token"]
            files = {}
            for k, fs in request.files.items():
                if fs and fs.filename:
                    files[k] = (fs.filename, fs.read(), fs.mimetype or "application/octet-stream")
    try:
        a = get_backend().call(request.method, request.path, query=request.query_string, rm=rm, json_body=json_body, form=form, files=files or None)
    except BackendDown:
        if request.path.startswith("/api/"):
            return {"error": "The analysis service is not answering. Try again in a minute."}, 503
        return render_template("error.html", code=503, msg="The analysis service is starting or not answering. Try again in a minute."), 503
    if a.headers.get(wire.PAGE_MODEL_HEADER):
        m = wire.loads(a.body)
        return render_template(m["template"], **m["context"]), a.status
    if 300 <= a.status < 400:
        return redirect(_path_only(a.headers.get("Location") or a.headers.get("location")), code=a.status)
    resp = Response(a.body, status=a.status, content_type=a.content_type or "application/json")
    for h in PASS_HEADERS:
        if a.headers.get(h):
            resp.headers[h] = a.headers[h]
    return resp


for rule, endpoint, methods in PAGES:
    app.add_url_rule(rule, endpoint, view_func=forward, methods=methods)


# ---------------------------------------------------------------- after every answer
ONE = re.compile(r"(?<![\d.,])\b1 ((?:data|overdue|open|other|real|sample|ineligible) )?(day|week|month|point|customer|task|case|document|decision|section|item|invoice|sentence|question|buyer|supplier|product|action|check|contradiction)s\b")


@app.after_request
def _singular(resp):
    """English plurals on rendered pages: '1 days' -> '1 day'. Engine text is written for counts above one."""
    if resp.mimetype == "text/html" and not resp.direct_passthrough:
        body = resp.get_data(as_text=True)
        fixed = ONE.sub(lambda m: f"1 {m.group(1) or ''}{m.group(2)}", body)
        if fixed != body:
            resp.set_data(fixed)
    return resp


@app.after_request
def _remember(resp):
    if getattr(g, "new_cookie", None):
        resp.set_cookie("rm", g.new_cookie, max_age=COOKIE_DAYS * 86400, httponly=True, samesite="Lax",
                        secure=request.is_secure or os.environ.get("WCF_COOKIE_SECURE") == "1")
    resp.headers.setdefault("Content-Security-Policy", CSP)
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")  # the customer link carries a secret token
    if HTTPS:
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    if request.endpoint not in ("static",):
        resp.headers.setdefault("Cache-Control", "no-store")
    return resp


def _handler(code):
    def handle(e):
        msg = getattr(e, "description", "")
        if request.path.startswith("/api/"):
            return {"error": msg}, code
        return render_template("error.html", code=code, msg=msg), code
    return handle


for _code in (400, 401, 403, 404, 409, 413, 415, 422, 429, 503):
    app.register_error_handler(_code, _handler(_code))


@app.errorhandler(BackendDown)
def _backend_down(e):
    """The backend is asleep, restarting or unreachable (e.g. while issuing a new RM code)."""
    msg = "The analysis service is starting or not answering. Try again in a minute."
    if request.path.startswith("/api/"):
        return {"error": msg}, 503
    return render_template("error.html", code=503, msg=msg), 503


if __name__ == "__main__":
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", 8000)), debug=False)
