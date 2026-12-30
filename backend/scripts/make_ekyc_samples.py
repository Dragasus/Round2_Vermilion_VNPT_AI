"""Sample files for the identity step. No ID card is generated, on purpose: see docs/USE_CASES.md, "Dữ liệu cho eKYC".

    python scripts/make_ekyc_samples.py                                   -> demo/ekyc (placeholders + two registrations), committed
    python scripts/make_ekyc_samples.py --name "HO TEN" --sme SYN-SME-0540 -> runtime/ekyc/registration.pdf, never committed

The second form is for a live VNPT test with a team member's own card: the registration must carry that person's name for
the representative check to pass. It holds a real name, so it goes to runtime/, which git ignores.
MOCK mode reads the outcome from the file name: "fake" on the front, "notlive" or "nomatch" on the selfie."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "synthsme")]
import documents as D  # noqa: E402  (fonts and page helpers)
from PIL import Image, ImageDraw  # noqa: E402

from wcf.data import repo  # noqa: E402

PICTURES = {"front.png": "FRONT OF ID CARD", "back.png": "BACK OF ID CARD", "selfie.png": "SELFIE", "front_fake.png": "FRONT, FAILS: NOT A REAL CARD",
            "selfie_notlive.png": "SELFIE, FAILS: NOT LIVE", "selfie_nomatch.png": "SELFIE, FAILS: OTHER PERSON"}


def placeholder(path, text):
    im = Image.new("RGB", (900, 560), "#e8ecf2")
    d = ImageDraw.Draw(im)
    d.rectangle((20, 20, 880, 540), outline="#8a96a8", width=4)
    d.text((60, 220), text, fill="#1d2b44", font_size=40)
    d.text((60, 290), "Placeholder for MOCK mode. Not an ID document.", fill="#5b6778", font_size=26)
    im.save(path, optimize=True)


def registration(path, sme_id, name):
    c0 = repo().case(sme_id)
    c = D.canvas.Canvas(str(path), pagesize=D.A4)
    D.watermark(c)
    y = D.H - 70
    c.setFont("DVB", 15)
    c.drawCentredString(D.W / 2, y, "GIẤY CHỨNG NHẬN ĐĂNG KÝ DOANH NGHIỆP")
    c.setFont("DV", 10)
    c.drawCentredString(D.W / 2, y - 18, "BẢN GIẢ LẬP ĐỂ THỬ PHẦN MỀM, KHÔNG CÓ GIÁ TRỊ PHÁP LÝ")
    rows = [("Mã số doanh nghiệp", c0.ma_so_thue_gia_lap), ("Tên công ty viết bằng tiếng Việt", f"DOANH NGHIỆP {sme_id} (SYN)"), ("Ngành nghề", c0.nganh),
            ("Tỉnh, thành phố", c0.tinh_thanh), ("Người đại diện theo pháp luật", ""), ("Họ và tên", name), ("Chức danh", "Giám đốc")]
    y -= 60
    for k, v in rows:
        c.setFont("DVB", 10.5)
        c.drawString(50, y, k + (":" if v else ""))
        c.setFont("DV", 10.5)
        c.drawString(250, y, str(v))
        y -= 24
    c.save()


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--name")
    a.add_argument("--sme", default="SYN-SME-0540")
    a = a.parse_args()
    if a.name:
        out = ROOT / "runtime" / "ekyc"
        out.mkdir(parents=True, exist_ok=True)
        registration(out / "registration.pdf", a.sme, a.name.upper())
        print(out / "registration.pdf")
        return
    out = ROOT / "demo" / "ekyc"
    out.mkdir(parents=True, exist_ok=True)
    for f, t in PICTURES.items():
        placeholder(out / f, t)
    truth = ROOT / "demo" / "documents" / "ground_truth.json"
    docs = [x for x in json.loads(truth.read_text(encoding="utf-8")) if x.get("type") != "registration"]
    for f, name in (("registration_SYN-SME-0540.pdf", "NGUYỄN VĂN AN"), ("registration_SYN-SME-0540_other.pdf", "TRẦN THỊ BÌNH")):
        registration(out / f, "SYN-SME-0540", name)
        docs.append({"file": f, "type": "registration", "sme_id": "SYN-SME-0540", "representative": name})
    truth.write_text(json.dumps(docs, ensure_ascii=False, indent=1, default=float), encoding="utf-8", newline="\n")
    print(sorted(p.name for p in out.iterdir()))


if __name__ == "__main__":
    main()
