"""SQLAlchemy 2.x engine and session factory for MySQL 8.4 (and test SQLite)."""

from __future__ import annotations

from collections.abc import Generator
from typing import Any

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session as SASession
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from smartbar.models import Base


class DatabaseManager:
    """Manages SQLAlchemy engine, session factory, and health checks."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        kwargs: dict[str, Any] = {"pool_pre_ping": True}
        if database_url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False}
            if ":memory:" in database_url:
                kwargs["poolclass"] = StaticPool
        self.engine: Engine = create_engine(database_url, **kwargs)
        self.session_factory: sessionmaker[SASession] = sessionmaker(
            bind=self.engine,
            autoflush=False,
            expire_on_commit=False,
        )

    def create_schema(self) -> None:
        """Create tables directly from SQLAlchemy metadata (dev/test convenience)."""
        Base.metadata.create_all(bind=self.engine)

    def session(self) -> Generator[SASession]:
        """Yield a request-scoped unit-of-work SQLAlchemy session."""
        db = self.session_factory()
        try:
            yield db
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def ping(self) -> bool:
        """Return True when the relational database responds to SELECT 1."""
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except SQLAlchemyError, OSError:
            return False

    def dispose(self) -> None:
        """Close pooled connections during graceful shutdown."""
        self.engine.dispose()
