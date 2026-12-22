# Taking ElimuBora live

The software is finished for launch. What is left are accounts only Avinaya can open, a server, and a few checks.
Work through this in order. The accounts take the longest, so apply for them on day 1.

## Day 1: apply for the accounts (they take days to weeks)

| Account | Where | What you get | Typical wait |
|---|---|---|---|
| Safaricom Daraja | developer.safaricom.co.ke: create an app with M-Pesa Express and C2B, then **Go Live** with Avinaya's paybill | Consumer key and secret, passkey, a paybill that sends confirmations to ElimuBora | 1–3 weeks (needs the paybill, KRA PIN and business documents) |
| Avinaya's own paybill | Safaricom business (M-Pesa for Business) | The paybill schools pay their ElimuBora invoices to | 1–2 weeks |
| Africa's Talking | africastalking.com: create an account, top up, request a **sender ID** (e.g. ELIMUBORA) | Username, API key, approved sender ID | Sender ID: 1–3 weeks; plain SMS works the same day |
| Domain | Any Kenyan registrar (e.g. a .co.ke domain) | The address schools and parents use | Same day |
| Server | A cloud server in or near Kenya: 4 GB memory, 2 CPUs, 80 GB disk, Ubuntu 24.04 (6 GB if you run virus scanning). A second, smaller one for the standby database | Where ElimuBora runs | Same day |
| Data Commissioner | odpc.go.ke: register Avinaya Solutions Ltd as a data processor (and controller for its own customers) | A registration certificate | 2–6 weeks |
| Optional: WhatsApp | Meta Business: verify Avinaya, add a WhatsApp number, create two templates (an *authentication* template for sign-in codes and a *utility* template with one variable `{{1}}`) | Token, phone number id, app secret, template names | 1–2 weeks |
| Optional: KRA eTIMS | itax.kra.go.ke, for each school that wants signed invoices: register an OSCU device | Branch id, device serial | Per school |
| Parent app stores | Google Play Console (USD 25 once), Apple Developer (USD 99 a year, as an organisation), Expo (free), Firebase (free, for Android notifications) | Avinaya's store listings and push notifications | Google: 1–3 days, plus 14 days of closed testing on a new personal account. Apple: 1–2 weeks with a D-U-N-S number |
| File storage | Cloudflare R2, AWS S3 or Backblaze B2: a **private** bucket and a key for it | Homework files and photos off the database | Same day |
| Optional: M-Pesa B2C | Safaricom Daraja: B2C on Avinaya's shortcode (initiator and security credential) | Paying agents' commission from the portal; also salaries for schools without their own keys | 1–3 weeks |
| Optional: Claude | console.anthropic.com | API key for the smart assistant (the rule-based one works without it) | Same day |

**Never paste keys into a chat, an email or a document.** They go only into `app.env` on the server.

## Day 2–3: the server

1. Point the domain at the server: an `A` record for `www` (and the bare domain) to the server's address.
2. On the server, as a user who can run Docker:
   ```sh
   git clone https://github.com/simonkaruga/ElimuBora.git && cd ElimuBora
   ./deploy/setup.sh
   ```
3. **Copy `BACKUP_PASSPHRASE` from `.env` to a safe place off the server** (a password manager). Without it no
   backup can ever be opened.
4. In `.env` set `SITE_ADDRESS=www.your-domain.co.ke` and `SITE_URL=https://www.your-domain.co.ke`.
5. In `app.env` set `ELIMU_PUBLIC_BASE_URL=https://www.your-domain.co.ke`.
6. Start it with https:
   ```sh
   docker compose --profile https up -d --build
   ```
   Open `https://www.your-domain.co.ke`: the landing page should load with a padlock.
7. Run the check. It lists everything not ready yet; "must fix" items stop the API from starting.
   ```sh
   docker compose exec backend python -m app.manage check
   ```

## Your admin account

```sh
docker compose exec backend python -m app.manage create-admin --phone 0797033513 --name "Your name"
```
Then open `/platform`, sign in, and turn on two-step sign-in (scan the QR code with Google or Microsoft
Authenticator). **Save the recovery codes somewhere safe.** Create a second admin for someone you trust, so one lost
phone never locks Avinaya out.

## When the accounts arrive

Put each one into `app.env`, then `docker compose up -d` to apply it, and test it:

**M-Pesa**
```
ELIMU_MPESA_ENV=production
ELIMU_MPESA_CONSUMER_KEY=…
ELIMU_MPESA_CONSUMER_SECRET=…
ELIMU_MPESA_PASSKEY=…
ELIMU_PLATFORM_PAYBILL=…            # Avinaya's paybill
ELIMU_PLATFORM_MPESA_PASSKEY=…
```
```sh
docker compose exec backend python -m app.manage test-mpesa                    # checks the keys
docker compose exec backend python -m app.manage test-mpesa --phone 07XXXXXXXX # KES 1 prompt to your phone
```
Pay the KES 1 prompt and check it arrives (Partner portal › Payments). Then in the portal press
*Register paybill callbacks*. Each school enters its own paybill under Setup › School and presses
*Register callback URLs*; pay KES 10 into it and watch it match to a learner.

**SMS**
```
ELIMU_SMS_PROVIDER=africastalking
ELIMU_AT_USERNAME=…
ELIMU_AT_API_KEY=…
ELIMU_AT_SENDER_ID=ELIMUBORA
ELIMU_INBOUND_SMS_TOKEN=…   # a random value; setup.sh made one
```
```sh
docker compose exec backend python -m app.manage test-sms --phone 07XXXXXXXX
```
Then sign in as a parent on a phone: the code must arrive by SMS.

