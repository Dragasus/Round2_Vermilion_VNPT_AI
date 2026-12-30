"""Confirmed facts -> a view of the customer's tables with those facts in it.

Two starting points (working_capital_cases.muc_du_lieu):
  full     the customer shares receivables and supplier bills: the 26-week forecast already contains them
  account  only the Bank A account is known: the forecast is last year's pattern (cashflow_model.account_forecast), and the
           ledgers read as empty because the bank has not seen them

Effect of each fact:
  payable         one more open bill. Counted as an extra payment in its due week, unless the RM says it is part of the
                  usual purchases. Marked as Tet stock, its sale is expected too: sold evenly over the four weeks before Tet
                  at the customer's gross margin (95% sold), collected after the usual invoice-to-cash days.
  receivable      one more open invoice, counted as an extra receipt in its due week unless it is part of usual sales
  other_receipts  buyer receipts seen on another bank's statement: only the revenue check uses them, not the forecast,
                  because the payments made from that account are not known
  move            a bill or invoice is paid on another date: becomes a move of the forecast (forecast.apply_scenario)
"""
from datetime import date, timedelta

import pandas as pd

from ..data import RepoView
from ..forecast import week_dates, week_of
from ..params import P, eval_date, tet_date
from .facts import clean

SELL_WEEKS, SOLD_SHARE = 4, 0.95
HIDDEN_TABLES = ("accounts_receivable", "accounts_payable", "customers", "sales_orders")
HIDDEN_FIELDS = {"cong_no_xac_nhan_vnd": 0.0, "doanh_thu_san_cho_ve_vnd": 0.0, "chi_phi_don_hang_vnd": 0.0, "chung_tu_xuat_vnd": 0.0,
                 "co_bo_chung_tu_xuat": 0, "ngay_chi_trong_yeu": None}


def data_level(case):
    return "account" if str(case.get("muc_du_lieu", "full")) == "account" else "full"


def _add(df, rows):
    if not rows:
        return df
    new = pd.DataFrame(rows).reindex(columns=df.columns)
    return pd.concat([df, new], ignore_index=True) if len(df) else new


def _status(d):
    return "qua_han" if date.fromisoformat(d) < eval_date() else "chua_den_han"


def _bump(fc, col, week, amount):
    if 1 <= week <= P("horizon_weeks"):
        fc.loc[fc.tuan == week, col] += round(amount, -3)


def _stock_sales(fc, case, amount):
    """Receipts from selling Tet stock (see the module docstring)."""
    margin = min(0.95, max(0.0, float(case.loi_nhuan_gop_pct)))
    lag = round(float(case.get("so_ngay_thu_tien", 30)) / 7)
    for k in range(1, P("horizon_weeks") + 1):
        if 0 < (tet_date() - week_dates(k)[0]).days / 7 <= SELL_WEEKS:
            _bump(fc, "thu_ky_vong_vnd", k + lag, amount / (1 - margin) * SOLD_SHARE / SELL_WEEKS)


