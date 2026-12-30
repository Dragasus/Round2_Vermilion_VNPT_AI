"""UC1, the owner's own submission: one secret link per case, opened by the RM, used by the business owner.

The link holds the progress only: consent given, identity checked, papers sent. What was read from the papers waits as
proposals for the RM (wcf/evidence); the owner never sees a forecast here. A new link closes the earlier one."""
import secrets
from datetime import datetime, timedelta

from . import audit

OWNER = "Owner (link)"   # who acted, in the log, when it was not an RM
DAYS = 14                # a link stays open this long
MAX_CHECKS = 5           # identity attempts per link: each one costs four VNPT calls
MAX_PAPERS = 10


def create(sme_id):
    now = datetime.now()
    link = {"token": secrets.token_urlsafe(24), "ts": now.isoformat(timespec="seconds"), "by": audit.who(),
            "expires": (now + timedelta(days=DAYS)).isoformat(timespec="seconds"), "consent": None, "checks": 0, "papers": [], "submitted": None}
    audit.set_extra(sme_id, "intake", link)
    audit.log("intake_created", sme_id, {"expires": link["expires"][:10]})
    return link


def find(token):
    """(sme_id, link) for a token that is still open, else (None, None)."""
    if not token or len(token) < 20:
        return None, None
    for sid, s in audit.all_states().items():
        k = s.get("intake") or {}
        if k.get("token") and secrets.compare_digest(k["token"].encode(), token.encode()):
            return (sid, k) if k["expires"] > datetime.now().isoformat() else (None, None)
    return None, None


def update(sme_id, **kw):
    link = {**(audit.get_state(sme_id).get("intake") or {}), **kw}
    if not link.get("token"):
        return link  # closed by a withdrawal while the owner was sending: nothing to update
    return audit.set_extra(sme_id, "intake", link)


def identity_ok(st):
    """The identity check that lets the owner's consent count by itself: a real card, a live face, the same person, and the
    name on the business registration. Anything less goes to the RM, who records the consent after checking."""
    ek = st.get("ekyc") or {}
    return bool(ek.get("passed") and ek.get("representative") == "same")


def submit(sme_id):
    st = audit.get_state(sme_id)
    now = audit._now()
    if identity_ok(st) and not audit.has_consent(sme_id):
        audit.record_consent(sme_id, True, True, OWNER, note="Given by the owner on the submission link, after the identity check.")
    link = update(sme_id, submitted=now)
    audit.log("intake_submitted", sme_id, {"papers": len(link.get("papers") or []), "identity": identity_ok(st)})
    return link


def reply(sme_id, answer, review_ts):
    """UC4: what the owner answers after reading the approved advice."""
    audit.set_extra(sme_id, "reply", {"answer": answer, "ts": audit._now(), "review_ts": review_ts, "seen": None})
    audit.log("owner_replied", sme_id, {"answer": answer})
