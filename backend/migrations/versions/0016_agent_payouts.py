"""agents' commission paid by M-Pesa B2C from Avinaya's shortcode. Not a school's data: no tenant_id, no RLS.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-21 15:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0016'
down_revision = '0015'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('agent_payouts',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('commission_id', sa.Integer(), nullable=False),
    sa.Column('agent_id', sa.Integer(), nullable=False),
    sa.Column('phone', sa.String(length=20), nullable=False),
    sa.Column('amount_cents', sa.BigInteger(), nullable=False),
    sa.Column('status', sa.String(length=10), nullable=False),
    sa.Column('originator_id', sa.String(length=64), nullable=False),
    sa.Column('conversation_id', sa.String(length=64), nullable=True),
    sa.Column('receipt', sa.String(length=30), nullable=True),
    sa.Column('result_desc', sa.String(length=300), nullable=True),
    sa.Column('requested_by', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('done_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['agent_id'], ['platform_users.id'], ),
    sa.ForeignKeyConstraint(['commission_id'], ['agent_commissions.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['requested_by'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('originator_id')
    )
    op.create_index(op.f('ix_agent_payouts_agent_id'), 'agent_payouts', ['agent_id'], unique=False)
    op.create_index(op.f('ix_agent_payouts_conversation_id'), 'agent_payouts', ['conversation_id'], unique=False)
    op.create_index('uq_agent_payout_live', 'agent_payouts', ['commission_id'], unique=True, postgresql_where="status <> 'failed'")


def downgrade() -> None:
    op.drop_index('uq_agent_payout_live', table_name='agent_payouts', postgresql_where="status <> 'failed'")
    op.drop_index(op.f('ix_agent_payouts_conversation_id'), table_name='agent_payouts')
    op.drop_index(op.f('ix_agent_payouts_agent_id'), table_name='agent_payouts')
    op.drop_table('agent_payouts')
