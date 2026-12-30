"""English wording for the Vietnamese text inside the dataset (VERMILION SynthSME).

Applied once when a table is loaded (wcf/data.py), so every screen, export and prompt reads English.
The dataset files are not changed. Company names are proper names and stay as they are; codes stay codes.
A value with no entry here is shown as it is, so a new dataset never breaks: add the entry when it appears.
"""
import re

INDUSTRY = {
    "Bán lẻ điện tử": "Electronics retail", "Nông sản và chế biến": "Agricultural products",
    "Ẩm thực và đồ uống": "Food and beverage", "Phân phối dược phẩm": "Pharmaceutical distribution",
    "Logistics và vận tải": "Logistics and transport", "Phân phối hàng tiêu dùng": "Consumer goods distribution",
    "Vật liệu xây dựng": "Construction materials", "Dệt may": "Garment and textile",
}
HOUSEHOLD = "Household business"
LEGAL_FORM = {"TNHH MTV": "Single-member LLC", "TNHH": "LLC", "CP": "Joint-stock company", "DNTN": "Private enterprise",
              "Hộ kinh doanh": HOUSEHOLD}
PROVINCE = {
    "Bình Dương": "Binh Duong", "Thành phố Hồ Chí Minh": "Ho Chi Minh City", "Bắc Ninh": "Bac Ninh", "Hà Nội": "Hanoi",
    "Đà Nẵng": "Da Nang", "Đồng Nai": "Dong Nai", "Quảng Ninh": "Quang Ninh", "Đồng Tháp": "Dong Thap", "Long An": "Long An",
    "Khánh Hòa": "Khanh Hoa", "Hưng Yên": "Hung Yen", "An Giang": "An Giang", "Hải Phòng": "Hai Phong", "Lâm Đồng": "Lam Dong",
    "Cần Thơ": "Can Tho", "Nghệ An": "Nghe An",
}
COUNTERPARTY = {
    "Khách hàng siêu thị chuỗi 01": "Supermarket chain buyer 01", "Khách hàng doanh nghiệp FDI 02": "FDI company buyer 02",
    "Khách hàng nhà nhập khẩu 03": "Importer buyer 03", "Khách hàng nhà máy 04": "Factory buyer 04",
    "Khách hàng đại lý 05": "Dealer buyer 05", "Khách hàng sàn thương mại điện tử 01": "E-commerce marketplace buyer 01",
    "Sàn thương mại điện tử - kỳ đối soát": "E-commerce marketplace - settlement cycle",
    "Nhà cung cấp nguyên liệu 01": "Raw material supplier 01", "Nhà cung cấp bao bì 02": "Packaging supplier 02",
    "Nhà phân phối đầu vào 03": "Input distributor 03",
    "Khối lương": "Payroll", "Chủ mặt bằng": "Landlord", "Điện nước": "Utilities", "Chi phí vận hành": "Operating costs",
    "Chủ sở hữu": "Owner",
}
TX_PREFIX = {
    "thu khach hang": "receipt from", "chi nha cung cap": "payment to", "chi luong": "payroll", "chi mat bang": "rent to",
    "chi dien nuoc": "utilities", "chi van hanh khac": "other operating costs", "chi lai vay": "interest to",
    "phi ngan hang": "bank fee", "rut von chu": "owner withdrawal",
}
DOCUMENT = {
    "Giấy chứng nhận đăng ký doanh nghiệp": "Business registration certificate",
    "Giấy ủy quyền tra cứu CIC": "Authorisation to check CIC",
    "Tờ khai thuế 12 tháng gần nhất": "Tax returns, last 12 months",
    "Sao kê tài khoản thanh toán 12 tháng": "Current account statements, 12 months",
    "Báo cáo tài chính năm gần nhất và số liệu tạm": "Latest annual financial statements and interim figures",
    "Giấy chứng nhận đăng ký hộ kinh doanh": "Household business registration certificate",
}
PAIN = {
    "Người mua thanh toán trễ so với điều khoản": "Buyers pay later than the agreed terms",
    "Chi phí thực hiện hợp đồng đã ký vượt tiền đang có": "Cost of signed contracts exceeds the cash on hand",
    "Phần lớn công nợ nằm ở chuỗi siêu thị với kỳ hạn dài": "Most receivables sit with supermarket chains on long terms",
    "Tiền bán hàng còn treo trên sàn thương mại điện tử": "Marketplace sales proceeds still pending",
    "Chưa có dự báo dòng tiền theo tuần": "No weekly cash-flow forecast",
    "Hạn mức hiện hữu đã dùng từ 90% trở lên": "Existing credit line at least 90% used",
    "Không có tài sản bảo đảm": "No collateral",
    "Hồ sơ tín dụng còn thiếu giấy tờ": "Credit file is missing documents",
    "Sắp vào vụ thu hoạch, cần vốn theo mùa": "Harvest ahead: seasonal funding need",
    "Chủ doanh nghiệp đang dùng tiền riêng để bù": "The owner is covering gaps with personal money",
    "Kỳ trả lương rơi đúng tuần bắt đầu thiếu tiền": "Payday falls in the week the shortfall starts",
    "Có hóa đơn nhà cung cấp đã quá hạn": "Overdue supplier invoices",
    "Đã ký hợp đồng nhưng dự báo vẫn thiếu tiền": "Signed contracts but the forecast still runs short",
    "Khó so sánh chi phí thật giữa các kênh vốn": "Hard to compare the true cost of financing channels",
    "Có nợ quá hạn tại tổ chức tín dụng": "Overdue debt at a credit institution",
    "Biên lợi nhuận gộp không đủ bù chi phí vận hành": "Gross margin does not cover operating costs",
}
EXPENSE = {
    "Chi lương và bảo hiểm": "Payroll and insurance", "Thuê mặt bằng": "Rent", "Điện, nước, viễn thông": "Utilities and telecom",
    "Vận hành và bán hàng": "Operations and sales", "Lãi vay hạn mức hiện hữu": "Interest on the existing credit line",
}
def _catalog():
    import json
    from .params import ROOT
    with open(ROOT / "config" / "catalog.json", encoding="utf-8") as f:
        return json.load(f)["products"]


