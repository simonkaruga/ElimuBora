"""the indigenous language as a subject for schools that already teach primary

New schools get them from services/defaults.py. Added only where the school teaches those levels and has no subject
with that code yet; the school can rename or remove them.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-21 16:00:00
"""
from alembic import op


revision = '0017'
down_revision = '0016'
branch_labels = None
depends_on = None

NEW = [("IND", "Indigenous Language Activities", "primary", ["primary"])]


def upgrade() -> None:
    for code, name, levels, taught in NEW:
        op.execute(f"""
            INSERT INTO subjects (tenant_id, name, code, levels, "order")
            SELECT t.id, '{name}', '{code}', '{levels}',
                   COALESCE((SELECT max(s."order") FROM subjects s WHERE s.tenant_id = t.id), 0) + 1
            FROM tenants t
            WHERE EXISTS (SELECT 1 FROM grades g WHERE g.tenant_id = t.id
                          AND g.level IN ({", ".join(f"'{x}'" for x in taught)}))
              AND NOT EXISTS (SELECT 1 FROM subjects s WHERE s.tenant_id = t.id AND s.code = '{code}')""")


def downgrade() -> None:
    pass  # schools may have used them in timetables by now: leave them
