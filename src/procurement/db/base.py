"""Declarative base and async engine factory with per-role DSN selection."""

from sqlalchemy import MetaData
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from procurement.config import DsnRole, Settings, get_settings

APP_SCHEMA = "app"


class Base(DeclarativeBase):
    metadata = MetaData(
        schema=APP_SCHEMA,
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        },
    )


def asyncpg_url(dsn: str) -> str:
    return dsn.replace("postgresql://", "postgresql+asyncpg://", 1)


def create_engine(
    role: DsnRole,
    settings: Settings | None = None,
    *,
    pool_size: int = 5,
    max_overflow: int = 10,
) -> AsyncEngine:
    """Create an engine connected as one database role."""
    return create_async_engine(
        asyncpg_url((settings or get_settings()).dsn(role)),
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_pre_ping=True,
    )
