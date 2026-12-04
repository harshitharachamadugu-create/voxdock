# VoxDock

Multilingual voice agent that turns spoken warehouse actions into validated SAP-style ERP transactions.
Built for the *Build with Google Gemini* hackathon (PS 02, Voice-Driven Agentic Workflow Automation).

Speak in Hindi, Kannada, Tamil, Telugu, English or a mix:
> "Receive 40 units of 4471 against PO 45002318, two cartons damaged, bin A-12."

VoxDock validates the PO, material, bin and tolerance, reads the transaction back, and posts only after an explicit "yes".
Out-of-tolerance receipts go to a supervisor. Every decision is audit-logged. **All data is synthetic; no employer or production SAP data is used.**

## Architecture
```mermaid
flowchart LR
  A[Operator PWA<br/>mic + speaker] <-- WebSocket PCM audio --> B[FastAPI on Cloud Run]
  B <-- Live API native audio --> C[Gemini agent<br/>function calling]
  C -- tool calls --> D[Tools: check_po, query_stock,<br/>post_receipt, transfer_stock,<br/>log_exception, search_sop]
  D --> E[Mock SAP OData-style ERP<br/>stock, POs, audit, exceptions]
  A -- approve --> F[Supervisor approval]
  F --> E
```
Production path: API gateway to S/4HANA OData/BAPIs, SSO and role-based access.

## Safety controls
- `post_receipt` / `transfer_stock` never write unless `confirmed=true`; the model must read back and hear a yes first.
- Quantity above PO tolerance (default +10%) creates a pending exception that only the supervisor endpoint can release.
- Unknown PO, material mismatch, unknown bin or insufficient stock are rejected by the tool layer, not just the prompt.

## Run locally
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # add your GEMINI_API_KEY
cd backend && ln -s ../static static
export $(cat ../.env | xargs) && uvicorn main:app --reload --port 8080
```
Open http://localhost:8080 (localhost allows the mic). No mic? Use the typed box or the example chips.

## Deploy to Cloud Run
```bash
gcloud run deploy voxdock --source . --region asia-south1 --allow-unauthenticated \
  --timeout 3600 --set-env-vars GEMINI_API_KEY=YOUR_KEY
```
Prefer Secret Manager for the key (`--set-secrets GEMINI_API_KEY=gemini-key:latest`). Cloud Run serves HTTPS, which phones need for the mic.

## Try these
| Say | Expect |
|---|---|
| Receive 40 of 4471 against PO 45002318, two cartons damaged, bin A-12 | Read-back, then post on "yes", damage logged |
| PO 45002318 ke against 4471 ke 40 units receive karo, bin A-12 | Same, in Hindi-English |
| Receive 80 of 4471 against PO 45002318, bin A-12 | Supervisor approval required |
| How do I handle damaged goods? | SOP answer |

## Layout
`backend/erp.py` mock ERP + tools · `backend/main.py` Gemini Live bridge · `static/index.html` operator UI
