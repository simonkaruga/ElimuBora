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
    debug: bool = True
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
    whatsapp_app_secret: str = ""  # when set, inbound webhooks must carry a valid X-Hub-Signature-256
    inbound_sms_token: str = "dev-inbound-sms"  # ?token= on the Africa's Talking incoming-SMS callback
    platform_paybill: str = "4123456"  # ElimuBora's own paybill shown on subscription invoices
    platform_mpesa_passkey: str = ""  # STK passkey for ElimuBora's paybill (falls back to mpesa_passkey)
    trial_days: int = 30  # new schools get every Complete feature, unbilled, for this long
    invoice_due_days: int = 30
    grace_days: int = 14  # after an invoice falls due; then staff accounts become read-only until paid
    billing_sweep_minutes: int = 60  # how often the worker issues invoices and sends billing reminders

    # M-Pesa Daraja: "simulate" runs fully offline; "sandbox"/"production" call Safaricom.
    mpesa_env: str = "simulate"
    mpesa_consumer_key: str = ""
    mpesa_consumer_secret: str = ""
    mpesa_passkey: str = ""
    # Public base URL Safaricom calls back to, e.g. https://api.elimubora.co.ke
    public_base_url: str = "http://localhost:8000"
    # Shared secret appended to callback URLs (Daraja callbacks are unsigned).
    mpesa_callback_token: str = "dev-callback-token"


@lru_cache
def get_settings() -> Settings:
    return Settings()
