"""ElimuBora data model.

Rules that hold everywhere:
- Every school-owned row carries tenant_id; every query is scoped by it (see deps.Ctx).
- Money is integer cents in KES (columns end in _cents).
- History is appended, not overwritten: enrollments per term, voided (never deleted) payments,
  reversing journal entries, frozen report-card snapshots.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def tenant_fk() -> Mapped[int]:
    return mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)


# --------------------------------------------------------------------------- tenancy

class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    kind: Mapped[str] = mapped_column(String(20), default="private")  # private | public
    county: Mapped[str | None] = mapped_column(String(80))
    uic: Mapped[str | None] = mapped_column(String(40))  # KEMIS institution code
    mpesa_shortcode: Mapped[str | None] = mapped_column(String(20), unique=True)
    sms_sender_id: Mapped[str | None] = mapped_column(String(20))
    phone: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(200))
    address: Mapped[str | None] = mapped_column(String(300))
    plan: Mapped[str] = mapped_column(String(20), default="core")
    trial_ends_on: Mapped[date | None] = mapped_column(Date)  # every Complete feature, unbilled, until this day
    pending_plan: Mapped[str | None] = mapped_column(String(20))  # a downgrade waiting for the next term
    storage_limit_mb: Mapped[int | None] = mapped_column(Integer)  # file space agreed with this school; else its plan's
    settings: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Branch(Base):
    __tablename__ = "branches"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    name: Mapped[str] = mapped_column(String(120))


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(String(200))
    phone: Mapped[str | None] = mapped_column(String(20), unique=True)
    email: Mapped[str | None] = mapped_column(String(200), unique=True)
    password_hash: Mapped[str | None] = mapped_column(String(200))
    # Set while nobody has proved, with an SMS code, that whoever chose the password holds this phone (a new school's
    # sign-up, a colleague added by an admin). Such a password opens staff roles in that one school and nothing else.
    password_tenant_id: Mapped[int | None] = mapped_column(Integer)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # every sign-in token carries this number; raising it signs the person out on every device
    session_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    memberships: Mapped[list[Membership]] = relationship(back_populates="user")


ROLES = ("director", "principal", "deputy", "bursar", "teacher", "staff", "parent", "learner")


class Membership(Base):
    """A user's role in one school. A parent with children in two schools has two memberships."""

    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("user_id", "tenant_id", "role"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    tenant_id: Mapped[int] = tenant_fk()
    branch_id: Mapped[int | None] = mapped_column(ForeignKey("branches.id"))
    role: Mapped[str] = mapped_column(String(20))
    # What a general "staff" login is for (deps.DUTIES): the nurse opens health records, the office the learner
    # register export. A guard, cook or driver has none, and so sees neither.
    duties: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    user: Mapped[User] = relationship(back_populates="memberships")
    tenant: Mapped[Tenant] = relationship()


class OtpCode(Base):
    __tablename__ = "otp_codes"
    id: Mapped[int] = mapped_column(primary_key=True)
    phone: Mapped[str] = mapped_column(String(20), index=True)
    code_hash: Mapped[str] = mapped_column(String(200))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    used: Mapped[bool] = mapped_column(Boolean, default=False)
    channels: Mapped[str] = mapped_column(String(40), default="sms")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(80))
    entity: Mapped[str] = mapped_column(String(60))
    entity_id: Mapped[int | None] = mapped_column(BigInteger)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class Counter(Base):
    """Per-school sequences for receipt and invoice numbers."""

    __tablename__ = "counters"
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[int] = mapped_column(BigInteger, default=0)


# --------------------------------------------------------------------------- academic calendar

