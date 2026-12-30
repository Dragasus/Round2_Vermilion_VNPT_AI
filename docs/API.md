# API

Two layers, both served by the backend (`backend/api/app.py`). The frontend forwards browser calls to them and adds who is acting.

## Calling the backend

| Header | Value |
|---|---|
| `X-RM` | the RM code (`RM001`...). Required except on `/healthz`, `/api/meta`, `/api/rm/new`, `/khach/<token>` and `/ho-so/<token>` |
| `X-Service-Token` | `BACKEND_SERVICE_TOKEN`. Required on every call when the variable is set (always on Render) |

From a browser, call the frontend instead: the same paths work with the signed `rm` cookie, and the frontend adds both headers. JSON bodies must be sent as `application/json` (415 otherwise). Errors are `{"error": "..."}` with the HTTP status.

## JSON API

| Method | Path | What it does |
|---|---|---|
| GET | `/healthz` | data loaded: `{"ok": true, "as_of": "2026-12-21", "customers": 600}` |
| GET | `/api/meta` | data date, week 1, horizon, language-model settings, VNPT service status |
| POST | `/api/rm/new` | next RM code for a new browser (demo sign-in) |
| GET | `/api/cases?q=&scope=&limit=` | search by code (`SME-0040` works too) or industry; no figures before consent |
| GET | `/api/radar?segment=&group=&industry=&limit=` | morning radar over all Bank A customers |
| POST | `/api/cases/{id}/consent` | `{"cic": true, "data_sharing": true}` records consent; `false` for either withdraws it (same effect as `/case/{id}/consent/withdraw`) |
| GET | `/api/cases/{id}/result` | full engine result: forecast, options, recommendation, fact book (needs consent) |
| POST | `/api/cases/{id}/scenario` | `{"moves": [{"kind": "supplier"|"customer", "item": "SYN-BILL-0040-0010", "days": 30}], "prefs": {...}, "stress": {...}}` |
| GET | `/api/cases/{id}/sensitivity?delay_days=&revenue_drop=&buffer=` | recompute without saving; `format=html` returns a page model |
| POST | `/api/cases/{id}/constraints` | `{"text": "không thế chấp nhà, cần tiền trong 9 ngày"}` → constraints applied, new decision |
| POST | `/api/cases/{id}/agent/{task}` | `rm_brief`, `credit_memo`, `owner_explain`, `customer_message`, `data_review`, `negotiation`, `qa` (`{"question": "..."}`) |
| POST | `/api/portfolio/ask` | the assistant without a case, from radar figures only |
| POST | `/api/cases/{id}/draft` | RM edits to the customer page, with a reason |
| POST | `/api/cases/{id}/review` | `{"status": "approved"}` or `{"status": "flagged", "reason": ..., "next_step": ...}` |
| POST | `/api/bulk/review` | the same rules for several customers |
| GET | `/api/cases/{id}/customer-view` | the approved customer page and its private link |
| POST | `/api/cases/{id}/reveal` | put this customer's real values back into a masked log line (logged) |
| GET | `/api/cases/{id}/similar` | what RMs decided on similar cases (reference only) |
| GET | `/api/flags`, `/api/audit`, `/api/feedback` | follow-up list, masked log, weekly decision feedback |
| GET | `/api/vnpt/status` | which VNPT services are configured (names only, never a key) |

Example:

```bash
curl -s https://vermilion-api.onrender.com/api/cases/SYN-SME-0040/result \
  -H "X-RM: RM001" -H "X-Service-Token: $BACKEND_SERVICE_TOKEN" | jq '.recommendation | {decision, label, plan: .plan.code}'
```

## Page models

Every page path answers JSON for the frontend to render:

```json
{"template": "case.html", "context": {"r": {...}, "facts": {...}, "st": {...}, "_meta": {"as_of": {"$d": "2026-12-21"}, ...}}}
```

with the header `X-Page-Model: 1`. Dates are `{"$d": ...}` / `{"$dt": ...}`, pre-escaped HTML is `{"$m": ...}` (`api/wire.py`).

| Method | Path | Page or action |
|---|---|---|
| GET | `/` | portfolio: radar, call list, search, demo cases |
| GET | `/case/{id}` | consent page (with eKYC) until consent is recorded, then the case workspace |
| POST | `/case/{id}/consent` | form: `cic=on`, `data=on` |
| POST | `/case/{id}/consent/withdraw` | form: `sure=on`. Closes the analysis, the submission link and any approved advice; deletes what the customer sent; keeps decisions, flags and the log |
| POST | `/case/{id}/ekyc` | multipart: `front`, `back`, `selfie` (images, 10 MB each at most), optional `registration` (PDF or image) → VNPT eKYC, and whether the person is the legal representative |
| POST | `/case/{id}/document` | multipart: `kind` = `invoice` or `statement`, `file` (PDF/JPG/PNG/HEIC) → VNPT SmartReader → ledger match, then a proposal |
| POST | `/case/{id}/voice` | multipart: `audio` (WAV/MP3/M4A/OGG/WEBM/FLAC/AAC) → VNPT SmartVoice → proposed payment dates and loan wishes |
| POST | `/case/{id}/note` | form: `text` (1,000 characters at most) → the same proposals from a typed note |
| POST | `/case/{id}/evidence` | form: `action` = `confirm` / `reject` / `remove` / `no_orders`, `id`; to confirm: `date`, `amount`, `item`, `extra=on`, `stock=on`. The engine recomputes and an earlier approval is withdrawn |
| POST | `/case/{id}/whatif`, `/today`, `/constraints`, `/stress`, `/draft`, `/review` | RM tools on the case |
| GET | `/case/{id}/profile`, `/case/{id}/customer` | profile and data; preview of the customer page |
| GET | `/khach/{token}` | the customer's own page (approved advice only) |
| POST | `/khach/{token}/phan-hoi` | the owner's answer: `answer` = `proceed` / `call` / `not_now` |
| POST | `/case/{id}/intake` | opens a submission link for the owner (14 days); a new link closes the earlier one |
| GET | `/ho-so/{token}` | the owner's submission page, in Vietnamese; no forecast on it |
| POST | `/ho-so/{token}/{step}` | `dong-y` (form: `face`, `data`, `cic`), `xac-thuc` (multipart: `front`, `back`, `selfie`, `registration`; 5 attempts), `giay-to` (multipart: `kind`, `file`, `due`; 10 papers), `gui` |
| GET | `/inbox` | files and answers from customers; POST `/case/{id}/reply-seen` marks an answer as handled |
| GET | `/summary` | `q` = one customer, `who=mine` = this RM's cases; eligibility, this week, this month, run history |
| POST | `/runs` | recalculates the portfolio now |
| GET | `/flags`, `/audit`, `/flags.csv`, `/feedback.csv` | follow-up, log, exports |

## VNPT AI calls made by the backend

See `docs/VNPT_API.md` for the endpoints, headers, error codes and the field mapping. Keys are read from the environment only. With `VNPT_MODE=mock`, the three upload routes answer from canned results, labelled MOCK on the page, for rehearsals without quota.
