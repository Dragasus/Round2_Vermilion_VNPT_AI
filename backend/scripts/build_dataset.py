"""Build the engine's tables from VERMILION SynthSME (the team's own synthetic data).

    python scripts/build_dataset.py [synthsme_dir] [out_dir]
    defaults: data/synthsme  ->  data/engine   (tables in data/engine/data/*.csv)

SynthSME holds what a bank sees for each SME client (account, 52 weeks of flows, receivables,
bills, recurring costs, loans, monthly P&L). This script reshapes it into the tables the engine
reads and adds the few fields SynthSME does not carry (buyer type, collateral type, credit-file
checklist...), drawn with a fixed seed so every build is identical. The 26-week forecast table is
produced by our own model (wcf/cashflow_model.py), not supplied by anyone.
Nothing here comes from any other dataset.
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from wcf.cashflow_model import H, Tables, account_forecast, buyer_delays, forecast  # noqa: E402

AS_OF = date(2026, 12, 21)
SEED = 2027
HOST = "Bank A"
# How much the bank has seen of a customer's books. "full": receivables and supplier bills are shared (accounting software
# or e-invoices linked). "account": only the Bank A account, so credit purchases stay invisible until the RM asks for the paper.
# A quarter of the customers in stock-holding trades start at "account" (SYN-SME-0540, the demo case, is one of them).
STOCK_TRADES = {"phan_phoi_fmcg", "duoc_phan_phoi", "f_and_b", "ban_le_dien_tu", "det_may"}
ACCOUNT_ONLY_SHARE = 0.25

INDUSTRY = {  # SynthSME label -> (engine code, Vietnamese name)
    "Electronics retail": ("ban_le_dien_tu", "Bán lẻ điện tử"),
    "Agricultural products": ("nong_san", "Nông sản và chế biến"),
    "Food and beverage": ("f_and_b", "Ẩm thực và đồ uống"),
    "Pharmaceutical distribution": ("duoc_phan_phoi", "Phân phối dược phẩm"),
    "Logistics services": ("logistics", "Logistics và vận tải"),
    "FMCG distribution": ("phan_phoi_fmcg", "Phân phối hàng tiêu dùng"),
    "Construction materials": ("xay_dung", "Vật liệu xây dựng"),
    "Garment and textile": ("det_may", "Dệt may"),
}
PROVINCE = {"Binh Duong": "Bình Dương", "Ho Chi Minh City": "Thành phố Hồ Chí Minh", "Nghe An": "Nghệ An", "Bac Ninh": "Bắc Ninh",
            "Hai Phong": "Hải Phòng", "Da Nang": "Đà Nẵng", "Dong Nai": "Đồng Nai", "Ha Noi": "Hà Nội", "Can Tho": "Cần Thơ",
            "Khanh Hoa": "Khánh Hòa"}
# buyer types by industry: (engine code, Vietnamese label), first ones are the larger buyers
BUYERS = {
    "phan_phoi_fmcg": [("sieu_thi", "chuỗi siêu thị"), ("dai_ly_sme", "đại lý")],
    "f_and_b": [("sieu_thi", "chuỗi siêu thị"), ("dai_ly_sme", "đại lý")],
    "duoc_phan_phoi": [("sieu_thi", "nhà thuốc"), ("dai_ly_sme", "đại lý")],
    "ban_le_dien_tu": [("san_tmdt", "sàn thương mại điện tử"), ("dai_ly_sme", "đại lý")],
    "det_may": [("nha_nhap_khau", "nhà nhập khẩu"), ("doanh_nghiep_fdi", "doanh nghiệp FDI")],
    "nong_san": [("nha_may", "nhà máy"), ("nha_nhap_khau", "nhà nhập khẩu")],
    "logistics": [("doanh_nghiep_fdi", "doanh nghiệp FDI"), ("nha_may", "nhà máy")],
    "xay_dung": [("nha_may", "nhà thầu"), ("dai_ly_sme", "đại lý")],
}
ANCHOR = {"sieu_thi", "doanh_nghiep_fdi", "nha_may", "nha_nhap_khau"}
SUPPLIERS = [("nguyen_lieu", "nguyên liệu"), ("bao_bi", "bao bì"), ("thuong_mai", "thương mại")]
PAIN = [  # our pain-point catalogue; codes match the ones wcf/analyze.py raises
    ("P01", "Người mua thanh toán trễ so với điều khoản"),
    ("P02", "Chi phí thực hiện hợp đồng đã ký vượt tiền đang có"),
    ("P03", "Phần lớn công nợ nằm ở chuỗi siêu thị với kỳ hạn dài"),
    ("P04", "Tiền bán hàng còn treo trên sàn thương mại điện tử"),
    ("P05", "Chưa có dự báo dòng tiền theo tuần"),
    ("P06", "Hạn mức hiện hữu đã dùng từ 90% trở lên"),
    ("P07", "Không có tài sản bảo đảm"),
    ("P08", "Hồ sơ tín dụng còn thiếu giấy tờ"),
    ("P09", "Sắp vào vụ thu hoạch, cần vốn theo mùa"),
    ("P10", "Chủ doanh nghiệp đang dùng tiền riêng để bù"),
    ("P11", "Kỳ trả lương rơi đúng tuần bắt đầu thiếu tiền"),
    ("P12", "Có hóa đơn nhà cung cấp đã quá hạn"),
    ("P13", "Đã ký hợp đồng nhưng dự báo vẫn thiếu tiền"),
    ("P14", "Khó so sánh chi phí thật giữa các kênh vốn"),
    ("P15", "Có nợ quá hạn tại tổ chức tín dụng"),
    ("P16", "Biên lợi nhuận gộp không đủ bù chi phí vận hành"),
]


def rng_for(*key) -> np.random.Generator:
    h = int(hashlib.sha256(("|".join(map(str, key)) + f"|{SEED}").encode()).hexdigest()[:12], 16)
    return np.random.default_rng(h)


def iso(d) -> str:
    return d.isoformat() if isinstance(d, date) else str(d)[:10]


def next_day(day: int) -> date:
    d = date(AS_OF.year, AS_OF.month, min(day, 28))
    return d if d >= AS_OF else (date(AS_OF.year + (AS_OF.month == 12), AS_OF.month % 12 + 1, min(day, 28)))


def main(src: Path, out: Path):
    S = pd.read_csv(src / "smes.csv")
    A = pd.read_csv(src / "accounts.csv").set_index("sme_id")
    W = pd.read_csv(src / "bank_flows_weekly.csv")
    AR = pd.read_csv(src / "receivables.csv")
    AP = pd.read_csv(src / "payables.csv")
    C = pd.read_csv(src / "recurring_costs.csv")
    LN = pd.read_csv(src / "loans.csv")
    PL = pd.read_csv(src / "pnl_monthly.csv")
    T = Tables(str(src), AS_OF)
    cat = json.load(open(ROOT / "config" / "catalog.json", encoding="utf-8"))["products"]

    # days from invoice to cash, per customer and per trade (the trade's median stands in when the books are not shared)
    cash_days = {sid: buyer_delays(T.AR[sid])[2] for sid in S.sme_id if sid in T.AR}
    trade_days = {ind: float(np.median([cash_days.get(x, 30.0) for x in g.sme_id])) for ind, g in S.groupby("industry")}

    cases, customers, suppliers, ar_rows, ap_rows, accts, txns, rec_rows, orders, fins, docs, fc_rows, acc_rows = ([] for _ in range(13))
    for s in S.itertuples():
        sid = s.sme_id
        r = rng_for(sid)
        code, nganh = INDUSTRY[s.industry]
        household = s.legal_form == "Household business"
        legal = "Hộ kinh doanh" if household else ("CP" if s.legal_form == "Joint stock company" else ("TNHH MTV" if r.random() < 0.35 else "TNHH"))
        pl = PL[PL.sme_id == sid].sort_values("month")
        rev12, cogs12, opex12 = pl.revenue_vnd.sum(), pl.cogs_vnd.sum(), pl.opex_vnd.sum()
        acc = A.loc[sid]
        loans = LN[LN.sme_id == sid]

        # ---- buyers and receivables
        ar = AR[AR.sme_id == sid].copy()
        btypes = BUYERS[code]
        bnames, bclass = {}, {}
        for j, b in enumerate(sorted(ar.buyer_id.unique()), 1):
            cls, label = btypes[0] if j <= max(1, len(ar.buyer_id.unique()) // 2) else btypes[1]
            bnames[b], bclass[b] = f"Người mua {j:02d} ({label})", cls
        per_buyer = {}
        paid = ar[ar.status == "paid"]
        if len(paid):
            late = (pd.to_datetime(paid.paid_date) - pd.to_datetime(paid.due_date)).dt.days.clip(lower=0)
            per_buyer = late.groupby(paid.buyer_id).mean().to_dict()
            terms = (pd.to_datetime(ar.due_date) - pd.to_datetime(ar.issue_date)).dt.days.groupby(ar.buyer_id).mean().to_dict()
        else:
            terms = {}
        enrolled = (not household) and r.random() < 0.18 and any(bclass[b] in ANCHOR for b in bclass)
        for b in bnames:
            customers.append({"customer_id": b, "ten": bnames[b], "phan_loai": bclass[b], "la_anchor": int(bclass[b] in ANCHOR),
                              "dieu_khoan_ngay": int(round(terms.get(b, 30))),
                              "xac_suat_thu": 0.9 if per_buyer.get(b, 0) > 15 else 0.97, "sme_id": sid})
        confirmed = export_docs = marketplace = 0.0
        for x in ar.itertuples():
            is_paid = x.status == "paid"
            cls = bclass[x.buyer_id]
            exp = 0 if is_paid else int(cls == "nha_nhap_khau")
            conf = 0 if is_paid else int(bool(x.e_invoice) and cls in ANCHOR and x.status == "open")
            delay = per_buyer.get(x.buyer_id, 0)
            expected = x.paid_date if is_paid else iso(max(date.fromisoformat(x.due_date) + timedelta(days=round(delay)), AS_OF + timedelta(days=7)))
            ar_rows.append({"invoice_id": x.invoice_id, "sme_id": sid, "customer_id": x.buyer_id, "ten_khach_hang": bnames[x.buyer_id],
                            "phan_loai_khach": cls, "ngay_hoa_don": x.issue_date, "han_thanh_toan": x.due_date, "ngay_thu_du_kien": expected,
                            "gia_tri_vnd": x.amount_vnd, "da_thu_vnd": x.amount_vnd if is_paid else 0.0, "con_lai_vnd": 0.0 if is_paid else x.amount_vnd,
                            "trang_thai": {"paid": "da_thu", "open": "chua_den_han", "overdue": "qua_han"}[x.status],
                            "xac_nhan_cong_no": conf, "ngoai_te": "VND", "bo_chung_tu_xuat": exp, "gia_tri_ngoai_te": np.nan, "ty_gia_quy_doi": np.nan})
            if not is_paid:
                confirmed += x.amount_vnd * conf
                export_docs += x.amount_vnd * exp
                marketplace += x.amount_vnd * (cls == "san_tmdt")

        # ---- suppliers and bills
        ap = AP[AP.sme_id == sid]
        snames = {}
        for j, sup in enumerate(sorted(ap.supplier_id.unique()), 1):
            grp, label = SUPPLIERS[(j - 1) % 3]
            snames[sup] = f"Nhà cung cấp {j:02d} ({label})"
            suppliers.append({"supplier_id": sup, "ten": snames[sup], "nhom": grp, "sme_id": sid})
        for x in ap.itertuples():
            ap_rows.append({"bill_id": x.bill_id, "sme_id": sid, "supplier_id": x.supplier_id, "ten_nha_cung_cap": snames[x.supplier_id],
                            "ngay_hoa_don": x.issue_date, "han_thanh_toan": x.due_date, "gia_tri_vnd": x.amount_vnd, "da_tra_vnd": 0.0,
                            "con_lai_vnd": x.amount_vnd, "trang_thai": "qua_han" if date.fromisoformat(x.due_date) < AS_OF else "chua_den_han"})

        # ---- recurring costs (engine types) and interest
        cc = C[(C.sme_id == sid) & (C.frequency == "monthly")]
        get = lambda t: float(cc[cc.cost_type == t].amount_vnd.sum())  # noqa: E731
        day = lambda t: int(cc[cc.cost_type == t].day_of_month.iloc[0]) if len(cc[cc.cost_type == t]) else 15  # noqa: E731
        interest_m = float((loans.outstanding_vnd * loans.rate_pa).sum() / 12) + float(acc.overdraft_used_vnd) * 0.11 / 12
        for k, (typ, name, amt, d_) in enumerate([
                ("luong", "Chi lương và bảo hiểm", get("payroll"), day("payroll")),
                ("mat_bang", "Thuê mặt bằng", get("rent and utilities") * 0.7, day("rent and utilities")),
                ("dien_nuoc", "Điện, nước, viễn thông", get("rent and utilities") * 0.3, day("rent and utilities")),
                ("van_hanh", "Vận hành và bán hàng", get("other operating"), day("other operating")),
                ("lai_vay", "Lãi vay hạn mức hiện hữu", interest_m, 25)], 1):
            if typ == "lai_vay" and amt <= 0:
                continue
            rec_rows.append({"expense_id": f"{sid}-E{k}", "sme_id": sid, "loai": typ, "ten": name, "so_tien_moi_ky_vnd": round(amt, -3),
                             "chu_ky": "thang", "ngay_trong_thang": d_, "ngay_thanh_toan_toi": iso(next_day(d_))})

        # ---- bank account and statement lines (from the weekly flows)
        g = W[W.sme_id == sid].sort_values("week_start")
        net_hist = float((g.inflow_vnd - g.outflow_vnd).sum())
        accts.append({"account_id": f"SYN-ACC-{sid[-4:]}", "sme_id": sid, "ngan_hang": HOST, "so_tai_khoan_gia_lap": f"990{sid[-4:]}{int(r.integers(100, 999))}",
                      "loai_tai_khoan": "thanh_toan", "loai_tien": "VND", "ngay_dau_ky": g.week_start.iloc[0],
                      "so_du_dau_ky_vnd": round(max(float(acc.balance_vnd) - net_hist, 0), -3), "so_du_so_sach_vnd": acc.balance_vnd,
                      "so_du_kha_dung_vnd": acc.balance_vnd, "giao_dich_cho_xu_ly_vnd": 0, "ngay_sao_ke": iso(AS_OF - timedelta(days=1)),
                      "ty_gia_quy_doi_minh_hoa": np.nan, "ghi_chu": np.nan})
        monthly_total = sum(x["so_tien_moi_ky_vnd"] for x in rec_rows if x["sme_id"] == sid)
        buyers_l, sups_l = list(bnames.values()) or ["Người mua 01 (đại lý)"], list(snames.values()) or ["Nhà cung cấp 01 (nguyên liệu)"]
        n = 0
        for w in g.itertuples():
            ws = date.fromisoformat(w.week_start)
            n += 1
            b = buyers_l[n % len(buyers_l)]
            txns.append({"txn_id": f"T{sid[-4:]}{n:03d}A", "sme_id": sid, "account_id": f"SYN-ACC-{sid[-4:]}", "ngay": iso(ws + timedelta(days=2)),
                         "huong": "ghi_co", "so_tien_vnd": w.inflow_vnd, "loai": "thu_khach_hang", "doi_tac": b,
                         "noi_dung": f"thu khach hang {b}", "trang_thai": "thanh_cong", "kenh": "chuyen_khoan"})
            fixed = monthly_total if ws.day <= 7 else 0.0
            if fixed:
                txns.append({"txn_id": f"T{sid[-4:]}{n:03d}B", "sme_id": sid, "account_id": f"SYN-ACC-{sid[-4:]}", "ngay": iso(ws + timedelta(days=3)),
                             "huong": "ghi_no", "so_tien_vnd": round(min(fixed, w.outflow_vnd), -3), "loai": "chi_luong", "doi_tac": "Khối lương",
                             "noi_dung": "chi luong Khối lương", "trang_thai": "thanh_cong", "kenh": "chuyen_khoan"})
            rest = max(w.outflow_vnd - fixed, 0)
            if rest:
                sp = sups_l[n % len(sups_l)]
                txns.append({"txn_id": f"T{sid[-4:]}{n:03d}C", "sme_id": sid, "account_id": f"SYN-ACC-{sid[-4:]}", "ngay": iso(ws + timedelta(days=4)),
                             "huong": "ghi_no", "so_tien_vnd": round(rest, -3), "loai": "chi_nha_cung_cap", "doi_tac": sp,
                             "noi_dung": f"chi nha cung cap {sp}", "trang_thai": "thanh_cong", "kenh": "chuyen_khoan"})

        # ---- monthly financials
        for m in pl.itertuples():
            fins.append({"sme_id": sid, "thang": m.month, "doanh_thu_vnd": m.revenue_vnd, "gia_von_vnd": m.cogs_vnd,
                         "chi_phi_van_hanh_vnd": m.opex_vnd, "ebitda_vnd": m.revenue_vnd - m.cogs_vnd - m.opex_vnd})

        # ---- signed orders (some distributors and processors stocking for Tet)
        order_cost = 0.0
        stock = float(ap[ap.purpose == "pre-Tet stock"].amount_vnd.sum())
        if stock > 0 and code in ("phan_phoi_fmcg", "f_and_b", "duoc_phan_phoi", "det_may") and not household and r.random() < 0.5:
            order_cost = round(stock * float(r.uniform(0.6, 0.9)), -6)
            cls, label = btypes[0]
            orders.append({"order_id": f"SYN-SO-{sid[-4:]}", "sme_id": sid, "ten_khach_hang": f"Người mua 01 ({label})", "phan_loai_khach": cls,
                           "ngay_ky": "2026-12-10", "ngay_giao_du_kien": "2027-01-25", "ngay_thu_tien_du_kien": "2027-03-08",
                           # about one order in seven is priced below its cost (a contract that loses money)
                           "gia_tri_hop_dong_vnd": round(order_cost * float(r.uniform(0.85, 0.97) if r.random() < 0.15 else r.uniform(1.15, 1.35)), -6),
                           "chi_phi_thuc_hien_vnd": order_cost,
                           "da_tam_ung_vnd": 0, "trang_thai": "da_ky_chua_giao", "ngoai_te": "VND", "ty_gia_quy_doi": np.nan,
                           "la_nguon_tai_tro_don_hang": 1})

        # ---- credit file checklist
        for ma, ten, have in [("uy_quyen_cic", "Giấy ủy quyền tra cứu CIC", r.random() < 0.9),
                              ("to_khai_thue", "Tờ khai thuế 12 tháng gần nhất", r.random() < 0.9),
                              ("sao_ke", "Sao kê tài khoản thanh toán 12 tháng", True),
                              ("bctc", "Báo cáo tài chính năm gần nhất và số liệu tạm", bool(s.has_audited_statements)),
                              ("dk_hkd" if household else "dk_kd",
                               "Giấy chứng nhận đăng ký hộ kinh doanh" if household else "Giấy chứng nhận đăng ký doanh nghiệp", r.random() < 0.92)]:
            docs.append({"sme_id": sid, "ma_ho_so": ma, "ten_ho_so": ten, "trang_thai": "co_san" if have else "thieu"})

        # ---- collateral, existing lines
        if s.has_collateral:
            tsbd = str(r.choice(["kho_nong_san", "dat_nong_nghiep"])) if code == "nong_san" else str(r.choice(["bat_dong_san", "may_moc", "hang_ton"], p=[0.45, 0.25, 0.30]))
            tsbd_val = round(rev12 * float(r.uniform(0.08, 0.3)), -6)
        else:
            tsbd, tsbd_val = "khong", 0.0
        limit = float(acc.overdraft_limit_vnd) + float(loans[loans.type == "revolving"].outstanding_vnd.sum())
        used = float(acc.overdraft_used_vnd) + float(loans[loans.type == "revolving"].outstanding_vnd.sum())
        debt = float(loans.outstanding_vnd.sum()) + float(acc.overdraft_used_vnd)

        # ---- forecast (our model) and the critical payment date
        f = forecast(T, sid, "learned")
        bal = f.balance
        level = "account" if code in STOCK_TRADES and rng_for(sid, "level").random() < ACCOUNT_ONLY_SHARE else "full"
        for fx, rows_out in [(f, fc_rows), (account_forecast(T, sid, HOST), acc_rows)]:  # both for everyone, so any customer can be run at either level
            b = fx.balance
            for k in range(H):
                ws = AS_OF + timedelta(weeks=k)
                rows_out.append({"sme_id": sid, "tuan": k + 1, "cua_so": "13_tuan_dau" if k < 13 else "tuan_14_den_26",
                                 "ngay_bat_dau": iso(ws), "ngay_ket_thuc": iso(ws + timedelta(days=6)),
                                 "so_du_dau_vnd": round(float(b[k - 1] if k else fx.opening), -3), "thu_ky_vong_vnd": round(float(fx.inflow[k]), -3),
                                 "chi_ky_vong_vnd": round(float(fx.outflow[k]), -3), "so_du_cuoi_vnd": round(float(b[k]), -3),
                                 "so_du_p10_vnd": round(float(fx.p10[k]), -3), "so_du_p90_vnd": round(float(fx.p90[k]), -3)})
        crit = None
        neg = next((k for k in range(H) if bal[k] < 0), None)
        if neg is not None and neg < 8:
            ws = AS_OF + timedelta(weeks=neg)
            due = ap[(pd.to_datetime(ap.due_date) >= pd.Timestamp(ws)) & (pd.to_datetime(ap.due_date) < pd.Timestamp(ws + timedelta(days=7)))]
            crit = due.sort_values("amount_vnd").due_date.iloc[-1] if len(due) else iso(ws + timedelta(days=4))

        opex_m = opex12 / 12
        years = int(s.years_operating)
        cases.append({
            "case_id": f"C-{sid[-4:]}", "sme_id": sid, "ngay_danh_gia": iso(AS_OF), "ten_doanh_nghiep": s.company_alias,
            "ma_so_thue_gia_lap": s.tax_code, "loai_hinh": legal, "ma_nganh": code, "nganh": nganh, "tinh_thanh": PROVINCE.get(s.province, s.province),
            "nam_thanh_lap": AS_OF.year - years, "so_nam_hoat_dong": years, "so_thang_hoat_dong": years * 12 + int(r.integers(0, 12)),
            "pham_vi_tu_van": "chi_ngan_hang" if r.random() < 0.35 else "thi_truong",
            "co_hoa_don_dien_tu": int(ar.e_invoice.mean() > 0.8) if len(ar) else 0, "so_nhan_su": int(s.employees),
            "doanh_thu_12_thang_vnd": rev12, "loi_nhuan_gop_pct": round(1 - cogs12 / rev12, 4) if rev12 else 0,
            "chi_phi_van_hanh_tren_doanh_thu": round(opex12 / rev12, 4) if rev12 else 0, "chi_phi_van_hanh_thang_vnd": round(opex_m, -3),
            "ngan_sach_doanh_thu_thang_vnd": round(rev12 / 12, -3), "tien_kha_dung_vnd": acc.balance_vnd, "so_du_so_sach_vnd": acc.balance_vnd,
            "nhom_no_cic": int(s.cic_group), "no_qua_han": int(s.cic_group >= 3), "ngan_hang_chinh": HOST,
            "du_no_hien_huu_vnd": round(debt, -3), "han_muc_tong_vnd": round(limit, -3), "han_muc_chua_dung_vnd": round(max(limit - used, 0), -3),
            "lai_suat_han_muc_hien_huu": round(float(r.uniform(0.09, 0.12)), 4), "loai_tsbd": tsbd, "gia_tri_tsbd_vnd": tsbd_val,
            "ngay_thu_vu_du_kien": "2027-03-20" if code == "nong_san" else np.nan, "cong_no_xac_nhan_vnd": round(confirmed, -3),
            "doanh_thu_san_cho_ve_vnd": round(marketplace, -3), "chi_phi_don_hang_vnd": order_cost, "chung_tu_xuat_vnd": round(export_docs, -3),
            "co_chuong_trinh_chuoi": int(enrolled), "co_bo_chung_tu_xuat": int(export_docs > 0),
            "muc_du_lieu": level, "so_ngay_thu_tien": round(trade_days[s.industry] if level == "account" else cash_days.get(sid, 30.0)),
            "so_ngay_co_the_tu_xoay": 7 if r.random() < 0.2 else 0, "ngay_chi_trong_yeu": crit if crit else np.nan,
        })

    products = []
    for c in cat:
        products.append({"ma_san_pham": c["code"], "nha_cung_cap": c["provider"], "nhom": c["group"], "ten_san_pham": c["name_vi"], "mo_ta": c["note_vi"],
                         "lai_suat_nam_toi_thieu": c["rate_min"], "lai_suat_nam_toi_da": c["rate_max"], "phi_khoan_vay_pct": c["fee"],
                         "so_ngay_giai_ngan": c["disb_days"], "ky_han_toi_da_ngay": c["tenor_days"], "han_muc_toi_da_vnd": c["cap_vnd"],
                         "ty_le_ung_truoc": c["advance"], "nguon_tai_san": c["source"], "cic_toi_da": c["cic_max"],
                         "so_nam_hoat_dong_toi_thieu": c["years_min"], "doanh_thu_toi_thieu_vnd": c["revenue_min_vnd"], "yeu_cau_tsbd": c["collateral"],
                         "nganh_ap_dung": c["industries"], "yeu_cau_chuong_trinh_scf": c["scf_required"], "pham_vi": c["scope"],
                         "doi_tuong": c["target"], "so_thang_hoat_dong_toi_thieu": c["months_min"], "co_so_lai_suat": c["rate_basis"],
                         "lai_suat_thang_cong_khai": np.nan, "url_tham_chieu": np.nan,
                         "ghi_chu_nguon": "Lãi suất theo hạn mức đã cấp cho từng doanh nghiệp." if c["rate_basis"] == "theo_han_muc_da_cap"
                         else "Lãi suất minh họa do nhóm đặt, không phải biểu phí của ngân hàng nào.",
                         "bieu_phi": "minh_hoa_khong_phai_bieu_phi_chinh_thuc"})

    d = out / "data"
    d.mkdir(parents=True, exist_ok=True)
    tables = {"working_capital_cases": cases, "sme_profiles": cases, "customers": customers, "suppliers": suppliers,
              "accounts_receivable": ar_rows, "accounts_payable": ap_rows, "bank_accounts": accts, "bank_transactions": txns,
              "recurring_expenses": rec_rows, "sales_orders": orders, "monthly_financials": fins, "credit_file_items": docs,
              "weekly_cashflow_forecast": fc_rows, "account_cashflow_forecast": acc_rows, "financing_products": products,
              "pain_points": [{"sme_id": np.nan, "ma_kho_khan": c_, "mo_ta": t, "la_danh_muc": 1} for c_, t in PAIN]}
    for name, rows in tables.items():
        df = pd.DataFrame(rows)
        if name == "sales_orders" and df.empty:
            df = pd.DataFrame(columns=["order_id", "sme_id"])
        df.to_csv(d / f"{name}.csv", index=False, encoding="utf-8")
    json.dump({"name": "VERMILION engine tables built from SynthSME v1", "as_of": iso(AS_OF), "smes": len(cases),
               "forecast": "wcf/cashflow_model.py (learned)", "tables": {k: len(v) for k, v in tables.items()}},
              open(d / "manifest.json", "w"), indent=1)
    print({k: len(v) for k, v in tables.items()})


if __name__ == "__main__":
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "synthsme"
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "data" / "engine"
    main(src, out)
