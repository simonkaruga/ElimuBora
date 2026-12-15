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

Open http://localhost:8088. Compose runs the API, a `worker` for background jobs, and PostgreSQL. The API connects as `elimubora_app`, a role that cannot bypass row-level security, and runs migrations as the table owner `elimubora`. Set `POSTGRES_PASSWORD` and `APP_DB_PASSWORD` before using it for anything real. The app role is created only when the database volume is first initialised, so an existing volume needs `backend/deploy/init-app-role.sh` run once by hand.

### Option B: local development

Requires Python 3.12, Node 20+ and a local PostgreSQL.

```bash
createdb elimubora
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env                       # optional: defaults work for local dev
.venv/bin/python -m app.seed_demo          # optional demo school
.venv/bin/uvicorn app.main:app --reload --port 8000   # applies migrations on start
.venv/bin/python -m app.worker             # background jobs (or set ELIMU_EMBEDDED_WORKER=true)

cd ../frontend
npm install
npm run dev                                # http://localhost:5173, proxies /api to :8000
```

If port 8000 is taken, run the API elsewhere and point Vite at it: `VITE_API_URL=http://localhost:8100 npm run dev`.

API docs: http://localhost:8000/docs

### Migrations

The schema is managed with Alembic (`backend/migrations`). The API applies pending migrations when it starts (`ELIMU_AUTO_MIGRATE=true`, the default). To run them yourself:

```bash
cd backend
.venv/bin/python -m app.migrate            # upgrade to the latest version, then grant the app role
.venv/bin/python -m app.migrate --check    # exit 1 if migrations are pending
.venv/bin/alembic revision --autogenerate -m "what changed"   # after editing models.py
```

**Backups:** when the owner is not a superuser, plain `pg_dump` stops on row-level security. Use `pg_dump --enable-row-security elimubora`, which dumps every school, and test a restore.

A database created by an earlier version (tables made on startup) is recognised and adopted as the baseline, with no data change.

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

