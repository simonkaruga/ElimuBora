"""parents can pay fees by card or Airtel Money through the school's own Paystack account

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-22 12:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0025'
down_revision = '0024'
branch_labels = None
depends_on = None

POLICY = ("nullif(current_setting('app.tenant_id', true), '') IS NULL "
          "OR tenant_id = nullif(current_setting('app.tenant_id', true), '')::int")


def upgrade() -> None:
    op.create_table('school_paystack_keys',
    sa.Column('tenant_id', sa.Integer(), nullable=False),
    sa.Column('public_key', sa.String(length=120), nullable=False),
    sa.Column('sealed_secret_key', sa.Text(), nullable=False),
    sa.Column('hook', sa.String(length=40), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_by', sa.Integer(), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['updated_by'], ['users.id'], ),
    sa.PrimaryKeyConstraint('tenant_id'),
    sa.UniqueConstraint('hook')
    )
    op.create_table('card_charges',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('tenant_id', sa.Integer(), nullable=False),
    sa.Column('learner_id', sa.Integer(), nullable=False),
    sa.Column('reference', sa.String(length=60), nullable=False),
    sa.Column('amount_cents', sa.BigInteger(), nullable=False),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('channel', sa.String(length=20), nullable=True),
    sa.Column('result_desc', sa.String(length=300), nullable=True),
    sa.Column('authorization_url', sa.String(length=500), nullable=True),
    sa.Column('payment_id', sa.Integer(), nullable=True),
    sa.Column('requested_by', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('checked_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['learner_id'], ['learners.id'], ),
    sa.ForeignKeyConstraint(['payment_id'], ['payments.id'], ),
    sa.ForeignKeyConstraint(['requested_by'], ['users.id'], ),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('reference')
    )
    op.create_index(op.f('ix_card_charges_tenant_id'), 'card_charges', ['tenant_id'], unique=False)
    for t in ("school_paystack_keys", "card_charges"):
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {t} USING ({POLICY}) WITH CHECK ({POLICY})")


def downgrade() -> None:
    op.drop_index(op.f('ix_card_charges_tenant_id'), table_name='card_charges')
    op.drop_table('card_charges')
    op.drop_table('school_paystack_keys')