_CAT = _catalog()
PROVIDER = {"Ngân hàng đang cấp hạn mức": "Current bank"}
PRODUCT_NAME = {c["name_vi"]: c["name_en"] for c in _CAT}
PRODUCT_NOTE = {c["note_vi"]: c["note_en"] for c in _CAT}
SOURCE_NOTE = {
    "Lãi suất minh họa do nhóm đặt, không phải biểu phí của ngân hàng nào.":
        "Illustrative rate set by the team, not any bank's price list.",
    "Lãi suất theo hạn mức đã cấp cho từng doanh nghiệp.": "Rate of the line already granted to each business.",
}
OTHER = {"Số dư USD không được tự động cộng vào dự báo VND.": "USD balances are not added to the VND forecast automatically."}

# table -> column -> mapping (or a function)
COLUMNS = {
    "working_capital_cases": {"nganh": INDUSTRY, "loai_hinh": LEGAL_FORM, "tinh_thanh": PROVINCE},
    "sme_profiles": {"nganh": INDUSTRY, "loai_hinh": LEGAL_FORM, "tinh_thanh": PROVINCE},
    "accounts_payable": {"ten_nha_cung_cap": COUNTERPARTY},
    "accounts_receivable": {"ten_khach_hang": COUNTERPARTY},
    "sales_orders": {"ten_khach_hang": COUNTERPARTY},
    "customers": {"ten": COUNTERPARTY},
    "suppliers": {"ten": COUNTERPARTY},
    "bank_transactions": {"doi_tac": COUNTERPARTY, "noi_dung": "tx"},
    "credit_file_items": {"ten_ho_so": DOCUMENT},
    "pain_points": {"mo_ta": PAIN},
    "recurring_expenses": {"ten": EXPENSE},
    "bank_accounts": {"ghi_chu": OTHER},
    "financing_products": {"nha_cung_cap": PROVIDER, "ten_san_pham": PRODUCT_NAME, "mo_ta": PRODUCT_NOTE, "ghi_chu_nguon": SOURCE_NOTE},
}
_TX = re.compile(r"^(" + "|".join(sorted(map(re.escape, TX_PREFIX), key=len, reverse=True)) + r")\s+(.*)$")


BUYER_CLASS = {"chuỗi siêu thị": "supermarket chain", "đại lý": "dealer", "nhà nhập khẩu": "importer",
               "doanh nghiệp FDI": "FDI company", "nhà máy": "factory", "sàn thương mại điện tử": "e-commerce marketplace",
               "nhà thuốc": "pharmacy chain", "nhà thầu": "contractor"}
SUPPLIER_CLASS = {"nguyên liệu": "raw materials", "bao bì": "packaging", "thương mại": "trading"}
_GEN = re.compile(r"^(Người mua|Nhà cung cấp) (\d+) \((.+)\)$")


def counterparty(v):
    """Fixed names first, then the generated ones: 'Người mua 02 (đại lý)' -> 'Buyer 02 (dealer)'."""
    if v in COUNTERPARTY:
        return COUNTERPARTY[v]
    m = _GEN.match(v)
    if not m:
        return v
    who, n, cls = m.groups()
    if who == "Người mua":
        return f"Buyer {n} ({BUYER_CLASS.get(cls, cls)})"
    return f"Supplier {n} ({SUPPLIER_CLASS.get(cls, cls)})"


def tx_text(v):
    """'thu khach hang Khách hàng siêu thị chuỗi 01' -> 'receipt from Supermarket chain buyer 01'."""
    m = _TX.match(str(v))
    if not m:
        return v
    return f"{TX_PREFIX[m.group(1)]} {counterparty(m.group(2))}"


def translate(table, df):
    for col, how in COLUMNS.get(table, {}).items():
        if col not in df.columns:
            continue
        if how == "tx":
            df[col] = df[col].map(lambda v: tx_text(v) if isinstance(v, str) else v)
        else:
            if how is COUNTERPARTY:
                df[col] = df[col].map(lambda v: counterparty(v) if isinstance(v, str) else v)
            else:
                df[col] = df[col].map(lambda v, m=how: m.get(v, v) if isinstance(v, str) else v)
    return df
