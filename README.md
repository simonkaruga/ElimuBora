# ElimuBora

School management for Kenyan schools: fees that reconcile themselves from M-Pesa, parents who can always get in, CBE assessment and report cards, and KEMIS/capitation tools for public schools.

```
backend/    FastAPI + SQLAlchemy 2 + PostgreSQL (modular monolith, one API for every client)
frontend/   React + TypeScript + Vite: staff web app and parent app in one PWA
```

## Run it

### Option A: Docker (everything included)

```bash
./deploy/setup.sh                # once: writes .env and app.env with random secrets
docker compose up -d --build
```

Open http://localhost:8088. This is the production set-up: debug is off, so sign-in codes are not shown on screen. To try it with the demo school, set `ELIMU_DEBUG=true` in `app.env`, run `docker compose up -d`, then `docker compose exec backend python -m app.seed_demo`.

| Service | What it does |
| --- | --- |
| `db` | PostgreSQL 16 |
| `migrate` | Brings the database up to date as its owner, then exits |
| `backend` | The API. It connects as `elimubora_app`, a role under row-level security that cannot change the schema or the audit log, and it never sees the owner's password |
| `worker` | Background jobs, billing, alerts. Finishes the job in hand before it stops |
| `frontend` | nginx: the app, security headers, and the way in to the API |
| `backup` | Nightly encrypted backups, each one restored to check it (see Backups) |
| `https` | Optional: Caddy with automatic certificates |

`elimubora_app` is created when the database volume is first made. On a volume from an earlier version run `deploy/init-app-role.sh` inside the `db` container once, with `APP_DB_PASSWORD` set, and put the password that volume was made with in `.env` as `POSTGRES_PASSWORD`: `setup.sh` writes new random ones, which an existing volume does not know.

### Option B: local development

Requires Python 3.12, Node 20+ and a local PostgreSQL.

