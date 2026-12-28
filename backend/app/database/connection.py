import logging

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    create_async_engine,
    async_sessionmaker,
    AsyncSession
)
from app.config.settings import settings
from app.database.base import Base

logger = logging.getLogger(__name__)

DATABASE_URL = settings.DATABASE_URL


def build_engine(url: str):
    """Create the async engine, applying SQLite reliability settings."""
    is_sqlite = url.startswith("sqlite")

    new_engine = create_async_engine(
        url,
        echo=settings.DATABASE_ECHO,
        # sqlite3 "timeout": how long to wait on a lock before raising
        # "database is locked".
        connect_args=(
            {"timeout": settings.SQLITE_BUSY_TIMEOUT_SECONDS} if is_sqlite else {}
        ),
    )

    if is_sqlite and settings.SQLITE_JOURNAL_MODE:
        journal_mode = settings.SQLITE_JOURNAL_MODE.upper()

        @event.listens_for(new_engine.sync_engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection, connection_record):
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute(f"PRAGMA journal_mode={journal_mode}")
            finally:
                cursor.close()

    return new_engine


engine = build_engine(DATABASE_URL)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False
)

async def get_db():
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            # Never leave a partially applied transaction behind.
            await session.rollback()
            raise


# Indexes added after the tables were first created. create_all() does not
# add indexes to tables that already exist, so they are created here with
# IF NOT EXISTS. Names match SQLAlchemy's ix_<table>_<column> convention used
# by index=True in the models, so fresh and existing databases converge.
_ADDITIONAL_INDEXES = (
    "CREATE INDEX IF NOT EXISTS ix_trials_status ON trials (status)",
    "CREATE INDEX IF NOT EXISTS ix_trials_created_at ON trials (created_at)",
)


async def create_tables():
    import app.models
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        for statement in _ADDITIONAL_INDEXES:
            await connection.execute(text(statement))
