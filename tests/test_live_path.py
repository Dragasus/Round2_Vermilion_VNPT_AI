"""What only happens with real VNPT services on (VNPT_MODE=live, WCF_LLM_PROVIDER=smartbot): Vietnamese answers, notes read by
SmartBot, calls made together, and a service that is down. No network: the services are replaced or answered by a fake server."""
import asyncio
import io
import time

import httpx
import pytest

from test_use_cases import SME, agree, identify, link, owner, send_paper  # noqa: F401 - owner is a fixture
from vnpt_ai import EKYC, VNPTError
from vnpt_ai.config import Creds
from wcf import audit
from wcf.agent import guard

CTX = {"so_lieu": {"need": {"value": 2365000000, "hien_thi": "VND 2.37bn"}, "factual_deficit": {"value": 2254099000, "hien_thi": "VND 2.25bn"},
                   "min_balance": {"value": -2254099000, "hien_thi": "-VND 2.25bn"}, "buffer": {"value": 110899000, "hien_thi": "VND 111m"},
                   "rec_rate": {"value": 0.0938, "hien_thi": "9.38%"}, "rec_days": {"value": 44, "hien_thi": "44 days"}}, "han": "05/01/2027"}


@pytest.mark.parametrize("text", [
    "Nhu cầu vốn khoảng 2,37 tỷ đồng, đệm an toàn 111 triệu đồng.", "Nhu cầu vốn 2.365.000.000 đồng, lãi suất 9,4%/năm, dùng 44 ngày.",
    "Số dư thấp nhất là âm 2,25 tỷ đồng.", "Vay 2 tỷ 365 triệu trong 44 ngày.", "Trước ngày 5 tháng 1, còn 3 việc cần làm.",
    "Nộp trước ngày 5 tháng 1 năm 2027.", "Đệm an toàn 110.899.000 đồng.", "The need is VND 2,365,000,000 for 44 days."])
def test_right_figures_in_vietnamese_pass(text):
    assert guard.check(text, CTX)["issues"] == []


@pytest.mark.parametrize("text", [
    "Khách cần vay 9,99 tỷ đồng.", "Khách cần vay 5 tỷ.", "Vay 9 tỷ 990 triệu.", "Vay 9.990.000.000.", "Lãi suất chỉ 3,5%/năm.", "Dùng trong 25 ngày.",
    "Nộp trước ngày 20 tháng 3 năm 2027.", "Cần vay hai tỷ rưỡi.", "Vay 3 tỷ rưỡi.", "Mức thiếu thực tế là 2,37 tỷ đồng.", "Nhu cầu vốn là 2,25 tỷ đồng."])
def test_invented_or_misnamed_figures_in_vietnamese_are_blocked(text):
    assert not guard.check(text, CTX)["ok"]


def _smartbot(monkeypatch, answer):
    from vnpt_ai.smartbot import BotReply, SmartBot

    async def ask(self, text, **kw):
        return BotReply(text=answer)
    monkeypatch.setenv("WCF_LLM_PROVIDER", "smartbot")
    for k in ("SMARTBOT_BOT_ID", "SMARTBOT_ACCESS_TOKEN", "SMARTBOT_TOKEN_ID", "SMARTBOT_TOKEN_KEY"):
        monkeypatch.setenv(k, "x")
    monkeypatch.setattr(SmartBot, "ask", ask)


def test_a_note_is_read_by_smartbot(agreed, monkeypatch):
    _smartbot(monkeypatch, '{"dates": [{"side": "supplier", "days": 15, "quote": "lùi 15 ngày"}], "wishes": {}}')
    r = agreed.post("/case/SYN-SME-0040/note", data={"text": "Nhà cung cấp đồng ý cho lùi 15 ngày"})
    assert r.status_code == 302
    p = audit.get_state("SYN-SME-0040")["proposals"]
    assert [(x["kind"], x["side"], x["days"]) for x in p] == [("move", "supplier", 15)]


def test_a_voice_note_goes_from_speech_to_a_proposal(agreed, monkeypatch):
    from vnpt_ai.smartvoice import SmartVoice, Transcript

    async def stt(self, audio):
        return Transcript("Nhà cung cấp đồng ý cho lùi 15 ngày", 0.9, 4.0)
    for k in ("VNPT_ACCESS_TOKEN", "VNPT_TOKEN_ID", "VNPT_TOKEN_KEY"):
        monkeypatch.setenv(k, "x")
    monkeypatch.setattr(SmartVoice, "transcribe", stt)
    _smartbot(monkeypatch, "not json")  # the rules still read the note
    r = agreed.post("/case/SYN-SME-0040/voice", data={"audio": (io.BytesIO(b"RIFF0000WAVE"), "n.wav", "audio/wav")}, content_type="multipart/form-data")
    assert r.status_code == 302 and "voice_error" not in r.headers["Location"]
    assert audit.get_state("SYN-SME-0040")["proposals"][0]["days"] == 15


# ---------------------------------------------------------------- the identity service is down
@pytest.fixture
def down(monkeypatch):
    async def fail(self, *a, **k):
        raise VNPTError("EKYC", "/ai/v1/ocr/id", 401, "IDG-00000401", "quota")
    monkeypatch.setenv("VNPT_MODE", "live")
    for k in ("VNPT_ACCESS_TOKEN", "VNPT_TOKEN_ID", "VNPT_TOKEN_KEY"):
        monkeypatch.setenv(k, "x")
    monkeypatch.setattr(EKYC, "verify_owner", fail)


def test_an_outage_costs_the_owner_no_try_and_does_not_block_the_papers(client, owner, down, monkeypatch):  # noqa: F811
    url = link(client)
    agree(owner, url)
    r = identify(owner, url)
    page = r.get_data(as_text=True)
    assert r.status_code == 422 and "không phải do ảnh" in page and "chụp lại rõ hơn" not in page and "Còn 5 lần" in page
    monkeypatch.setenv("VNPT_MODE", "mock")
    assert send_paper(owner, url).status_code == 302
    assert owner.post(url + "/gui").status_code == 302 and not audit.has_consent(SME)  # not identified: the RM records the consent


async def test_identity_calls_run_together():
    async def handler(req):
        await asyncio.sleep(0.1)
        o = {"hash": "h", "fileType": "jpg"} if req.url.path.endswith("/addFile") else {"liveness": "success", "msg": "MATCH", "name": "A"}
        return httpx.Response(200, json={"message": "IDG-00000000", "object": o})
    async with EKYC(Creds("i", "k", "a"), http=httpx.AsyncClient(transport=httpx.MockTransport(handler))) as ek:
        t = time.perf_counter()
        r = await ek.verify_owner(("f.jpg", b"1"), ("b.jpg", b"2"), ("s.jpg", b"3"))
    assert r.passed and time.perf_counter() - t < 0.5  # seven calls one after another would take 0.7 s


async def test_calls_stop_retrying_at_the_deadline():
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(503, json={"message": "IDG-00000500"})
    async with EKYC(Creds("i", "k", "a"), http=httpx.AsyncClient(transport=httpx.MockTransport(handler)), budget=1.0) as ek:
        with pytest.raises(VNPTError) as e:
            await ek.upload(("a.jpg", b"1"))
    assert len(calls) == 1 and e.value.is_outage
