# VERMILION: Working Capital Assistant for SME banking

**VNPT AI Hackathon 2026 "Sovereign Intelligence, NOW!", Track 1, Topic 01 (BFSI).**

> **Tóm tắt.** Trợ lý cho chuyên viên quan hệ khách hàng (RM) của ngân hàng: mỗi sáng quét 600 khách hàng SME, dự báo số dư 26 tuần, báo ai sắp thiếu tiền (nhất là mùa Tết), so sánh các phương án vốn lưu động, và nói rõ khi nào **không nên** cho vay. Số liệu và quyết định do bộ máy quy tắc tính; AI (VNPT SmartBot) chỉ giải thích; RM duyệt trước khi khách thấy. VNPT eKYC xác minh chủ doanh nghiệp ở bước đồng ý, SmartReader đọc hóa đơn GTGT để đối chiếu sổ công nợ, SmartVoice chuyển lời khách thành ràng buộc. Toàn bộ dữ liệu do nhóm tự sinh (SynthSME), không có dữ liệu thật.

**Rules compute, AI explains, humans decide.** The RM's assistant scans every SME customer each morning, forecasts each one's balance 26 weeks ahead, flags who will run short and when (Lunar New Year above all), compares financing options from Bank A and the market with their real cost and timing, and says plainly when a loan is the wrong answer. VNPT AI brings in what the bank cannot read from its own systems: the owner's identity (eKYC), paper invoices (SmartReader), the customer's own words (SmartVoice), and the language model that explains it all (SmartBot).

## Live demo

- Web: `https://vermilion-web.onrender.com` (set after the first deploy; see docs/DEPLOY.md)
- Source: `https://github.com/Dragasus/Round2_Vermilion_VNPT_AI`
- Six demo cases on the home page: an electronics retailer whose account looks fine until two supplier orders are read (`SYN-SME-0540`), a pharmaceutical distributor short of cash before Tet (`SYN-SME-0040`), a consumer goods distributor (`SYN-SME-0104`), borrowing not advised (`SYN-SME-0014`), figures that do not reconcile (`SYN-SME-0036`), a household business (`SYN-SME-0130`).
- Sample papers for the SmartReader demo: `backend/demo/documents/` (`tet_order_SYN-SME-0540_1.pdf` due 09/01/2027, `_2.pdf` due 20/01/2027, `other_bank_SYN-SME-0036.pdf`).

## What it does

Four use cases, each with its own actor, input, output and screens. Workflows: [docs/USE_CASES.md](docs/USE_CASES.md) (Vietnamese).

| Use case | Actor | Input | Output |
|---|---|---|---|
| UC1 Send the file (`/ho-so/<token>`) | business owner | consent, identity, papers | checked identity, figures waiting for the RM |
| UC2 Background calculation | system | bank data, confirmed papers | forecast, need, call groups |
| UC3 Questions and results (`/summary`, assistant) | RM, manager | one question | who is eligible, this week, this month |
| UC4 Answer the owner (`/khach/<token>`, `/inbox`) | RM, then owner | draft advice | approved advice, the owner's answer |

Inside a case, step by step:

| Step | What the RM sees | Who computes |
|---|---|---|
| Morning radar | 600 customers sorted into call today / book a meeting / **ask for papers** / verify first / monitor / no need, with the week the shortfall starts | Engine (no CIC, no product before consent) |
| Consent + identity | CIC and data consent; optional VNPT eKYC of the owner (real card, live face, same person) | VNPT eKYC |
| Forecast | 26-week balance with a P10-P90 band, actual shortfall vs safety buffer, what drives it | `wcf/cashflow_model.py` |
| Options | every in-scope product screened on 10 conditions, with amount, cost, speed, tenor; non-credit actions; the closest Bank A option | Engine |
| Decision | borrow / combine / partial / not now / do not borrow / **verify the figures first**, with the reason and the repayment source | Engine |
| Papers | which one or two papers to ask for and why; a supplier order or another bank's statement is read, the RM confirms, the forecast is recomputed and shown before and after | VNPT SmartReader reads, RM confirms, engine recomputes |
| RM's note | "the supplier agrees to wait 15 days, money within 9 days", spoken or typed: proposed dates and wishes the RM confirms | VNPT SmartVoice + SmartBot |
| Explanation | brief, credit memo draft, owner's version, questions to ask; every number checked against the engine | VNPT SmartBot + output guard |
| Approval | RM approves or flags; only approved advice reaches the customer's private page | RM |

