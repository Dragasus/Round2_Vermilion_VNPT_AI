# Architecture

## Principle

**Rules compute, AI explains, humans decide.** Every figure and the decision come from a deterministic, tested engine. The language model (VNPT SmartBot) works only on a masked copy of those results (explain, question, draft), and its output is checked before anyone sees it. The RM approves before anything reaches the customer. VNPT eKYC, SmartReader and SmartVoice bring in what the bank cannot read from its own systems: the owner's identity, paper invoices, and the customer's own words.

The app is split into four use cases (owner sends a file, background calculation, questions and results, answer to the owner): [USE_CASES.md](USE_CASES.md).

## Two services

```mermaid
flowchart LR
  B([RM's browser]) -- HTTPS, signed cookie, form token --> W
  C([SME owner's browser]) -- "/ho-so/token, /khach/token" --> W
  subgraph W["vermilion-web (frontend/)"]
    direction TB
    WA[web/app.py<br/>sign-in, CSRF, security headers,<br/>forwards every page and form]
    WT[templates + static<br/>charts, filters: wording only]
  end
  W -- "HTTPS, X-RM + X-Service-Token<br/>page models (JSON) and /api/..." --> A
  subgraph A["vermilion-api (backend/)"]
    direction TB
    AP[api/app.py<br/>JSON only: page models + API]
    VR[api/vnpt_routes.py, evidence_routes.py<br/>eKYC, SmartReader, SmartVoice]
    E[wcf/ engine<br/>forecast, eligibility, ranking,<br/>decision, guard, audit]
    M[wcf/cashflow_model.py<br/>26-week forecast]
    D[(SynthSME tables<br/>built at deploy)]
  end
  A -- "HTTPS, Bearer + Token-id/key" --> V
  subgraph V["VNPT AI (api.idg.vnpt.vn, assistant-stream.vnpt.vn)"]
    K[eKYC] --- R[SmartReader] --- S[SmartVoice] --- SB[SmartBot]
  end
```

| | Frontend `vermilion-web` | Backend `vermilion-api` |
|---|---|---|
| Holds | templates, CSS, fonts, the small script (charts hover, assistant, voice recorder) | engine, data, rules (`config/`), audit log, VNPT keys |
| Answers | HTML pages to browsers | JSON only: page models and `/api/...` |
| Knows | the RM's signed cookie, form tokens | which RM acts (from the frontend), nothing about cookies |
| Scales | stateless: add instances freely | one instance per data copy; state in `runtime/` (production: a database) |
| Imports | never `wcf` (checked by `tests/test_split.py` and CI) | Flask, pandas, httpx |

A **page model** is what a template needs, as JSON: `{"template": "case.html", "context": {...}}`, marked with the `X-Page-Model` header. Dates and pre-escaped HTML travel tagged (`api/wire.py`, the same file as `frontend/web/wire.py`). Forms are posted to the same paths on the backend; a redirect comes back as a redirect. So every engine change is a backend change, and the frontend only changes when a screen does.

Without `BACKEND_URL` the frontend runs the backend in its own process (`frontend/web/client.py`, `LocalBackend`): one command for a local demo, and the way the test suite drives the whole system end to end.

## Inside the backend

```mermaid
flowchart LR
  subgraph Data["Data layer (wcf/data.py)"]
    CB[(Core banking: accounts, transactions, limits)]
    CIC[(CIC: group, overdue)]
    EI[(E-invoices / receivables)]
    ERP[(Bills, recurring costs, monthly P&L, orders)]
    CAT[(Product catalogue: config/catalog.json)]
  end
  subgraph Engine["Deterministic engine (wcf/)"]
    FM[cashflow_model.py<br/>buyer delays, seasonality,<br/>purchasing cycle, P10-P90]
    AN[analyze.py<br/>position, drivers, data checks]
    FC["forecast.py<br/>B(k), buffer, deficit, what-if"]
    EL[eligibility.py<br/>conditions 1-10]
    EV[evaluate.py<br/>amount, cost, timing,<br/>repayment source, non-credit]
    RC[recommend.py<br/>rank, decide, Bank A alternative,<br/>verify-first rule]
    PL[planner.py + unlock.py<br/>cheapest plan, price of a document]
    RD[radar.py<br/>600 customers, no CIC, no product]
  end
  subgraph AI["AI layer (wcf/agent)"]
    CTX[context.py] --> PII[pii.py mask] --> LLM[llm.py<br/>SmartBot / offline] --> G[guard.py] --> NR[narrator.py fallback]
  end
  subgraph VN["VNPT services (api/vnpt_routes.py + vnpt_ai/)"]
    EK[eKYC: owner check at consent]
    SR[SmartReader: invoice, statement -> proposed fact]
    SV[SmartVoice: RM note -> proposed dates, wishes]
  end
  CF{{RM confirms}}
  EVD[wcf/evidence: confirmed facts<br/>on a copy of the tables]
  Data --> FM --> FC
  Data --> AN & EL
  FC --> EV --> RC --> PL
  FC --> RD
  RC --> CTX
  SR & SV --> CF --> EVD --> FC
```

