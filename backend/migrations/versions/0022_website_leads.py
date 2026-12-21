"""leads from the website: no agent yet, what they wrote and where they came from

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-21 12:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0022'
down_revision = '0021'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column('agent_leads', 'agent_id', existing_type=sa.Integer(), nullable=True)
    op.add_column('agent_leads', sa.Column('kind', sa.String(length=10), server_default='school', nullable=False))
    op.add_column('agent_leads', sa.Column('message', sa.Text(), nullable=True))
    op.add_column('agent_leads', sa.Column('source', sa.String(length=80), nullable=True))


def downgrade() -> None:
    op.drop_column('agent_leads', 'source')
    op.drop_column('agent_leads', 'message')
    op.drop_column('agent_leads', 'kind')
    op.execute("DELETE FROM agent_leads WHERE agent_id IS NULL")
    op.alter_column('agent_leads', 'agent_id', existing_type=sa.Integer(), nullable=False)
