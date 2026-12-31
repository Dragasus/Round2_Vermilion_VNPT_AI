"""Another bank's statement (SmartReader scan-table) -> buyer receipts over the last 12 months.

Transfers from the customer's own accounts, loan drawdowns, refunds and interest are not sales, so they are left out and
listed for the RM. The reader accepts `rows` as lists or as cell objects; other layouts give a clear error, not a guess.
"""
import re
import unicodedata
from datetime import timedelta
from html.parser import HTMLParser

from vnpt_ai.parsers import parse_vn_date, parse_vnd

from ..params import eval_date

NOT_SALES = ("noi bo", "cung chu", "tu tai khoan", "giai ngan", "vay", "hoan tien", "hoan tra", "lai tien gui", "gop von", "nop tien mat chu")
HEAD = {"date": ("ngay",), "text": ("noi dung", "dien giai", "mo ta"), "credit": ("ghi co", "tien vao", "phat sinh co"), "debit": ("ghi no", "tien ra", "phat sinh no")}


def plain(s):
    s = unicodedata.normalize("NFD", str(s or "").lower().replace("đ", "d"))
    return re.sub(r"\s+", " ", "".join(ch for ch in s if not unicodedata.combining(ch))).strip()


def _cell(c):
    if isinstance(c, dict):
        c = c.get("text", c.get("value", ""))
    return "" if c is None else str(c)


class _Html(HTMLParser):
    """Rows of the tables in SmartReader's `html`. A cell over n columns takes n places, so the columns stay in line."""

    def __init__(self):
        super().__init__()
        self.rows, self.cell, self.span = [], None, 1

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th"):
            n = str(dict(attrs).get("colspan") or "1")
            self.cell, self.span = "", min(int(n), 20) if n.isdigit() and int(n) else 1

    def handle_data(self, data):
        if self.cell is not None:
            self.cell += data

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None and self.rows:
            self.rows[-1] += [self.cell.strip()] + [""] * (self.span - 1)
            self.cell = None


def _tables(x):
    """Every table in the answer: a list of rows, each a list of cells. The live service gives a table as `html`."""
    if isinstance(x, dict):
        if "<table" in str(x.get("html") or ""):
            p = _Html()
            p.feed(x["html"])
            yield p.rows
            return
        rows = x.get("rows")
        if isinstance(rows, list) and rows and all(isinstance(r, (list, dict)) for r in rows):
            got = [r if isinstance(r, list) else (r.get("cells") or []) for r in rows]
            if any(got):
                yield [[_cell(c) for c in r] for r in got]
                return
        for v in x.values():
            yield from _tables(v)
    elif isinstance(x, list):
        for v in x:
            yield from _tables(v)


def _columns(row):
    cells = [plain(c) for c in row]
    return {k: i for k, words in HEAD.items() for i, c in enumerate(cells) if any(c.startswith(w) or w in c for w in words)}


def read(fields):
    """{"receipts", "left_out", "lines", "skipped": [...], "first", "last"}; ValueError when no table can be used."""
    since, until = eval_date() - timedelta(days=365), eval_date()
    total = left = 0.0
    n, unread, skipped, days = 0, 0, [], []
    found, cols = False, {}
    for t in _tables(fields):
        for row in t:
            head = _columns(row)
            if {"date", "text", "credit"} <= set(head):
                found, cols = True, head
                continue
            if not cols or len(row) <= max(cols["date"], cols["text"], cols["credit"]):
                continue
            raw = row[cols["credit"]]
            amount, day = parse_vnd(raw), parse_vn_date(row[cols["date"]])
            if not amount:
                unread += bool(raw.strip() and raw.strip() not in "-0")
                continue
            if day is None:
                unread += 1
                continue
            if not since <= day <= until:
                continue
            n += 1
            days.append(day)
            text = plain(row[cols["text"]])
            if any(w in text for w in NOT_SALES):
                left += amount
                skipped.append({"date": day.isoformat(), "amount": amount})
            else:
                total += amount
    if not found:
        raise ValueError("No statement table was found: it needs the columns date, description and credit")
    if not n:
        raise ValueError("The statement has no money in during the last 12 months")
    return {"receipts": total, "left_out": left, "lines": n, "unread": unread, "skipped": skipped[:20],
            "first": min(days).isoformat(), "last": max(days).isoformat()}
