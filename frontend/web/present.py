"""Template filters and helpers: wording and formatting only. Every figure arrives from the backend in the page model."""
import re
from datetime import date, timedelta

from jinja2 import pass_context
from markupsafe import Markup, escape

from . import fmt, labels

MONEY = re.compile(r"VND (-?\d{1,3}(?:,\d{3})+)")
ITEM = re.compile(r" ?\((?:(?:A[PR]|DH|SO)-[A-Z0-9]+-\d+|SYN-(?:INV|BILL)-\d+-\d+|SYN-SO-\d+)\)| (?:(?:A[PR]|DH|SO)-[A-Z0-9]+-\d+|SYN-(?:INV|BILL)-\d+-\d+|SYN-SO-\d+)")


def soft(text, names=None):
    """Engine sentences with short amounts, and product names in place of product codes."""
    text = str(text)
    for code, name in (names or {}).items():
        text = text.replace(code, name)
    text = re.sub(r"(\d\d/\d\d)-(\d\d/\d\d/\d{4})", r"\1 to \2", text)
    return ITEM.sub("", MONEY.sub(lambda m: fmt.vnd(float(m.group(1).replace(",", ""))), text))


def alias(sme_id):
    return f"DN-{sme_id}"


def mask_tax(x):
    s = str(x)
    return s[:3] + "*" * max(0, len(s) - 5) + s[-2:]


def ts(s):
    return f"{s[11:16]} on {fmt.d(s[:10])}"


def nb(s):
    """Keep an amount and its unit on one line in large type."""
    return re.sub(r"VND (?=-?\d)", "VND\u00a0", str(s))


def cap(s):
    return s[:1].upper() + s[1:]


def dm(x):
    return f"{date.fromisoformat(str(x)[:10]):%d/%m}" if x else "–"


def tr(x):
    """Money in a table column headed 'VND m': 5517712000 -> '5,518'. Missing is a dash, zero is 0."""
    if x is None or x != x:
        return Markup('<span class="na" title="No data">—</span>')
    v = round(float(x) / 1e6)
    return ("−" if v < 0 else "") + f"{abs(v):,.0f}"


def fig(facts, key, short=True, tr_=False, **kw):
    """A traced figure: value + tooltip with its source / formula. tr=True: money in millions, for a table column."""
    tr_ = kw.get("tr", tr_)
    f = (facts or {}).get(key)
    if not f:
        return Markup('<span class="na" title="No data">—</span>')
    v, u = f["value"], f["unit"]
    if v is None:
        return Markup(f'<span class="na" title="{escape(f["label"])}: no data">—</span>')
    disp = {"VND": lambda: str(tr(v)) if tr_ else fmt.vnd(v, short), "%": lambda: fmt.pct(v, 2 if "rate" in key else 1), "date": lambda: fmt.d(v),
            "week": lambda: f"week {v}", "weeks": lambda: f"{v} weeks", "days": lambda: f"{v} days", "months": lambda: f"{v} months",
            "x": lambda: f"{v:.2f}x", "points": lambda: str(v)}.get(u, lambda: f"{v} {u}" if u not in ("text", "group") else str(v))()
    tip = f["label"] + (f" | Source: {f['source']}" if f["source"] else "") + (f" | Formula: {f['formula']}" if f["formula"] else "")
    return Markup(f'<span class="fig" tabindex="0" data-tip="{escape(tip)}">{escape(disp)}</span>')


def guide_items(page):
    """What the assistant on the customer page can answer: each answer is lines of the approved page, plus where they sit on it."""
    if not page:
        return []

    def s(x):
        return x if not x or x.endswith(".") else x + "."
    dates = [f"{m['label']}: {fmt.d(m['date'])}." for m in page["milestones"] if m["kind"] != "today"]
    rows = [("Will my account run short of money?", "c-top", [s(page["headline"]), page["situation"]]),
            ("Why might it run short?", "c-gap", [page["why"]] if page["gap"] else []),
            ("What should I do?", "c-advice", [s(page["advice"]), page["advice_sub"], page["reason"], page.get("rm_note") or ""] + [f"{f['label']}: {f['value']}." for f in page["facts"]]),
            ("How much does it cost?", "c-costs", [f"{c['label']}: {fmt.lc(c['text'])}." for c in page["costs"]] + ([page["cheaper"]] if page["costs"] else [])),
            ("What do I need to do, and when?", "c-todo", dates + [s(t) for t in page["todo"]])]
    return [{"q": q, "at": at, "lines": [x for x in lines if x]} for q, at, lines in rows if any(lines)]


@pass_context
def week(ctx, k):
    w1 = (ctx.get("_meta") or {}).get("week1")
    if not isinstance(w1, date):
        return f"week {k}"
    s = w1 + timedelta(days=7 * (int(k) - 1))
    return f"week {k} ({s:%d/%m}–{s + timedelta(days=6):%d/%m/%Y})"


@pass_context
def as_of(ctx):
    return (ctx.get("_meta") or {}).get("as_of")


@pass_context
def rm_name(ctx, code):
    if not code:
        return "Another RM"
    return ((ctx.get("_meta") or {}).get("rm_names") or {}).get(code) or code


@pass_context
def reveal(ctx, text, sme_id=None):
    """RM pages only: the backend sends the real wording of this case's stored note next to its masked form."""
    return (ctx.get("_revealed") or {}).get(text, text)


FILTERS = {"vnd": fmt.vnd, "pct": fmt.pct, "d": fmt.d, "vi": labels.label, "tsbd": labels.collateral_req, "soft": soft, "ts": ts, "nb": nb,
           "lcap": fmt.lc, "cap": cap, "pt": str, "dm": dm, "week": week, "tr": tr, "reveal": reveal}
GLOBALS = {"fig": fig, "guide_items": guide_items, "as_of": as_of, "alias": alias, "rm_name": rm_name, "mask_tax": mask_tax}
