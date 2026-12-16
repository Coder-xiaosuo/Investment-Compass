"""One connection pool per Python process, one session per unit of work."""
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from shared.config import settings


engine = create_engine(
    settings.DATABASE_URL,
    pool_pre_ping=True,
    pool_size=settings.DATABASE_POOL_SIZE,
    max_overflow=settings.DATABASE_MAX_OVERFLOW,
    pool_recycle=settings.DATABASE_POOL_RECYCLE,
    pool_timeout=30,
)


def new_session() -> Session:
    return Session(engine)