## Results on SynthSME (600 companies, hidden ground truth)

| | Rule baseline | Our model |
|---|---|---|
| Forecast error (WAPE, weekly net flow) | 0.747 | **0.554** |
| First negative week right within ±1 week | 65.6% | **81.1%** |
| Funding need found (recall) | 95.2% | **99.0%** |
| Actual balances inside the P10-P90 band | - | 79.6% |

With only the Bank A account, none of the 162 customers who run short because of Tet stock are found; after the two largest supplier orders are read and confirmed, 80% are, with no false alarm among the 16 others.

Decisions: 81.0% match the hidden expected direction; a loan is proposed to **0.7%** of companies that should not borrow or must be verified first. Details and limits: docs/DATA.md.

## Architecture

```
browser ──HTTPS──▶ vermilion-web (frontend/)          vermilion-api (backend/)
                   templates, CSS, sign-in, CSRF  ──▶  JSON only: page models + /api
                   no engine, no data                  engine (wcf/), SynthSME, audit
                                                       vnpt_ai/ ──HTTPS──▶ VNPT eKYC, SmartReader,
                                                                           SmartVoice, SmartBot
```

Two Render services from one repository (`render.yaml`). The frontend asks the backend for a page model for each page and renders it; the backend answers only the frontend (shared service token). Full picture: docs/ARCHITECTURE.md.

## Repository

```
backend/                 vermilion-api
  api/app.py             JSON API and page models
  api/vnpt_routes.py     eKYC, SmartReader, SmartVoice on the case
  api/evidence_routes.py proposals the RM confirms, rejects or removes
  api/intake_routes.py   the owner's submission link, inbox, results page, the owner's answer
  vnpt_ai/               async clients for the VNPT AI gateway (auth, upload, retry, parsers)
  wcf/                   engine: forecast model, eligibility, ranking, decision, AI guard, audit, privacy
  config/                parameters, product catalogue (fictional banks), documents
  scripts/               setup_data, SynthSME generator, converter, evaluations, docs export
  demo/                  sample papers, synthetic RM feedback
frontend/                vermilion-web
  web/app.py             sign-in, CSRF, security headers, forwards pages and forms
  web/templates, static  pages, charts, voice recorder
tests/                   428 tests, the whole system end to end (frontend with the backend in-process)
docs/                    architecture, API, deploy, data, VNPT integration, prompts, parameters, testing
render.yaml              Render Blueprint (two services)
.github/workflows/ci.yml tests on every push
```

## Run it locally

```bash
pip install -r requirements-dev.txt
cd backend && python scripts/setup_data.py && cd ..     # builds the data (about 30 s)
cd frontend && python -m web.app                        # http://127.0.0.1:8000 (backend runs inside)
```

Without VNPT keys the app works fully; the VNPT blocks say "not configured" and the assistant uses its template. For a rehearsal without keys: `VNPT_MODE=mock` (answers are labelled MOCK on screen). Keys go in `backend/.env` (copy `.env.example`, never commit it).

Tests: `python -m pytest` from the repository root.

## Deploy

Render → New → Blueprint → `Dragasus/Round2_Vermilion_VNPT_AI`. Then add the VNPT keys to `vermilion-api`. Step by step: docs/DEPLOY.md.

## Honest limits

- Synthetic data only. Bank A/B/C and Fintech D/E are fictional; rates are illustrative.
- The demo keeps consent, reviews and the log in files on the server; they reset on each deploy (production: PostgreSQL).
- The nightly run needs a scheduler on the server (`backend/scripts/nightly_run.py`); none is configured in `render.yaml`. The sandbox data date is fixed.
- The submission link is a secret address, without a one-time code. A bank should add one before real use.
- Advice for an RM, not a credit decision. Nothing is disbursed, signed or approved by the app.
