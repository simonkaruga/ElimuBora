"""Bring the database schema up to date.

    python -m app.migrate            upgrade to the latest revision
    python -m app.migrate --check    exit 1 if a migration is pending (for deploy pipelines)

A database made before migrations existed (tables created on startup) is adopted: it is stamped at the
baseline revision, which matches that schema exactly, and then upgraded.
"""
import logging
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, pool, text

from .config import get_settings

log = logging.getLogger(__name__)
BASELINE = "0001"
HERE = Path(__file__).resolve().parent.parent


def _config(url: str) -> Config:
    cfg = Config(str(HERE / "alembic.ini"))
    cfg.set_main_option("script_location", str(HERE / "migrations"))
    cfg.attributes["url"] = url
    return cfg


def _url() -> str:
    s = get_settings()
    return s.migrate_database_url or s.database_url


def pending(url: str | None = None) -> bool:
    url = url or _url()
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as conn:
        current = MigrationContext.configure(conn).get_current_revision()
    return current != ScriptDirectory.from_config(_config(url)).get_current_head()


def behind(url: str | None = None) -> bool:
    """The database is older than this code. (A newer one is fine: that is a deploy in progress.)"""
    url = url or _url()
    script = ScriptDirectory.from_config(_config(url))
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as conn:
        current = MigrationContext.configure(conn).get_current_revision()
    return current is None or (current != script.get_current_head()
                               and current in {r.revision for r in script.walk_revisions()})


def upgrade(url: str | None = None) -> None:
    url = url or _url()
    cfg = _config(url)
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as conn:
        tables = set(inspect(conn).get_table_names())
    if "alembic_version" not in tables and "tenants" in tables:
        log.warning("Adopting a database created before migrations: stamping it at the baseline")
        command.stamp(cfg, BASELINE)
    command.upgrade(cfg, "head")
    grant_app_role(url)


def grant_app_role(url: str | None = None) -> None:
    """Let the API's own (non-owner) role read and write every table, now and in later migrations. Safe to
    repeat. It may add to the audit log but never change or delete it. Row-level security applies to that role because it neither owns the tables nor bypasses RLS."""
    role = get_settings().db_app_role
    if not role:
        return
    q = '"' + role.replace('"', '""') + '"'
    engine = create_engine(url or _url(), poolclass=pool.NullPool)
    with engine.begin() as conn:
        for stmt in (f"GRANT USAGE ON SCHEMA public TO {q}",
                     f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {q}",
                     f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {q}",
                     f"REVOKE UPDATE, DELETE ON audit_logs FROM {q}",
                     f"REVOKE INSERT, UPDATE, DELETE ON alembic_version, backup_runs FROM {q}",
                     f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {q}",
                     f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO {q}"):
            conn.execute(text(stmt))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    if "--check" in sys.argv:
        sys.exit(1 if pending() else 0)
    upgrade()
    print("Database is up to date.")