class AcademicYear(Base):
    __tablename__ = "academic_years"
    __table_args__ = (UniqueConstraint("tenant_id", "year"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    year: Mapped[int] = mapped_column(Integer)
    is_current: Mapped[bool] = mapped_column(Boolean, default=False)


class Term(Base):
    __tablename__ = "terms"
    __table_args__ = (UniqueConstraint("tenant_id", "academic_year_id", "number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    academic_year_id: Mapped[int] = mapped_column(ForeignKey("academic_years.id", ondelete="CASCADE"))
    number: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(40))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    is_current: Mapped[bool] = mapped_column(Boolean, default=False)
    academic_year: Mapped[AcademicYear] = relationship()


LEVELS = ("pre_primary", "primary", "junior", "senior", "legacy")


class Grade(Base):
    __tablename__ = "grades"
    __table_args__ = (UniqueConstraint("tenant_id", "name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    name: Mapped[str] = mapped_column(String(40))
    level: Mapped[str] = mapped_column(String(20))
    order: Mapped[int] = mapped_column(Integer, default=0)
    streams: Mapped[list[Stream]] = relationship(back_populates="grade", order_by="Stream.name")


class Stream(Base):
    __tablename__ = "streams"
    __table_args__ = (UniqueConstraint("tenant_id", "grade_id", "name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    grade_id: Mapped[int] = mapped_column(ForeignKey("grades.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(40))
    class_teacher_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    grade: Mapped[Grade] = relationship(back_populates="streams")


class Subject(Base):
    """A subject (8-4-4/IGCSE) or a CBE learning area."""

    __tablename__ = "subjects"
    __table_args__ = (UniqueConstraint("tenant_id", "code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    name: Mapped[str] = mapped_column(String(120))
    code: Mapped[str] = mapped_column(String(20))
    levels: Mapped[str] = mapped_column(String(120), default="")  # comma list of LEVELS
    order: Mapped[int] = mapped_column(Integer, default=0)


# --------------------------------------------------------------------------- people

class Learner(Base):
    __tablename__ = "learners"
    __table_args__ = (UniqueConstraint("tenant_id", "admission_no"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    branch_id: Mapped[int | None] = mapped_column(ForeignKey("branches.id"))
    admission_no: Mapped[str] = mapped_column(String(40))
    first_name: Mapped[str] = mapped_column(String(80))
    middle_name: Mapped[str | None] = mapped_column(String(80))
    last_name: Mapped[str] = mapped_column(String(80))
    gender: Mapped[str | None] = mapped_column(String(10))
    dob: Mapped[date | None] = mapped_column(Date)
    grade_id: Mapped[int | None] = mapped_column(ForeignKey("grades.id"))
    stream_id: Mapped[int | None] = mapped_column(ForeignKey("streams.id"))
    pathway: Mapped[str | None] = mapped_column(String(40))  # senior school: STEM, Social Sciences, Arts & Sports
    status: Mapped[str] = mapped_column(String(20), default="active")  # active|transferred|left|alumni
    upi: Mapped[str | None] = mapped_column(String(20))
    birth_cert_no: Mapped[str | None] = mapped_column(String(30))
    assessment_no: Mapped[str | None] = mapped_column(String(30))
    nationality: Mapped[str | None] = mapped_column(String(40), default="Kenyan")
    is_boarder: Mapped[bool] = mapped_column(Boolean, default=False)
    is_capitation_eligible: Mapped[bool] = mapped_column(Boolean, default=True)
    medical_notes: Mapped[str | None] = mapped_column(Text)
    admitted_on: Mapped[date | None] = mapped_column(Date)
    left_on: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    grade: Mapped[Grade | None] = relationship()
    stream: Mapped[Stream | None] = relationship()
    guardian_links: Mapped[list[LearnerGuardian]] = relationship(back_populates="learner", cascade="all, delete-orphan")

    @property
    def full_name(self) -> str:
        return " ".join(p for p in (self.first_name, self.middle_name, self.last_name) if p)


class Guardian(Base):
    __tablename__ = "guardians"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    full_name: Mapped[str] = mapped_column(String(200))
    phone: Mapped[str] = mapped_column(String(20), index=True)
    alt_phone: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(200))
    relationship_to_learner: Mapped[str | None] = mapped_column("relationship", String(40))
    id_number: Mapped[str | None] = mapped_column(String(30))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class LearnerGuardian(Base):
    __tablename__ = "learner_guardians"
    __table_args__ = (UniqueConstraint("learner_id", "guardian_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), index=True)
    guardian_id: Mapped[int] = mapped_column(ForeignKey("guardians.id", ondelete="CASCADE"), index=True)
    is_primary: Mapped[bool] = mapped_column(Boolean, default=True)
    learner: Mapped[Learner] = relationship(back_populates="guardian_links")
    guardian: Mapped[Guardian] = relationship()


class Enrollment(Base):
    """Which grade and stream a learner was in for a term. Appended, never edited."""

    __tablename__ = "enrollments"
    __table_args__ = (UniqueConstraint("learner_id", "term_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"))
    term_id: Mapped[int] = mapped_column(ForeignKey("terms.id", ondelete="CASCADE"))
    grade_id: Mapped[int | None] = mapped_column(ForeignKey("grades.id"))
    stream_id: Mapped[int | None] = mapped_column(ForeignKey("streams.id"))


# --------------------------------------------------------------------------- fees

class VoteHead(Base):
    __tablename__ = "vote_heads"
    __table_args__ = (UniqueConstraint("tenant_id", "code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    code: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(120))
    priority: Mapped[int] = mapped_column(Integer, default=100)  # lower is paid first
    is_optional: Mapped[bool] = mapped_column(Boolean, default=False)  # transport, lunch, boarding


class FeeStructure(Base):
    __tablename__ = "fee_structures"
    __table_args__ = (UniqueConstraint("tenant_id", "term_id", "grade_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    term_id: Mapped[int] = mapped_column(ForeignKey("terms.id", ondelete="CASCADE"))
    grade_id: Mapped[int] = mapped_column(ForeignKey("grades.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    items: Mapped[list[FeeItem]] = relationship(back_populates="structure", cascade="all, delete-orphan")


class FeeItem(Base):
    __tablename__ = "fee_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    structure_id: Mapped[int] = mapped_column(ForeignKey("fee_structures.id", ondelete="CASCADE"))
    vote_head_id: Mapped[int] = mapped_column(ForeignKey("vote_heads.id"))
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    structure: Mapped[FeeStructure] = relationship(back_populates="items")
    vote_head: Mapped[VoteHead] = relationship()


class LearnerOptionalItem(Base):
    """A learner who takes an optional vote head (transport, lunch, boarding) every term."""

    __tablename__ = "learner_optional_items"
    __table_args__ = (UniqueConstraint("learner_id", "vote_head_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"))
    vote_head_id: Mapped[int] = mapped_column(ForeignKey("vote_heads.id", ondelete="CASCADE"))


class Discount(Base):
    """A standing reduction on a learner's invoice: sibling, staff child, scholarship."""

    __tablename__ = "discounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), index=True)
    term_id: Mapped[int | None] = mapped_column(ForeignKey("terms.id"))  # null = every term
    name: Mapped[str] = mapped_column(String(120))
    amount_cents: Mapped[int | None] = mapped_column(BigInteger)
    percent: Mapped[float | None] = mapped_column(Float)
    vote_head_id: Mapped[int | None] = mapped_column(ForeignKey("vote_heads.id"))  # null = whole invoice
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Invoice(Base):
    __tablename__ = "invoices"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), index=True)
    term_id: Mapped[int | None] = mapped_column(ForeignKey("terms.id"))
    number: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(20), default="term")  # term | opening_balance | adhoc
    issued_on: Mapped[date] = mapped_column(Date)
    due_on: Mapped[date] = mapped_column(Date)
    total_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | void
    memo: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    lines: Mapped[list[InvoiceLine]] = relationship(back_populates="invoice", cascade="all, delete-orphan")
    term: Mapped[Term | None] = relationship()


class InvoiceLine(Base):
    __tablename__ = "invoice_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    vote_head_id: Mapped[int | None] = mapped_column(ForeignKey("vote_heads.id"))
    description: Mapped[str] = mapped_column(String(200))
    amount_cents: Mapped[int] = mapped_column(BigInteger)  # negative for discounts
    invoice: Mapped[Invoice] = relationship(back_populates="lines")
    vote_head: Mapped[VoteHead | None] = relationship()


# --------------------------------------------------------------------------- payments

PAYMENT_METHODS = ("mpesa", "card", "airtel", "bank", "eft", "cash", "cheque", "in_kind", "bursary", "grant", "ecitizen")


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (
        # Idempotency: one row per provider transaction (M-Pesa TransID, bank ref, cheque no).
        Index("uq_payment_ref", "tenant_id", "method", "reference", unique=True,
              postgresql_where="reference IS NOT NULL AND status <> 'voided'"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    learner_id: Mapped[int | None] = mapped_column(ForeignKey("learners.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="receipt")  # receipt | refund
    method: Mapped[str] = mapped_column(String(20))
    amount_cents: Mapped[int] = mapped_column(BigInteger)  # negative for refunds
    reference: Mapped[str | None] = mapped_column(String(80))
    bill_ref: Mapped[str | None] = mapped_column(String(80))  # what the payer typed as account number
    payer_name: Mapped[str | None] = mapped_column(String(200))
    payer_phone: Mapped[str | None] = mapped_column(String(20), index=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    receipt_no: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="matched")  # matched | unmatched | voided
    match_source: Mapped[str | None] = mapped_column(String(20))  # auto | manual | suggestion
    in_kind_description: Mapped[str | None] = mapped_column(String(300))
    notes: Mapped[str | None] = mapped_column(String(500))
    void_reason: Mapped[str | None] = mapped_column(String(300))
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    raw_payload: Mapped[dict | None] = mapped_column(JSON)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    learner: Mapped[Learner | None] = relationship()


class PaymentAllocation(Base):
    """How a payment was spread across invoice lines (and so vote heads). Derived; rebuilt on change."""

    __tablename__ = "payment_allocations"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id", ondelete="CASCADE"), index=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    vote_head_id: Mapped[int | None] = mapped_column(ForeignKey("vote_heads.id"))
    amount_cents: Mapped[int] = mapped_column(BigInteger)


class StkRequest(Base):
    __tablename__ = "stk_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id"))
    phone: Mapped[str] = mapped_column(String(20))
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    checkout_request_id: Mapped[str] = mapped_column(String(80), unique=True)
    merchant_request_id: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | success | failed
    result_desc: Mapped[str | None] = mapped_column(String(300))
    purpose: Mapped[str] = mapped_column(String(10), default="fees", server_default="fees")  # fees | wallet
    payment_id: Mapped[int | None] = mapped_column(ForeignKey("payments.id"))
    wallet_txn_id: Mapped[int | None] = mapped_column(ForeignKey("wallet_txns.id", ondelete="SET NULL"))
    requested_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PaymentPlan(Base):
    __tablename__ = "payment_plans"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), index=True)
    total_cents: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | completed | cancelled
    notes: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    instalments: Mapped[list[PaymentPlanInstalment]] = relationship(
        back_populates="plan", cascade="all, delete-orphan", order_by="PaymentPlanInstalment.due_on")


class PaymentPlanInstalment(Base):
    __tablename__ = "payment_plan_instalments"
    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("payment_plans.id", ondelete="CASCADE"))
    due_on: Mapped[date] = mapped_column(Date)
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    plan: Mapped[PaymentPlan] = relationship(back_populates="instalments")


class Pledge(Base):
    __tablename__ = "pledges"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), index=True)
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    due_on: Mapped[date] = mapped_column(Date)
    pledged_by: Mapped[str | None] = mapped_column(String(200))
    notes: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# --------------------------------------------------------------------------- ledger

class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = (UniqueConstraint("tenant_id", "code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    code: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(120))
    type: Mapped[str] = mapped_column(String(20))  # asset | liability | equity | income | expense
    vote_head_id: Mapped[int | None] = mapped_column(ForeignKey("vote_heads.id"))


class JournalEntry(Base):
    __tablename__ = "journal_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    entry_date: Mapped[date] = mapped_column(Date, index=True)
    memo: Mapped[str] = mapped_column(String(300))
    source_type: Mapped[str] = mapped_column(String(30))
    source_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    lines: Mapped[list[JournalLine]] = relationship(back_populates="entry", cascade="all, delete-orphan")


class JournalLine(Base):
    __tablename__ = "journal_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    entry_id: Mapped[int] = mapped_column(ForeignKey("journal_entries.id", ondelete="CASCADE"), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), index=True)
    debit_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    credit_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    entry: Mapped[JournalEntry] = relationship(back_populates="lines")
    account: Mapped[Account] = relationship()


# --------------------------------------------------------------------------- communication

class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    channel: Mapped[str] = mapped_column(String(20), default="sms")  # sms | whatsapp | in_app
    to_phone: Mapped[str] = mapped_column(String(20))
    body: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(30), default="general")  # receipt|reminder|otp|absence|notice
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued|sent|delivered|failed
    cost_cents: Mapped[int] = mapped_column(Integer, default=0)
    provider_ref: Mapped[str | None] = mapped_column(String(120), index=True)
    error: Mapped[str | None] = mapped_column(String(300))
    learner_id: Mapped[int | None] = mapped_column(ForeignKey("learners.id", ondelete="SET NULL"))
    job_id: Mapped[int | None] = mapped_column(Integer, index=True)  # the background job that sent it
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class Notice(Base):
    __tablename__ = "notices"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    grade_id: Mapped[int | None] = mapped_column(ForeignKey("grades.id"))  # null = whole school
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# --------------------------------------------------------------------------- attendance

class AttendanceRecord(Base):
    __tablename__ = "attendance_records"
    __table_args__ = (UniqueConstraint("learner_id", "day"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), index=True)
    stream_id: Mapped[int | None] = mapped_column(ForeignKey("streams.id"))
    day: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[str] = mapped_column(String(10))  # present | absent | late | excused
    note: Mapped[str | None] = mapped_column(String(200))
    marked_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


# --------------------------------------------------------------------------- CBE curriculum and assessment

class Strand(Base):
    __tablename__ = "strands"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id", ondelete="CASCADE"))
    grade_id: Mapped[int | None] = mapped_column(ForeignKey("grades.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(200))
    order: Mapped[int] = mapped_column(Integer, default=0)
    sub_strands: Mapped[list[SubStrand]] = relationship(back_populates="strand", cascade="all, delete-orphan")


class SubStrand(Base):
    __tablename__ = "sub_strands"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    strand_id: Mapped[int] = mapped_column(ForeignKey("strands.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(200))
    learning_outcome: Mapped[str | None] = mapped_column(Text)
    strand: Mapped[Strand] = relationship(back_populates="sub_strands")


class Competency(Base):
    __tablename__ = "competencies"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    name: Mapped[str] = mapped_column(String(120))


class RubricScheme(Base):
    """Rubric levels are data, versioned: a KICD/KNEC change creates a new version, not an edit."""

    __tablename__ = "rubric_schemes"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    name: Mapped[str] = mapped_column(String(120))
    version: Mapped[int] = mapped_column(Integer, default=1)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    levels: Mapped[list[RubricLevel]] = relationship(
        back_populates="scheme", cascade="all, delete-orphan", order_by="RubricLevel.points.desc()")


class RubricLevel(Base):
    __tablename__ = "rubric_levels"
    id: Mapped[int] = mapped_column(primary_key=True)
    scheme_id: Mapped[int] = mapped_column(ForeignKey("rubric_schemes.id", ondelete="CASCADE"))
    code: Mapped[str] = mapped_column(String(10))
    label: Mapped[str] = mapped_column(String(80))
    points: Mapped[int] = mapped_column(Integer)
    min_percent: Mapped[float] = mapped_column(Float, default=0)
    descriptor: Mapped[str | None] = mapped_column(String(300))
    scheme: Mapped[RubricScheme] = relationship(back_populates="levels")


class AssessmentTask(Base):
    __tablename__ = "assessment_tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    term_id: Mapped[int] = mapped_column(ForeignKey("terms.id", ondelete="CASCADE"))
    grade_id: Mapped[int] = mapped_column(ForeignKey("grades.id", ondelete="CASCADE"))
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id", ondelete="CASCADE"))
    sub_strand_id: Mapped[int | None] = mapped_column(ForeignKey("sub_strands.id", ondelete="SET NULL"))
    scheme_id: Mapped[int] = mapped_column(ForeignKey("rubric_schemes.id"))
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(20), default="formative")  # formative | summative | sba
    task_date: Mapped[date] = mapped_column(Date)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class AssessmentResult(Base):
    __tablename__ = "assessment_results"
    __table_args__ = (UniqueConstraint("task_id", "learner_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    task_id: Mapped[int] = mapped_column(ForeignKey("assessment_tasks.id", ondelete="CASCADE"), index=True)
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), index=True)
    rubric_level_id: Mapped[int] = mapped_column(ForeignKey("rubric_levels.id"))
    comment: Mapped[str | None] = mapped_column(String(500))
    entered_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    rubric_level: Mapped[RubricLevel] = relationship()


class GradingScheme(Base):
    __tablename__ = "grading_schemes"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(20))  # cbe | 844 | igcse
    bands: Mapped[list[GradeBand]] = relationship(
        back_populates="scheme", cascade="all, delete-orphan", order_by="GradeBand.min_score.desc()")


class GradeBand(Base):
    __tablename__ = "grade_bands"
    id: Mapped[int] = mapped_column(primary_key=True)
    scheme_id: Mapped[int] = mapped_column(ForeignKey("grading_schemes.id", ondelete="CASCADE"))
    min_score: Mapped[float] = mapped_column(Float)
    label: Mapped[str] = mapped_column(String(10))
    points: Mapped[float] = mapped_column(Float)
    remark: Mapped[str | None] = mapped_column(String(80))
    scheme: Mapped[GradingScheme] = relationship(back_populates="bands")


class Exam(Base):
    __tablename__ = "exams"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    term_id: Mapped[int] = mapped_column(ForeignKey("terms.id", ondelete="CASCADE"))
    grade_id: Mapped[int] = mapped_column(ForeignKey("grades.id", ondelete="CASCADE"))
    grading_scheme_id: Mapped[int] = mapped_column(ForeignKey("grading_schemes.id"))
    name: Mapped[str] = mapped_column(String(120))
    out_of: Mapped[float] = mapped_column(Float, default=100)
    is_published: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Mark(Base):
    __tablename__ = "marks"
    __table_args__ = (UniqueConstraint("exam_id", "learner_id", "subject_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    exam_id: Mapped[int] = mapped_column(ForeignKey("exams.id", ondelete="CASCADE"), index=True)
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), index=True)
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id", ondelete="CASCADE"))
    score: Mapped[float] = mapped_column(Float)
    entered_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class ReportCard(Base):
    """A frozen snapshot: later mark edits do not change an issued report card."""

    __tablename__ = "report_cards"
    __table_args__ = (UniqueConstraint("learner_id", "term_id", "exam_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), index=True)
    term_id: Mapped[int] = mapped_column(ForeignKey("terms.id", ondelete="CASCADE"))
    exam_id: Mapped[int | None] = mapped_column(ForeignKey("exams.id", ondelete="CASCADE"))
    data: Mapped[dict] = mapped_column(JSON)
    teacher_comment: Mapped[str | None] = mapped_column(Text)
    principal_comment: Mapped[str | None] = mapped_column(Text)
    comment_status: Mapped[str] = mapped_column(String(20), default="draft")  # draft | approved
    is_published: Mapped[bool] = mapped_column(Boolean, default=False)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# --------------------------------------------------------------------------- public-school money

class CapitationRate(Base):
    """What government owes per eligible learner for a term, split by vote head."""

    __tablename__ = "capitation_rates"
    __table_args__ = (UniqueConstraint("tenant_id", "term_id", "vote_head_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    term_id: Mapped[int] = mapped_column(ForeignKey("terms.id", ondelete="CASCADE"))
    vote_head_id: Mapped[int] = mapped_column(ForeignKey("vote_heads.id", ondelete="CASCADE"))
    amount_per_learner_cents: Mapped[int] = mapped_column(BigInteger)


class CapitationReceipt(Base):
    __tablename__ = "capitation_receipts"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    term_id: Mapped[int] = mapped_column(ForeignKey("terms.id", ondelete="CASCADE"))
    vote_head_id: Mapped[int] = mapped_column(ForeignKey("vote_heads.id"))
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    received_on: Mapped[date] = mapped_column(Date)
    reference: Mapped[str | None] = mapped_column(String(80))


class PendingBill(Base):
    __tablename__ = "pending_bills"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    supplier: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(String(300))
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    due_on: Mapped[date | None] = mapped_column(Date)
    vote_head_id: Mapped[int | None] = mapped_column(ForeignKey("vote_heads.id"))
    status: Mapped[str] = mapped_column(String(20), default="unpaid")  # unpaid | paid
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# =========================================================================== Phase 3: HR & payroll

class StaffProfile(Base):
    """An employee record. TSC teachers are kept for HR but paid by TSC, so payroll skips them."""

    __tablename__ = "staff_profiles"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    staff_no: Mapped[str | None] = mapped_column(String(30))
    full_name: Mapped[str] = mapped_column(String(200))
    phone: Mapped[str | None] = mapped_column(String(20))
    employer: Mapped[str] = mapped_column(String(10), default="bom")  # tsc | bom | private
    job_title: Mapped[str | None] = mapped_column(String(120))
    department: Mapped[str | None] = mapped_column(String(80))
    id_number: Mapped[str | None] = mapped_column(String(30))
    kra_pin: Mapped[str | None] = mapped_column(String(20))
    nssf_no: Mapped[str | None] = mapped_column(String(30))
    shif_no: Mapped[str | None] = mapped_column(String(30))
    tsc_no: Mapped[str | None] = mapped_column(String(30))
    pay_method: Mapped[str] = mapped_column(String(10), default="bank")  # bank | mpesa | cash
    bank_name: Mapped[str | None] = mapped_column(String(80))
    bank_branch: Mapped[str | None] = mapped_column(String(80))
    bank_account: Mapped[str | None] = mapped_column(String(40))
    mpesa_phone: Mapped[str | None] = mapped_column(String(20))
    basic_salary_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    contract_type: Mapped[str] = mapped_column(String(20), default="permanent")  # permanent|contract|casual|intern
    contract_start: Mapped[date | None] = mapped_column(Date)
    contract_end: Mapped[date | None] = mapped_column(Date)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    pay_items: Mapped[list[StaffPayItem]] = relationship(back_populates="staff", cascade="all, delete-orphan")


class StaffPayItem(Base):
    """A standing monthly allowance or deduction (house allowance, SACCO, salary advance)."""

    __tablename__ = "staff_pay_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    staff_id: Mapped[int] = mapped_column(ForeignKey("staff_profiles.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # earning | deduction
    name: Mapped[str] = mapped_column(String(80))
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    taxable: Mapped[bool] = mapped_column(Boolean, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    staff: Mapped[StaffProfile] = relationship(back_populates="pay_items")


class LeaveType(Base):
    __tablename__ = "leave_types"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    name: Mapped[str] = mapped_column(String(60))
    days_per_year: Mapped[int] = mapped_column(Integer, default=21)
    is_paid: Mapped[bool] = mapped_column(Boolean, default=True)


class LeaveRequest(Base):
    __tablename__ = "leave_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    staff_id: Mapped[int] = mapped_column(ForeignKey("staff_profiles.id", ondelete="CASCADE"), index=True)
    leave_type_id: Mapped[int] = mapped_column(ForeignKey("leave_types.id"))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    days: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending|approved|rejected|cancelled
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    staff: Mapped[StaffProfile] = relationship()
    leave_type: Mapped[LeaveType] = relationship()


class PayrollRun(Base):
    __tablename__ = "payroll_runs"
    __table_args__ = (UniqueConstraint("tenant_id", "period"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    period: Mapped[date] = mapped_column(Date)  # first day of the month
    status: Mapped[str] = mapped_column(String(10), default="draft")  # draft | approved | paid
    rates: Mapped[dict] = mapped_column(JSON, default=dict)  # snapshot of the statutory rates used
    remittances: Mapped[dict] = mapped_column(JSON, default=dict)  # {"paye": {"date":..,"ref":..}, ...}
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    payslips: Mapped[list[Payslip]] = relationship(back_populates="run", cascade="all, delete-orphan")


class Payslip(Base):
    __tablename__ = "payslips"
    __table_args__ = (UniqueConstraint("run_id", "staff_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    run_id: Mapped[int] = mapped_column(ForeignKey("payroll_runs.id", ondelete="CASCADE"), index=True)
    staff_id: Mapped[int] = mapped_column(ForeignKey("staff_profiles.id"), index=True)
    gross_cents: Mapped[int] = mapped_column(BigInteger)
    taxable_cents: Mapped[int] = mapped_column(BigInteger)
    paye_cents: Mapped[int] = mapped_column(BigInteger)
    nssf_cents: Mapped[int] = mapped_column(BigInteger)
    shif_cents: Mapped[int] = mapped_column(BigInteger)
    ahl_cents: Mapped[int] = mapped_column(BigInteger)
    other_deductions_cents: Mapped[int] = mapped_column(BigInteger)
    net_cents: Mapped[int] = mapped_column(BigInteger)
    employer_nssf_cents: Mapped[int] = mapped_column(BigInteger)
    employer_ahl_cents: Mapped[int] = mapped_column(BigInteger)
    data: Mapped[dict] = mapped_column(JSON)  # every line as printed on the payslip
    run: Mapped[PayrollRun] = relationship(back_populates="payslips")
    staff: Mapped[StaffProfile] = relationship()


# =========================================================================== Phase 3: accounting

class Supplier(Base):
    __tablename__ = "suppliers"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    name: Mapped[str] = mapped_column(String(200))
    phone: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(200))
    kra_pin: Mapped[str | None] = mapped_column(String(20))
    address: Mapped[str | None] = mapped_column(String(300))
    payment_details: Mapped[str | None] = mapped_column(String(300))  # bank account / paybill
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class PurchaseOrder(Base):
    """LPO (goods) or LSO (services). Approved before the supplier delivers; billed after."""

    __tablename__ = "purchase_orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    number: Mapped[str] = mapped_column(String(30))
    kind: Mapped[str] = mapped_column(String(3), default="lpo")  # lpo | lso
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"))
    vote_head_id: Mapped[int | None] = mapped_column(ForeignKey("vote_heads.id"))
    account_code: Mapped[str] = mapped_column(String(20))
    order_date: Mapped[date] = mapped_column(Date)
    lines: Mapped[list] = mapped_column(JSON, default=list)  # [{description, qty, unit_cents}]
    total_cents: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(12), default="draft")  # draft|approved|billed|cancelled
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    supplier: Mapped[Supplier] = relationship()


class SupplierBill(Base):
    """What the school owes a supplier: Dr expense (or stores), Cr accounts payable."""

    __tablename__ = "supplier_bills"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    number: Mapped[str] = mapped_column(String(30))
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"))
    po_id: Mapped[int | None] = mapped_column(ForeignKey("purchase_orders.id"))
    supplier_ref: Mapped[str | None] = mapped_column(String(60))
    # the supplier's KRA eTIMS invoice number: without one the expense is not tax-deductible (from 2026)
    etims_invoice_no: Mapped[str | None] = mapped_column(String(60))
    description: Mapped[str] = mapped_column(String(300))
    account_code: Mapped[str] = mapped_column(String(20))
    vote_head_id: Mapped[int | None] = mapped_column(ForeignKey("vote_heads.id"))
    bill_date: Mapped[date] = mapped_column(Date)
    due_on: Mapped[date | None] = mapped_column(Date)
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    paid_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    status: Mapped[str] = mapped_column(String(12), default="unpaid")  # unpaid | part_paid | paid | void
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    supplier: Mapped[Supplier] = relationship()


class PaymentVoucher(Base):
    """Every shilling out goes through a voucher: prepared, approved by someone else, then paid."""

    __tablename__ = "payment_vouchers"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    number: Mapped[str] = mapped_column(String(30))
    payee: Mapped[str] = mapped_column(String(200))
    supplier_id: Mapped[int | None] = mapped_column(ForeignKey("suppliers.id"))
    bill_id: Mapped[int | None] = mapped_column(ForeignKey("supplier_bills.id"))
    description: Mapped[str] = mapped_column(String(300))
    account_code: Mapped[str | None] = mapped_column(String(20))  # expense account when not paying a bill
    vote_head_id: Mapped[int | None] = mapped_column(ForeignKey("vote_heads.id"))
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    method: Mapped[str] = mapped_column(String(12), default="bank")  # bank|cheque|mpesa|cash|petty_cash
    reference: Mapped[str | None] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(12), default="prepared")  # prepared|approved|paid|cancelled
    prepared_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    paid_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    paid_on: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Budget(Base):
    __tablename__ = "budgets"
    __table_args__ = (UniqueConstraint("tenant_id", "term_id", "vote_head_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    term_id: Mapped[int] = mapped_column(ForeignKey("terms.id", ondelete="CASCADE"))
    vote_head_id: Mapped[int] = mapped_column(ForeignKey("vote_heads.id", ondelete="CASCADE"))
    amount_cents: Mapped[int] = mapped_column(BigInteger)


class BankStatementLine(Base):
    __tablename__ = "bank_statement_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    account_code: Mapped[str] = mapped_column(String(20), default="1020")
    txn_date: Mapped[date] = mapped_column(Date, index=True)
    description: Mapped[str] = mapped_column(String(300))
    reference: Mapped[str | None] = mapped_column(String(80))
    amount_cents: Mapped[int] = mapped_column(BigInteger)  # money in is positive, money out negative
    journal_line_id: Mapped[int | None] = mapped_column(ForeignKey("journal_lines.id"), unique=True)
    status: Mapped[str] = mapped_column(String(10), default="unmatched")  # unmatched | matched | ignored
    batch: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# =========================================================================== Phase 3: operations

class Vehicle(Base):
    __tablename__ = "vehicles"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    reg_no: Mapped[str] = mapped_column(String(20))
    name: Mapped[str | None] = mapped_column(String(80))
    capacity: Mapped[int] = mapped_column(Integer, default=33)
    driver_name: Mapped[str | None] = mapped_column(String(120))
    driver_phone: Mapped[str | None] = mapped_column(String(20))
    insurance_expiry: Mapped[date | None] = mapped_column(Date)
    inspection_expiry: Mapped[date | None] = mapped_column(Date)


class Route(Base):
    __tablename__ = "routes"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    name: Mapped[str] = mapped_column(String(120))
    vehicle_id: Mapped[int | None] = mapped_column(ForeignKey("vehicles.id", ondelete="SET NULL"))
    term_fee_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    stops: Mapped[list[RouteStop]] = relationship(back_populates="route", cascade="all, delete-orphan",
                                                  order_by="RouteStop.sequence")
    vehicle: Mapped[Vehicle | None] = relationship()


class RouteStop(Base):
    __tablename__ = "route_stops"
    id: Mapped[int] = mapped_column(primary_key=True)
    route_id: Mapped[int] = mapped_column(ForeignKey("routes.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    sequence: Mapped[int] = mapped_column(Integer, default=1)
    pickup_time: Mapped[str | None] = mapped_column(String(10))
    fee_cents: Mapped[int | None] = mapped_column(BigInteger)  # overrides the route fee when set
    lat: Mapped[float | None] = mapped_column(Float)  # where the stop is, so parents see how near the bus is
    lng: Mapped[float | None] = mapped_column(Float)
    route: Mapped[Route] = relationship(back_populates="stops")


class LearnerRoute(Base):
    __tablename__ = "learner_routes"
    __table_args__ = (UniqueConstraint("learner_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"))
    route_id: Mapped[int] = mapped_column(ForeignKey("routes.id", ondelete="CASCADE"), index=True)
    stop_id: Mapped[int | None] = mapped_column(ForeignKey("route_stops.id", ondelete="SET NULL"))
    direction: Mapped[str] = mapped_column(String(10), default="both")  # both | morning | evening


class Dormitory(Base):
    __tablename__ = "dormitories"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    name: Mapped[str] = mapped_column(String(80))
    gender: Mapped[str | None] = mapped_column(String(10))
    capacity: Mapped[int] = mapped_column(Integer, default=40)
    patron: Mapped[str | None] = mapped_column(String(120))


class BedAllocation(Base):
    __tablename__ = "bed_allocations"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    dormitory_id: Mapped[int] = mapped_column(ForeignKey("dormitories.id", ondelete="CASCADE"), index=True)
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), index=True)
    bed_no: Mapped[str | None] = mapped_column(String(10))
    from_date: Mapped[date] = mapped_column(Date)
    to_date: Mapped[date | None] = mapped_column(Date)


class Book(Base):
    __tablename__ = "books"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    title: Mapped[str] = mapped_column(String(250))
    author: Mapped[str | None] = mapped_column(String(200))
    isbn: Mapped[str | None] = mapped_column(String(20), index=True)
    category: Mapped[str | None] = mapped_column(String(60))
    copies: Mapped[int] = mapped_column(Integer, default=1)


class Loan(Base):
    __tablename__ = "loans"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id", ondelete="CASCADE"), index=True)
    learner_id: Mapped[int | None] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), index=True)
    borrower_name: Mapped[str] = mapped_column(String(200))
    issued_on: Mapped[date] = mapped_column(Date)
    due_on: Mapped[date] = mapped_column(Date)
    returned_on: Mapped[date | None] = mapped_column(Date)
    fine_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    fine_invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id"))
    book: Mapped[Book] = relationship()


class StockItem(Base):
    __tablename__ = "stock_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    name: Mapped[str] = mapped_column(String(120))
    unit: Mapped[str] = mapped_column(String(20), default="pcs")
    category: Mapped[str | None] = mapped_column(String(60))
    expense_account: Mapped[str] = mapped_column(String(20), default="5100")  # charged when issued
    reorder_level: Mapped[float] = mapped_column(Float, default=0)
    qty_on_hand: Mapped[float] = mapped_column(Float, default=0)
    value_cents: Mapped[int] = mapped_column(BigInteger, default=0)  # weighted-average cost x qty
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class StockMovement(Base):
    __tablename__ = "stock_movements"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    item_id: Mapped[int] = mapped_column(ForeignKey("stock_items.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # receive | issue | adjust
    qty: Mapped[float] = mapped_column(Float)  # signed: + in, - out
    value_cents: Mapped[int] = mapped_column(BigInteger)  # signed
    supplier_id: Mapped[int | None] = mapped_column(ForeignKey("suppliers.id"))
    bill_id: Mapped[int | None] = mapped_column(ForeignKey("supplier_bills.id"))
    issued_to: Mapped[str | None] = mapped_column(String(120))
    vote_head_id: Mapped[int | None] = mapped_column(ForeignKey("vote_heads.id"))
    move_date: Mapped[date] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(String(300))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class WalletTxn(Base):
    """Pocket money held for a learner. The school owes it back, so it sits in a liability account."""

    __tablename__ = "wallet_txns"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # deposit | spend | withdraw
    amount_cents: Mapped[int] = mapped_column(BigInteger)  # signed: deposits +, spend/withdraw -
    method: Mapped[str | None] = mapped_column(String(12))
    reference: Mapped[str | None] = mapped_column(String(60))
    note: Mapped[str | None] = mapped_column(String(200))
    txn_date: Mapped[date] = mapped_column(Date)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# =========================================================================== Phase 4: LMS and quizzes

class LearnerAccount(Base):
    """A learner's own login (school code + admission number + PIN), for homework and quizzes."""

    __tablename__ = "learner_accounts"
    __table_args__ = (UniqueConstraint("learner_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    pin_hash: Mapped[str] = mapped_column(String(200))
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LmsResource(Base):
    __tablename__ = "lms_resources"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    grade_id: Mapped[int] = mapped_column(ForeignKey("grades.id", ondelete="CASCADE"), index=True)
    stream_id: Mapped[int | None] = mapped_column(ForeignKey("streams.id", ondelete="CASCADE"))
    subject_id: Mapped[int | None] = mapped_column(ForeignKey("subjects.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(10), default="note")  # note | link | video | file
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(String(500))
    is_published: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Assignment(Base):
    __tablename__ = "assignments"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    grade_id: Mapped[int] = mapped_column(ForeignKey("grades.id", ondelete="CASCADE"), index=True)
    stream_id: Mapped[int | None] = mapped_column(ForeignKey("streams.id", ondelete="CASCADE"))
    subject_id: Mapped[int | None] = mapped_column(ForeignKey("subjects.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(200))
    instructions: Mapped[str | None] = mapped_column(Text)
    due_on: Mapped[date] = mapped_column(Date)
    max_score: Mapped[float] = mapped_column(Float, default=10)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Submission(Base):
    __tablename__ = "submissions"
    __table_args__ = (UniqueConstraint("assignment_id", "learner_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    assignment_id: Mapped[int] = mapped_column(ForeignKey("assignments.id", ondelete="CASCADE"), index=True)
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), index=True)
    answer: Mapped[str | None] = mapped_column(Text)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    score: Mapped[float | None] = mapped_column(Float)
    feedback: Mapped[str | None] = mapped_column(Text)
    marked_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    marked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Quiz(Base):
    __tablename__ = "quizzes"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    grade_id: Mapped[int] = mapped_column(ForeignKey("grades.id", ondelete="CASCADE"), index=True)
    stream_id: Mapped[int | None] = mapped_column(ForeignKey("streams.id", ondelete="CASCADE"))
    subject_id: Mapped[int | None] = mapped_column(ForeignKey("subjects.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(200))
    instructions: Mapped[str | None] = mapped_column(Text)
    time_limit_minutes: Mapped[int | None] = mapped_column(Integer)
    opens_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closes_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    max_attempts: Mapped[int] = mapped_column(Integer, default=1)
    show_answers: Mapped[bool] = mapped_column(Boolean, default=True)  # after submitting
    pick_count: Mapped[int | None] = mapped_column(Integer)  # each attempt gets this many, drawn at random
    shuffle_questions: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    shuffle_options: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    is_published: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    questions: Mapped[list[QuizQuestion]] = relationship(back_populates="quiz", cascade="all, delete-orphan",
                                                         order_by="QuizQuestion.position")


class QuizQuestion(Base):
    __tablename__ = "quiz_questions"
    id: Mapped[int] = mapped_column(primary_key=True)
    quiz_id: Mapped[int] = mapped_column(ForeignKey("quizzes.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=1)
    kind: Mapped[str] = mapped_column(String(10))  # single | multi | truefalse | short
    prompt: Mapped[str] = mapped_column(Text)
    options: Mapped[list] = mapped_column(JSON, default=list)
    answer: Mapped[list] = mapped_column(JSON, default=list)  # option indexes, or accepted short answers
    points: Mapped[float] = mapped_column(Float, default=1)
    explanation: Mapped[str | None] = mapped_column(Text)
    quiz: Mapped[Quiz] = relationship(back_populates="questions")


class QuizAttempt(Base):
    __tablename__ = "quiz_attempts"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    quiz_id: Mapped[int] = mapped_column(ForeignKey("quizzes.id", ondelete="CASCADE"), index=True)
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), index=True)
    attempt_no: Mapped[int] = mapped_column(Integer, default=1)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    answers: Mapped[dict] = mapped_column(JSON, default=dict)  # {question_id: [...]}, options by original index
    # this learner's paper: {"q": [question ids in order], "o": {question_id: [original option index, ...]}}
    paper: Mapped[dict | None] = mapped_column(JSON)
    score: Mapped[float | None] = mapped_column(Float)
    max_score: Mapped[float | None] = mapped_column(Float)
    late: Mapped[bool] = mapped_column(Boolean, default=False)


# =========================================================================== Phase 4: assistant

class AssistantSession(Base):
    """What the WhatsApp/SMS assistant remembers about a conversation: which school and child."""

    __tablename__ = "assistant_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    phone: Mapped[str] = mapped_column(String(20), unique=True)
    tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    learner_id: Mapped[int | None] = mapped_column(ForeignKey("learners.id", ondelete="SET NULL"))
    lang: Mapped[str] = mapped_column(String(2), default="en")
    state: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # the parent's last WhatsApp message: free text reaches them only within 24 hours of it
    last_inbound_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AssistantLog(Base):
    __tablename__ = "assistant_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    phone: Mapped[str] = mapped_column(String(20), index=True)
    channel: Mapped[str] = mapped_column(String(10))  # whatsapp | sms | try
    text_in: Mapped[str] = mapped_column(Text)
    intent: Mapped[str] = mapped_column(String(30))
    text_out: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


# =========================================================================== Phase 4: platform (plans, agents)

class PlatformUser(Base):
    """ElimuBora's own people: platform admins and commission agents. Not tied to a school."""

    __tablename__ = "platform_users"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    role: Mapped[str] = mapped_column(String(10))  # admin | agent
    agent_code: Mapped[str | None] = mapped_column(String(20), unique=True)
    commission_pct: Mapped[float] = mapped_column(Float, default=12.5)
    county: Mapped[str | None] = mapped_column(String(80))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SupportSession(Base):
    """An Avinaya admin looking at a school's screens to help it, read-only and for a limited time. The school
    sees each one (who, why, when, which pages) under Settings and can end it or switch support access off."""

    __tablename__ = "support_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    reason: Mapped[str] = mapped_column(String(300))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_by: Mapped[str | None] = mapped_column(String(10))  # avinaya | school
    pages: Mapped[list] = mapped_column(JSON, default=list)  # the pages opened, in order, at most 200


class SchoolPayoutKeys(Base):
    """A school's own M-Pesa B2C credentials, so salaries leave from its own shortcode. Encrypted with a key
    derived from ELIMU_SECRET_KEY (security.seal); the API only ever says whether they are set."""

    __tablename__ = "school_payout_keys"
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    consumer_key: Mapped[str] = mapped_column(String(120))  # the school's own Daraja app
    sealed_consumer_secret: Mapped[str] = mapped_column(Text)
    shortcode: Mapped[str] = mapped_column(String(20))
    initiator: Mapped[str] = mapped_column(String(80))
    sealed_credential: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class SchoolPaystackKeys(Base):
    """A school's own Paystack account, so parents can pay fees by Visa/Mastercard or Airtel Money and the money
    settles to the school's bank. The secret key is sealed (security.seal); the API never sends it back.
    hook is the random part of the webhook URL the school pastes into its Paystack dashboard."""

    __tablename__ = "school_paystack_keys"
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    public_key: Mapped[str] = mapped_column(String(120))
    sealed_secret_key: Mapped[str] = mapped_column(Text)
    hook: Mapped[str] = mapped_column(String(40), unique=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class CardCharge(Base):
    """A parent's card or Airtel Money payment through the school's Paystack checkout. It becomes a Payment only
    once Paystack's verify API says it succeeded for the full amount."""

    __tablename__ = "card_charges"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id"))
    reference: Mapped[str] = mapped_column(String(60), unique=True)
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending | success | failed | abandoned
    channel: Mapped[str | None] = mapped_column(String(20))  # card | mobile_money
    result_desc: Mapped[str | None] = mapped_column(String(300))
    authorization_url: Mapped[str | None] = mapped_column(String(500))
    payment_id: Mapped[int | None] = mapped_column(ForeignKey("payments.id"))
    requested_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentSchool(Base):
    __tablename__ = "agent_schools"
    __table_args__ = (UniqueConstraint("tenant_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    agent_id: Mapped[int] = mapped_column(ForeignKey("platform_users.id"), index=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    signed_on: Mapped[date] = mapped_column(Date)


class AgentLead(Base):
    __tablename__ = "agent_leads"
    id: Mapped[int] = mapped_column(primary_key=True)
    # None: came in through the website and is waiting for Avinaya to call or hand it to an agent
    agent_id: Mapped[int | None] = mapped_column(ForeignKey("platform_users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10), default="school", server_default="school")  # school | agent
    school_name: Mapped[str] = mapped_column(String(200))
    contact_name: Mapped[str | None] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(20))
    county: Mapped[str | None] = mapped_column(String(80))
    learners_estimate: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10), default="prospect")  # prospect|demo|pilot|signed|lost
    notes: Mapped[str | None] = mapped_column(Text)
    message: Mapped[str | None] = mapped_column(Text)  # what the person wrote on the website form
    source: Mapped[str | None] = mapped_column(String(80))  # where they first came from: agent:CODE, utm:…, site:slug
    tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PlatformInvoice(Base):
    """ElimuBora's bill to a school: active learners x plan price, once a term."""

    __tablename__ = "platform_invoices"
    __table_args__ = (UniqueConstraint("tenant_id", "period", "kind", name="uq_platform_invoice_period_kind"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    number: Mapped[str] = mapped_column(String(30), unique=True)
    period: Mapped[str] = mapped_column(String(20))  # e.g. 2027-T1
    kind: Mapped[str] = mapped_column(String(20), default="term", server_default="term")  # term | upgrade:<plan>
    plan: Mapped[str] = mapped_column(String(20))
    learners: Mapped[int] = mapped_column(Integer)
    rate_cents: Mapped[int] = mapped_column(BigInteger)
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    issued_on: Mapped[date] = mapped_column(Date)
    due_on: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), default="unpaid")  # unpaid | paid | void
    paid_cents: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    paid_on: Mapped[date | None] = mapped_column(Date)
    reference: Mapped[str | None] = mapped_column(String(60))
    reminded: Mapped[str | None] = mapped_column(String(20))  # last stage sent: issued|due_soon|overdue|locked|blocked
    reminded_on: Mapped[date | None] = mapped_column(Date)  # when; read-only reminders repeat every few days


class PlatformPayment(Base):
    """Money a school paid ElimuBora (M-Pesa to ElimuBora's paybill, or recorded by an admin). It clears the
    oldest unpaid invoices first; what is left over is credit for the next invoice. A paybill payment whose
    account number matches no school waits with no tenant until an admin assigns it."""

    __tablename__ = "platform_payments"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    unapplied_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    method: Mapped[str] = mapped_column(String(10))  # mpesa | bank | manual
    reference: Mapped[str | None] = mapped_column(String(60), unique=True)
    phone: Mapped[str | None] = mapped_column(String(20))
    bill_ref: Mapped[str | None] = mapped_column(String(60))
    payer_name: Mapped[str | None] = mapped_column(String(120))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    recorded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    raw: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PlatformAllocation(Base):
    __tablename__ = "platform_allocations"
    id: Mapped[int] = mapped_column(primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("platform_payments.id", ondelete="CASCADE"), index=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("platform_invoices.id", ondelete="CASCADE"), index=True)
    amount_cents: Mapped[int] = mapped_column(BigInteger)


class PlatformStkRequest(Base):
    """An M-Pesa prompt for a school to pay ElimuBora (to ElimuBora's paybill, not the school's)."""

    __tablename__ = "platform_stk_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    phone: Mapped[str] = mapped_column(String(20))
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    checkout_request_id: Mapped[str] = mapped_column(String(80), unique=True)
    merchant_request_id: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | success | failed
    result_desc: Mapped[str | None] = mapped_column(String(300))
    payment_id: Mapped[int | None] = mapped_column(ForeignKey("platform_payments.id"))
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("platform_invoices.id"))  # paid first, e.g. a year ahead
    requested_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AgentCommission(Base):
    __tablename__ = "agent_commissions"
    __table_args__ = (UniqueConstraint("invoice_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    agent_id: Mapped[int] = mapped_column(ForeignKey("platform_users.id"), index=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    invoice_id: Mapped[int] = mapped_column(ForeignKey("platform_invoices.id", ondelete="CASCADE"))
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(10), default="due")  # due | paid
    paid_on: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# =========================================================================== Phase 5: hardening

class Job(Base):
    """Background work (bulk invoicing, bulk SMS, report cards) picked up by `python -m app.worker`."""

    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_pending", "status", "run_after"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    kind: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(10), default="queued")  # queued | running | done | failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    result: Mapped[dict | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    beat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # last sign of life while running
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class UserMfa(Base):
    """Two-step sign-in with an authenticator app (TOTP, RFC 6238) and single-use recovery codes."""

    __tablename__ = "user_mfa"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    secret: Mapped[str] = mapped_column(String(64))
    enabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_step: Mapped[int] = mapped_column(BigInteger, default=0)  # a code cannot be used twice
    recovery_hashes: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuthThrottle(Base):
    """Failed sign-in attempts per identifier, to slow password and code guessing."""

    __tablename__ = "auth_throttle"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(120), unique=True)
    failures: Mapped[int] = mapped_column(Integer, default=0)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# =========================================================================== Phase 7: files, question bank, timetable

class LmsFile(Base):
    """A file on homework, on shared notes, or handed in by a learner. Exactly one owner is set. The bytes are in
    `data` (loaded only when the file is opened) or, with ELIMU_FILE_STORAGE=s3, in the bucket under storage_key."""

    __tablename__ = "lms_files"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    assignment_id: Mapped[int | None] = mapped_column(ForeignKey("assignments.id", ondelete="CASCADE"), index=True)
    resource_id: Mapped[int | None] = mapped_column(ForeignKey("lms_resources.id", ondelete="CASCADE"), index=True)
    submission_id: Mapped[int | None] = mapped_column(ForeignKey("submissions.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(200))
    content_type: Mapped[str] = mapped_column(String(100))
    size: Mapped[int] = mapped_column(Integer)
    data: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    storage_key: Mapped[str | None] = mapped_column(String(80), unique=True)
    uploaded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BankQuestion(Base):
    """A reusable question. Quizzes copy it, so editing the bank never changes a quiz already set."""

    __tablename__ = "bank_questions"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id", ondelete="CASCADE"), index=True)
    grade_id: Mapped[int | None] = mapped_column(ForeignKey("grades.id", ondelete="SET NULL"), index=True)
    topic: Mapped[str | None] = mapped_column(String(120))
    difficulty: Mapped[str] = mapped_column(String(10), default="medium")  # easy | medium | hard
    kind: Mapped[str] = mapped_column(String(10))  # as QuizQuestion
    prompt: Mapped[str] = mapped_column(Text)
    options: Mapped[list] = mapped_column(JSON, default=list)
    answer: Mapped[list] = mapped_column(JSON, default=list)
    points: Mapped[float] = mapped_column(Float, default=1)
    explanation: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Application(Base):
    """An application for a place, sent from the school's public admissions page or entered by staff."""

    __tablename__ = "applications"
    __table_args__ = (UniqueConstraint("tenant_id", "ref"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    ref: Mapped[str] = mapped_column(String(20))  # APP-2027-0001: the parent quotes it
    status: Mapped[str] = mapped_column(String(12), default="submitted", index=True)
    # submitted | reviewing | offered | accepted | admitted | declined | withdrawn
    first_name: Mapped[str] = mapped_column(String(80))
    middle_name: Mapped[str | None] = mapped_column(String(80))
    last_name: Mapped[str] = mapped_column(String(80))
    gender: Mapped[str | None] = mapped_column(String(10))
    dob: Mapped[date | None] = mapped_column(Date)
    grade_id: Mapped[int | None] = mapped_column(ForeignKey("grades.id", ondelete="SET NULL"))
    intake_year: Mapped[int] = mapped_column(Integer)
    previous_school: Mapped[str | None] = mapped_column(String(200))
    upi: Mapped[str | None] = mapped_column(String(20))
    assessment_no: Mapped[str | None] = mapped_column(String(30))
    birth_cert_no: Mapped[str | None] = mapped_column(String(30))
    is_boarder: Mapped[bool] = mapped_column(Boolean, default=False)
    pathway: Mapped[str | None] = mapped_column(String(40))
    medical_notes: Mapped[str | None] = mapped_column(Text)
    guardian_name: Mapped[str] = mapped_column(String(200))
    guardian_phone: Mapped[str] = mapped_column(String(20), index=True)
    guardian_email: Mapped[str | None] = mapped_column(String(200))
    guardian_relationship: Mapped[str | None] = mapped_column(String(40))
    note: Mapped[str | None] = mapped_column(Text)  # from the parent
    staff_note: Mapped[str | None] = mapped_column(Text)
    interview_on: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(String(10), default="online")  # online | office
    learner_id: Mapped[int | None] = mapped_column(ForeignKey("learners.id", ondelete="SET NULL"))
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SubjectOffer(Base):
    """A subject a grade offers in senior school: compulsory for all, or an elective in a pathway, with an optional
    limit on how many learners can take it (labs, teachers, rooms)."""

    __tablename__ = "subject_offers"
    __table_args__ = (UniqueConstraint("grade_id", "subject_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    grade_id: Mapped[int] = mapped_column(ForeignKey("grades.id", ondelete="CASCADE"), index=True)
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id", ondelete="CASCADE"))
    compulsory: Mapped[bool] = mapped_column(Boolean, default=False)
    pathway: Mapped[str | None] = mapped_column(String(40))  # STEM | Social Sciences | Arts and Sports Science
    capacity: Mapped[int | None] = mapped_column(Integer)


class SubjectChoice(Base):
    """An elective a learner takes. Compulsory subjects are not stored: every learner in the grade takes them."""

    __tablename__ = "subject_choices"
    __table_args__ = (UniqueConstraint("learner_id", "subject_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), index=True)
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id", ondelete="CASCADE"), index=True)
    chosen_by: Mapped[str] = mapped_column(String(10), default="staff")  # staff | learner
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ConductRecord(Base):
    """Discipline or merit: what happened, what the school did, and whether the parent was told."""

    __tablename__ = "conduct_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10), default="incident")  # incident | merit
    happened_on: Mapped[date] = mapped_column(Date)
    category: Mapped[str] = mapped_column(String(40))
    severity: Mapped[str] = mapped_column(String(10), default="minor")  # minor | major | serious (incidents)
    points: Mapped[int] = mapped_column(Integer, default=0)  # minus for incidents, plus for merits
    description: Mapped[str] = mapped_column(Text)
    action: Mapped[str | None] = mapped_column(String(40))  # warning | counselling | detention | parent_meeting | suspension | ...
    action_until: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), default="open")  # open | closed
    parent_notified: Mapped[bool] = mapped_column(Boolean, default=False)
    recorded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ClinicVisit(Base):
    """A visit to the sick bay. Health data: only the nurse (staff) and the school's leaders see it."""

    __tablename__ = "clinic_visits"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), index=True)
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    complaint: Mapped[str] = mapped_column(String(300))
    temperature: Mapped[float | None] = mapped_column(Float)
    treatment: Mapped[str | None] = mapped_column(Text)
    medication: Mapped[str | None] = mapped_column(String(300))
    outcome: Mapped[str] = mapped_column(String(20), default="back_to_class")
    # back_to_class | rest | sent_home | referred
    parent_notified: Mapped[bool] = mapped_column(Boolean, default=False)
    seen_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class Exeat(Base):
    """Permission to leave school: requested, approved, out through the gate, back."""

    __tablename__ = "exeats"
    __table_args__ = (UniqueConstraint("tenant_id", "code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(8))  # shown at the gate
    reason: Mapped[str] = mapped_column(String(300))
    leaves_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    due_back_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    collected_by: Mapped[str | None] = mapped_column(String(200))
    collector_phone: Mapped[str | None] = mapped_column(String(20))
    collector_id_no: Mapped[str | None] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(10), default="approved", index=True)
    # approved | out | returned | cancelled
    out_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    returned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Visitor(Base):
    """The visitors' book at the gate."""

    __tablename__ = "visitors"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    name: Mapped[str] = mapped_column(String(200))
    phone: Mapped[str | None] = mapped_column(String(20))
    id_no: Mapped[str | None] = mapped_column(String(30))
    purpose: Mapped[str] = mapped_column(String(300))
    to_see: Mapped[str | None] = mapped_column(String(200))
    learner_id: Mapped[int | None] = mapped_column(ForeignKey("learners.id", ondelete="SET NULL"))
    vehicle_reg: Mapped[str | None] = mapped_column(String(20))
    in_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    out_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    signed_in_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class FixedAsset(Base):
    """Something the school owns and uses for years: buildings, desks, computers, buses. Cost goes to the books when
    it is bought; depreciation spreads it over its useful life."""

    __tablename__ = "fixed_assets"
    __table_args__ = (UniqueConstraint("tenant_id", "tag"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    tag: Mapped[str] = mapped_column(String(30))  # the number painted or stuck on it
    name: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(30))
    location: Mapped[str | None] = mapped_column(String(120))
    custodian: Mapped[str | None] = mapped_column(String(120))
    serial_no: Mapped[str | None] = mapped_column(String(80))
    acquired_on: Mapped[date] = mapped_column(Date)
    cost_cents: Mapped[int] = mapped_column(BigInteger)
    salvage_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    life_years: Mapped[float | None] = mapped_column(Float)  # empty: not depreciated (land)
    method: Mapped[str] = mapped_column(String(10), default="straight")  # straight | reducing
    rate_percent: Mapped[float | None] = mapped_column(Float)  # reducing balance, per year
    funding: Mapped[str] = mapped_column(String(12), default="purchase")  # purchase | donation | government | opening
    depreciated_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    depreciated_to: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), default="active")  # active | disposed
    disposed_on: Mapped[date | None] = mapped_column(Date)
    proceeds_cents: Mapped[int | None] = mapped_column(BigInteger)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AiUsage(Base):
    """Calls to Claude per school, day and feature: for the daily limit and for showing the school what it used."""

    __tablename__ = "ai_usage"
    __table_args__ = (UniqueConstraint("tenant_id", "day", "feature"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    day: Mapped[date] = mapped_column(Date)
    feature: Mapped[str] = mapped_column(String(20))  # ask | comment | questions | assistant
    calls: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)


class BellSchedule(Base):
    """The school day for some levels: periods = [{"name", "start": "08:00", "end": "08:40", "break": false}]."""

    __tablename__ = "bell_schedules"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    name: Mapped[str] = mapped_column(String(60))
    levels: Mapped[str] = mapped_column(String(120))  # comma list; a level is in one schedule at most
    days: Mapped[int] = mapped_column(Integer, default=5)  # 5 = Mon-Fri, 6 = with Saturday
    periods: Mapped[list] = mapped_column(JSON, default=list)


class Room(Base):
    """A shared room (lab, computer room, field). A class's own classroom needs no entry."""

    __tablename__ = "rooms"
    __table_args__ = (UniqueConstraint("tenant_id", "name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    name: Mapped[str] = mapped_column(String(60))


class TeachingLoad(Base):
    """What a class takes each week: a subject, how many lessons, who teaches it and any shared room."""

    __tablename__ = "teaching_loads"
    __table_args__ = (UniqueConstraint("stream_id", "subject_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    stream_id: Mapped[int] = mapped_column(ForeignKey("streams.id", ondelete="CASCADE"), index=True)
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id", ondelete="CASCADE"))
    teacher_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    room_id: Mapped[int | None] = mapped_column(ForeignKey("rooms.id", ondelete="SET NULL"))
    lessons: Mapped[int] = mapped_column(Integer)  # per week
    doubles: Mapped[int] = mapped_column(Integer, default=0)  # how many of them are double lessons (2 each)


class TeacherLimit(Base):
    __tablename__ = "teacher_limits"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    max_per_day: Mapped[int | None] = mapped_column(Integer)
    unavailable: Mapped[list] = mapped_column(JSON, default=list)  # [{"day": 0, "start": "08:00", "end": "10:00"}]


class Timetable(Base):
    __tablename__ = "timetables"
    __table_args__ = (Index("uq_timetable_published", "tenant_id", unique=True,
                            postgresql_where=text("is_published")),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    name: Mapped[str] = mapped_column(String(120))
    is_published: Mapped[bool] = mapped_column(Boolean, default=False)
    bells: Mapped[list] = mapped_column(JSON, default=list)  # the bell schedules as they were when generated
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TimetableLesson(Base):
    """One class, one subject, one period. A block (joint lesson or option block) has a row for every class and
    option; rows sharing block_id, day and period are one piece and always move together."""

    __tablename__ = "timetable_lessons"
    __table_args__ = (UniqueConstraint("timetable_id", "stream_id", "day", "period", "option",
                                       deferrable=True, initially="DEFERRED", name="uq_lesson_slot"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    timetable_id: Mapped[int] = mapped_column(ForeignKey("timetables.id", ondelete="CASCADE"), index=True)
    stream_id: Mapped[int] = mapped_column(ForeignKey("streams.id", ondelete="CASCADE"), index=True)
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id", ondelete="CASCADE"))
    teacher_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    room_id: Mapped[int | None] = mapped_column(ForeignKey("rooms.id", ondelete="SET NULL"))
    day: Mapped[int] = mapped_column(Integer)  # 0 = Monday
    period: Mapped[int] = mapped_column(Integer)  # index into the class's bell schedule
    locked: Mapped[bool] = mapped_column(Boolean, default=False)  # kept where it is when regenerating
    # copied from the block, with no foreign key: a timetable keeps its blocks even when the block is later deleted
    block_id: Mapped[int | None] = mapped_column(Integer)
    block_name: Mapped[str | None] = mapped_column(String(80))
    option: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # 0, 1, 2... within the block
    option_id: Mapped[int | None] = mapped_column(Integer)


# =========================================================================== Phase 8: blocks, cover, bus check-in

class LessonBlock(Base):
    """Classes taught at the same time. One option: a joint lesson (two classes, one teacher). Several options: an
    option block, where each learner goes to the subject they chose."""

    __tablename__ = "lesson_blocks"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    name: Mapped[str] = mapped_column(String(80))
    lessons: Mapped[int] = mapped_column(Integer)  # per week
    doubles: Mapped[int] = mapped_column(Integer, default=0)
    classes: Mapped[list[LessonBlockClass]] = relationship(cascade="all, delete-orphan",
                                                           order_by="LessonBlockClass.id")
    options: Mapped[list[LessonBlockOption]] = relationship(cascade="all, delete-orphan",
                                                            order_by="LessonBlockOption.position")


class LessonBlockClass(Base):
    __tablename__ = "lesson_block_classes"
    __table_args__ = (UniqueConstraint("block_id", "stream_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    block_id: Mapped[int] = mapped_column(ForeignKey("lesson_blocks.id", ondelete="CASCADE"))
    stream_id: Mapped[int] = mapped_column(ForeignKey("streams.id", ondelete="CASCADE"), index=True)


class LessonBlockOption(Base):
    __tablename__ = "lesson_block_options"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    block_id: Mapped[int] = mapped_column(ForeignKey("lesson_blocks.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id", ondelete="CASCADE"))
    teacher_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    room_id: Mapped[int | None] = mapped_column(ForeignKey("rooms.id", ondelete="SET NULL"))


class BlockChoice(Base):
    """The option a learner takes in a block. Without one, their timetable shows every option."""

    __tablename__ = "block_choices"
    __table_args__ = (UniqueConstraint("block_id", "learner_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    block_id: Mapped[int] = mapped_column(ForeignKey("lesson_blocks.id", ondelete="CASCADE"))
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), index=True)
    option_id: Mapped[int] = mapped_column(ForeignKey("lesson_block_options.id", ondelete="CASCADE"), index=True)


class TeacherAbsence(Base):
    """A teacher away on some days, entered by hand. Approved leave counts too and is read from leave_requests."""

    __tablename__ = "teacher_absences"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    start: Mapped[str | None] = mapped_column(String(5))  # "10:00" when away for part of the day only
    end: Mapped[str | None] = mapped_column(String(5))
    reason: Mapped[str | None] = mapped_column(String(200))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LessonCover(Base):
    """Who takes an absent teacher's lesson on one day. The lesson is copied as text, so the record stays true
    after the timetable changes. No cover_id means the class was left with work (see note)."""

    __tablename__ = "lesson_covers"
    __table_args__ = (UniqueConstraint("tenant_id", "day", "absent_id", "start"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    day: Mapped[date] = mapped_column(Date, index=True)
    absent_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    cover_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    start: Mapped[str] = mapped_column(String(5))
    end: Mapped[str] = mapped_column(String(5))
    classes: Mapped[str] = mapped_column(String(300))
    subject: Mapped[str] = mapped_column(String(200))
    room: Mapped[str | None] = mapped_column(String(120))
    note: Mapped[str | None] = mapped_column(String(200))
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BusTrip(Base):
    """One run of a route: to school in the morning, or home in the evening."""

    __tablename__ = "bus_trips"
    __table_args__ = (UniqueConstraint("route_id", "day", "direction"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    route_id: Mapped[int] = mapped_column(ForeignKey("routes.id", ondelete="CASCADE"))
    day: Mapped[date] = mapped_column(Date, index=True)
    direction: Mapped[str] = mapped_column(String(10))  # morning | evening
    vehicle: Mapped[str | None] = mapped_column(String(20))  # registration on the day
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    # where the phone on the bus last was, while the trip runs and the person checking in shares it
    last_lat: Mapped[float | None] = mapped_column(Float)
    last_lng: Mapped[float | None] = mapped_column(Float)
    last_accuracy_m: Mapped[int | None] = mapped_column(Integer)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BusCheck(Base):
    __tablename__ = "bus_checks"
    __table_args__ = (UniqueConstraint("trip_id", "learner_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    trip_id: Mapped[int] = mapped_column(ForeignKey("bus_trips.id", ondelete="CASCADE"))
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), index=True)
    stop: Mapped[str | None] = mapped_column(String(120))
    boarded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dropped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    missed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # expected but not on the bus
    texted: Mapped[list] = mapped_column(JSON, default=list)  # events the parent was told about
    checked_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


# ================================================================== running the service (not school data)

class ErrorEvent(Base):
    """A fault in the API, the worker or someone's browser. Repeats are counted on one row. Holds where it
    happened and the kind of error, never request bodies, names or phone numbers (services.errors masks them)."""

    __tablename__ = "error_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    source: Mapped[str] = mapped_column(String(10))  # api | worker | browser
    kind: Mapped[str] = mapped_column(String(120))
    message: Mapped[str] = mapped_column(String(300), default="")
    place: Mapped[str] = mapped_column(String(200), default="")
    trace: Mapped[str | None] = mapped_column(Text)
    count: Mapped[int] = mapped_column(Integer, default=1)
    school_id: Mapped[int | None] = mapped_column(Integer)  # the last school it happened to
    release: Mapped[str | None] = mapped_column(String(40))
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    alerted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SystemStatus(Base):
    """Small facts about the running service, e.g. the worker's last sign of life."""

    __tablename__ = "system_status"
    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    data: Mapped[dict] = mapped_column(JSON, default=dict)


class BackupRun(Base):
    """One row per backup, written by deploy/backup/backup.sh as the database owner; the API only reads it."""

    __tablename__ = "backup_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(10), server_default="running")  # running | ok | failed
    filename: Mapped[str | None] = mapped_column(String(200))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    rows: Mapped[int | None] = mapped_column(BigInteger)
    verified: Mapped[bool] = mapped_column(Boolean, server_default="false")  # restored and every row count matched
    offsite: Mapped[bool] = mapped_column(Boolean, server_default="false")
    error: Mapped[str | None] = mapped_column(Text)


# =========================================================================== gaps: photos, payouts, eTIMS

class LearnerPhoto(Base):
    """A learner's passport photo for ID cards and the learner page. Counted in the school's file space."""

    __tablename__ = "learner_photos"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), unique=True)
    content_type: Mapped[str] = mapped_column(String(40))
    size: Mapped[int] = mapped_column(Integer)
    data: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    storage_key: Mapped[str | None] = mapped_column(String(80), unique=True)
    uploaded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SalaryPayout(Base):
    """One salary sent to a phone through M-Pesa B2C. status: sent (waiting for Safaricom's result) | paid | failed |
    unknown (Safaricom timed out: the money may or may not have moved, so it is never sent again on its own)."""

    __tablename__ = "salary_payouts"
    __table_args__ = (Index("uq_payout_live", "payslip_id", unique=True, postgresql_where="status <> 'failed'"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    run_id: Mapped[int] = mapped_column(ForeignKey("payroll_runs.id", ondelete="CASCADE"), index=True)
    payslip_id: Mapped[int] = mapped_column(ForeignKey("payslips.id", ondelete="CASCADE"))
    phone: Mapped[str] = mapped_column(String(20))
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(10), default="sent")
    originator_id: Mapped[str] = mapped_column(String(64), unique=True)
    conversation_id: Mapped[str | None] = mapped_column(String(64), index=True)
    receipt: Mapped[str | None] = mapped_column(String(30))
    result_desc: Mapped[str | None] = mapped_column(String(300))
    requested_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EtimsInvoice(Base):
    """A fee invoice (NS) or its cancellation (NC) waiting for, or signed by, KRA eTIMS. invc_no is the school's own
    gapless sequence, given in the same transaction as the invoice, and they are sent strictly in that order."""

    __tablename__ = "etims_invoices"
    __table_args__ = (UniqueConstraint("tenant_id", "invc_no"), UniqueConstraint("invoice_id", "label"))
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    label: Mapped[str] = mapped_column(String(2))  # NS sale | NC credit note
    invc_no: Mapped[int] = mapped_column(Integer)
    org_invc_no: Mapped[int | None] = mapped_column(Integer)  # for NC: the sale it cancels
    status: Mapped[str] = mapped_column(String(10), default="queued", index=True)  # queued | signed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(String(300))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    cu_invoice_no: Mapped[str | None] = mapped_column(String(60))
    receipt_no: Mapped[int | None] = mapped_column(Integer)
    internal_data: Mapped[str | None] = mapped_column(String(200))
    signature: Mapped[str | None] = mapped_column(String(200))
    tried_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# --------------------------------------------------------------------------- push notifications (parent app)

class PushDevice(Base):
    """A phone with the parent app signed in. Belongs to the person, not a school, like memberships."""

    __tablename__ = "push_devices"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token: Mapped[str] = mapped_column(String(200), unique=True)  # ExponentPushToken[...]
    platform: Mapped[str] = mapped_column(String(10))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PushMessage(Base):
    """Outbox: written in the same transaction as the event (a receipt, a notice), sent by the worker, so a
    slow push service never holds up a payment and a rolled-back payment never notifies anyone."""

    __tablename__ = "push_outbox"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(120))
    body: Mapped[str] = mapped_column(String(1000))
    kind: Mapped[str] = mapped_column(String(30))
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(10), default="pending", index=True)  # pending, sent, failed
    attempts: Mapped[int] = mapped_column(default=0)
    error: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentPayout(Base):
    """An agent's commission sent to their phone by M-Pesa B2C from Avinaya's own shortcode (ELIMU_MPESA_B2C_*).
    Same states as a salary payout: sending, sent, paid, failed, unknown (never sent again on its own)."""

    __tablename__ = "agent_payouts"
    __table_args__ = (Index("uq_agent_payout_live", "commission_id", unique=True,
                            postgresql_where="status <> 'failed'"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    commission_id: Mapped[int] = mapped_column(ForeignKey("agent_commissions.id", ondelete="CASCADE"))
    agent_id: Mapped[int] = mapped_column(ForeignKey("platform_users.id"), index=True)
    phone: Mapped[str] = mapped_column(String(20))
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(10), default="sending")
    originator_id: Mapped[str] = mapped_column(String(64), unique=True)
    conversation_id: Mapped[str | None] = mapped_column(String(64), index=True)
    receipt: Mapped[str | None] = mapped_column(String(30))
    result_desc: Mapped[str | None] = mapped_column(String(300))
    requested_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# --------------------------------------------------------------------------- the school's brand and website

class SchoolLogo(Base):
    """The school's logo, shown on its portal, website, report cards and receipts. Small and public, so it is kept in
    the database and not counted in the school's file space."""

    __tablename__ = "school_logos"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), unique=True)
    content_type: Mapped[str] = mapped_column(String(40))
    size: Mapped[int] = mapped_column(Integer)
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    uploaded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SitePost(Base):
    """A news item on the school's public website."""

    __tablename__ = "site_posts"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    published: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LessonPlan(Base):
    """A teacher's CBC lesson plan, often first drafted by AI. body holds the plan's sections."""

    __tablename__ = "lesson_plans"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    grade_id: Mapped[int | None] = mapped_column(ForeignKey("grades.id", ondelete="SET NULL"))
    subject_id: Mapped[int | None] = mapped_column(ForeignKey("subjects.id", ondelete="SET NULL"))
    strand: Mapped[str] = mapped_column(String(200))
    sub_strand: Mapped[str | None] = mapped_column(String(200))
    minutes: Mapped[int] = mapped_column(Integer, default=40)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# --------------------------------------------------------------------------- scanners: fingerprint, face and cards

class GateDevice(Base):
    """A fingerprint, face or card scanner. kind: zkteco (pushes scans by itself, known by its serial number) |
    reader (a card reader or other system posting to /api/gate/punch with its key). direction: in | out | auto (a
    person's first scan of the day is in, the next out, and so on)."""

    __tablename__ = "gate_devices"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(10))
    serial_no: Mapped[str | None] = mapped_column(String(40), unique=True)
    key_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    direction: Mapped[str] = mapped_column(String(4), default="auto")
    allowed_ip: Mapped[str | None] = mapped_column(String(45))  # only scans from this address, when set
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_ip: Mapped[str | None] = mapped_column(String(45))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GateTag(Base):
    """A card number or a scanner's user ID, linked to a learner or a staff member. Without a tag, an ID that is an
    admission number or a staff number is taken to be that person."""

    __tablename__ = "gate_tags"
    __table_args__ = (UniqueConstraint("tenant_id", "code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    code: Mapped[str] = mapped_column(String(40))
    learner_id: Mapped[int | None] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), index=True)
    staff_id: Mapped[int | None] = mapped_column(ForeignKey("staff_profiles.id", ondelete="CASCADE"), index=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GateScan(Base):
    """One scan: someone came in or went out. code is kept even when it matched nobody, so the office can link it.
    method: fingerprint | face | card | pin | typed | other."""

    __tablename__ = "gate_scans"
    __table_args__ = (UniqueConstraint("tenant_id", "code", "at"),)  # a scanner that sends a scan twice is harmless
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = tenant_fk()
    device_id: Mapped[int | None] = mapped_column(ForeignKey("gate_devices.id", ondelete="SET NULL"))
    code: Mapped[str] = mapped_column(String(40))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    direction: Mapped[str] = mapped_column(String(4))
    method: Mapped[str] = mapped_column(String(12), default="other")
    learner_id: Mapped[int | None] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), index=True)
    staff_id: Mapped[int | None] = mapped_column(ForeignKey("staff_profiles.id", ondelete="CASCADE"), index=True)
    scanned_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SchoolCover(Base):
    """A wide photo of the school: the top of the dashboard and of the school's website. Public, like the logo."""

    __tablename__ = "school_covers"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), unique=True)
    content_type: Mapped[str] = mapped_column(String(40))
    size: Mapped[int] = mapped_column(Integer)
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    uploaded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
