"""The assistant on the portfolio page: answers about the whole Bank A book without opening a case.

It reads what the Morning Radar shows (wcf/radar.py): totals per group, the call list, counts per industry and per
starting week; and the answers of the results page (wcf/summary.py): who is eligible and this month's work. Customers
appear only by their code (DN-SYN-SME-xxxx), never by name. A product is named only for customers whose consent is
recorded; for the others the answer says that consent is missing.
"""
import re

from ..params import eval_date
from collections import defaultdict

from .. import fmt, radar, summary
from ..privacy import alias

NAMES = {"goi_ngay": "Call today", "hen_lich": "Book a meeting", "hoi_giay_to": "Ask for papers", "xac_minh": "Verify first", "theo_doi": "Monitor", "khong_can": "No funding need"}
from ..data import find_codes
CALL_LIST = 10


def _need(amount, group):
    if amount:
        return fmt.vnd(amount)
    return "need not known before the supplier orders are read" if group == "hoi_giay_to" else "no extra funding needed"


def asked_codes(question):
    return find_codes(question)


def _row(r):
    return {"ma": r["alias"], "nganh": r["nganh"], "nhom": NAMES[r["group"]],
            "thieu_tu": fmt.d(r["first_date"]) if r["first_date"] else None,
            "can": _need(r["need"], r["group"]), "noi_gi_khi_goi": r["reason"]}


def _verdict(v):
    out = {"ma": v["alias"], "ket_luan": v["label"], "ly_do": v["why"], "buoc_tiep": v["next"]}
    if v.get("amount"):
        out.update(san_pham=v["product"], so_tien=fmt.vnd(v["amount"]), nop_truoc=fmt.d(v["submit_by"]) if v["submit_by"] else None)
    return out


def portfolio_context(question=None, result_for=None, rm=None):
    scan = radar.scan()
    rows = scan["rows"]
    by_ind = defaultdict(lambda: {"so_khach": 0, "thieu": 0, "need": 0.0})
    for r in rows:
        x = by_ind[r["nganh"]]
        x["so_khach"] += 1
        x["thieu"] += r["need"] > 0
        x["need"] += r["need"]
    industries = sorted(by_ind.items(), key=lambda kv: -kv[1]["need"])
    found = {r["sme_id"]: r for r in rows}
    codes = asked_codes(question)
    extra = {}
    if result_for:
        el, k = summary.eligible(result_for), summary.kpi()
        extra = {"du_dieu_kien": {"y_nghia": "can be submitted for assessment, not a credit decision", "han_trong_tuan": [_verdict(v) for v in el["week"][:CALL_LIST]],
                                  "han_sau_do": [_verdict(v) for v in el["later"][:CALL_LIST]], "so_khach_chua_dong_y_nhung_co_nhu_cau": el["prescreen_n"], "nhu_cau_cua_ho": fmt.vnd(el["prescreen_need"])},
                 "thang_nay": {"thang": f"{k['month'][5:]}/{k['month'][:4]}", "pham_vi": "all RMs", "so_lieu": {x["label"]: x["n"] for x in k["rows"]}, "nhu_cau_da_duyet_tu_van": fmt.vnd(k["need_approved"])},
                 "ket_luan_khach_duoc_hoi": [_verdict(summary.verdict(c, result_for, found[c])) for c in codes if c in found]}
    return {
        **extra,
        "pham_vi": f"{scan['total']} Bank A business customers, data as of {eval_date():%d/%m/%Y}, 26-week balance forecast",
        "tong": {"so_khach": scan["total"], "so_khach_se_thieu_tien": scan["with_need"], "tong_nhu_cau": fmt.vnd(scan["need"])},
        "nhom": [{"nhom": NAMES[s["group"]], "y_nghia": s["hint"], "so_khach": s["count"],
                  "nhu_cau": _need(s["need"], s["group"])} for s in scan["summary"]],
        "goi_truoc": [_row(r) for r in rows[:CALL_LIST]],
        "theo_nganh": [{"nganh": n, "so_khach": v["so_khach"], "so_khach_se_thieu_tien": v["thieu"], "nhu_cau": fmt.vnd(v["need"])}
                       for n, v in industries],
        "theo_tuan_bat_dau_thieu": [{"tuan_tu": fmt.d(w["start"]), "so_khach": w["count"], "nhu_cau": fmt.vnd(w["need"])}
                                    for w in scan["by_week"][:8] if w["count"]],
        "khach_duoc_hoi": [_row(found[c]) if c in found else {"ma": alias(c), "ghi_chu": "not in the Bank A-only portfolio; open the case to see it"}
                           for c in codes],
        "gioi_han": "No CIC or customer names here. A product appears only for a customer whose consent is recorded.",
    }


