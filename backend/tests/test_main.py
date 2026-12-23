import threading
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Auction, AuctionEvent, Organization, RFQ
from app.services import close_finished_auctions


def test_app_lifespan_activates_scheduled_auction(monkeypatch) -> None:
    from app import main

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    Base.metadata.create_all(engine)
    now = datetime.now(timezone.utc)

    with session_factory() as db:
        buyer = Organization(name="Lifespan test buyer", role="buyer")
        db.add(buyer)
        db.flush()
        rfq = RFQ(
            buyer_organization_id=buyer.id,
            reference="LIFESPAN-START-001",
            name="Scheduled auction start test",
            service_date=now + timedelta(days=1),
            currency="USD",
        )
        auction = Auction(
            status="scheduled",
            starts_at=now - timedelta(minutes=7),
            initial_close_at=now + timedelta(minutes=5),
            close_at=now + timedelta(minutes=5),
            forced_close_at=now + timedelta(minutes=10),
            trigger_window_minutes=2,
            extension_minutes=1,
            triggers=["bid_received"],
        )
        rfq.auction = auction
        db.add(rfq)
        db.commit()
        auction_id = auction.id

    checker_called = threading.Event()

    def run_checker() -> None:
        try:
            close_finished_auctions(
                session_factory=session_factory,
                auction_ids={auction_id},
            )
        finally:
            checker_called.set()

    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(main, "ensure_bid_sequence_unique_index", lambda: None)
    monkeypatch.setattr(main, "close_finished_auctions", run_checker)

    try:
        with TestClient(main.app) as client:
            assert client.get("/health").json() == {"status": "ok"}
            assert checker_called.wait(timeout=3), "Lifespan did not start the auction checker."

        with session_factory() as db:
            auction = db.get(Auction, auction_id)
            started_event = db.scalar(
                select(AuctionEvent).where(
                    AuctionEvent.auction_id == auction_id,
                    AuctionEvent.event_type == "started",
                )
            )
            assert auction.status == "active"
            assert started_event is not None
    finally:
        engine.dispose()
