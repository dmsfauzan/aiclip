"""Koneksi SQLite + session factory + migrasi Alembic."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from alembic import command
from alembic.config import Config
from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

ENGINE_DIR = Path(__file__).resolve().parents[2]
BASELINE_REVISION = "0001_baseline"

_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


def _configure_sqlite(dbapi_connection, _connection_record) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.close()


def create_db_engine(url: str) -> Engine:
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    engine = create_engine(url, connect_args=connect_args, future=True)
    if url.startswith("sqlite"):
        event.listen(engine, "connect", _configure_sqlite)
    return engine


def _alembic_config(url: str) -> Config:
    config = Config(str(ENGINE_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(ENGINE_DIR / "alembic"))
    config.set_main_option("sqlalchemy.url", url)
    return config


def run_migrations(url: str, engine: Engine | None = None) -> None:
    """Jalankan Alembic upgrade head; database lama (pra-Alembic) di-stamp baseline dulu."""
    config = _alembic_config(url)
    probe_engine = engine or create_db_engine(url)
    try:
        inspector = inspect(probe_engine)
        tables = set(inspector.get_table_names())
    finally:
        if engine is None:
            probe_engine.dispose()
    if "alembic_version" not in tables and "projects" in tables:
        # Database dari PHASE 1-6 (sebelum Alembic): skemanya identik dengan baseline.
        logger.info("Database lama terdeteksi tanpa alembic_version → stamp %s", BASELINE_REVISION)
        command.stamp(config, BASELINE_REVISION)
    command.upgrade(config, "head")


def init_db(engine: Engine | None = None) -> Engine:
    """Buat engine global (sekali) dan pastikan skema termigrasi ke versi terbaru."""
    global _engine, _SessionLocal
    if engine is None:
        if _engine is not None:
            return _engine
        settings = get_settings()
        settings.data_path.mkdir(parents=True, exist_ok=True)
        db_url = f"sqlite:///{settings.db_path.as_posix()}"
        engine = create_db_engine(db_url)
        run_migrations(db_url, engine)
        _engine = engine
        _SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    else:
        run_migrations(str(engine.url), engine)
    _recover_stale_state(engine)
    return engine


def _recover_stale_state(engine: Engine) -> None:
    """Tandai pekerjaan yang terputus karena engine berhenti mendadak."""
    with engine.begin() as connection:
        connection.execute(text("UPDATE transcripts SET status = 'failed' WHERE status = 'processing'"))


def get_session_factory() -> sessionmaker[Session]:
    if _SessionLocal is None:
        init_db()
    assert _SessionLocal is not None
    return _SessionLocal


@contextmanager
def session_scope() -> Iterator[Session]:
    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def dispose_db() -> None:
    global _engine, _SessionLocal
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _SessionLocal = None


def db_dependency() -> Iterator[Session]:
    """FastAPI dependency."""
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()
