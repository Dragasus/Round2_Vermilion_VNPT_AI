"""Real-call smoke test for the VNPT APIs, run on a team machine that has .env.

    python scripts/smoke_vnpt.py reader-invoice  samples/hoa-don-gtgt_sample.pdf
    python scripts/smoke_vnpt.py reader-table    samples/van-ban-hanh-chinh_sample.pdf
    python scripts/smoke_vnpt.py reader-hkd      samples/giay-dang-ky-ho-kinh-doanh_sample.jpg
    python scripts/smoke_vnpt.py ekyc            front.jpg back.jpg selfie.jpg
    python scripts/smoke_vnpt.py voice           samples/eLabs-1.wav
    python scripts/smoke_vnpt.py bot             "Xin chào"

Put the BTC sample files in samples/ first (that folder is not committed).
It prints result codes and a short summary only: no keys, and for eKYC no
personal data. Use the BTC sample files, or an ID card whose owner agreed.
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
except ImportError:
    pass

from vnpt_ai import EKYC, MissingCredentials, SmartBot, SmartReader, SmartVoice, VNPTError, invoice_to_record  # noqa: E402


async def main(cmd: str, args: list[str]) -> int:
    t0 = time.perf_counter()
    try:
        if cmd == "reader-invoice":
            async with SmartReader() as sr:
                ex = await sr.read_invoice(args[0])
            rec = invoice_to_record(ex.fields)
            print("OK invoice", rec["invoice_number"], rec["issue_date"], "total", rec["total_vnd"], "review", rec["needs_review"], "warnings", ex.warnings)
        elif cmd == "reader-table":
            async with SmartReader() as sr:
                ex = await sr.scan_table(args[0])
            print("OK scan-table pages", ex.num_of_pages, "keys", sorted(ex.fields)[:10], "warnings", ex.warnings)
        elif cmd == "reader-hkd":
            async with SmartReader() as sr:
                ex = await sr.household_registration(args[0])
            print("OK household registration fields", sorted(ex.fields), "warnings", ex.warnings)
        elif cmd == "ekyc":
            async with EKYC() as ek:
                r = await ek.verify_owner(*args[:3])
            print("OK eKYC", r)  # repr shows pass flags only
        elif cmd == "voice":
            async with SmartVoice() as sv:
                tr = await sv.transcribe(args[0])
            print("OK STT", f"{tr.audio_seconds}s audio:", tr.text[:200])
        elif cmd == "bot":
            async with SmartBot() as bot:
                r = await bot.ask(args[0] if args else "Xin chào")
            print("OK SmartBot", r.events, "events, handoff", r.handoff, ":", r.text[:300])
        else:
            print(__doc__)
            return 2
    except (VNPTError, MissingCredentials) as e:
        print("FAILED", e)
        return 1
    print(f"time {time.perf_counter() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(asyncio.run(main(sys.argv[1], sys.argv[2:])))
