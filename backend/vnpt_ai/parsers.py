"""Turn SmartReader output into VERMILION records.

SmartReader returns every value as text in Vietnamese format:
"66.336.289 VND", "28/07/2022". With details=true each field is an object
{"text": ..., "confidence_score": ...} instead of a plain string.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

REVIEW_BELOW = 0.80  # fields under this confidence go to the RM to confirm
KEY_FIELDS = ("invoice_number", "issued_date", "seller_tax_code", "grand_total_after_tax")


def parse_vnd(text: Any) -> float | None:
    """'66.336.289 VND' -> 66336289; '1,234,567' -> 1234567; '12,5' -> 12.5; '' -> None."""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    s = re.sub(r"[^\d.,\-]", "", str(text))
    if not re.search(r"\d", s):
        return None
    neg = s.startswith("-")
    s = s.lstrip("-")
    if "." in s and "," in s:
        dec = "." if s.rfind(".") > s.rfind(",") else ","
        thou = "," if dec == "." else "."
        s = s.replace(thou, "").replace(dec, ".")
    elif "." in s or "," in s:
        sep = "." if "." in s else ","
        groups = s.split(sep)
        if len(groups) > 2 or all(len(g) == 3 for g in groups[1:]):
            s = s.replace(sep, "")  # thousands separators
        else:
            s = s.replace(sep, ".")  # decimal mark
    try:
        v = float(s)
    except ValueError:
        return None
    return -v if neg else v


def parse_vn_date(text: Any) -> date | None:
    """'28/07/2022', '28-07-2022', 'Ngày 28 tháng 07 năm 2022' -> date(2022, 7, 28)."""
    if not text:
        return None
    s = str(text)
    m = re.search(r"(\d{1,2})\s*[/\-.]\s*(\d{1,2})\s*[/\-.]\s*(\d{4})", s) or \
        re.search(r"[Nn]gày\s*(\d{1,2})\s*tháng\s*(\d{1,2})\s*năm\s*(\d{4})", s)
    if not m:
        return None
    d, mth, y = (int(x) for x in m.groups())
    try:
        return date(y, mth, d)
    except ValueError:
        return None


def field_value(v: Any) -> tuple[Any, float | None]:
    """Plain value, or (text, confidence) from a details=true field."""
    if isinstance(v, dict) and "text" in v:
        conf = v.get("confidence_score")
        return v.get("text"), float(conf) if conf is not None else None
    return v, None


def invoice_to_record(fields: dict[str, Any]) -> dict[str, Any]:
    """Map a SmartReader VAT invoice (hoa-don-gtgt) to one receivable/payable row plus its lines."""
    vals, confs = {}, {}
    for k, v in fields.items():
        if k == "details":
            continue
        vals[k], c = field_value(v)
        if c is not None:
            confs[k] = c
    d = fields.get("details") or {}

    def col(name: str) -> list:
        v = d.get(name) or []
        if isinstance(v, dict):  # details=true wraps lists as well
            v = v.get("text") or []
        return v if isinstance(v, list) else [v]

    names, units, qty, price, amount = col("Description"), col("Unit"), col("Quantity"), col("Unit_price"), col("amount")
    lines = []
    for i in range(max(len(names), len(amount))):
        lines.append({
            "name": names[i] if i < len(names) else None,
            "unit": units[i] if i < len(units) else None,
            "qty": parse_vnd(qty[i]) if i < len(qty) else None,
            "unit_price": parse_vnd(price[i]) if i < len(price) else None,
            "amount": parse_vnd(amount[i]) if i < len(amount) else None,
        })
    issued = parse_vn_date(vals.get("issued_date"))
    total = parse_vnd(vals.get("grand_total_after_tax"))
    vat = parse_vnd(vals.get("total_tax_amount"))
    subtotal = parse_vnd(vals.get("grand_total_before_tax"))
    if subtotal is None and total is not None and vat is not None:
        subtotal = total - vat
    rate = parse_vnd(vals.get("general_tax_rates"))
    rec = {
        "invoice_number": (vals.get("invoice_number") or None),
        "serial": vals.get("serial") or None,
        "issue_date": issued.isoformat() if issued else None,
        "seller_name": vals.get("seller_name") or vals.get("signed_by") or None,
        "seller_tax_code": vals.get("seller_tax_code") or None,
        "buyer_name": vals.get("buyer_company_name") or vals.get("buyer_name") or None,
        "buyer_tax_code": vals.get("buyer_tax_code") or None,
        "subtotal_vnd": subtotal,
        "vat_rate": rate / 100 if rate is not None and rate > 1 else rate,
        "vat_vnd": vat,
        "total_vnd": total,
        "payment_method": vals.get("payment_method") or None,
        "lines": lines,
    }
    missing = [k for k in KEY_FIELDS if not vals.get(k)]
    low = sorted(k for k, c in confs.items() if c < REVIEW_BELOW)
    rec["needs_review"] = sorted(set(missing) | set(low))
    rec["sum_check_ok"] = None
    if lines and subtotal is not None and all(l["amount"] is not None for l in lines):
        rec["sum_check_ok"] = abs(sum(l["amount"] for l in lines) - subtotal) <= max(1.0, 0.005 * subtotal)
        if not rec["sum_check_ok"]:
            rec["needs_review"].append("lines_do_not_add_up")
    return rec
