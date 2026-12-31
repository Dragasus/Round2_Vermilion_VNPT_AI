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
    # only the first number: SmartReader can glue the next line of the page to a value ("1.307.928.600 đ ... v1")
    m = re.search(r"-?\s*(?:\d{1,3}(?: \d{3})+(?![\d.,])|\d[\d.,]*)", str(text))
    if not m:
        return None
    s = re.sub(r"\s", "", m.group()).rstrip(".,")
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


def text_lines(fields: dict[str, Any]) -> list[tuple[str, float | None]]:
    """[(line, confidence)] of a scan answer: fields["lines"] is a list of blocks, each with its lines in `cells`."""
    out = []
    for block in fields.get("lines") or []:
        for c in (block.get("cells") or [block]) if isinstance(block, dict) else [block]:
            text, conf = field_value(c)
            if isinstance(text, str) and text.strip():
                out.append((text.strip(), conf))
    return out


_MONEY = r"(\d{1,3}(?:[.,]\d{3})+|\d+)"
ON_PAPER = {  # field of the invoice endpoint -> how the same value is printed on the paper
    "invoice_number": r"(?<!\w)Số(?:\s+hóa\s+đơn)?(?:\s*\(No\.?\))?\s*:\s*(\d{1,8})(?!\d)",
    "serial": r"(?<!\w)Ký\s+hiệu(?:\s*\([^)]*\))?\s*:\s*(\w{5,8})(?!\w)",
    "total_tax_amount": r"Tiền\s+thuế[^:\d]*:\s*" + _MONEY,
    "general_tax_rates": r"Thuế\s+suất[^:\d]*:?\s*(\d{1,2})\s*%",
    "seller_name": r"^(?:Đơn\s+vị\s+bán\s+hàng|(?:Tên\s+)?người\s+bán)[^:]*:\s*(.+)",
    "buyer_name": r"^(?:Tên\s+)?người\s+mua(?:\s+hàng)?(?:\s*\([^)]*\))?\s*:\s*(.+)",
}
NEEDED = ("invoice_number", "total_tax_amount")  # worth a second reading when the invoice endpoint leaves them empty


def is_empty(v: Any) -> bool:
    return not str(field_value(v)[0] or "").strip()


def fill_from_text(fields: dict[str, Any], lines: list[tuple[str, float | None]]) -> dict[str, Any]:
    """Fields the invoice endpoint left empty, taken from the plain text of the same page. A value already read is never replaced."""
    out = dict(fields)
    for k, pattern in ON_PAPER.items():
        if not is_empty(out.get(k)) and not (k == "general_tax_rates" and parse_vnd(field_value(out[k])[0]) is None):
            continue
        if k == "buyer_name" and not is_empty(out.get("buyer_company_name")):
            continue
        for text, conf in lines:
            m = re.search(pattern, text, re.I)
            if m:
                out[k] = {"text": m.group(1).strip(), "confidence_score": conf}
                break
    return out


def _table_rows(d: dict) -> list[dict[str, Any]]:
    """The item table with details=true: rows[].cells[], each cell with its column's `name`."""
    rows = []
    for r in d.get("rows") or []:
        cells = {c.get("name"): c.get("text") for c in (r.get("cells") or []) if isinstance(c, dict)} if isinstance(r, dict) else {}
        if cells:
            rows.append(cells)
    return rows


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

    table = _table_rows(d)
    if table:
        d = {k: [r.get(k) for r in table] for k in ("Description", "Unit", "Quantity", "Unit_price", "amount")}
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
    if None not in (subtotal, vat, total) and abs(subtotal + vat - total) > max(1.0, 0.005 * total):
        rec["sum_check_ok"] = False  # a digit too many or too few in the total shows here
        rec["needs_review"].append("total_does_not_add_up")
    return rec
