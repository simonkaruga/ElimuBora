from collections.abc import Iterator

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings


class Base(DeclarativeBase):
    pass


# hide_parameters: outside debug, values (names, phones) stay out of logged database errors
engine = create_engine(get_settings().database_url, pool_pre_ping=True, future=True,
                       hide_parameters=not get_settings().debug)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ---------------------------------------------------------------- row-level security scope
# Once a request knows its school, every transaction on its session runs with app.tenant_id set (SET LOCAL),
# so Postgres row-level security hides other schools' rows even if a query forgets its tenant filter.

def set_tenant(db: Session, tenant_id: int | None) -> None:
    """Scope this session to one school (None: unscoped). Applies now and to every later transaction."""
    db.info["tenant_id"] = tenant_id
    if db.in_transaction():
        db.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id or "")})


@event.listens_for(Session, "after_begin")
def _scope_transaction(session: Session, _transaction, connection) -> None:
    tid = session.info.get("tenant_id")
    if tid:
        connection.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tid)})
