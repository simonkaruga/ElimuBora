import os
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All settings come from environment variables prefixed ELIMU_ (or a .env file)."""

    model_config = SettingsConfigDict(env_file=".env", env_prefix="ELIMU_", extra="ignore")

    app_name: str = "ElimuBora"
    # Unix-socket connection to a local Postgres as the current OS user by default.
    database_url: str = "postgresql+psycopg:///elimubora"
    # Migrations run as the schema owner. Leave unset to use database_url (fine when that role owns the tables).
    migrate_database_url: str | None = None
    # When the app connects as a separate role, migrations grant it read/write on every table.
    db_app_role: str | None = None
    # Run pending migrations when the API starts. Turn off if you run "python -m app.migrate" in your deploy.
    auto_migrate: bool = True
    # Bulk work above this many learners goes to the job queue instead of running inside the request.
    inline_job_limit: int = 400
    # Run the job worker as a thread inside the API (one-box installs). Otherwise run "python -m app.worker".
    embedded_worker: bool = False
    secret_key: str = "dev-secret-change-me-before-going-live-0000"
    # In debug mode OTP codes are returned in the API response so you can log in without an SMS gateway.
    # Off unless asked for (dev.sh, .env.example and the tests turn it on), so a server set up by hand is never
    # left handing out sign-in codes.
    debug: bool = False
    release: str = ""  # the version that is running (a git commit), shown with errors
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    # Sessions: parents get long sessions so they are not locked out; staff shorter.
    parent_token_days: int = 90
    staff_token_hours: int = 12
    otp_ttl_seconds: int = 300
    otp_max_per_hour: int = 5

    # SMS: "console" logs messages and marks them sent; "africastalking" sends for real.
    sms_provider: str = "console"
    at_username: str = "sandbox"
    at_api_key: str = ""
    at_sender_id: str = ""
    sms_cost_cents: int = 80  # cost per 160-char segment, in KES cents, shown to the school

    # WhatsApp Cloud API (optional). When set, OTPs and receipts are also sent over WhatsApp.
    whatsapp_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_verify_token: str = "dev-whatsapp-verify"  # echoed back when Meta verifies the webhook
    # Approved message templates (WhatsApp Manager), for messages outside the 24-hour window. The OTP template is
    # an "authentication" template with a copy-code button; the notice template has one body variable {{1}} that
    # carries the whole message. Empty: outside the window, WhatsApp is skipped and the SMS still goes.
    whatsapp_otp_template: str = ""
    whatsapp_notice_template: str = ""
    whatsapp_template_lang: str = "en"
    # Parent app push notifications, through Expo's push service (free). "log" only writes them to the log.
    # Homework files and learner photos: "database" (default) or "s3" for an S3-compatible bucket (R2, S3, B2, MinIO).
    file_storage: str = "database"
    s3_endpoint: str = ""  # e.g. https://<account>.r2.cloudflarestorage.com or https://s3.eu-west-1.amazonaws.com
    s3_bucket: str = ""
    s3_region: str = "auto"  # R2: auto; AWS: the bucket's region
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_timeout: float = 30.0
    push_provider: str = "expo"
    expo_push_url: str = "https://exp.host/--/api/v2/push/send"
    expo_access_token: str = ""  # only if "enhanced push security" is turned on in the Expo account
    whatsapp_app_secret: str = ""  # when set, inbound webhooks must carry a valid X-Hub-Signature-256
    inbound_sms_token: str = "dev-inbound-sms"  # ?token= on the Africa's Talking callbacks: SMS, delivery reports, USSD
    # Avinaya's platform admins must use two-step sign-in (outside debug): until they turn it on, the partner
    # portal opens only its set-up screen. Agents never see school data, so it is their choice.
    platform_admin_mfa: bool = True
    signup_limit: int = 5  # new schools from one address in 15 minutes
    platform_paybill: str = "4123456"  # ElimuBora's own paybill shown on subscription invoices
    platform_mpesa_passkey: str = ""  # STK passkey for ElimuBora's paybill (falls back to mpesa_passkey)
    trial_days: int = 30  # new schools get every Complete feature, unbilled, for this long
    invoice_due_days: int = 30
    first_invoice_due_days: int = 7  # the first invoice after a free trial
    annual_discount_pct: int = 10  # off when a school pays three terms at once (an admin can set it per school)
    year_offer_days: int = 14  # an unpaid pay-a-year offer lapses after this; money paid towards it becomes credit
    grace_days: int = 14  # after an invoice falls due; then staff accounts become read-only until paid
    locked_remind_days: int = 7  # while read-only, the director and bursar are reminded this often
    staff_block_days: int = 14  # days read-only before only the director can sign in (0: never)
    followup_after_locked_days: int = 60  # then ElimuBora is alerted to call the school; nobody is cut off
    billing_sweep_minutes: int = 60  # how often the worker issues invoices and sends billing reminders

    # Space for uploaded files per school, by plan. An ElimuBora admin can agree another figure with one school.
    storage_mb_free: int = 500
    storage_mb_core: int = 5 * 1024
    storage_mb_complete: int = 20 * 1024

    # Watching the service. New errors and late backups go to a webhook (Slack, Teams, Discord and others take
    # {"text": ...}) and by SMS to these phones. Both empty: they only show in the partner portal > System.
    alert_webhook_url: str = ""
    alert_phones: list[str] = []
    expect_backups: bool = False  # true where the backup service runs: warn when the last good one is too old
    backup_max_age_hours: int = 26
    error_keep_days: int = 90

    # Claude (Anthropic) for plain-language questions, comment drafts, question drafts and the parent assistant.
    # Empty: those features use their built-in rules. ANTHROPIC_API_KEY is read too when this is empty.
    ai_api_key: str = ""
    ai_model: str = "claude-opus-5-5"
    ai_daily_calls: int = 300  # per school, so one school cannot run up the bill
    ai_timeout_seconds: float = 60

    # M-Pesa Daraja: "simulate" runs fully offline; "sandbox"/"production" call Safaricom.
    mpesa_env: str = "simulate"
    mpesa_consumer_key: str = ""
    mpesa_consumer_secret: str = ""
    mpesa_passkey: str = ""
    # Public base URL Safaricom calls back to, e.g. https://api.elimubora.co.ke
    public_base_url: str = "http://localhost:8000"
    # Shared secret appended to callback URLs (Daraja callbacks are unsigned).
    mpesa_callback_token: str = "dev-callback-token"
    # B2C, for paying salaries straight to phones. The security credential is the initiator's password encrypted
    # with Safaricom's certificate: make it on the Daraja portal and paste it here. Empty: payouts are off
    # (except with mpesa_env=simulate, which pretends).
    mpesa_b2c_shortcode: str = ""
    mpesa_b2c_initiator: str = ""
    mpesa_b2c_security_credential: str = ""

    # ClamAV virus scanning of uploads (services/antivirus.py). Empty host: uploads are not scanned.
    clamav_host: str = ""
    clamav_port: int = 3310
    clamav_timeout: float = 30.0
    clamav_required: bool = True  # with a host set: refuse uploads while clamd is down

    # KRA eTIMS (OSCU) for signing fee invoices: "simulate" signs locally and sends nothing; "sandbox" and
    # "production" call KRA. Each school turns it on and gives its PIN, branch and device serial under Setup.
    etims_env: str = "simulate"


@lru_cache
def get_settings() -> Settings:
    return Settings()


def problems(s: Settings, rls: str = "unknown") -> tuple[list[str], list[str]]:
    """(what must be fixed before going live, what works but is probably not meant). Nothing is fatal in debug."""
    stop, warn = [], []
    if s.secret_key.startswith("dev-") or len(s.secret_key) < 32:
        stop.append("Set ELIMU_SECRET_KEY to a long random value (32 characters or more)")
    if rls == "bypassed":
        stop.append("The database role is a superuser or has BYPASSRLS, so row-level security is off. Connect the "
                    "API as a plain role (see README, Going to production)")
    if s.mpesa_env != "simulate" and s.mpesa_callback_token.startswith("dev-"):
        stop.append("Set ELIMU_MPESA_CALLBACK_TOKEN: anyone who knows the default could post fake payments")
    for name, value in (("ELIMU_MPESA_CALLBACK_TOKEN", s.mpesa_callback_token), ("ELIMU_INBOUND_SMS_TOKEN", s.inbound_sms_token)):
        if len(value or "") < 12:
            stop.append(f"Set {name} to a random value of 12 characters or more: callbacks are refused until then")
    if s.inbound_sms_token.startswith("dev-"):
        stop.append("Set ELIMU_INBOUND_SMS_TOKEN to a random value: the USSD and SMS callbacks answer with fee balances")
    if s.whatsapp_token and not s.whatsapp_app_secret:
        stop.append("Set ELIMU_WHATSAPP_APP_SECRET: without it, incoming WhatsApp messages are not verified")
    if s.mpesa_env != "simulate" and not s.mpesa_b2c_security_credential:
        warn.append("No server-wide B2C keys (ELIMU_MPESA_B2C_*): only schools that saved their own payout keys "
                    "can pay salaries to phones")
    if s.file_storage not in ("database", "s3"):
        stop.append("ELIMU_FILE_STORAGE must be database or s3")
    elif s.file_storage == "s3" and not (s.s3_endpoint and s.s3_bucket and s.s3_access_key and s.s3_secret_key):
        stop.append("ELIMU_FILE_STORAGE=s3 needs ELIMU_S3_ENDPOINT, ELIMU_S3_BUCKET, ELIMU_S3_ACCESS_KEY and "
                    "ELIMU_S3_SECRET_KEY")
    elif s.file_storage == "database":
        warn.append("Homework files and photos are kept in the database, so backups grow with them: for a big "
                    "school use ELIMU_FILE_STORAGE=s3 (see README, File storage)")
    if not s.clamav_host:
        warn.append("Uploaded files are not scanned for viruses (ELIMU_CLAMAV_HOST): start the clamav service")
    if s.etims_env == "simulate":
        warn.append("KRA eTIMS is simulated (ELIMU_ETIMS_ENV): invoices are signed locally, not by KRA")
    if s.mpesa_env == "simulate":
        warn.append("M-Pesa is simulated (ELIMU_MPESA_ENV): payments are pretend and no money moves")
    if s.sms_provider != "africastalking" or not s.at_api_key:
        warn.append("SMS are only written to the log (ELIMU_SMS_PROVIDER): parents cannot receive sign-in codes")
    if not s.public_base_url.startswith("https://"):
        warn.append("ELIMU_PUBLIC_BASE_URL is not an https address: Safaricom cannot call back")
    if not (s.ai_api_key or os.environ.get("ANTHROPIC_API_KEY")):
        warn.append("Claude is not set up (ELIMU_AI_API_KEY): questions, comments and the assistant use simple rules")
    if not s.alert_webhook_url and not s.alert_phones:
        warn.append("No one is alerted about errors (ELIMU_ALERT_WEBHOOK_URL or ELIMU_ALERT_PHONES)")
    if not s.expect_backups:
        warn.append("Backups are not being watched (ELIMU_EXPECT_BACKUPS)")
    return stop, warn
