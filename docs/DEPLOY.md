# Deploy on Render

Two web services from one GitHub repository, described in `render.yaml`:

| Service | Folder | Start | Health |
|---|---|---|---|
| `vermilion-api` | `backend/` | `gunicorn api.app:app` (1 worker, 8 threads) | `/healthz` |
| `vermilion-web` | `frontend/` | `gunicorn web.app:app` (2 workers) | `/healthz` |

## First deploy (about 10 minutes)

1. Push this repository to GitHub (see the README).
2. Render dashboard → **New** → **Blueprint** → pick the repository → **Apply**. Render creates both services, generates `BACKEND_SERVICE_TOKEN`, `WCF_VAULT_KEY` and `WCF_SECRET_KEY`, and points `BACKEND_URL` of the frontend at the backend.
3. Open `vermilion-api` → **Environment** and fill in the VNPT keys (they are marked `sync: false`, so Render asks for them):
   - `VNPT_ACCESS_TOKEN`, `VNPT_TOKEN_ID`, `VNPT_TOKEN_KEY`: shared by eKYC, SmartReader and SmartVoice. If the portal gave one set per service, use `EKYC_*`, `SMARTREADER_*`, `SMARTVOICE_*` instead (same three names after the prefix).
   - `SMARTBOT_BOT_ID`, `SMARTBOT_ACCESS_TOKEN`, `SMARTBOT_TOKEN_ID`, `SMARTBOT_TOKEN_KEY`.
   - Save: the service restarts.
4. Open the `vermilion-web` URL. The first page can take up to a minute on the free plan while both services wake up.

5. **Set `WCF_ACCESS_CODE` on `vermilion-web`.** Without it, anyone who has the address enters as an RM and sees every customer. A new browser types the code once; give it to the judges with the link.

## Settings

| Variable | Service | Default | Meaning |
|---|---|---|---|
| `BACKEND_URL` | web | from Render | where the backend is; empty = run it in the same process |
| `BACKEND_SERVICE_TOKEN` | both | generated | only the frontend may call the backend |
| `WCF_SECRET_KEY` | web | generated | signs the RM cookie and form tokens |
| `WCF_COOKIE_SECURE` | web | `1` | the site is behind HTTPS: secure cookie, HSTS, and `https` in the links sent to customers |
| `WCF_ACCESS_CODE` | web | empty | shared sign-in code; required on a public address |
| `WCF_LLM_PROVIDER` | api | `smartbot` | `smartbot` or `offline` (template narrator, no AI call) |
| `VNPT_MODE` | api | `live` | `mock` = canned answers labelled MOCK, rehearsals only |
| `WCF_VAULT_KEY` | api | generated | encrypts the token table of masked personal data |
| `PYTHON_VERSION` | both | 3.12.8 | |

## Checks after a deploy

```bash
curl https://<api>.onrender.com/healthz                       # {"ok": true, "customers": 600, ...}
curl https://<web>.onrender.com/healthz                       # {"ok": true}
curl https://<api>.onrender.com/api/cases -H "X-RM: RM001"    # 401: the token is required, as it should be
```

On the site: open a demo case → the consent page shows "1. Check the owner's identity  VNPT eKYC". If it says "not configured", the keys are missing on `vermilion-api`. The tag next to each VNPT block shows MOCK when `VNPT_MODE=mock`.

## If something does not work

- **The site says "The analysis service is starting or not answering".** The backend is waking up (free plan) or failed to build. Wait a minute; if it stays, open `vermilion-api` → Logs.
- **The Blueprint sync complains about `RENDER_EXTERNAL_URL`.** Set `BACKEND_URL` on `vermilion-web` by hand to the backend's address (e.g. `https://vermilion-api.onrender.com`; a bare host name also works) and redeploy.
- **Every page answers 401 from the backend.** `BACKEND_SERVICE_TOKEN` differs between the two services: copy the value from `vermilion-api` to `vermilion-web`.
- **A VNPT block says the keys were refused or the quota is used up (IDG-00000401).** Renew the access token on the VNPT portal and paste it into `vermilion-api` → Environment. For a rehearsal meanwhile, set `VNPT_MODE=mock`.

## Known limits of the free plan

- Services sleep after 15 minutes without traffic; the first request wakes them (30-60 s). Open the site a minute before a demo.
- The disk is not kept between deploys: consent, reviews and the audit log start empty after each deploy (they are demo data). Production: PostgreSQL.
- 512 MB of memory: the backend uses about 230 MB with one worker.

## Running locally

```bash
pip install -r requirements-dev.txt
cd backend && python scripts/setup_data.py && cd ..
# one process (the frontend runs the backend inside):
cd frontend && python -m web.app            # http://127.0.0.1:8000
# or two processes, as on Render:
cd backend && python -m api.app             # http://127.0.0.1:8001
cd frontend && BACKEND_URL=http://127.0.0.1:8001 python -m web.app
```

Keys for local runs go in `backend/.env` (copy `.env.example`; never commit it).
