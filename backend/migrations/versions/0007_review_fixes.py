"""review fixes: passwords nobody has proved, resumable bulk messages, recording a voided payment again

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-20 22:47:40.554541
"""
from alembic import op
import sqlalchemy as sa


revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('jobs', sa.Column('beat_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('messages', sa.Column('job_id', sa.Integer(), nullable=True))
    op.create_index(op.f('ix_messages_job_id'), 'messages', ['job_id'], unique=False)
    op.add_column('users', sa.Column('password_tenant_id', sa.Integer(), nullable=True))
    op.drop_index('uq_payment_ref', table_name='payments')
    op.create_index('uq_payment_ref', 'payments', ['tenant_id', 'method', 'reference'], unique=True,
                    postgresql_where="reference IS NOT NULL AND status <> 'voided'")


def downgrade() -> None:
    # fails if money was recorded again after a void: the old rule allows one row per reference
    op.drop_index('uq_payment_ref', table_name='payments')
    op.create_index('uq_payment_ref', 'payments', ['tenant_id', 'method', 'reference'], unique=True,
                    postgresql_where='reference IS NOT NULL')
    op.drop_column('users', 'password_tenant_id')
    op.drop_index(op.f('ix_messages_job_id'), table_name='messages')
    op.drop_column('messages', 'job_id')
    op.drop_column('jobs', 'beat_at')
