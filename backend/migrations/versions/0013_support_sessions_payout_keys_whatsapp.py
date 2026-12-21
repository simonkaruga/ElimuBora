"""support sessions, per-school payout keys, WhatsApp window

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-21 10:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0013'
down_revision = '0012'
branch_labels = None
depends_on = None


POLICY = ("nullif(current_setting('app.tenant_id', true), '') IS NULL "
          "OR tenant_id = nullif(current_setting('app.tenant_id', true), '')::int")


def upgrade() -> None:
    op.create_table('support_sessions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('tenant_id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('reason', sa.String(length=300), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ends_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('ended_by', sa.String(length=10), nullable=True),
    sa.Column('pages', sa.JSON(), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_support_sessions_tenant_id'), 'support_sessions', ['tenant_id'], unique=False)
    op.create_table('school_payout_keys',
    sa.Column('tenant_id', sa.Integer(), nullable=False),
    sa.Column('consumer_key', sa.String(length=120), nullable=False),
    sa.Column('sealed_consumer_secret', sa.Text(), nullable=False),
    sa.Column('shortcode', sa.String(length=20), nullable=False),
    sa.Column('initiator', sa.String(length=80), nullable=False),
    sa.Column('sealed_credential', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_by', sa.Integer(), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['updated_by'], ['users.id'], ),
    sa.PrimaryKeyConstraint('tenant_id')
    )
    op.add_column('assistant_sessions', sa.Column('last_inbound_at', sa.DateTime(timezone=True), nullable=True))
    for t in ("support_sessions", "school_payout_keys"):
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {t} USING ({POLICY}) WITH CHECK ({POLICY})")


def downgrade() -> None:
    op.drop_column('assistant_sessions', 'last_inbound_at')
    op.drop_table('school_payout_keys')
    op.drop_index(op.f('ix_support_sessions_tenant_id'), table_name='support_sessions')
    op.drop_table('support_sessions')