def answer(ctx, question):
    """Offline answer from the same context: used when no model is set or the model's answer fails the checks."""
    q = (question or "").lower()
    t, L = ctx["tong"], []
    eligible = re.search(r"đủ điều kiện|du dieu kien|eligib|qualif", q)
    if eligible and ctx.get("ket_luan_khach_duoc_hoi"):
        for v in ctx["ket_luan_khach_duoc_hoi"]:
            L.append(f"{v['ma']}: {fmt.lc(v['ket_luan'])}." + (f" {v['san_pham']}, {v['so_tien']}." if v.get("so_tien") else ""))
            L.append(f"Why: {v['ly_do'].rstrip('.')}. Next: {v['buoc_tiep']}.")
        return "\n".join(L)
    if eligible and ctx.get("du_dieu_kien"):
        e = ctx["du_dieu_kien"]
        for title, rows in (("Eligible to submit, paperwork must start this week:", e["han_trong_tuan"]), ("Eligible to submit, can start later:", e["han_sau_do"])):
            if rows:
                L += [title] + [f"- {v['ma']}: {v['san_pham']}, {v['so_tien']}, submit by {v['nop_truoc'] or 'no fixed date'}" for v in rows]
        L = L or ["No customer with recorded consent is eligible yet."]
        L.append(f"{e['so_khach_chua_dong_y_nhung_co_nhu_cau']} more customers will run short within 8 weeks but have not consented; their need is {e['nhu_cau_cua_ho']}.")
        return "\n".join(L)
    if ctx.get("thang_nay") and re.search(r"\bkpi\b|tháng này|thang nay|this month|kết quả tháng", q):
        m = ctx["thang_nay"]
        L.append(f"Month {m['thang']}, {m['pham_vi']}:")
        L += [f"- {name}: {n}" for name, n in m["so_lieu"].items()]
        L.append(f"Funding need in that advice: {m['nhu_cau_da_duyet_tu_van']}. No target is set, so progress against KPI cannot be given.")
        return "\n".join(L)
    if ctx["khach_duoc_hoi"]:
        for r in ctx["khach_duoc_hoi"]:
            if "ghi_chu" in r:
                L.append(f"{r['ma']}: {r['ghi_chu']}.")
            else:
                L.append(f"{r['ma']} ({r['nganh']}), group {r['nhom'].lower()}: "
                         + (f"short from {r['thieu_tu']}, needs {r['can']}. " if r["thieu_tu"] else r["can"] + ". ") + r["noi_gi_khi_goi"] + ".")
        L.append("Suitable products and CIC: open the case and record the customer's consent to see them.")
        return "\n".join(L)
    if re.search(r"ngành|nganh|lĩnh vực|industr|sector", q):
        L.append("Industries with the largest funding need:")
        L += [f"- {x['nganh']}: {x['so_khach_se_thieu_tien']} of {x['so_khach']} customers will run short, need {x['nhu_cau']}" for x in ctx["theo_nganh"][:5]]
        return "\n".join(L)
    if re.search(r"tuần|tuan|khi nào|bao giờ|thời điểm|week|when|timing", q):
        L.append("Customers starting to run short, by week:")
        L += [f"- Week from {w['tuan_tu']}: {w['so_khach']} customers, need {w['nhu_cau']}" for w in ctx["theo_tuan_bat_dau_thieu"]]
        return "\n".join(L)
    if re.search(r"gọi|goi|ưu tiên|trước|hôm nay|liên hệ|call|priorit|first|today|contact", q):
        L.append("Call the customers who run short soonest first, then those who need the most:")
        L += [f"- {r['ma']} ({r['nganh']}): short from {r['thieu_tu']}, needs {r['can']}" for r in ctx["goi_truoc"][:5] if r["thieu_tu"]]
        L.append("Open each case to see the options and prepare the call.")
        return "\n".join(L)
    L.append(f"{t['so_khach_se_thieu_tien']} of {t['so_khach']} customers will run short in the next 26 weeks, total need {t['tong_nhu_cau']}.")
    L += [f"- {g['nhom']}: {g['so_khach']} customers, {g['nhu_cau']}" for g in ctx["nhom"] if g["so_khach"]]
    L.append("You can ask: who is eligible this week, how is this month, who to call first today, which industry is shortest, or about a customer code such as SYN-SME-0370.")
    return "\n".join(L)
