"""an M-Pesa prompt to ElimuBora can be for one invoice (a year paid ahead)

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-22 09:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0024'
down_revision = '0023'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('platform_stk_requests', sa.Column('invoice_id', sa.Integer(), nullable=True))
    op.create_foreign_key('platform_stk_requests_invoice_id_fkey', 'platform_stk_requests', 'platform_invoices',
                          ['invoice_id'], ['id'])


def downgrade() -> None:
    op.drop_constraint('platform_stk_requests_invoice_id_fkey', 'platform_stk_requests', type_='foreignkey')
    op.drop_column('platform_stk_requests', 'invoice_id')
