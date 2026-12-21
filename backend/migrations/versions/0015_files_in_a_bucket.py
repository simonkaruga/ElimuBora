"""homework files and learner photos can live in an S3-compatible bucket: data may be empty, storage_key set

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-21 14:00:00
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0015'
down_revision = '0014'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('learner_photos', sa.Column('storage_key', sa.String(length=80), nullable=True))
    op.alter_column('learner_photos', 'data',
               existing_type=postgresql.BYTEA(),
               nullable=True)
    op.create_unique_constraint('learner_photos_storage_key_key', 'learner_photos', ['storage_key'])
    op.add_column('lms_files', sa.Column('storage_key', sa.String(length=80), nullable=True))
    op.alter_column('lms_files', 'data',
               existing_type=postgresql.BYTEA(),
               nullable=True)
    op.create_unique_constraint('lms_files_storage_key_key', 'lms_files', ['storage_key'])


def downgrade() -> None:
    # Only after `move-files` in reverse: rows whose bytes are in the bucket would break the NOT NULL below.
    op.drop_constraint('lms_files_storage_key_key', 'lms_files', type_='unique')
    op.alter_column('lms_files', 'data',
               existing_type=postgresql.BYTEA(),
               nullable=False)
    op.drop_column('lms_files', 'storage_key')
    op.drop_constraint('learner_photos_storage_key_key', 'learner_photos', type_='unique')
    op.alter_column('learner_photos', 'data',
               existing_type=postgresql.BYTEA(),
               nullable=False)
    op.drop_column('learner_photos', 'storage_key')
