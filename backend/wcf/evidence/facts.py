"""The fixed list of facts the engine accepts, and the checks each must pass. Anything else is dropped."""
import math
import re
from datetime import date

KINDS = {
    "payable": "Supplier bill to pay",
    "receivable": "Buyer invoice to collect",
    "other_receipts": "Buyer receipts at another bank",
    "move": "New payment date",
    "no_orders": "No stock bought on credit for Tet",
}
MAX_FACTS = 40
MAX_VND = 1e12
_ID = re.compile(r"[A-Za-z0-9_-]{1,40}")


def _day(x):
    try:
        return date.fromisoformat(str(x)[:10])
    except ValueError:
        return None


def _money(x):
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or not 0 < x <= MAX_VND:
        return None
    return float(round(x))


def clean_one(raw):
    """One confirmed fact with only known keys and valid values, or None."""
    if not isinstance(raw, dict) or raw.get("kind") not in KINDS or not _ID.fullmatch(str(raw.get("id") or "")):
        return None
    k, out = raw["kind"], {"id": str(raw["id"]), "kind": raw["kind"], "source": str(raw.get("source") or "")[:120]}
    if k == "no_orders":
        return out
    if k == "move":
        d, item = _day(raw.get("date")), str(raw.get("item") or "")
        if d is None or raw.get("side") not in ("supplier", "buyer") or not _ID.fullmatch(item):
            return None
        return {**out, "side": raw["side"], "item": item, "date": d.isoformat()}
    amount = _money(raw.get("amount"))
    if amount is None:
        return None
    out["amount"] = amount
    if k == "other_receipts":
        return out
    d = _day(raw.get("date"))
    if d is None:
        return None
    issued = _day(raw.get("issued"))
    return {**out, "date": d.isoformat(), "issued": issued.isoformat() if issued else None, "number": str(raw.get("number") or "")[:40],
            "party": str(raw.get("party") or "")[:80], "extra": raw.get("extra") is not False, "stock": k == "payable" and raw.get("stock") is True}


def clean(raw):
    out = {}
    for f in raw if isinstance(raw, (list, tuple)) else []:
        c = clean_one(f)
        if c:
            out[c["id"]] = c  # the same document confirmed twice counts once
    return list(out.values())[:MAX_FACTS]
