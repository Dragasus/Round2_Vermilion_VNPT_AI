"""VNPT AI services in the app: eKYC at consent, SmartReader invoices, SmartVoice notes, SmartBot as the language model.

VNPT_MODE=mock answers from canned results (labelled MOCK on screen), so these tests run without keys or network.
The real HTTP calls are tested in tests/test_vnpt_ai.py against a fake VNPT server."""
import io
import json
from pathlib import Path

import pytest

from wcf import audit

DOCS = Path(__file__).resolve().parents[1] / "backend" / "demo" / "documents"  # committed sample invoices
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


@pytest.fixture
def mock(monkeypatch):
    monkeypatch.setenv("VNPT_MODE", "mock")


def _img(name):
    return (io.BytesIO(PNG), name, "image/png")


# ---------------------------------------------------------------- status and "not configured"
def test_without_keys_every_form_says_so_and_nothing_breaks(agreed, monkeypatch):
    for k in ("VNPT_ACCESS_TOKEN", "VNPT_TOKEN_ID", "VNPT_TOKEN_KEY", "EKYC_ACCESS_TOKEN", "SMARTREADER_ACCESS_TOKEN", "SMARTVOICE_ACCESS_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    html = agreed.get("/case/SYN-SME-0040").get_data(as_text=True)
    assert "SmartReader is not configured" in html and "SmartVoice is not configured" in html
    assert agreed.get("/api/vnpt/status").get_json()["services"]["smartreader"] is False
    r = agreed.post("/case/SYN-SME-0040/document", data={"file": (io.BytesIO(b"%PDF-1.4"), "x.pdf", "application/pdf")},
                    content_type="multipart/form-data")
    assert r.status_code == 302 and "doc_error=" in r.headers["Location"]
    page = agreed.get(r.headers["Location"]).get_data(as_text=True)
    assert "not configured on the server" in page


def test_status_names_services_never_keys(client, monkeypatch, mock):
    monkeypatch.setenv("VNPT_TOKEN_KEY", "super-secret-value")
    j = client.get("/api/vnpt/status").get_json()
    assert j["mode"] == "mock" and all(j["services"][k] for k in ("ekyc", "smartreader", "smartvoice"))
    assert "super-secret-value" not in json.dumps(j)


# ---------------------------------------------------------------- eKYC at the consent step
def test_ekyc_keeps_only_a_masked_summary(client, mock, tmp_path):
    html = client.get("/case/SYN-SME-0040").get_data(as_text=True)
    assert "Check the owner’s identity" in html and "VNPT eKYC" in html
    r = client.post("/case/SYN-SME-0040/ekyc", data={"front": _img("front.png"), "back": _img("back.png"), "selfie": _img("me.png")},
                    content_type="multipart/form-data")
    assert r.status_code == 302
    ek = audit.get_state("SYN-SME-0040")["ekyc"]
    assert ek["passed"] and ek["face_match"] and ek["mode"] == "mock"
    assert ek["name"] == "NGUYEN V** AN" and ek["id"] == "079******234"  # never the full name or ID number
    page = client.get("/case/SYN-SME-0040").get_data(as_text=True)
    assert "Identity confirmed" in page and "mock answer" in page
    assert not [p for p in tmp_path.rglob("*") if p.suffix.lower() in (".png", ".jpg", ".jpeg")]  # images are never written
    line = json.dumps(audit.read_log("SYN-SME-0040"))
    assert "ekyc_checked" in line and "NGUYEN" not in line and "079200001234" not in line


def test_ekyc_needs_all_three_photos(client, mock):
    r = client.post("/case/SYN-SME-0040/ekyc", data={"front": _img("front.png")}, content_type="multipart/form-data")
    assert r.status_code == 422 and "back of the ID card" in r.get_data(as_text=True)
    assert "ekyc" not in audit.get_state("SYN-SME-0040")


def test_ekyc_does_not_record_consent(client, mock):
    client.post("/case/SYN-SME-0040/ekyc", data={"front": _img("f.png"), "back": _img("b.png"), "selfie": _img("s.png")},
                content_type="multipart/form-data")
    assert not audit.has_consent("SYN-SME-0040")  # the RM still records the customer's consent


# ---------------------------------------------------------------- SmartReader: an invoice matched against the ledger
def test_invoice_is_read_and_matched_to_the_receivable(agreed, mock):
    truth = {d["file"]: d for d in json.loads((DOCS / "ground_truth.json").read_text(encoding="utf-8"))}["demo_SYN-SME-0040_1.pdf"]
    pdf = (DOCS / "demo_SYN-SME-0040_1.pdf").read_bytes()
    r = agreed.post("/case/SYN-SME-0040/document", data={"file": (io.BytesIO(pdf), "demo_SYN-SME-0040_1.pdf", "application/pdf")},
                    content_type="multipart/form-data")
    assert r.status_code == 302 and r.headers["Location"].endswith("#papers")
    d = audit.get_state("SYN-SME-0040")["documents"][-1]
    assert d["number"] == truth["number"] and d["total"] == pytest.approx(truth["total"])
    assert d["match"]["status"] == "matched" and d["match"]["id"] == truth["source_invoice_id"]
    assert d["needs_review"] == [] and d["sum_ok"]
    html = agreed.get("/case/SYN-SME-0040").get_data(as_text=True)
    assert "Papers read so far" in html and truth["number"] in html and "Matches " in html


def test_reading_a_document_never_changes_the_forecast_or_the_approval(agreed, mock):
    import stack
    before = stack.result_for("SYN-SME-0040")["forecast"]["need"]
    assert agreed.post("/api/cases/SYN-SME-0040/review", json={"status": "approved"}).status_code == 200
    pdf = (DOCS / "demo_SYN-SME-0040_2.pdf").read_bytes()
    agreed.post("/case/SYN-SME-0040/document", data={"file": (io.BytesIO(pdf), "demo_SYN-SME-0040_2.pdf", "application/pdf")},
                content_type="multipart/form-data")
    assert stack.result_for("SYN-SME-0040")["forecast"]["need"] == before
    assert audit.get_state("SYN-SME-0040")["review"]["status"] == "approved"


def test_an_invoice_of_another_company_is_not_matched():
    from api.vnpt_routes import match_invoice
    m = match_invoice("SYN-SME-0040", {"seller_tax_code": "SYN000000000", "buyer_tax_code": "SYN111111111", "total_vnd": 1e6, "issue_date": "2026-11-01"})
    assert m["status"] == "other_party"
    own = __import__("wcf.data", fromlist=["repo"]).repo().case("SYN-SME-0040").ma_so_thue_gia_lap
    m = match_invoice("SYN-SME-0040", {"seller_tax_code": own, "total_vnd": 123_456_789, "issue_date": "2026-11-01"})
    assert m["status"] == "not_in_ledger" and "ask the customer" in m["text"]


def test_document_upload_needs_consent(client, mock):
    r = client.post("/case/SYN-SME-0040/document", data={"file": (io.BytesIO(b"%PDF"), "x.pdf", "application/pdf")},
                    content_type="multipart/form-data")
    assert r.status_code == 409


def test_document_must_be_a_pdf_or_photo(agreed, mock):
    r = agreed.post("/case/SYN-SME-0040/document", data={"file": (io.BytesIO(b"MZ"), "tool.exe", "application/octet-stream")},
                    content_type="multipart/form-data")
    assert r.status_code == 302 and "PDF" in agreed.get(r.headers["Location"]).get_data(as_text=True)


# ---------------------------------------------------------------- SmartVoice: the RM's note becomes proposals
def test_voice_note_waits_for_the_rm_then_withdraws_an_approval(agreed, mock):
    from webutil import khach
    assert agreed.post("/api/cases/SYN-SME-0040/review", json={"status": "approved"}).status_code == 200
    r = agreed.post("/case/SYN-SME-0040/voice", data={"audio": (io.BytesIO(b"RIFF0000WAVE"), "note.wav", "audio/wav")},
                    content_type="multipart/form-data")
    assert r.status_code == 302
    props = {p["kind"]: p for p in audit.get_state("SYN-SME-0040")["proposals"]}
    assert set(props) == {"move", "prefs"} and "prefs" not in audit.get_scenario("SYN-SME-0040")
    assert agreed.get(khach("SYN-SME-0040")).status_code == 200   # a proposal changes nothing
    agreed.post("/case/SYN-SME-0040/evidence", data={"action": "confirm", "id": "WISHES"})
    prefs = audit.get_scenario("SYN-SME-0040")["prefs"]
    assert prefs == {"max_disb_days": 9}
    assert agreed.get(khach("SYN-SME-0040")).status_code == 403   # new figures: the approval is withdrawn
    v = audit.get_state("SYN-SME-0040")["voice"]
    assert v["mode"] == "mock" and v["found"]
    assert "Last voice note" in agreed.get("/case/SYN-SME-0040").get_data(as_text=True)


def test_voice_note_must_be_audio(agreed, mock):
    r = agreed.post("/case/SYN-SME-0040/voice", data={"audio": (io.BytesIO(b"x"), "note.txt", "text/plain")},
                    content_type="multipart/form-data")
    assert r.status_code == 302 and "voice_error" in r.headers["Location"]
    assert "prefs" not in audit.get_scenario("SYN-SME-0040")


# ---------------------------------------------------------------- SmartBot as the language model
def test_smartbot_answer_passes_through_the_guard(monkeypatch):
    from vnpt_ai.smartbot import BotReply, SmartBot
    from wcf.agent import llm
    seen = {}

    async def ask(self, text, **kw):
        seen.update(text=text, **kw)
        return BotReply(text="Xin chào, đây là bản tóm tắt.")
    monkeypatch.setenv("WCF_LLM_PROVIDER", "smartbot")
    for k, v in {"SMARTBOT_BOT_ID": "bot-1", "SMARTBOT_ACCESS_TOKEN": "t", "SMARTBOT_TOKEN_ID": "i", "SMARTBOT_TOKEN_KEY": "k"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(SmartBot, "ask", ask)
    out = llm.complete("SYSTEM", [{"role": "user", "content": "Q1"}, {"role": "assistant", "content": "A1"}, {"role": "user", "content": "Q2"}])
    assert out == "Xin chào, đây là bản tóm tắt."
    assert seen["system_prompt"] == "SYSTEM" and "RM: Q1" in seen["text"] and seen["text"].endswith("Q2")
    assert len(seen["session_id"]) == 32  # a fresh session for every call


def test_smartbot_failure_falls_back_to_the_template(monkeypatch):
    from vnpt_ai.base import VNPTError
    from vnpt_ai.smartbot import SmartBot
    from wcf.agent.agent import run_task
    from wcf.data import repo
    from wcf.pipeline import run_case

    async def ask(self, text, **kw):
        raise VNPTError("SMARTBOT", "/v1/conversation", 401, "IDG-00000401", "quota")
    monkeypatch.setenv("WCF_LLM_PROVIDER", "smartbot")
    for k, v in {"SMARTBOT_BOT_ID": "bot-1", "SMARTBOT_ACCESS_TOKEN": "t", "SMARTBOT_TOKEN_ID": "i", "SMARTBOT_TOKEN_KEY": "k"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(SmartBot, "ask", ask)
    out = run_task("customer_message", run_case("SYN-SME-0040"), repo().case("SYN-SME-0040"))
    assert out["source"] == "template_error" and out["text"].strip()


def test_smartbot_without_keys_is_an_llm_error(monkeypatch):
    from wcf.agent import llm
    monkeypatch.setenv("WCF_LLM_PROVIDER", "smartbot")
    for k in ("SMARTBOT_BOT_ID", "SMARTBOT_ACCESS_TOKEN", "VNPT_ACCESS_TOKEN", "SMARTBOT_TOKEN_ID", "VNPT_TOKEN_ID"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(llm.LLMError):
        llm.complete("s", [{"role": "user", "content": "q"}])
