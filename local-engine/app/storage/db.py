"""Koneksi SQLite + session factory + inisialisasi schema."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.logging import get_logger
from app.storage.models import Base

logger = get_logger(__name__)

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


# Kolom yang ditambahkan setelah PHASE 1 — untuk database yang sudah ada.
_LIGHTWEIGHT_MIGRATIONS: dict[str, dict[str, str]] = {
    "source_videos": {
        "source_type": "VARCHAR(16) NOT NULL DEFAULT 'upload'",
        "source_url": "TEXT",
        "checksum_sha256": "VARCHAR(64)",
        "mime_type": "VARCHAR(128)",
        "status": "VARCHAR(16) NOT NULL DEFAULT 'ready'",
        "error_message": "TEXT",
        "audio_status": "VARCHAR(16) NOT NULL DEFAULT 'pending'",
    },
    "clips": {
        "crop_data": "JSON",
        "crop_analyzed_at": "DATETIME",
    },
    "render_jobs": {
        "batch_id": "VARCHAR(32)",
        "error_code": "VARCHAR(64)",
        "message": "VARCHAR(255)",
    },
}


def _apply_lightweight_migrations(engine: Engine) -> None:
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    with engine.begin() as connection:
        for table, columns in _LIGHTWEIGHT_MIGRATIONS.items():
            if table not in existing_tables:
                continue
            present = {c["name"] for c in inspector.get_columns(table)}
            for name, ddl in columns.items():
                if name not in present:
                    logger.info("Migrasi ringan: menambah kolom %s.%s", table, name)
                    connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


def init_db(engine: Engine | None = None) -> Engine:
    """Buat engine global (sekali) dan pastikan semua tabel tersedia."""
    global _engine, _SessionLocal
    if engine is None:
        if _engine is not None:
            return _engine
        settings = get_settings()
        settings.data_path.mkdir(parents=True, exist_ok=True)
        db_url = f"sqlite:///{settings.db_path.as_posix()}"
        engine = create_db_engine(db_url)
        _engine = engine
        _SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(engine)
    _apply_lightweight_migrations(engine)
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
