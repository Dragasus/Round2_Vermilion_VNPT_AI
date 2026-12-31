"""An RM's note after a visit (typed, or SmartVoice text) -> proposed payment-date changes.

Rules read the common sentences. SmartBot, when configured, reads the rest; its answer is kept only when the days or the date
it gives are written in the note. Which bill or invoice is meant is proposed, never assumed: the RM picks it on screen.
"""
import re
from datetime import date

from ..params import eval_date

SUPPLIER = r"(?:nhà cung cấp|ncc|bên bán|suppliers?)"
BUYER = r"(?:người mua|bên mua|khách|siêu thị|nhà thuốc|đại lý|chuỗi|nhà thầu|nhà máy|nhà nhập khẩu|sàn|buyers?|pharmac\w+|supermarkets?|dealers?)"
PAY = r"(?:trả|thanh toán|chuyển tiền|chuyển khoản|lùi|gia hạn|chậm|trễ|muộn|sớm|pays?|paid|later?|extend\w*|more days)"
DAYS = r"(\d{1,3})\s*(?:ngày|days?)"
DATE = r"(\d{1,2})\s*(?:/|-|\s+tháng\s+)\s*(\d{1,2})(?:\s*(?:/|-|\s+năm\s+)\s*(\d{4}))?"
KIND = {"siêu thị": "supermarket", "nhà thuốc": "pharmacy", "đại lý": "dealer", "nhà thầu": "contractor", "nhà máy": "factory", "nhập khẩu": "importer", "sàn": "marketplace"}


def _date(m):
    d, mth, y = int(m.group(1)), int(m.group(2)), m.group(3)
    try:
        if y:
            return date(int(y), mth, d)
        x = date(eval_date().year, mth, d)
        return x if x >= eval_date() else date(eval_date().year + 1, mth, d)
    except ValueError:
        return None


TOLD = rf"{BUYER}\s+(?:nói|bảo|báo|kể|cho biết|says?|said)\s+(?:rằng\s+|là\s+|that\s+)?(?=(?:the\s+)?(?:{SUPPLIER}|{BUYER}))"  # "khách nói nhà cung cấp ...": the supplier's date


def _clauses(sentence):
    """Speech comes back without full stops: a new clause starts at a party's name once the one before has a party, a payment and a date."""
    start = 0
    for m in re.finditer(rf"{SUPPLIER}|{BUYER}", sentence, re.I):
        before = sentence[start:m.start()].lower()
        if re.search(rf"{SUPPLIER}|{BUYER}", before) and re.search(PAY, before) and (re.search(DATE, before) or re.search(DAYS, before)):
            yield sentence[start:m.start()]
            start = m.start()
    yield sentence[start:]


def parse(text):
    """[{"side", "days" or "date", "hint", "quote"}] from the note."""
    out = []
    for s in (c for x in re.split(r"(?<!\d)[.;\n!?]+|[.;\n!?]+(?!\d)", text or "") for c in _clauses(x)):
        t = re.sub(TOLD, "", s.strip().lower())
        sup, buy = re.search(SUPPLIER, t), re.search(BUYER, t)
        if not (sup or buy) or not re.search(PAY, t):
            continue
        side = "supplier" if sup and (not buy or sup.start() < buy.start()) else "buyer"
        got = {"side": side, "quote": s.strip()[:200], "hint": next((en for vi, en in KIND.items() if vi in t), None)}
        dm, nm = re.search(DATE, t), re.search(DAYS, t)
        when = _date(dm) if dm else None
        if when:
            out.append({**got, "date": when.isoformat()})
        elif nm and 0 < int(nm.group(1)) <= 120:
            early = re.search(r"\b(?:sớm|early|earlier)\b", t)
            out.append({**got, "days": -int(nm.group(1)) if early else int(nm.group(1))})
    return out[:6]


def check(raw, text):
    """Model output reduced to the same shape as parse(). A figure that is not in the note is dropped."""
    nums, out = set(map(int, re.findall(r"\d+", text or ""))), []
    for r in raw if isinstance(raw, list) else []:
        if not isinstance(r, dict) or r.get("side") not in ("supplier", "buyer"):
            continue
        got = {"side": r["side"], "hint": None, "quote": str(r.get("quote") or "")[:200]}
        if not got["quote"] or got["quote"].lower().strip(" .") not in (text or "").lower():
            continue
        days = r.get("days")
        if isinstance(days, int) and not isinstance(days, bool) and 0 < abs(days) <= 120 and abs(days) in nums:
            out.append({**got, "days": days})
            continue
        try:
            d = date.fromisoformat(str(r.get("date") or ""))
        except ValueError:
            continue
        if d.day in nums and d.month in nums:
            out.append({**got, "date": d.isoformat()})
    return out[:6]


def pick(row, items):
    """The bill or invoice proposed for this sentence: the trade named in it first, then the largest. None when there is nothing on file."""
    named = [i for i in items if row.get("hint") and row["hint"] in i["who"].lower()]
    return (named or items or [None])[0]