**Alerts** (so you hear about problems before schools do)
```
ELIMU_ALERT_PHONES=["0797033513"]
```
```sh
docker compose exec backend python -m app.manage test-alert
```
Also point a free uptime monitor (e.g. UptimeRobot) at `https://www.your-domain.co.ke/api/health/all`.

**Virus scanning** (recommended): `docker compose --profile https --profile antivirus up -d`, then
`ELIMU_CLAMAV_HOST=clamav` in `app.env`.

**File storage** (before schools upload much homework)
```
ELIMU_FILE_STORAGE=s3
ELIMU_S3_ENDPOINT=https://…
ELIMU_S3_BUCKET=…
ELIMU_S3_REGION=auto
ELIMU_S3_ACCESS_KEY=…
ELIMU_S3_SECRET_KEY=…
```
```sh
docker compose exec backend python -m app.manage test-storage
docker compose exec backend python -m app.manage move-files      # what is already in the database
```
Turn on versioning for the bucket, or copy it off-site: the nightly backup no longer includes these files.

**Parent app**: follow `mobile/README.md` (set the server address, `eas init`, the Firebase file for Android
notifications, then `eas build` and `eas submit`). Test on a real phone: a cash receipt recorded on the website
must arrive as a notification within seconds.

**Agents' commission by M-Pesa** (optional): `ELIMU_MPESA_B2C_SHORTCODE`, `ELIMU_MPESA_B2C_INITIATOR` and
`ELIMU_MPESA_B2C_SECURITY_CREDENTIAL` for Avinaya's own shortcode. Send the first one for a small amount and check
the receipt in the portal against Avinaya's M-Pesa statement.

**Off-site backups**: set `BACKUP_REMOTE` in `.env` and the bucket details in `rclone.env` (see the README's
Backups section). Then restore one backup to a spare machine once, to prove it works.

## Before the first paying school

- [ ] `python -m app.manage check` shows no "must fix" items
- [ ] A real KES 1 STK prompt and a real paybill payment both arrived and matched
- [ ] A real SMS sign-in code arrived on a parent's phone
- [ ] The parent app, installed from a test build, signed in, paid KES 1 and got the receipt as a notification
- [ ] `test-storage` passed and existing files were moved (`move-files`)
- [ ] `test-alert` reached your phone; the uptime monitor is on
- [ ] Backups run nightly (Partner portal › System) and one restore was tried, including a restore to a chosen minute (`backup pitr`)
- [ ] Optional but recommended: a standby database on a second server (README › Standby database)
- [ ] Two Avinaya admins, both with two-step sign-in and saved recovery codes
- [ ] Data Commissioner registration done; a data processing agreement signed with the school
- [ ] Have a lawyer read the privacy policy (`/privacy`) and terms (`/terms`)
- [ ] An outside security test (penetration test), at least before the first 10 schools
- [ ] Load test on the real server: `python deploy/loadtest.py --base https://… --users 100` (against a test
      copy, never during school hours)

## Being found on Google and by AI assistants

The home page, the guides (`/guides`) and the legal pages are written out as real HTML when the site is built.
Each published school website is served as plain HTML to search engines, AI assistants and link previews. For
the addresses in them to be right:

- [ ] Build with `VITE_SITE_URL=https://your-domain` and set `ELIMU_PUBLIC_BASE_URL` to the same address
- [ ] Open `https://your-domain/robots.txt`, `/sitemap.xml` and `/llms.txt` and check the addresses in them
- [ ] If Cloudflare or another firewall sits in front, make sure it does not block AI crawlers (GPTBot,
      OAI-SearchBot, PerplexityBot, ClaudeBot): some turn this on by default
- [ ] Google Search Console: add the domain and submit `https://your-domain/sitemap.xml`
- [ ] Bing Webmaster Tools: the same (Bing's index also feeds several AI assistants)
- [ ] Google Business Profile for Avinaya Solutions Ltd, with the same name, phone and one-line description
- [ ] Once a month, ask ChatGPT, Gemini and Perplexity the questions a school director would ask, and note
      whether ElimuBora is named and which sites they cite
- [ ] When a rate in a guide changes (PAYE, NSSF, SHIF, the housing levy), update the guide and its `updated` date
      in `frontend/src/content/guides.ts`

## The first school

Open it from the Partner portal (Schools › Open a school), give the director the one-time password by phone, and
sit with the bursar for the first fee import. Keep their old method running alongside for the first month.

Card and Airtel Money (optional, per school): the school opens its own account at paystack.com (Paystack asks for the school's business
documents and bank account and checks them before live payments). The director then pastes
the live public and secret keys under School setup › Support & payments, and copies the webhook URL shown there
into Paystack (Settings › API Keys & Webhooks). Money settles to the school's bank; Avinaya never holds it. Test
it with the school's test keys first. Parents then see "Card or Airtel Money" next to "Pay with M-Pesa".

The M-Pesa, Visa, Mastercard and Airtel logos on the home page and the parent's pay button are in
`frontend/public/pay/` (`m-pesa.png`, `visa.png`, `mastercard.png`, `airtel-money.png`). They were made from the
copies on Wikimedia Commons. Before launch, replace each with the brand's own file under the same name, unchanged:
Visa from brand.visa.com, Mastercard from mastercard.com/brandcenter, M-Pesa from Safaricom, and the Airtel Money
mark (the current file is the Airtel logo) from Airtel or Paystack. A missing file shows the brand's name instead.
