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
| Learner | Learner tab: school code `demo-academy`, the admission number `seed_demo` prints, PIN `123456` |
| ElimuBora admin | `/platform`: `0700000099` / `demo1234` |
| Sales agent | `/platform`: `0700000098` / `demo1234` (agent code `KEVI001`) |

Or press **New school** on the login page to sign up a fresh school. It is seeded with a term calendar, grades, vote heads, subjects, CBE rubrics and KCSE grading.

### Tests

```bash
createdb elimubora_test
cd backend && .venv/bin/python -m pytest -q
```

The 53 API tests cover invoicing, M-Pesa C2B and STK (including duplicate callbacks), the exceptions queue, arrears-first allocation, voids and refunds with balanced books, statement import, parent OTP login and isolation, multi-school parents, USSD, attendance SMS, exam ranking, report cards, KEMIS checks, capitation, Excel import, tenant isolation and role permissions. Phase 3 tests also cover PAYE/NSSF/SHIF/housing-levy maths (2025 and 2026 rates), two-person approval of payroll, orders and vouchers, petty-cash limits, budget overspend, bank-statement import and reconciliation, closing and reopening a term, route fees on invoices, bus capacity, boarding, library fines, weighted-average stores and pocket money. Phase 4 tests cover learner PIN login and lockout, quiz marking (single, multi, true/false, short answers by value), the time limit with autosave, two simultaneous quiz starts, homework marking and the parent view, the parent assistant in English and Swahili (balance, M-Pesa prompt, choosing between children), WhatsApp webhook verification and signatures, inbound SMS, ask-the-data, early warnings, branches and the group view, subscription invoices, agent attribution and commission, and isolation between schools.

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
| HR | Staff records (TSC, BOM, private) with KRA PIN, NSSF, SHIF, bank or M-Pesa details and contracts (expiry warnings); leave types and balances, staff self-service requests, approval by someone else |
| Payroll | Monthly runs with PAYE, NSSF (Tier I/II), SHIF and the housing levy computed from dated, per-school overridable rates (NSSF year 4 from Feb 2026); allowances and deductions; payslips; approval by a second person posts to the ledger; salary and statutory payments recorded; bank/M-Pesa list, PAYE, NSSF, SHIF and levy CSVs. TSC staff are kept on record but not paid by the school |
| Expenses | Suppliers with statements; LPOs and LSOs with approval and print; supplier bills (Dr expense or stores, Cr payables); payment vouchers prepared, approved by someone else, then paid by bank, cheque, M-Pesa, cash or petty cash; petty-cash float that cannot go negative; transfers between cash, bank and M-Pesa |
| Budgets and reports | Budget per vote head per term with billed, collected, spent and overspend flags; income and expenditure statement; balance sheet; term-close pack with checklist, trial balance and statements; closing a term locks the books up to its last day (the director can reopen the latest close) |
| Bank reconciliation | Import bank or M-Pesa statements (CSV/Excel, letterhead skipped, duplicates skipped); automatic matching by amount and date; manual match; post bank charges straight from a statement line; reconciliation summary |
| Operations | Transport routes, stops, vehicles (insurance and inspection alerts), seat limits, manifests and route-wide SMS, with the route or stop fee billed on the invoice; dormitories and bed allocation that switch boarding fees on and off; library catalogue, loans, overdue SMS and fines billed to fees; stores at weighted average cost with receipts on credit or cash, issues to vote heads and stock counts; pocket-money wallets with tuck-shop spending, daily limits and a parent view |
| Learning (LMS) | Teachers set homework (optionally SMS parents), mark it online or from paper, and share notes, links and videos per grade, stream and subject. The quiz builder has single and multiple choice, true/false and short answers (several accepted answers, case-insensitive, numbers by value), with a time limit, close date, attempts and an answer review; results show each learner's best attempt and how many got each question right. Learners sign in with the school code, admission number and a 6-digit PIN (printable slips, locked after 5 wrong tries); answers autosave and the server enforces the clock. Parents see homework and quiz results |
| Parent assistant | WhatsApp (Meta Cloud API webhook, signed) and inbound SMS. Understands English, Swahili and Sheng and menu numbers: balance, pay (sends the M-Pesa prompt, "elfu mbili" and "5k" understood), last receipt, results, attendance, homework, pocket money, term dates; asks which child when a parent has several. Staff can try it in Messages, which never sends a payment prompt; usage stats and a conversation log |
| Insights | Ask the data in plain words ("Grade 7 below 40% in maths", "owe over KES 10,000 and not paid in 30 days", Swahili too), shown with what was understood; early warnings when two or more signs show at once (attendance, low or falling marks, unpaid fees) with the reasons; trends for collections, attendance, exam means, enrolment and online learning |
| Group and branches | A director sees every school they run side by side (learners, collections, arrears, attendance) and opens any of them; branches per school with a per-branch breakdown and bulk assignment |
| Onboarding | A checklist on the dashboard for new schools (profile, term, streams, fees, learners, parent phones, staff, paybill, first invoice, first payment) |
| Plans and partners | Free (up to 100 learners, KES 0), Core (KES 35) and Complete (KES 60) per learner per term. A partner portal at `/platform` for ElimuBora: admins bill every school once a term, record payments, suspend or mark churn, and track paying schools and churn against the Phase 4 gate; agents keep a lead pipeline, sign schools up on their behalf, and earn 10-15% of a school's first-year payments. Schools can also enter an agent code (or open `/login?agent=CODE`) at signup. Schools see their plan and ElimuBora invoices under School setup |
| Control | Roles (director, principal, deputy, bursar, teacher, staff, parent), per-school scoping on every query, audit log, full data export (ZIP of CSVs), multi-school switching, group view for directors |

