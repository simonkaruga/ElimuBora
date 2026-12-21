"""a cover photo for the school: the dashboard banner and the website's top

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-21 23:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0020'
down_revision = '0019'
branch_labels = None
depends_on = None

POLICY = ("nullif(current_setting('app.tenant_id', true), '') IS NULL "
          "OR tenant_id = nullif(current_setting('app.tenant_id', true), '')::int")


def upgrade() -> None:
    op.create_table('school_covers',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('tenant_id', sa.Integer(), nullable=False),
    sa.Column('content_type', sa.String(length=40), nullable=False),
    sa.Column('size', sa.Integer(), nullable=False),
    sa.Column('data', sa.LargeBinary(), nullable=False),
    sa.Column('uploaded_by', sa.Integer(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['uploaded_by'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id')
    )
    op.execute("ALTER TABLE school_covers ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE school_covers FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant_isolation ON school_covers USING ({POLICY}) WITH CHECK ({POLICY})")


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON school_covers")
    op.drop_table('school_covers')
