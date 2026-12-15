# ElimuBora

School management for Kenyan schools: fees that reconcile themselves from M-Pesa, parents who can always get in, CBE assessment and report cards, and KEMIS/capitation tools for public schools.

```
backend/    FastAPI + SQLAlchemy 2 + PostgreSQL (modular monolith, one API for every client)
frontend/   React + TypeScript + Vite: staff web app and parent app in one PWA
```

## Run it

### Option A: Docker (everything included)

```bash
docker compose up --build
docker compose exec backend python -m app.seed_demo   # optional demo school
```

Open http://localhost:8088.

### Option B: local development

Requires Python 3.12, Node 20+ and a local PostgreSQL.

```bash
createdb elimubora
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env                       # optional: defaults work for local dev
.venv/bin/python -m app.seed_demo          # optional demo school
.venv/bin/uvicorn app.main:app --reload --port 8000

cd ../frontend
npm install
npm run dev                                # http://localhost:5173, proxies /api to :8000
```

If port 8000 is taken, run the API elsewhere and point Vite at it: `VITE_API_URL=http://localhost:8100 npm run dev`.

API docs: http://localhost:8000/docs

### Demo logins (after `seed_demo`)

| Who | How |
| --- | --- |
| Director | Staff tab: `0700000001` / `demo1234` |
| Bursar | Staff tab: `0700000002` / `demo1234` |
| Principal | Staff tab: `0700000003` / `demo1234` |
| Teacher | Staff tab: `0700000004` / `demo1234` |
| Parent | Parent tab: `0722000001`. The OTP code shows on screen while `ELIMU_DEBUG=true` |

Or press **New school** on the login page to sign up a fresh school. It is seeded with a term calendar, grades, vote heads, subjects, CBE rubrics and KCSE grading.

### Tests

```bash
createdb elimubora_test
cd backend && .venv/bin/python -m pytest -q
```

The 24 end-to-end API tests cover invoicing, M-Pesa C2B and STK (including duplicate callbacks), the exceptions queue, arrears-first allocation, voids and refunds with balanced books, statement import, parent OTP login and isolation, multi-school parents, USSD, attendance SMS, exam ranking, report cards, KEMIS checks, capitation, Excel import, tenant isolation and role permissions.

## What is built

| Area | What works |
| --- | --- |
| Onboarding | Self-serve school signup; calendar, grades PP1 to Grade 12 plus legacy Forms, vote heads, learning areas, CBE rubrics (4- and 8-level) and KCSE grading seeded automatically |
| Learners | Admission, guardians, siblings, UPI/birth certificate/assessment no., pathways, status changes, promotion, per-term enrolment history, Excel/CSV import that understands other systems' column names, with a dry run first |
| Fees | Fee structures per grade, term and vote head; optional services (transport, lunch, boarding); discounts and sibling rules; idempotent term invoicing; ad-hoc and opening-balance invoices; statements by vote head |
| Payments | M-Pesa C2B (validation and confirmation) and STK push via Daraja, with a full offline simulator; cash, cheque, EFT, bank, in-kind, bursary, grant and eCitizen receipts; idempotent on transaction ID; void with reason; refunds; printable thermal-width receipts; SMS receipt with the new balance |
| Reconciliation | Exact admission-number matching after cleaning typos; an exceptions queue whose matching assistant ranks learners with reasons (guardian phone, payment history, near-miss account number, letter-for-digit typos, names, amount = balance); one-tap confirm; daily statement import (M-Pesa, bank, eCitizen) that skips duplicates so missed callbacks are caught |
| Arrears | Ageing buckets, payment plans with on-track status, pledges, clearance gate list, bulk SMS reminders with cost preview |
| Books | Double-entry ledger posted from every invoice, receipt, void and refund; trial balance; cashbook and account ledgers; collections by vote head and channel; M-Pesa auto-match rate |
| Public-school money | Capitation tracker (expected vs received per vote head, learners at risk without a UPI), pending-bills register, cash-flow forecast |
| KEMIS | Register checks for missing, malformed and duplicate UPIs and birth certificates, implausible ages, missing assessment numbers and pathways; mismatch report; CSV export |
| Parents | Phone + OTP login over SMS (and WhatsApp when configured), 90-day sessions, all children in one view, pay by STK push, statements, published report cards, attendance, notices, last data cached for offline use; USSD balance check |
| Attendance | Class registers in seconds, absence SMS (sent once per absence), daily completion summary; saved on the device when offline and synced later |
| CBE and exams | Strands and sub-strands, assessment tasks rated on versioned rubrics, exam mark entry, ranking (overall and stream), subject/stream analysis, deviation and top improvers |
| Report cards | Frozen snapshots combining exam, CBE levels, attendance and balance; comments drafted in English or Kiswahili that a teacher edits and approves; publish to parents with SMS |
| Messaging | Bulk SMS/WhatsApp by school, grade or stream with placeholders and cost shown first; notices; message log with spend; Africa's Talking delivery reports |
| Control | Roles (director, principal, deputy, bursar, teacher, staff, parent), per-school scoping on every query, audit log, full data export (ZIP of CSVs), multi-school switching, group view for directors |