```bash
createdb elimubora
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
cp .env.example .env                       # debug mode and dev settings: without it the API refuses to start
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

The 173 API tests cover invoicing, M-Pesa C2B and STK (including duplicate callbacks), the exceptions queue, arrears-first allocation, voids and refunds with balanced books, statement import, parent OTP login and isolation, multi-school parents, USSD, attendance SMS, exam ranking, report cards, KEMIS checks, capitation, Excel import, tenant isolation and role permissions. Phase 3 tests also cover PAYE/NSSF/SHIF/housing-levy maths (2025 and 2026 rates), two-person approval of payroll, orders and vouchers, petty-cash limits, budget overspend, bank-statement import and reconciliation, closing and reopening a term, route fees on invoices, bus capacity, boarding, library fines, weighted-average stores and pocket money. Phase 4 tests cover learner PIN login and lockout, quiz marking (single, multi, true/false, short answers by value), the time limit with autosave, two simultaneous quiz starts, homework marking and the parent view, the parent assistant in English and Swahili (balance, M-Pesa prompt, choosing between children), WhatsApp webhook verification and signatures, inbound SMS, ask-the-data, early warnings, branches and the group view, subscription invoices, agent attribution and commission, and isolation between schools. Phase 5 tests check that the migrations match the models, that row-level security hides other schools' rows and refuses cross-school writes, that an SMS code never opens a staff account, two-step sign-in (including code replay and recovery codes), a school requiring it, password reset and change, login throttling, and background jobs (queued, run by the worker, failures recorded). The test database is built from the migrations. Phase 6 tests cover plan features switching on and off, the trial, part payments, credit, repeated and unmatched paybill payments, locking and unlocking, upgrades and deferred downgrades, reminders, and a school being unable to lift its own suspension. Phase 7 tests cover the timetable solver (no class, teacher or room in two places, limits kept, a full 22-class school filled), moving, swapping and locking lessons, who sees the published timetable, homework files both ways and who may open them, file checks, the question bank, randomised papers and their marking, and seeding the demo school from nothing. Phase 8 tests cover option blocks and joint lessons in the solver and by hand (a block always moves whole), learners seeing only the subject they chose, the cover list from absence to SMS, one M-Pesa payment counting once whichever of Safaricom's two messages arrives first, and bus check-in including late syncing and refusing to close a trip with a child on board. Phase 9 tests cover signing out everywhere, file space (including two uploads racing for the last of it), errors kept without personal data, the worker stopping cleanly, alerts about late backups, refusing unsafe settings, and what the restricted database role may not do. Review tests pin fixes from a full code review (taking over an account with a parent's phone, racing payments and voids, callbacks without their token, and more). Claude tests use a fake client: what is sent (no names, admission numbers or phones), Claude's answers mapped onto the school's own classes and checked, the daily limit, a school turning it off, and every feature falling back to its rules. Later tests cover admissions from the public form to an admitted learner (duplicates, flooding, privacy between schools), senior-school electives (rules, mark sheets, two learners racing for a subject's last place), discipline, the sick bay, exeat passes at the gate, visitors, leaving certificates, ID cards, fixed assets through purchase, depreciation and sale in the books, and expenses without an eTIMS invoice. Gap tests cover learner photos (checked by content, replaced not added, counted in file space, private to the school), the bus's position reaching parents only while the trip runs, salaries sent to phones once (a bursar cannot send, late, repeated and timed-out Safaricom answers, settling by hand, the books afterwards), and eTIMS invoices signed strictly in number order, held while KRA is down, with voids as credit notes.

One test needs the API to run as its own database role, so it is skipped with a single local role. CI (`.github/workflows/ci.yml`) runs all of them as the restricted role, builds the frontend, and starts the Docker stack from nothing and checks it with `deploy/smoke.sh`.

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
| Sessions | *Sign out other devices* for staff, parents and learners; an admin can sign out a colleague whose phone is lost. A changed or reset password, or a new learner PIN, ends older sessions. Work saved offline waits until the same person signs in again |
| File space | A limit per school by plan (0.5, 5 and 20 GB), or a figure agreed with one school. *Homework & quizzes* › *File space* shows what uses it and clears old handed-in work without touching marks |
| Watching the service | Partner portal › *System*: settings that are not ready for real use, worker, backups, file space, and errors from the API, the worker and browsers. Repeats are counted on one entry, personal data is masked, people get a short code to quote, and new errors and late backups go to a webhook or by SMS |
| Admissions | A public page per school (`/apply/<school>`) where parents apply without signing in and check progress with their reference and phone; an SMS reference; review, interview invitation, offer or decline by SMS; *Admit* creates the learner, guardian and next admission number in one step |
| Senior school | Per grade: compulsory subjects, electives by pathway (STEM, Social Sciences, Arts and Sports Science) with optional group limits; the number of electives and a minimum from the learner's pathway; learners choose in their app while choices are open, or staff choose for them; mark sheets for an elective list only its learners |
| Welfare & gate | Discipline and merits with points, actions and parent SMS (only the principal or director can suspend); repeat-incident list. Sick bay visits visible only to the nurse and leaders, parents told when a child goes home or to hospital (not why), outbreak warning when five learners share a complaint in two days. Exeat passes with a gate code, SMS to the parent when issued, out and back. Visitors' book |
| Documents | Numbered leaving certificates (no fee information: certificates may not be held back over fees) and printable class ID cards |
| Fixed assets & eTIMS | Asset register with tag, place and custodian; purchase, donation or opening balance into the books; monthly straight-line or reducing-balance depreciation; disposal with gain or loss. Supplier bills carry the supplier's eTIMS invoice number, and Expenses warns about bills without one (not deductible) and suppliers without a KRA PIN. Payroll exports an M-Pesa bulk payment file |
| Gaps closed | Learner photos on the learner page and ID cards (shrunk on the phone before upload). The bus phone can share its location during a trip; parents see when the bus was last seen with a map link. The director or head teacher can send approved M-Pesa salaries straight to phones through Safaricom B2C (`SalaryPayment`); a timeout is never retried on its own but settled by hand against the statement. Fee invoices can be signed through KRA eTIMS (OSCU) from an outbox, in gapless number order, with voids sent as credit notes and the KRA invoice number shown on statements |
| Claude (optional) | With `ELIMU_AI_API_KEY` set, Claude (`claude-opus-5-5`) understands *Ask the data* questions in English, Kiswahili or Sheng, drafts report-card comments and quiz questions for a teacher to check, and reads parent messages the assistant's keywords miss. It only chooses filters or one of the assistant's fixed answers; a guessed *pay* asks how much and never sends an M-Pesa prompt. A director can turn it off under Setup › School; each school has a daily limit (`ELIMU_AI_DAILY_CALLS`, 300) and use is counted per day. Without a key, or when Claude is unavailable, every feature uses its rules |
| Avinaya support & control | From the partner portal an admin opens a school's screens in a new tab to help it: read-only, for 15 minutes to 2 hours, never the whole-school download, with a banner on every page. The school sees each visit under Setup › Support & payouts (who, why, which pages), can end it, and the director can switch support access off. Admins can also record a refund of a school's credit. A phone or email gets one free trial; a second school starts on its plan (an admin can still give a trial). Both two-step set-up screens show a QR code (drawn in the browser, no library) |
| Uploads, payouts, WhatsApp | Homework files and photos are scanned by ClamAV when `ELIMU_CLAMAV_HOST` is set (`docker compose --profile antivirus up -d`); with the scanner down, uploads wait instead of slipping through (`ELIMU_CLAMAV_REQUIRED`). A director signed in with two-step sign-in can save the school's own Daraja app and B2C shortcode, sealed with the server's secret key, so salaries leave from the school's shortcode; without them the server's `ELIMU_MPESA_B2C_*` are used. WhatsApp sends free text only inside the 24-hour window after the parent last wrote, and approved templates outside it (`ELIMU_WHATSAPP_OTP_TEMPLATE`, `ELIMU_WHATSAPP_NOTICE_TEMPLATE`); with no template it is skipped and the SMS still goes |
| Platform | Alembic migrations; PostgreSQL row-level security on every table with a `tenant_id` as a second wall behind the application's own scoping (each request sets the school for its transaction); a background job queue in PostgreSQL (no Redis needed). Invoicing, fee reminders, bulk SMS and report cards for more than `ELIMU_INLINE_JOB_LIMIT` learners (400) are queued and run by the worker with retries, and the screen shows progress then the result |

## Not built yet

These are from the master plan and are **not** in this codebase:

- **Phase 3 gaps:** iTax/NSSF/SHA portal uploads are CSVs to upload by hand (no direct API filing); bank salaries are paid by uploading the bank file (no bank API).
- **Phase 4 gaps:** without a Claude key, the assistant and "ask the data" use rules, so unusual wording gets the menu or a hint. WhatsApp templates must be created and approved in Meta's WhatsApp Manager first, then named in the settings. Agents' commission can be sent by M-Pesa B2C from Avinaya's own shortcode (tested in simulate mode only, like salaries), or marked paid after paying another way.
- **Biometric devices** and photo-to-marks.
- **Claude gaps:** payment suggestions are still rule-based; report cards generated in bulk get the rule-based draft (Claude drafts one card at a time when the teacher asks). The Claude features were tested against a fake client, not the live API.
- **Parent app gaps:** the Expo app in [mobile/](mobile/README.md) has sign-in, fees and M-Pesa payment, report cards, homework and quizzes, timetable, attendance, pocket money, the school bus, receipts, notices and push notifications. A school can have its own build (name, colour, icon, app ID). Parents still use the website for anything else. Push was tested on the server side against a stand-in for Expo's service; a real push needs the Expo project and a store or test build on a phone. The website itself has no browser push yet (it would need the `pywebpush` package).
- **Phase 5 gaps:** row-level security covers the tables that carry `tenant_id`; their child rows (invoice lines, quiz questions and similar) are reached only through a protected parent, and `memberships`, assistant sessions and agent leads are scoped by the application alone. Sign-in, webhooks, the worker's job claim and the partner portal run before a school is known, so they are not under RLS. Parents sign in with an SMS code to their phone and learners with a PIN; neither has a second factor.

- **Phase 6 gaps:** the pricing table does not say which plan has homework and quizzes, insights, the parent assistant (placed in Core), HR and the library (placed in Complete); change `FEATURES` in `services/billing.py` to move them. The one-trial rule matches phone and email, so a person with a new phone and email can still get a second trial. A refund is written down in the app, but the money is sent by M-Pesa or bank by hand.

- **Phase 7 gaps:** the timetable is placed in Core by judgement (the pricing table does not mention it). The usual lessons a week follow the ministry's CBE timetabling guidelines, with the indigenous language (2 a week) in Grades 1-3. The pastoral programme (PPI, 1 a week) is held outside the daily periods, so it is not in the generated timetable; a school that wants it there can add a period to its bell. There are none for senior school, where each learner's pathway decides the subjects. Homework files are in the database unless `ELIMU_FILE_STORAGE=s3` (see File storage); virus scanning needs the clamav service running (about 1.5 GB of memory). The full export holds uploaded files too and can be large.

- **Later additions, gaps:** the M-Pesa bulk file's columns follow a common layout, so check it against your portal's template; admissions has no application fee.
- **Gap fixes, limits:** B2C and eTIMS were tested in simulate mode only. Each school can save its own B2C keys; otherwise the server's (`ELIMU_MPESA_B2C_*`) are used, and on a shared server every school without its own keys would pay from that one shortcode. Changing `ELIMU_SECRET_KEY` makes saved keys unreadable, so schools must enter them again. M-Pesa pays whole shillings, so cents stay owed and go with *Record salaries paid*. eTIMS tax codes follow KRA's TIS specification v2.0 (A exempt, B 16%, C zero-rated, D non-VAT, E 8%), but the OSCU endpoint and field names come from integrators' write-ups of KRA's API guide: check them in KRA's sandbox before production. Items are not registered with KRA by the app (enter the classification code KRA gives for the school's fees), and the device key is kept in the school's settings. The bus location comes from the phone of whoever checks learners in, only while that screen is open, and is shown for 20 minutes after the last update.

- **Phase 8 gaps:** classes in a block must keep the same lesson times. Approved leave reaches the cover list only when the staff record is linked to a login. Bus check-in is by name on a phone (no cards), messages go to the main parent only, and checks that sync more than an hour late are recorded but not texted. An SMS per child per trip costs money: the school chooses which ones to send.

- **Phase 9 gaps:** failover to the standby is started by hand (a command), not automatic, and a standby on the same server does not survive losing that server. The off-site copy was tested against a folder, not a cloud account, and nothing deletes old off-site copies: set a lifecycle rule on the bucket. The `https` service was tested with a local certificate, not a public domain. Load test (`deploy/loadtest.py`, demo data, one machine): 100 people at once against 4 API workers gave 71 requests a second with no errors, p50 146 ms and p95 610 ms. The dashboard is the slowest page (p95 870 ms); one worker managed about 27 requests a second. Since then the dashboard runs 31 queries instead of 42 (84 ms to 72 ms alone) and the grades page 10 instead of 21. Run it again on the real server before launch.

## Going to production

The step-by-step launch guide, with the accounts to apply for and how to test each, is in [GO-LIVE.md](GO-LIVE.md). The steps below are the reference.

1. On the server run `./deploy/setup.sh`, then **copy `BACKUP_PASSPHRASE` from `.env` to a safe place elsewhere**: without it no backup can be opened. Fill in `app.env` (steps 4 to 7) and start with `docker compose up -d --build`. `docker compose exec backend python -m app.manage check` lists what is not ready. With debug off the API refuses to start on a default secret, a superuser database role, or unprotected payment and message callbacks.
2. Without Docker: connect the API and worker as a role that is not a superuser and has no BYPASSRLS (`ELIMU_DATABASE_URL`), and run `python -m app.migrate` as the owner in your deploy step with `ELIMU_DB_APP_ROLE` naming that role; set `ELIMU_AUTO_MIGRATE=false` for the API.
3. Staff whose phone has not been proved by an SMS code (a password set at sign-up or by a colleague) can use only the school it was set for; they prove it under *My account* › *Confirm your phone*, which two-step sign-in also needs. Ask directors, principals and bursars to turn on two-step sign-in, then require it under *My account* › School rule. Staff signed in before this release sign in again once.
4. Serve it over HTTPS: point the domain at the server, set `SITE_ADDRESS` in `.env`, and run `docker compose --profile https up -d` (ports 80 and 443). With your own proxy, forward to `HTTP_PORT` and pass `X-Forwarded-Proto`. Set `ELIMU_PUBLIC_BASE_URL` and a random `ELIMU_MPESA_CALLBACK_TOKEN` (Daraja callbacks are unsigned, so the token in the URL is the check). Callback secrets shorter than 12 characters are refused outright, so a forgotten setting fails closed. Set `SITE_URL` in `.env` to the public address (e.g. `https://www.your-domain.co.ke`) so Google results and WhatsApp link previews show the right picture and address.
5. M-Pesa: set `ELIMU_MPESA_ENV=production` plus the consumer key, secret and passkey; enter the school's paybill under School setup and press *Register callback URLs*. Load the paybill statement daily from Payments › Import statement as a safety net.
6. SMS: `ELIMU_SMS_PROVIDER=africastalking` with `ELIMU_AT_USERNAME`, `ELIMU_AT_API_KEY` and an approved sender ID. Point the delivery-report URL at `/api/messages/delivery-report?token=` and the USSD callback at `/api/ussd?token=`, each followed by `ELIMU_INBOUND_SMS_TOKEN` (requests without it are refused).
7. Parent assistant: for WhatsApp set `ELIMU_WHATSAPP_TOKEN`, `ELIMU_WHATSAPP_PHONE_NUMBER_ID`, `ELIMU_WHATSAPP_APP_SECRET` (signatures are then required) and a random `ELIMU_WHATSAPP_VERIFY_TOKEN`, and register `/api/whatsapp/webhook` in Meta. For SMS, point Africa's Talking incoming messages at `/api/sms/inbound?token=` plus a random `ELIMU_INBOUND_SMS_TOKEN`.
8. Partner portal (Avinaya's back office): create the first admin with `docker compose exec backend python -m app.manage create-admin --phone 07… --name "…"`. Admins can only be added or removed from the server (`list-admins`, `remove-admin --phone 07…`), never from the website, and each admin must turn on two-step sign-in at `/platform` before the portal opens (`ELIMU_PLATFORM_ADMIN_MFA`, on by default outside debug). Removing an admin signs them out everywhere, and the last admin cannot be removed. set `ELIMU_PLATFORM_PAYBILL` and `ELIMU_PLATFORM_MPESA_PASSKEY` to ElimuBora's own, then press *Register paybill callbacks* under Payments. Keep a worker running: it issues the invoices. When phase 6 is applied to an existing database, schools below Complete get a 30-day trial and overdue invoices fall due that day, so no one is locked without notice.
9. KEMIS: the export follows a reasonable column order and the format rules are per-school settings (`settings.kemis`). Check both against the Ministry's current upload template before relying on them.
10. Claude (optional): set `ELIMU_AI_API_KEY` to an Anthropic API key and, if wanted, `ELIMU_AI_MODEL` and `ELIMU_AI_DAILY_CALLS`. Results, class and subject names and parents' messages are then sent to Anthropic: mention it in each school's data processing agreement.
11. Data protection: register with the ODPC, sign a DPA with each school and host in-region.
12. Watching: set `ELIMU_ALERT_WEBHOOK_URL` or `ELIMU_ALERT_PHONES` and try it with `python -m app.manage test-alert`. Point an outside uptime monitor at `/api/health/all`: it answers 503 when the database, the worker or the backups have stopped.

To upgrade: `docker compose exec backup backup now`, pull the new code, then `RELEASE=$(git rev-parse --short HEAD) docker compose up -d --build`.

## Backups

Every night at 02:00 Nairobi time (`BACKUP_HOUR`) the `backup` service dumps the whole database, uploaded files included, encrypts it with `BACKUP_PASSPHRASE`, restores it into a scratch database and compares the row count of every table. Only then does it count as good. It keeps 14 days, plus the first backup of each month for a year. A failed or late backup raises an alert.

**Keep a copy off the server.** Set `BACKUP_REMOTE=offsite:bucket-name` in `.env` and the account in `rclone.env`, for example for S3-style storage:

```
RCLONE_CONFIG_OFFSITE_TYPE=s3
RCLONE_CONFIG_OFFSITE_PROVIDER=Cloudflare
RCLONE_CONFIG_OFFSITE_ACCESS_KEY_ID=…
RCLONE_CONFIG_OFFSITE_SECRET_ACCESS_KEY=…
RCLONE_CONFIG_OFFSITE_ENDPOINT=https://…
```

To restore (on a new server, first put the old `.env` and `app.env` back and start the stack):

```bash
docker compose exec backup backup fetch                # what is off-site; add a name to bring it back
docker compose exec backup backup list
docker compose exec backup backup restore elimubora-20261215-020000   # beside the live database
docker compose stop backend worker backup
docker compose run --rm --no-deps backup swap          # the old database is kept under another name
docker compose up -d
```

### File storage

Homework files and learner photos are kept in the database by default, so the nightly backup covers them. A big
school's files soon make the database and every backup heavy. To keep them in a bucket instead, set in `app.env`:

```
ELIMU_FILE_STORAGE=s3
ELIMU_S3_ENDPOINT=https://<account>.r2.cloudflarestorage.com   # or https://s3.<region>.amazonaws.com, Backblaze, MinIO
ELIMU_S3_BUCKET=elimubora-files
ELIMU_S3_REGION=auto                                           # R2: auto; AWS: the bucket's region
ELIMU_S3_ACCESS_KEY=…
ELIMU_S3_SECRET_KEY=…
```

Then:

1. `python -m app.manage test-storage` writes, reads and deletes one object.
2. New uploads go to the bucket.
3. `python -m app.manage move-files` (or `--school <id>` for one school) moves what is already stored. Each file is read back and compared before the database copy is emptied.

Some things to know:

- **Keep the bucket private.** Files are only handed out by the API, after its checks. Object keys are random, never the file name.
- **The nightly database backup no longer includes the files.** Turn on the bucket's versioning, or copy it off-site with rclone, so a deleted file can come back.
- **Unused objects are cleaned up daily.** The worker deletes objects that no row points to any more and that are over a day old: a deleted homework, a replaced photo, an upload whose save failed.
- **What was tested:** the request signing (AWS Signature V4, no AWS library) against a real S3 server (SeaweedFS). The homework file tests also pass with files kept there.

### Restore to any minute

The database also writes every change, compressed, to the `walarchive` volume (at least every 5 minutes), and each nightly run takes a physical base backup (`*.base.tar.gpg`, kept `BACKUP_KEEP_PITR_DAYS`, 7 days) and checks it opens. Together they restore the database as it was at any minute in that time, for example just before a mistaken bulk delete. With `BACKUP_REMOTE` set, the archive is also copied off-site, encrypted, every 5 minutes. A crash loses at most the last 5 minutes.

```bash
docker compose exec backup backup list                 # base backups, and the size of the WAL archive
docker compose exec backup backup pitr elimubora-20261215-020000 "2026-12-15 10:14"   # Nairobi time
docker compose stop backend worker backup
docker compose run --rm --no-deps backup swap
docker compose up -d
```

The time must be after the base backup was taken and before the newest archived change; otherwise it stops and says so. `/api/health/all` answers 503 when changes stop reaching the archive.

### Standby database

`docker compose --profile standby up -d` starts a second database that follows the main one change by change (tested: a new row reached it within a second) and refuses writes. If the main database is lost:

```bash
docker compose exec -u postgres standby pg_ctl promote -D /var/lib/postgresql/data
# then in app.env point ELIMU_DATABASE_URL (and the migrate and backup services) at host "standby" instead of "db"
docker compose up -d
```

On the same server it guards against a damaged database. To survive losing the whole server, run it on a second one: set `PRIMARY_HOST` there to the first server's private address, publish the main database's port 5432 on the private network only, and give it the same `POSTGRES_PASSWORD`.

## Layout

```
backend/app/
  main.py            app, CORS, routers
  models.py          ~40 tables; every school-owned row has tenant_id; money in integer cents
  deps.py            auth context, role checks, sign-in method rules, tenant-scoped lookups
  db.py              engine, sessions; sets the school for row-level security per transaction
  migrate.py         apply migrations (python -m app.migrate), grant the app role
  worker.py          background job worker (python -m app.worker)
  seed_demo.py       demo school
  manage.py          check the configuration, create the first admin, test alerts
  routers/           auth, setup, learners, finance, mpesa, parent, messages (+USSD),
                     attendance, academics, compliance (KEMIS, capitation, bills), dashboard, export,
                     hr, accounting, ops, lms (+ learner login), assistant (WhatsApp/SMS), insights
                     (ask, warnings, trends, group, branches, onboarding), platform (plans, agents),
                     account (two-step sign-in, passwords), jobs
  services/          ledger, balances (allocation), invoicing, payments, matching, mpesa,
                     messaging, kemis, academics, importer, defaults, payroll, assistant,
                     jobs (queue), throttle (login lockout),
                     billing (plans, trials, ElimuBora's invoices and payments)
mobile/              the parent app (Expo / React Native); build and store steps in mobile/README.md
backend/migrations/  Alembic: 0001 baseline schema, 0002 phase 5 tables and RLS policies,
                     0003 billing, 0004 to 0006 phases 7 to 9
deploy/              setup.sh (secrets), smoke.sh (check a running stack), init-app-role.sh, Caddyfile,
                     backup/ (the backup service)
backend/tests/       end-to-end API tests against PostgreSQL
frontend/src/
  api.ts             fetch client, offline cache, write outbox
  pages/             one file per screen; Parent.tsx is the parent app, LearnerApp.tsx the
                     learner app, Platform.tsx the partner portal
  components/        UI kit, learner and payment forms
```
