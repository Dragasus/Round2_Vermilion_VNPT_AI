"""Which paper to ask for: at most two, each with the reason. No language model."""
from ..fmt import pct
from ..params import P, eval_date, tet_date

STOCK_TRADES = {"phan_phoi_fmcg", "duoc_phan_phoi", "f_and_b", "ban_le_dien_tu", "det_may"}


def stock_season(case):
    """A trade that buys stock on credit, close enough before Tet for the bills to be running now."""
    return case.ma_nganh in STOCK_TRADES and 0 < (tet_date() - eval_date()).days <= P("tet_stock_window_days")


def needs_orders(case, level, facts):
    return level == "account" and stock_season(case) and not any(f["kind"] in ("payable", "no_orders") for f in facts)


def wanted(case, level, facts, mismatch=None):
    """mismatch = relative gap between declared revenue and receipts seen, when above the threshold."""
    out = []
    if needs_orders(case, level, facts):
        out.append({"code": "orders", "upload": "invoice", "title": "Supplier invoices or orders for Tet stock",
                    "why": f"This trade buys stock on credit before Tet ({tet_date():%d/%m/%Y}). The Bank A account shows the payment only on the day it leaves, "
                           "so a shortage cannot be seen yet. The one or two largest orders are enough."})
    if mismatch:
        has = any(f["kind"] == "other_receipts" for f in facts)
        out.append({"code": "statement", "upload": "statement", "title": "Tax returns or sales invoices" if has else "Statement of the customer's account at another bank, 12 months",
                    "why": f"Declared revenue and the buyer receipts seen so far are {pct(mismatch, 0)} apart. No loan is proposed until the gap is explained."})
    return out[:2]