The 105 API tests cover invoicing, M-Pesa C2B and STK (including duplicate callbacks), the exceptions queue, arrears-first allocation, voids and refunds with balanced books, statement import, parent OTP login and isolation, multi-school parents, USSD, attendance SMS, exam ranking, report cards, KEMIS checks, capitation, Excel import, tenant isolation and role permissions. Phase 3 tests also cover PAYE/NSSF/SHIF/housing-levy maths (2025 and 2026 rates), two-person approval of payroll, orders and vouchers, petty-cash limits, budget overspend, bank-statement import and reconciliation, closing and reopening a term, route fees on invoices, bus capacity, boarding, library fines, weighted-average stores and pocket money. Phase 4 tests cover learner PIN login and lockout, quiz marking (single, multi, true/false, short answers by value), the time limit with autosave, two simultaneous quiz starts, homework marking and the parent view, the parent assistant in English and Swahili (balance, M-Pesa prompt, choosing between children), WhatsApp webhook verification and signatures, inbound SMS, ask-the-data, early warnings, branches and the group view, subscription invoices, agent attribution and commission, and isolation between schools. Phase 5 tests check that the migrations match the models, that row-level security hides other schools' rows and refuses cross-school writes, that an SMS code never opens a staff account, two-step sign-in (including code replay and recovery codes), a school requiring it, password reset and change, login throttling, and background jobs (queued, run by the worker, failures recorded). The test database is built from the migrations. Phase 6 tests cover plan features switching on and off, the trial, part payments, credit, repeated and unmatched paybill payments, locking and unlocking, upgrades and deferred downgrades, reminders, and a school being unable to lift its own suspension. Phase 7 tests cover the timetable solver (no class, teacher or room in two places, limits kept, a full 22-class school filled), moving, swapping and locking lessons, who sees the published timetable, homework files both ways and who may open them, file checks, the question bank, randomised papers and their marking, and seeding the demo school from nothing. Phase 8 tests cover option blocks and joint lessons in the solver and by hand (a block always moves whole), learners seeing only the subject they chose, the cover list from absence to SMS, one M-Pesa payment counting once whichever of Safaricom's two messages arrives first, and bus check-in including late syncing and refusing to close a trip with a child on board.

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
| Bus check-in | Mark learners on and off the bus from a phone, also without a signal (checks sync later). Parents get an SMS for the events the school turns on, and see the trips in their app. A trip home cannot be closed while a child is still on the bus. |
| Pocket money by M-Pesa | Parents top up in their app, or pay to the paybill with account `PM` + admission number. The deposit goes to the learner's pocket money, not to fees. |
| Learning (LMS) | Teachers set homework (optionally SMS parents), mark it online or from paper, and share notes, links and videos per grade, stream and subject. The quiz builder has single and multiple choice, true/false and short answers (several accepted answers, case-insensitive, numbers by value), with a time limit, close date, attempts and an answer review; results show each learner's best attempt and how many got each question right. Learners sign in with the school code, admission number and a 6-digit PIN (printable slips, locked after 5 wrong tries); answers autosave and the server enforces the clock. Parents see homework and quiz results. Teachers attach worksheets and share files; learners hand in photos, PDFs or Office files (5 files of 10 MB; photos are made smaller on the phone first) |
| Question bank | Reusable questions by subject, grade, topic and difficulty. The quiz builder picks from the bank or draws some at random, and a quiz's questions can be saved to it. A quiz can give each learner a different set of questions and mix the order of questions and options; a second attempt prefers questions not seen yet |
| Timetable | Set the school day per level, what each class takes (with a starting point from the CBE guidelines), teachers, double lessons, shared rooms, days away and daily limits. A check explains overloads first, then the generator places the lessons with no class, teacher or room in two places, even where primary and junior keep different bells. What cannot fit is listed. Change it by hand (move, swap, lock, another teacher), publish one, print per class or per teacher. Teachers, learners and parents see their own week Joint lessons (several classes, one teacher) and option blocks (several subjects at once, with each learner's choice) are placed and moved as one piece. |
| Cover list | Mark a teacher away for days or part of a day (approved leave is picked up by itself); every lesson left open is listed with the teachers who are free, best first. Fill them all at once or choose, leave a class with work, print the list, and text each covering teacher once. |
| Parent assistant | WhatsApp (Meta Cloud API webhook, signed) and inbound SMS. Understands English, Swahili and Sheng and menu numbers: balance, pay (sends the M-Pesa prompt, "elfu mbili" and "5k" understood), last receipt, results, attendance, homework, pocket money, term dates; asks which child when a parent has several. Staff can try it in Messages, which never sends a payment prompt; usage stats and a conversation log |
| Insights | Ask the data in plain words ("Grade 7 below 40% in maths", "owe over KES 10,000 and not paid in 30 days", Swahili too), shown with what was understood; early warnings when two or more signs show at once (attendance, low or falling marks, unpaid fees) with the reasons; trends for collections, attendance, exam means, enrolment and online learning |
| Group and branches | A director sees every school they run side by side (learners, collections, arrears, attendance) and opens any of them; branches per school with a per-branch breakdown and bulk assignment |
| Onboarding | A checklist on the dashboard for new schools (profile, term, streams, fees, learners, parent phones, staff, paybill, first invoice, first payment) |
| Plans and partners | Free (KES 0), Core (KES 35) and Complete (KES 60) per learner per term, described as in the master plan's pricing table. A partner portal at `/platform` for ElimuBora: admins bill schools, record payments, assign paybill payments that match no school, extend trials, suspend or mark churn, and track paying schools and churn against the Phase 4 gate; agents keep a lead pipeline, sign schools up on their behalf, and earn 10-15% of a school's first-year payments. Schools can also enter an agent code (or open `/login?agent=CODE`) at signup. Schools see their plan and ElimuBora invoices under School setup |
| Billing | New schools get a 30-day trial of every feature. After it, the plan decides what is on: a screen outside the plan says which plan has it, and its data is kept. The worker bills active learners once a term and texts the director when an invoice is issued, nearly due, overdue and locking. Schools pay by M-Pesa prompt or to ElimuBora's paybill with their school code or invoice number; payments clear the oldest invoice first, part payments count and any extra is credit. An upgrade starts at once and bills the difference; a downgrade waits for the next term if this one is already billed. 14 days after the due date staff accounts become read-only until it is paid. Parents, learners, M-Pesa callbacks, billing pages and the data export are never blocked |
| Control | Roles (director, principal, deputy, bursar, teacher, staff, parent), per-school scoping on every query, audit log, full data export (ZIP of CSVs), multi-school switching, group view for directors |
| Account security | Two-step sign-in for staff with any authenticator app (TOTP), 10 single-use recovery codes, codes cannot be replayed; a director can require it for directors, principals and bursars, who are then held on *My account* until they turn it on. Password change, and reset by SMS code, which also needs the authenticator code when two-step sign-in is on, so a SIM swap alone is not enough. Repeated wrong passwords lock that login for 15 minutes. Each session records how it signed in: an SMS code opens parent accounts only, a learner PIN only the learner app |
| Platform | Alembic migrations; PostgreSQL row-level security on every table with a `tenant_id` as a second wall behind the application's own scoping (each request sets the school for its transaction); a background job queue in PostgreSQL (no Redis needed). Invoicing, fee reminders, bulk SMS and report cards for more than `ELIMU_INLINE_JOB_LIMIT` learners (400) are queued and run by the worker with retries, and the screen shows progress then the result |

## Not built yet

These are from the master plan and are **not** in this codebase:

- **Phase 3 gaps:** iTax/NSSF/SHA portal uploads are CSVs to upload by hand (no direct API filing); no bulk salary payment through M-Pesa B2C or bank APIs; no fixed-asset register or depreciation; transport has no live GPS.
- **Phase 4 gaps:** the assistant and "ask the data" use rules, not a language model, so unusual wording gets the menu or a hint. WhatsApp replies are free text, so they only reach a parent inside Meta's 24-hour window (no approved templates yet). Agents are paid outside the system.
- **Biometric devices** and photo-to-marks.
- **LLM features:** report comments, payment suggestions, the parent assistant and "ask the data" are rule-based and work with no API key.
- **Native mobile app:** the frontend is an installable PWA that works offline. A React Native/Expo app with white-label branding is still to do.
- **Phase 5 gaps:** row-level security covers the tables that carry `tenant_id`; their child rows (invoice lines, quiz questions and similar) are reached only through a protected parent, and `memberships`, assistant sessions and agent leads are scoped by the application alone. Sign-in, webhooks, the worker's job claim and the partner portal run before a school is known, so they are not under RLS. There is no QR code on the two-step set-up screen (the key is typed in, or tapped open on the phone); parents and learners have no second factor; there is no "sign out everywhere".

- **Phase 6 gaps:** the pricing table does not say which plan has homework and quizzes, insights, the parent assistant (placed in Core), HR and the library (placed in Complete); change `FEATURES` in `services/billing.py` to move them. Nothing stops someone signing up a second school for another trial. Invoices are not eTIMS tax invoices, and there is no refund of credit in the app.

- **Phase 7 gaps:** the timetable is placed in Core by judgement (the pricing table does not mention it). The usual lessons a week leave out the pastoral programme and indigenous languages, and there are none for senior school. Homework files are stored in the database, so they are covered by its isolation and backups but make both bigger; there is no storage quota and no virus scan. The full export holds uploaded files too and can be large.

- **Phase 8 gaps:** classes in a block must keep the same lesson times. Learners' choices are entered by the school, not by learners, and are not checked against a group size or used to set class lists for marks. Approved leave reaches the cover list only when the staff record is linked to a login. Bus check-in is by name on a phone (no cards or GPS), messages go to the main parent only, and checks that sync more than an hour late are recorded but not texted. An SMS per child per trip costs money: the school chooses which ones to send.

## Going to production

1. Set `ELIMU_SECRET_KEY` to a long random value and `ELIMU_DEBUG=false`. The API refuses to start on the default key once debug is off.
2. Database: connect the API and worker with a role that is not a superuser and has no BYPASSRLS (`ELIMU_DATABASE_URL`), and run migrations as the owner (`ELIMU_MIGRATE_DATABASE_URL`, with `ELIMU_DB_APP_ROLE` naming the app role so it is granted access to new tables). `/api/health` reports `row_level_security: enforced`; it says `bypassed` and the log warns when the API connects as a superuser. Run one or more `python -m app.worker` processes, or set `ELIMU_AUTO_MIGRATE=false` and run `python -m app.migrate` in your deploy step.
3. Ask directors, principals and bursars to turn on two-step sign-in, then require it under *My account* › School rule. Staff signed in before this release sign in again once.
4. Serve the API over HTTPS. Set `ELIMU_PUBLIC_BASE_URL` and a random `ELIMU_MPESA_CALLBACK_TOKEN` (Daraja callbacks are unsigned, so the token in the URL is the check).
5. M-Pesa: set `ELIMU_MPESA_ENV=production` plus the consumer key, secret and passkey; enter the school's paybill under School setup and press *Register callback URLs*. Load the paybill statement daily from Payments › Import statement as a safety net.
6. SMS: `ELIMU_SMS_PROVIDER=africastalking` with `ELIMU_AT_USERNAME`, `ELIMU_AT_API_KEY` and an approved sender ID. Point the delivery-report URL at `/api/messages/delivery-report` and the USSD callback at `/api/ussd`.
7. Parent assistant: for WhatsApp set `ELIMU_WHATSAPP_TOKEN`, `ELIMU_WHATSAPP_PHONE_NUMBER_ID`, `ELIMU_WHATSAPP_APP_SECRET` (signatures are then required) and a random `ELIMU_WHATSAPP_VERIFY_TOKEN`, and register `/api/whatsapp/webhook` in Meta. For SMS, point Africa's Talking incoming messages at `/api/sms/inbound?token=` plus a random `ELIMU_INBOUND_SMS_TOKEN`.
8. Partner portal: create the first ElimuBora admin as a `platform_users` row (role `admin`) for an existing user; set `ELIMU_PLATFORM_PAYBILL` and `ELIMU_PLATFORM_MPESA_PASSKEY` to ElimuBora's own, then press *Register paybill callbacks* under Payments. Keep a worker running: it issues the invoices. When phase 6 is applied to an existing database, schools below Complete get a 30-day trial and overdue invoices fall due that day, so no one is locked without notice.
9. KEMIS: the export follows a reasonable column order and the format rules are per-school settings (`settings.kemis`). Check both against the Ministry's current upload template before relying on them.
10. Data protection: register with the ODPC, sign a DPA with each school and host in-region.

## Layout

```
backend/app/
  main.py            app, CORS, routers
  models.py          ~40 tables; every school-owned row has tenant_id; money in integer cents
  deps.py            auth context, role checks, sign-in method rules, tenant-scoped lookups
  db.py              engine, sessions; sets the school for row-level security per transaction
  migrate.py         apply migrations (python -m app.migrate), grant the app role
  worker.py          background job worker (python -m app.worker)
  routers/           auth, setup, learners, finance, mpesa, parent, messages (+USSD),
                     attendance, academics, compliance (KEMIS, capitation, bills), dashboard, export,
                     hr, accounting, ops, lms (+ learner login), assistant (WhatsApp/SMS), insights
                     (ask, warnings, trends, group, branches, onboarding), platform (plans, agents),
                     account (two-step sign-in, passwords), jobs
  services/          ledger, balances (allocation), invoicing, payments, matching, mpesa,
                     messaging, kemis, academics, importer, defaults, payroll, assistant,
                     jobs (queue), throttle (login lockout),
                     billing (plans, trials, ElimuBora's invoices and payments)
backend/migrations/  Alembic: 0001 baseline schema, 0002 phase 5 tables and RLS policies,
                     0003 billing
backend/deploy/      init-app-role.sh for the Docker database
  seed_demo.py       demo school
backend/tests/       end-to-end API tests against PostgreSQL
frontend/src/
  api.ts             fetch client, offline cache, write outbox
  pages/             one file per screen; Parent.tsx is the parent app, LearnerApp.tsx the
                     learner app, Platform.tsx the partner portal
  components/        UI kit, learner and payment forms
```