## Evidence: what AI reads, what the engine uses

A bank that only holds the account cannot see a purchase on credit until the money leaves. Each customer therefore has a data level:

| Level | Known | Forecast |
|---|---|---|
| `full` | account, receivables, bills | buyer delays, purchasing cycle, open invoices |
| `account` | the Bank A account | last year's pattern of the account; receivables, bills, orders and buyers read as empty |

For an `account` customer in a trade that stocks up before Tet, the radar says **Ask for papers** and the engine gives no loan advice (`can_hoi_giay_to`). At most two papers are asked for, each with its reason (`wcf/evidence/ask.py`).

Papers come from the RM on the case page, or from the owner on the submission link. Both follow the same path:

1. SmartReader, SmartVoice or SmartBot reads. The result is a **proposal** stored beside the case. No figure changes.
2. The RM checks the amount, enters the payment date (a VAT invoice does not return it; if the owner typed one it is filled in) and confirms, or rejects.
3. A **confirmed fact** goes into the case scenario. The engine runs on a copy of the customer's tables (`wcf/evidence/apply.py`), so removing the fact restores the earlier result exactly. Any earlier approval is withdrawn.
4. The page shows the balance before and after the papers.

An invoice already in the ledger, or already confirmed, is not counted again. A date read by the language model is dropped unless its number and quote are in the note. Parameter `advice_scope` (`bank_a` by default) keeps the advice to Bank A products; `market` restores the neutral comparison.

## One advisory session

```mermaid
sequenceDiagram
  actor RM
  participant W as Frontend
  participant A as Backend
  participant V as VNPT AI
  actor C as SME owner
  RM->>W: morning radar, choose a customer
  W->>A: GET /case/SYN-SME-0040 (X-RM)
  A-->>W: page model: consent.html
  opt owner identity
    RM->>W: ID card front, back, selfie
    W->>A: POST /case/.../ekyc (multipart)
    A->>V: eKYC OCR, card liveness, face liveness, face compare
    V-->>A: results
    A-->>W: masked summary kept, photos dropped
  end
  RM->>W: record consent
  W->>A: POST /case/.../consent
  A->>A: run_case: forecast, eligibility, rank, decide, plan
  A-->>W: page model: case.html (every figure traced)
  opt the RM's note after the visit
    RM->>W: voice note
    W->>A: POST /case/.../voice
    A->>V: SmartVoice speech-to-text
    A->>A: read payment dates and wishes, keep as proposals
  end
  opt a paper the bank has not seen
    RM->>W: supplier order or other bank's statement (PDF/photo)
    W->>A: POST /case/.../document
    A->>V: SmartReader VAT invoice or scan-table
    A->>A: match with receivables / bills, keep as a proposal
    RM->>W: confirm with the payment date
    W->>A: POST /case/.../evidence
    A->>A: recompute, withdraw any approval
    A-->>W: before and after the papers
  end
  RM->>W: "Ask AI"
  W->>A: POST /api/cases/.../agent/qa
  A->>V: SmartBot (masked CONTEXT, system prompt)
  V-->>A: draft
  A->>A: guard: no approval language, every number traced, no identity
  A-->>W: answer (or template if the guard fails twice)
  RM->>W: approve or flag
  W->>A: POST /case/.../review
  A-->>C: customer page at /khach/token (approved only)
```

## Personal data: detect, mask, map back

When an external model is used (VNPT SmartBot, or another provider), personal data is found, hidden, and mapped back.

```mermaid
sequenceDiagram
  participant RM
  participant APP as App (wcf/agent)
  participant PII as pii.py + encrypted token table
  participant LLM as External model
  participant G as Guard
  RM->>APP: question ("When does SUPERMARKET CHAIN BUYER 01 pay? call 0912…")
  APP->>PII: mask CONTEXT (known values) + question (values and patterns)
  PII-->>APP: "When does [KH_01] pay? call [PHONE_01]" (new tokens saved, encrypted)
  APP->>LLM: tokens and pre-computed figures only
  LLM-->>APP: answer with tokens
  APP->>G: approval language, traceable figures, no real value
  G-->>APP: ok (else retry once, then template)
  APP->>PII: map tokens back
  APP-->>RM: answer with real names + "Masked N identifying detail(s)"
  APP->>APP: log question and answer as tokens
```

