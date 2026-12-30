"""Synthetic document set for testing SmartReader extraction: invoices and bank statements as PDF,
each with a ground-truth JSON. Every page carries a 'SYNTHETIC SAMPLE - NO LEGAL VALUE' watermark.
Usage: python documents.py <data_dir> <out_dir> [--invoices 30] [--statements 6]"""
import argparse
import json
from pathlib import Path

import pandas as pd
from reportlab.lib.colors import Color, HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

pdfmetrics.registerFont(TTFont("DV", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"))
pdfmetrics.registerFont(TTFont("DVB", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"))
W, H = A4
ITEMS = {
    "FMCG distribution": ["Nước giải khát thùng 24 lon", "Bánh quy hộp 400g", "Dầu ăn chai 1L", "Mì gói thùng 30 gói"],
    "Pharmaceutical distribution": ["Vitamin C 500mg hộp 100 viên", "Khẩu trang y tế hộp 50 cái", "Siro ho chai 100ml"],
    "Food and beverage": ["Suất ăn công nghiệp", "Cà phê rang xay 500g", "Bánh trung thu hộp"],
    "Construction materials": ["Xi măng bao 50kg", "Thép cuộn D8 (tấn)", "Gạch ốp lát thùng"],
    "Garment and textile": ["Áo sơ mi nam", "Vải cotton (mét)", "Quần âu nữ"],
    "Agricultural products": ["Gạo ST25 bao 25kg", "Cà phê nhân (tấn)", "Hạt điều rang muối thùng"],
    "Electronics retail": ["Tai nghe không dây", "Sạc dự phòng 20.000mAh", "Loa bluetooth"],
    "Logistics services": ["Cước vận chuyển nội địa (chuyến)", "Phí lưu kho (pallet/tháng)", "Phí bốc xếp"],
}


def vnd(x):
    return f"{int(round(x)):,}".replace(",", ".")


def watermark(c):
    c.saveState()
    c.setFont("DVB", 34)
    c.setFillColor(Color(0.85, 0.1, 0.1, alpha=0.13))
    c.translate(W / 2, H / 2)
    c.rotate(35)
    c.drawCentredString(0, 0, "MẪU GIẢ LẬP – KHÔNG CÓ GIÁ TRỊ PHÁP LÝ")
    c.restoreState()


def invoice(path, inv, sme, buyer_alias, items):
    c = canvas.Canvas(str(path), pagesize=A4)
    watermark(c)
    c.setFont("DVB", 15)
    c.drawCentredString(W / 2, H - 60, "HÓA ĐƠN GIÁ TRỊ GIA TĂNG")
    c.setFont("DV", 9)
    c.drawCentredString(W / 2, H - 75, "(Hóa đơn điện tử – bản thể hiện giả lập phục vụ kiểm thử OCR)")
    c.drawString(40, H - 100, f"Ký hiệu: 1C26SYN    Số: {inv['number']}")
    c.drawRightString(W - 40, H - 100, f"Ngày {inv['date'][8:10]} tháng {inv['date'][5:7]} năm {inv['date'][:4]}")
    y = H - 130
    for lbl, val in [("Đơn vị bán hàng", sme["company_alias"]), ("Mã số thuế", sme["tax_code"]),
                     ("Địa chỉ", f"{sme['province']}, Việt Nam"), ("Người mua", buyer_alias),
                     ("Mã số thuế người mua", inv["buyer_tax_code"]), ("Hình thức thanh toán", "Chuyển khoản"),
                     ("Hạn thanh toán", inv["due_date"])]:
        c.setFont("DVB", 9.5)
        c.drawString(40, y, f"{lbl}:")
        c.setFont("DV", 9.5)
        c.drawString(175, y, str(val))
        y -= 16
    y -= 8
    cols = [40, 65, 300, 350, 420, 490]
    c.setFillColor(HexColor("#E8F1FB"))
    c.rect(38, y - 4, W - 76, 18, stroke=0, fill=1)
    c.setFillColor(HexColor("#1B2A3A"))
    c.setFont("DVB", 9)
    for x, t in zip(cols, ["STT", "Tên hàng hóa, dịch vụ", "ĐVT", "Số lượng", "Đơn giá", "Thành tiền"]):
        c.drawString(x, y, t)
    c.setFont("DV", 9)
    for k, it in enumerate(items, 1):
        y -= 18
        for x, t in zip(cols, [str(k), it["name"], it["unit"], str(it["qty"]), vnd(it["price"]), vnd(it["amount"])]):
            c.drawString(x, y, t)
    y -= 30
    for lbl, val in [("Cộng tiền hàng", inv["subtotal"]), (f"Thuế suất GTGT {int(inv['vat_rate'] * 100)}% – Tiền thuế", inv["vat"]),
                     ("Tổng cộng tiền thanh toán", inv["total"])]:
        c.setFont("DVB" if "Tổng" in lbl else "DV", 10)
        c.drawString(300, y, lbl + ":")
        c.drawRightString(W - 40, y, vnd(val) + " đ")
        y -= 16
    c.setFont("DV", 8)
    c.drawString(40, 50, "Dữ liệu do nhóm VERMILION tự sinh (VERMILION SynthSME v1). Không phải hóa đơn thật.")
    c.save()


def statement(path, sme, acc, weeks):
    c = canvas.Canvas(str(path), pagesize=A4)
    watermark(c)
    c.setFont("DVB", 14)
    c.drawString(40, H - 60, "SAO KÊ TÀI KHOẢN (GIẢ LẬP) – BANK A")
    c.setFont("DV", 9.5)
    c.drawString(40, H - 80, f"Chủ tài khoản: {sme['company_alias']}    Số tài khoản: {acc}")
    c.drawString(40, H - 95, f"Kỳ sao kê: {weeks[0]['week_start']} đến {weeks[-1]['week_start']} (tổng hợp theo tuần)")
    y = H - 125
    c.setFont("DVB", 9)
    for x, t in zip([40, 160, 300, 440], ["Tuần bắt đầu", "Tiền vào (VND)", "Tiền ra (VND)", "Số giao dịch"]):
        c.drawString(x, y, t)
    c.setFont("DV", 9)
    for w in weeks:
        y -= 16
        for x, t in zip([40, 160, 300, 440], [w["week_start"], vnd(w["inflow_vnd"]), vnd(w["outflow_vnd"]), str(w["transactions"])]):
            c.drawString(x, y, t)
    c.setFont("DV", 8)
    c.drawString(40, 50, "Dữ liệu do nhóm VERMILION tự sinh (VERMILION SynthSME v1). Không phải sao kê thật.")
    c.save()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("data")
    ap.add_argument("out")
    ap.add_argument("--invoices", type=int, default=30)
    ap.add_argument("--statements", type=int, default=6)
    ap.add_argument("--demo", default="", help="comma-separated SME ids that also get two invoices each")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    S = pd.read_csv(f"{a.data}/smes.csv").set_index("sme_id")
    AR = pd.read_csv(f"{a.data}/receivables.csv")
    WK = pd.read_csv(f"{a.data}/bank_flows_weekly.csv")
    ACC = pd.read_csv(f"{a.data}/accounts.csv").set_index("sme_id")
    import numpy as np
    rng = np.random.default_rng(7)
    picks = AR[(AR.status != "paid") & (AR.e_invoice)].sample(a.invoices, random_state=11)
    truth = []
    for n, (_, inv) in enumerate(picks.iterrows(), 1):
        sme = S.loc[inv.sme_id]
        names = ITEMS[sme.industry]
        k = int(rng.integers(1, min(4, len(names)) + 1))
        vat_rate = 0.08 if rng.random() < 0.5 else 0.10
        subtotal = inv.amount_vnd / (1 + vat_rate)
        weights = rng.dirichlet(np.ones(k))
        items = []
        for nm, wgt in zip(rng.choice(names, k, replace=False), weights):
            amt = round(subtotal * wgt, -3)
            qty = int(rng.integers(5, 400))
            items.append({"name": str(nm), "unit": "đơn vị", "qty": qty, "price": round(amt / qty), "amount": amt})
        sub = sum(i["amount"] for i in items)
        rec = {"file": f"invoice_{n:02d}.pdf", "type": "invoice", "number": f"{int(rng.integers(1000, 99999)):08d}",
               "date": inv.issue_date, "due_date": inv.due_date, "seller": sme.company_alias, "seller_tax_code": sme.tax_code,
               "buyer": f"Khách hàng {inv.buyer_id[-2:]} của {inv.sme_id} (SYN)", "buyer_tax_code": f"SYN{int(rng.integers(10**8, 10**9))}",
               "items": items, "subtotal": sub, "vat_rate": vat_rate, "vat": round(sub * vat_rate), "total": sub + round(sub * vat_rate),
               "source_invoice_id": inv.invoice_id}
        invoice(out / rec["file"], rec, sme, rec["buyer"], items)
        truth.append(rec)
    for n, sid in enumerate(rng.choice(S.index, a.statements, replace=False), 1):
        weeks = WK[WK.sme_id == sid].tail(12).to_dict("records")
        acc = ACC.loc[sid].account_id
        rec = {"file": f"statement_{n:02d}.pdf", "type": "bank_statement", "sme_id": sid, "account": acc,
               "weeks": [{k: w[k] for k in ("week_start", "inflow_vnd", "outflow_vnd", "transactions")} for w in weeks]}
        statement(out / rec["file"], S.loc[sid], acc, rec["weeks"])
        truth.append(rec)
    # two extra invoices for each demo company, so every demo case has a document to read with SmartReader
    drng = np.random.default_rng(13)
    for sid in [x for x in (a.demo or "").split(",") if x]:
        own = AR[(AR.sme_id == sid) & (AR.status != "paid") & (AR.e_invoice)].sort_values("amount_vnd", ascending=False).head(2)
        for n, (_, inv) in enumerate(own.iterrows(), 1):
            sme = S.loc[sid]
            names = ITEMS[sme.industry]
            k = int(drng.integers(1, min(4, len(names)) + 1))
            vat_rate = 0.08 if drng.random() < 0.5 else 0.10
            subtotal = inv.amount_vnd / (1 + vat_rate)
            items = []
            for nm, wgt in zip(drng.choice(names, k, replace=False), drng.dirichlet(np.ones(k))):
                amt = round(subtotal * wgt, -3)
                qty = int(drng.integers(5, 400))
                items.append({"name": str(nm), "unit": "đơn vị", "qty": qty, "price": round(amt / qty), "amount": amt})
            sub = sum(i["amount"] for i in items)
            rec = {"file": f"demo_{sid}_{n}.pdf", "type": "invoice", "number": f"{int(drng.integers(1000, 99999)):08d}",
                   "date": inv.issue_date, "due_date": inv.due_date, "seller": sme.company_alias, "seller_tax_code": sme.tax_code,
                   "buyer": f"Khách hàng {inv.buyer_id[-2:]} của {sid} (SYN)", "buyer_tax_code": f"SYN{int(drng.integers(10**8, 10**9))}",
                   "items": items, "subtotal": sub, "vat_rate": vat_rate, "vat": round(sub * vat_rate), "total": sub + round(sub * vat_rate),
                   "source_invoice_id": inv.invoice_id}
            invoice(out / rec["file"], rec, sme, rec["buyer"], items)
            truth.append(rec)
    (out / "ground_truth.json").write_text(json.dumps(truth, ensure_ascii=False, indent=1, default=float))
    print(len(truth), "documents")


if __name__ == "__main__":
    main()