## Not built yet

These are from the master plan and are **not** in this codebase:

- **Phase 3 back office:** HR and payroll (PAYE, SHIF, NSSF, Housing Levy), expenses and supplier payments, vouchers/LPOs/LSOs, budgets per vote head, transport, boarding, library and stores.
- **Phase 4:** LMS and online quizzes, reseller/agent portal.
- **Timetable generator**, biometric devices, photo-to-marks.
- **LLM features:** report comments and payment suggestions are rule-based (and work with no API key). The WhatsApp parent assistant and "ask the data" are not built.
- **Native mobile app:** the frontend is an installable PWA that works offline. A React Native/Expo app with white-label branding is still to do.
- **Background job queue (Redis):** invoicing, bulk SMS and report cards run inside the request. That is fine for a few hundred learners; move them to a worker before large schools.
- **PostgreSQL row-level security:** tenant isolation is enforced in the application (every query is scoped and tested). Adding RLS policies is a planned extra layer.
- **Migrations:** tables are created on startup. Add Alembic before the first production schema change.
- **Staff MFA** and a password-reset flow.

## Going to production

1. Set `ELIMU_SECRET_KEY` to a long random value and `ELIMU_DEBUG=false`. The API refuses to start on the default key once debug is off.
2. Serve the API over HTTPS. Set `ELIMU_PUBLIC_BASE_URL` and a random `ELIMU_MPESA_CALLBACK_TOKEN` (Daraja callbacks are unsigned, so the token in the URL is the check).
3. M-Pesa: set `ELIMU_MPESA_ENV=production` plus the consumer key, secret and passkey; enter the school's paybill under School setup and press *Register callback URLs*. Load the paybill statement daily from Payments › Import statement as a safety net.
4. SMS: `ELIMU_SMS_PROVIDER=africastalking` with `ELIMU_AT_USERNAME`, `ELIMU_AT_API_KEY` and an approved sender ID. Point the delivery-report URL at `/api/messages/delivery-report` and the USSD callback at `/api/ussd`.
5. KEMIS: the export follows a reasonable column order and the format rules are per-school settings (`settings.kemis`). Check both against the Ministry's current upload template before relying on them.
6. Data protection: register with the ODPC, sign a DPA with each school and host in-region.

## Layout

```
backend/app/
  main.py            app, CORS, routers
  models.py          ~40 tables; every school-owned row has tenant_id; money in integer cents
  deps.py            auth context, role checks, tenant-scoped lookups
  routers/           auth, setup, learners, finance, mpesa, parent, messages (+USSD),
                     attendance, academics, compliance (KEMIS, capitation, bills), dashboard, export
  services/          ledger, balances (allocation), invoicing, payments, matching, mpesa,
                     messaging, kemis, academics, importer, defaults
  seed_demo.py       demo school
backend/tests/       end-to-end API tests against PostgreSQL
frontend/src/
  api.ts             fetch client, offline cache, write outbox
  pages/             one file per screen; Parent.tsx is the parent app
  components/        UI kit, learner and payment forms
```