def view(base, sme_id, facts=(), level=None):
    """(tables to read, moves from confirmed facts). Without facts, a customer who shares the ledgers reads the stored tables."""
    case, facts = base.case(sme_id), clean(facts)
    level = level or data_level(case)
    if level == "full" and not facts:
        return base, []
    c, tables = case.copy(), {}
    if level == "account":
        for t in HIDDEN_TABLES:
            tables[t] = base.rows(t, sme_id).iloc[0:0]
        for k, v in HIDDEN_FIELDS.items():
            c[k] = v
        fc = base.rows("account_cashflow_forecast", sme_id)
    else:
        fc = base.rows("weekly_cashflow_forecast", sme_id)
    fc = fc.sort_values("tuan").reset_index(drop=True)
    fc[["thu_ky_vong_vnd", "chi_ky_vong_vnd"]] = fc[["thu_ky_vong_vnd", "chi_ky_vong_vnd"]].astype(float)
    bills, invoices, other = [], [], 0.0
    for f in facts:
        if f["kind"] == "payable":
            bills.append({"bill_id": f["id"], "sme_id": sme_id, "supplier_id": f"{sme_id}-DOC", "ten_nha_cung_cap": f["party"] or "Supplier on the document",
                          "ngay_hoa_don": f["issued"] or f["date"], "han_thanh_toan": f["date"], "gia_tri_vnd": f["amount"], "da_tra_vnd": 0.0,
                          "con_lai_vnd": f["amount"], "trang_thai": _status(f["date"])})
            if f["extra"]:
                _bump(fc, "chi_ky_vong_vnd", max(1, week_of(f["date"])), f["amount"])
                if f["stock"]:
                    _stock_sales(fc, case, f["amount"])
        elif f["kind"] == "receivable":
            invoices.append({"invoice_id": f["id"], "sme_id": sme_id, "customer_id": f"{sme_id}-DOC", "ten_khach_hang": f["party"] or "Buyer on the document",
                             "phan_loai_khach": "dai_ly_sme", "ngay_hoa_don": f["issued"] or f["date"], "han_thanh_toan": f["date"], "ngay_thu_du_kien": f["date"],
                             "gia_tri_vnd": f["amount"], "da_thu_vnd": 0.0, "con_lai_vnd": f["amount"], "trang_thai": _status(f["date"]),
                             "xac_nhan_cong_no": 0, "ngoai_te": "VND", "bo_chung_tu_xuat": 0})
            if f["extra"]:
                _bump(fc, "thu_ky_vong_vnd", max(1, week_of(f["date"])), f["amount"])
        elif f["kind"] == "other_receipts":
            other += f["amount"]
    get = lambda t: tables[t] if t in tables else base.rows(t, sme_id)  # noqa: E731
    if bills:
        tables["accounts_payable"] = _add(get("accounts_payable"), bills)
    if invoices:
        tables["accounts_receivable"] = _add(get("accounts_receivable"), invoices)
    bal = float(case.tien_kha_dung_vnd) + (fc.thu_ky_vong_vnd - fc.chi_ky_vong_vnd).cumsum()
    shift = bal - fc.so_du_cuoi_vnd.astype(float)
    for col in ("so_du_cuoi_vnd", "so_du_p10_vnd", "so_du_p90_vnd"):
        fc[col] = fc[col].astype(float) + shift
    fc["so_du_dau_vnd"] = [float(case.tien_kha_dung_vnd), *fc.so_du_cuoi_vnd.iloc[:-1]]
    tables["weekly_cashflow_forecast"] = fc
    c["thu_ngan_hang_khac_vnd"] = other
    if any(b["trang_thai"] != "qua_han" for b in bills):
        c["ngay_chi_trong_yeu"] = _critical(fc, tables["accounts_payable"]) or (None if level == "account" else case.ngay_chi_trong_yeu)
    rv = RepoView(base, sme_id, c, tables)
    return rv, _moves(rv, sme_id, facts)


def _critical(fc, ap):
    """Largest open bill due in the first week the balance is negative (weeks 1-8), as in scripts/build_dataset.py."""
    neg = fc[(fc.so_du_cuoi_vnd < 0) & (fc.tuan <= 8)]
    if neg.empty:
        return None
    due = ap[(ap.con_lai_vnd > 0) & (ap.han_thanh_toan.astype(str).map(lambda d: week_of(d[:10])) == int(neg.tuan.iloc[0]))]
    return str(due.sort_values("con_lai_vnd").han_thanh_toan.iloc[-1])[:10] if len(due) else None


def items(repo, sme_id, side):
    """Open bills (supplier) or invoices (buyer) a payment date can be moved for, largest first."""
    t, key, who, when = (("accounts_payable", "bill_id", "ten_nha_cung_cap", "han_thanh_toan") if side == "supplier"
                         else ("accounts_receivable", "invoice_id", "ten_khach_hang", "ngay_thu_du_kien"))
    df = repo.rows(t, sme_id)
    df = df[df.con_lai_vnd > 0].sort_values("con_lai_vnd", ascending=False)
    return [{"id": str(getattr(r, key)), "who": str(getattr(r, who)), "date": str(getattr(r, when))[:10], "amount": float(r.con_lai_vnd)}
            for r in df.itertuples()]


def _moves(repo, sme_id, facts):
    out = []
    for f in facts:
        if f["kind"] != "move":
            continue
        it = next((i for i in items(repo, sme_id, f["side"]) if i["id"] == f["item"]), None)
        if it is None or f["date"] == it["date"]:
            continue
        a, b = max(1, week_of(it["date"])), max(1, week_of(f["date"]))
        if a > P("horizon_weeks"):
            continue
        d = date.fromisoformat(f["date"])
        who = "Supplier agrees: pay" if f["side"] == "supplier" else "Buyer pays"
        out.append({"direction": "outflow" if f["side"] == "supplier" else "inflow", "amount": it["amount"], "from_week": a, "to_week": b,
                    "to_date": f["date"], "item": it["id"], "label": f"{who} {it['id']} on {d:%d/%m/%Y}"})
    return out


def shift(day, days):
    return (date.fromisoformat(day) + timedelta(days=days)).isoformat()