- Detection: by column (company, buyers, suppliers, tax code, accounts), by pattern in typed text (phone, e-mail, 12-digit citizen ID, tax code, account) and by known names written without accents or in another case, including other companies in the portfolio. Patterns run only on typed text, so engine amounts are never taken for IDs.
- Storage: RM notes are stored as tokens; the token table is AES-256-GCM encrypted (`WCF_VAULT_KEY`; KMS/HSM in production). Logs and CSV never hold real values.
- Map back: on RM pages, and on the log page through `/api/cases/{id}/reveal` for a signed-in RM; every reveal is logged.
- Portfolio assistant: one prompt may list several customers, but only by code with the figures already on the portfolio page (no names, no CIC, no product).

## Several RMs

- Identity: each browser gets the next RM code on its first visit (RM001, RM002…, `wcf/identity.py`), in a cookie the frontend signs with `WCF_SECRET_KEY` (a hand-written code is refused). With `WCF_ACCESS_CODE` set, a new browser first types the shared code at `/login`. Every state change and log line records the RM of the session; the API ignores any `actor` sent in the body. With SSO, only the lookup changes; `config/rms.json` maps codes to SSO names.
- Forged requests: page forms carry a token bound to the RM's cookie; the JSON API needs the cookie (not sent cross-site) and a JSON body. The frontend then calls the backend with the RM code in `X-RM` and the shared `BACKEND_SERVICE_TOKEN`; the backend answers nobody else. Responses carry `Content-Security-Policy`, `X-Frame-Options: DENY`, `X-Content-Type-Options`, `Referrer-Policy: no-referrer`.
- The customer's page lives at `/khach/{token}`: a random token made at each approval, so the case code cannot be used to read another customer's advice.
- Revealing masked values (`/reveal`, RM notes) puts back only the customer's own values, after consent: another company's code stays a code.
- Conflicts: each customer's state has a version and the last change (who, when, what). Page forms carry the version they were drawn with; a decision on a stale page is refused and names who changed it, instead of overwriting. Bulk actions skip such customers.
- Limits of the sandbox: state is a JSON file guarded by a lock in one server process. Production: a transactional database with the same row version, SSO, branch-level access.

## Model call limits

`wcf/agent/ratelimit.py` keeps two sliding one-minute windows (per RM, and for the server). A question reserves one call before the model is asked; past a limit the model is not called and the offline template answers, marked as rate-limited with the wait time. The offline provider is never limited. Production: a shared counter or the API gateway, with the limits agreed with the provider contract.

## Feedback from RM decisions

Every decision stores `feedback = {agreed, engine plan, final plan, adjust_reason | flag_reason, rules}` and is appended to the customer's decision history. `rules` fingerprints `config/*.json`, so a later rule change can be told apart from a change of mind. Approving a plan different from the engine's proposal requires a reason from `adjust_reasons`.

`wcf/feedback.py` gives it back, reading the structured fields only (never notes):

```mermaid
flowchart LR
  D[RM decides<br/>approve / adjust / flag] --> F[(decision history<br/>structured feedback)]
  S[(demo/feedback_seed.jsonl<br/>synthetic, labelled)] -.-> W
  F --> W[Weekly table on /flags<br/>kept share, reasons,<br/>proposals changed most]
  F --> M[Similar cases line<br/>in the case assistant]
  W --> P[Policy owner reviews<br/>config/*.json]
  P -- new rules fingerprint --> F
  M -. reference only .-> RM[RM]
```

- Similar cases: same industry and same proposal, under the rules in force now (sample data always shown as such), widened to any industry below three decisions, never the customer itself. Shown with counts and "reference only"; not used by the ranking or put in the model's prompt, so one RM's choice does not steer the next.
- The AI never changes a rule. Roadmap: approved RM notes into the assistant's knowledge, after a second reviewer.

## Deployment and scale

- Render Blueprint (`render.yaml`): two web services from one repository, `rootDir` backend/ and frontend/. The backend builds SynthSME and the engine tables at deploy time (about 30 s), so no data file is committed.
- Health checks: `/healthz` on both. The frontend shows a "not answering" page (HTTP 503) instead of an error when the backend is asleep or restarting.
- Memory: one backend worker holds the 600-company data set in about 230 MB; the free plan runs one worker with 8 threads.
- Scale-out path: the frontend is stateless; the backend's `runtime/` state (consent, reviews, audit log, token table) moves to PostgreSQL with the same row version check; the data layer reads from the bank's systems instead of CSV; VNPT calls go through a queue for long audio and multi-page documents (SmartReader async table OCR and SmartVoice async STT are already in `vnpt_ai/`).
