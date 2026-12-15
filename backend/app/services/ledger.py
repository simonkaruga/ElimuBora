"""Double-entry ledger. Every invoice, payment, void and refund posts a balanced journal entry."""
from collections import defaultdict
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Account, JournalEntry, JournalLine, VoteHead

STANDARD_ACCOUNTS = [
    ("1000", "Cash on hand", "asset"),
    ("1010", "M-Pesa paybill", "asset"),
    ("1020", "Bank", "asset"),
    ("1030", "Stores (payment in kind)", "asset"),
    ("1100", "Fees receivable", "asset"),
    ("1110", "Bursaries and grants receivable", "asset"),
    ("2000", "Unallocated receipts (suspense)", "liability"),
    ("3000", "Accumulated fund", "equity"),
    ("4999", "Other fee income", "income"),
]

METHOD_ACCOUNT = {
    "cash": "1000", "mpesa": "1010", "bank": "1020", "eft": "1020", "cheque": "1020",
    "ecitizen": "1020", "in_kind": "1030", "bursary": "1110", "grant": "1110",
}


def ensure_standard_accounts(db: Session, tenant_id: int) -> None:
    existing = set(db.scalars(select(Account.code).where(Account.tenant_id == tenant_id)))
    for code, name, typ in STANDARD_ACCOUNTS:
        if code not in existing:
            db.add(Account(tenant_id=tenant_id, code=code, name=name, type=typ))
    db.flush()


def income_account_for(db: Session, tenant_id: int, vote_head_id: int | None) -> Account:
    if vote_head_id is None:
        return account(db, tenant_id, "4999")
    acct = db.scalar(select(Account).where(Account.tenant_id == tenant_id, Account.vote_head_id == vote_head_id))
    if acct is None:
        vh = db.get(VoteHead, vote_head_id)
        acct = Account(tenant_id=tenant_id, code=f"4{vote_head_id:03d}", name=f"Fee income: {vh.name}",
                       type="income", vote_head_id=vote_head_id)
        db.add(acct)
        db.flush()
    return acct


def account(db: Session, tenant_id: int, code: str) -> Account:
    acct = db.scalar(select(Account).where(Account.tenant_id == tenant_id, Account.code == code))
    if acct is None:
        ensure_standard_accounts(db, tenant_id)
        acct = db.scalar(select(Account).where(Account.tenant_id == tenant_id, Account.code == code))
    return acct


def post(db: Session, tenant_id: int, entry_date: date, memo: str, source_type: str, source_id: int | None,
         lines: list[tuple[Account, int, int]]) -> JournalEntry:
    """lines: (account, debit_cents, credit_cents). Refuses an unbalanced entry."""
    debit = sum(d for _, d, _ in lines)
    credit = sum(c for _, _, c in lines)
    if debit != credit:
        raise ValueError(f"Unbalanced journal entry: debit {debit} != credit {credit}")
    entry = JournalEntry(tenant_id=tenant_id, entry_date=entry_date, memo=memo,
                         source_type=source_type, source_id=source_id)
    for acct, d, c in lines:
        if d or c:
            entry.lines.append(JournalLine(tenant_id=tenant_id, account_id=acct.id, debit_cents=d, credit_cents=c))
    db.add(entry)
    db.flush()
    return entry


def reverse(db: Session, tenant_id: int, source_type: str, source_id: int, entry_date: date, memo: str) -> None:
    """Post the mirror image of every entry for a source, leaving the originals untouched."""
    entries = db.scalars(select(JournalEntry).where(
        JournalEntry.tenant_id == tenant_id, JournalEntry.source_type == source_type,
        JournalEntry.source_id == source_id))
    net: dict[int, int] = defaultdict(int)
    for e in entries:
        for ln in e.lines:
            net[ln.account_id] += ln.debit_cents - ln.credit_cents
    lines = []
    for acct_id, amt in net.items():
        if amt:
            acct = db.get(Account, acct_id)
            lines.append((acct, 0, amt) if amt > 0 else (acct, -amt, 0))
    if lines:
        post(db, tenant_id, entry_date, memo, source_type + "_reversal", source_id, lines)


def post_invoice(db: Session, invoice) -> None:
    by_account: dict[int, int] = defaultdict(int)
    accounts = {}
    for line in invoice.lines:
        acct = income_account_for(db, invoice.tenant_id, line.vote_head_id)
        accounts[acct.id] = acct
        by_account[acct.id] += line.amount_cents
    total = sum(by_account.values())
    lines = [(account(db, invoice.tenant_id, "1100"), max(total, 0), max(-total, 0))]
    for acct_id, amt in by_account.items():
        lines.append((accounts[acct_id], max(-amt, 0), max(amt, 0)))
    post(db, invoice.tenant_id, invoice.issued_on, f"Invoice {invoice.number}", "invoice", invoice.id, lines)


def post_payment(db: Session, payment) -> None:
    """Dr cash/M-Pesa/bank; Cr fees receivable (or suspense while unmatched). Refunds are negative."""
    t = payment.tenant_id
    cash = account(db, t, METHOD_ACCOUNT.get(payment.method, "1020"))
    other = account(db, t, "1100" if payment.learner_id else "2000")
    amt = payment.amount_cents
    lines = [(cash, amt, 0), (other, 0, amt)] if amt >= 0 else [(cash, 0, -amt), (other, -amt, 0)]
    post(db, t, payment.received_at.date(), f"{payment.kind.title()} {payment.receipt_no or payment.reference}",
         "payment", payment.id, lines)


def post_suspense_release(db: Session, payment) -> None:
    t = payment.tenant_id
    post(db, t, payment.received_at.date(), f"Matched {payment.receipt_no} to learner", "payment", payment.id,
         [(account(db, t, "2000"), payment.amount_cents, 0), (account(db, t, "1100"), 0, payment.amount_cents)])


def trial_balance(db: Session, tenant_id: int, as_of: date | None = None) -> list[dict]:
    q = (select(Account.code, Account.name, Account.type,
                func.coalesce(func.sum(JournalLine.debit_cents), 0),
                func.coalesce(func.sum(JournalLine.credit_cents), 0))
         .join(JournalLine, JournalLine.account_id == Account.id)
         .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
         .where(Account.tenant_id == tenant_id)
         .group_by(Account.code, Account.name, Account.type).order_by(Account.code))
    if as_of:
        q = q.where(JournalEntry.entry_date <= as_of)
    rows = []
    for code, name, typ, d, c in db.execute(q):
        net = int(d) - int(c)
        rows.append({"code": code, "name": name, "type": typ,
                     "debit_cents": max(net, 0), "credit_cents": max(-net, 0)})
    return rows