## Not built yet

These are from the master plan and are **not** in this codebase:

- **Phase 3 gaps:** iTax/NSSF/SHA portal uploads are CSVs to upload by hand (no direct API filing); no bulk salary payment through M-Pesa B2C or bank APIs; parents cannot top up pocket money by M-Pesa yet (the bursar records deposits); no fixed-asset register or depreciation; transport has no live GPS or boarding-the-bus check-in.
- **Phase 4 gaps:** the assistant and "ask the data" use rules, not a language model, so unusual wording gets the menu or a hint. WhatsApp replies are free text, so they only reach a parent inside Meta's 24-hour window (no approved templates yet). ElimuBora's own invoices are marked paid by hand (no paybill callback). There is no file upload for homework, no question bank or randomised quizzes, and agents are paid outside the system. The Free plan's 100-learner limit is my placeholder; the master plan does not set one.
- **Timetable generator**, biometric devices, photo-to-marks.
- **LLM features:** report comments, payment suggestions, the parent assistant and "ask the data" are rule-based and work with no API key.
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
5. Parent assistant: for WhatsApp set `ELIMU_WHATSAPP_TOKEN`, `ELIMU_WHATSAPP_PHONE_NUMBER_ID`, `ELIMU_WHATSAPP_APP_SECRET` (signatures are then required) and a random `ELIMU_WHATSAPP_VERIFY_TOKEN`, and register `/api/whatsapp/webhook` in Meta. For SMS, point Africa's Talking incoming messages at `/api/sms/inbound?token=` plus a random `ELIMU_INBOUND_SMS_TOKEN`.
6. Partner portal: create the first ElimuBora admin as a `platform_users` row (role `admin`) for an existing user; set `ELIMU_PLATFORM_PAYBILL` to ElimuBora's own paybill.
7. KEMIS: the export follows a reasonable column order and the format rules are per-school settings (`settings.kemis`). Check both against the Ministry's current upload template before relying on them.
8. Data protection: register with the ODPC, sign a DPA with each school and host in-region.

## Layout

```
backend/app/
  main.py            app, CORS, routers
  models.py          ~40 tables; every school-owned row has tenant_id; money in integer cents
  deps.py            auth context, role checks, tenant-scoped lookups
  routers/           auth, setup, learners, finance, mpesa, parent, messages (+USSD),
                     attendance, academics, compliance (KEMIS, capitation, bills), dashboard, export,
                     hr, accounting, ops, lms (+ learner login), assistant (WhatsApp/SMS), insights
                     (ask, warnings, trends, group, branches, onboarding), platform (plans, agents)
  services/          ledger, balances (allocation), invoicing, payments, matching, mpesa,
                     messaging, kemis, academics, importer, defaults, payroll, assistant
  seed_demo.py       demo school
backend/tests/       end-to-end API tests against PostgreSQL
frontend/src/
  api.ts             fetch client, offline cache, write outbox
  pages/             one file per screen; Parent.tsx is the parent app, LearnerApp.tsx the
                     learner app, Platform.tsx the partner portal
  components/        UI kit, learner and payment forms
```
