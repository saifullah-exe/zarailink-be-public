from uuid import uuid4

from sqlalchemy import make_url
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase
from app.core.config import get_settings

settings = get_settings()

# Supabase's session pooler (:5432) allows 15 clients in total and every serverless instance holds its own pool,
# so app traffic goes through the transaction pooler (:6543) instead (EMAXCONNSESSION on 2026-12-06).
# asyncpg must not reuse prepared statements there. Alembic keeps the session pooler (it reads the setting directly).
DB_URL = make_url(settings.database_url.replace(".pooler.supabase.com:5432/", ".pooler.supabase.com:6543/")
                  ).update_query_dict({"prepared_statement_cache_size": "0"})

engine = create_async_engine(
    DB_URL,
    pool_size=5,
    max_overflow=10,
    pool_pre_ping=True,
    echo=False,
    connect_args={"statement_cache_size": 0, "prepared_statement_name_func": lambda: f"__asyncpg_{uuid4()}__"},
)

AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    pass


async def get_db():
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
            from app.services import push_service  # local import: models import this module
            await push_service.flush(session)  # FCM only after the event committed; never raises
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
