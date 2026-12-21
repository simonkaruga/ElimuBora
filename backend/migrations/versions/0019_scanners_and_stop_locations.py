"""fingerprint, face and card scanners; where bus stops are

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-21 21:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0019'
down_revision = '0018'
branch_labels = None
depends_on = None

POLICY = ("nullif(current_setting('app.tenant_id', true), '') IS NULL "
          "OR tenant_id = nullif(current_setting('app.tenant_id', true), '')::int")
TABLES = ("gate_devices", "gate_tags", "gate_scans")


def upgrade() -> None:
    op.create_table('gate_devices',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('tenant_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('kind', sa.String(length=10), nullable=False),
    sa.Column('serial_no', sa.String(length=40), nullable=True),
    sa.Column('key_hash', sa.String(length=64), nullable=True),
    sa.Column('direction', sa.String(length=4), nullable=False),
    sa.Column('allowed_ip', sa.String(length=45), nullable=True),
    sa.Column('is_active', sa.Boolean(), nullable=False),
    sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_ip', sa.String(length=45), nullable=True),
    sa.Column('created_by', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('key_hash'),
    sa.UniqueConstraint('serial_no')
    )
    op.create_index(op.f('ix_gate_devices_tenant_id'), 'gate_devices', ['tenant_id'], unique=False)
    op.create_table('gate_tags',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('tenant_id', sa.Integer(), nullable=False),
    sa.Column('code', sa.String(length=40), nullable=False),
    sa.Column('learner_id', sa.Integer(), nullable=True),
    sa.Column('staff_id', sa.Integer(), nullable=True),
    sa.Column('created_by', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['learner_id'], ['learners.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['staff_id'], ['staff_profiles.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'code')
    )
    op.create_index(op.f('ix_gate_tags_learner_id'), 'gate_tags', ['learner_id'], unique=False)
    op.create_index(op.f('ix_gate_tags_staff_id'), 'gate_tags', ['staff_id'], unique=False)
    op.create_index(op.f('ix_gate_tags_tenant_id'), 'gate_tags', ['tenant_id'], unique=False)
    op.create_table('gate_scans',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('tenant_id', sa.Integer(), nullable=False),
    sa.Column('device_id', sa.Integer(), nullable=True),
    sa.Column('code', sa.String(length=40), nullable=False),
    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('direction', sa.String(length=4), nullable=False),
    sa.Column('method', sa.String(length=12), nullable=False),
    sa.Column('learner_id', sa.Integer(), nullable=True),
    sa.Column('staff_id', sa.Integer(), nullable=True),
    sa.Column('scanned_by', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['device_id'], ['gate_devices.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['learner_id'], ['learners.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['scanned_by'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['staff_id'], ['staff_profiles.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'code', 'at')
    )
    op.create_index(op.f('ix_gate_scans_at'), 'gate_scans', ['at'], unique=False)
    op.create_index(op.f('ix_gate_scans_learner_id'), 'gate_scans', ['learner_id'], unique=False)
    op.create_index(op.f('ix_gate_scans_staff_id'), 'gate_scans', ['staff_id'], unique=False)
    op.create_index(op.f('ix_gate_scans_tenant_id'), 'gate_scans', ['tenant_id'], unique=False)
    op.add_column('route_stops', sa.Column('lat', sa.Float(), nullable=True))
    op.add_column('route_stops', sa.Column('lng', sa.Float(), nullable=True))
    for t in TABLES:
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {t} USING ({POLICY}) WITH CHECK ({POLICY})")


def downgrade() -> None:
    op.drop_column('route_stops', 'lng')
    op.drop_column('route_stops', 'lat')
    for t in reversed(TABLES):
        op.drop_table(t)
