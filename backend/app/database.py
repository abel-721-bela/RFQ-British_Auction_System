from collections.abc import Generator
import logging

from sqlalchemy import create_engine
from sqlalchemy import text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import DATABASE_URL


class Base(DeclarativeBase):
    pass


engine = create_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

logger = logging.getLogger(__name__)


def ensure_bid_sequence_unique_index() -> None:
    """Install the bid-sequence uniqueness index without changing existing rows."""
    if engine.dialect.name != "postgresql":
        return

    with engine.begin() as connection:
        duplicate_count = connection.execute(
            text(
                """
                SELECT COUNT(*)
                FROM (
                    SELECT 1
                    FROM bids
                    GROUP BY auction_id, supplier_organization_id, sequence
                    HAVING COUNT(*) > 1
                ) duplicates
                """
            )
        ).scalar_one()
        if duplicate_count:
            logger.warning(
                "Did not create bid sequence uniqueness index: %d duplicate groups exist.",
                duplicate_count,
            )
            return
        connection.execute(
            text(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS uq_bids_auction_supplier_sequence
                ON bids (auction_id, supplier_organization_id, sequence)
                """
            )
        )


def get_db() -> Generator[Session, None, None]:
    with SessionLocal() as session:
        yield session
