import os
import threading
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, delete, event, select, text
from sqlalchemy.orm import Session, joinedload, sessionmaker

from app.database import Base
from app.models import Auction, AuctionEvent, Bid, Invitation, Organization, RFQ, User
from app.schemas import BidCreate
from app.services import close_finished_auctions, submit_bid


postgres_url = os.getenv("POSTGRES_TEST_URL")
pytestmark = pytest.mark.skipif(
    not postgres_url,
    reason="Set POSTGRES_TEST_URL to run the PostgreSQL concurrency suite.",
)


@pytest.fixture
def postgres_db():
    marker = f"cc-{uuid4().hex[:12]}"
    company_names = [f"{marker}-buyer", f"{marker}-supplier-0", f"{marker}-supplier-1"]
    user_names = [
        f"{marker}-buyer-user",
        f"{marker}-supplier-user-0",
        f"{marker}-supplier-user-1",
    ]
    engine = create_engine(postgres_url, pool_pre_ping=True)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    Base.metadata.create_all(engine)

    try:
        with session_factory() as db:
            companies = [
                Organization(name=name, role="buyer" if index == 0 else "supplier")
                for index, name in enumerate(company_names)
            ]
            db.add_all(companies)
            db.flush()
            users = [
                User(name=user_names[0], role="buyer", organization_id=companies[0].id),
                User(name=user_names[1], role="supplier", organization_id=companies[1].id),
                User(name=user_names[2], role="supplier", organization_id=companies[2].id),
            ]
            db.add_all(users)
            db.commit()
            supplier_user_ids = [users[1].id, users[2].id]
            supplier_organization_ids = [companies[1].id, companies[2].id]

        yield (
            engine,
            session_factory,
            supplier_user_ids,
            supplier_organization_ids,
            marker,
        )
    finally:
        try:
            with session_factory() as cleanup_db:
                rfq_ids = cleanup_db.scalars(
                    select(RFQ.id).where(RFQ.reference.like(f"{marker}-%"))
                ).all()
                if rfq_ids:
                    auction_ids = cleanup_db.scalars(
                        select(Auction.id).where(Auction.rfq_id.in_(rfq_ids))
                    ).all()
                    if auction_ids:
                        cleanup_db.execute(
                            delete(AuctionEvent).where(AuctionEvent.auction_id.in_(auction_ids))
                        )
                        cleanup_db.execute(
                            delete(Bid).where(Bid.auction_id.in_(auction_ids))
                        )
                        cleanup_db.execute(
                            delete(Invitation).where(Invitation.auction_id.in_(auction_ids))
                        )
                        cleanup_db.execute(
                            delete(Auction).where(Auction.id.in_(auction_ids))
                        )
                    cleanup_db.execute(delete(RFQ).where(RFQ.id.in_(rfq_ids)))
                cleanup_db.execute(delete(User).where(User.name.in_(user_names)))
                cleanup_db.execute(
                    delete(Organization).where(Organization.name.in_(company_names))
                )
                cleanup_db.commit()
        finally:
            engine.dispose()


def make_auction(
    db: Session,
    supplier_users: list[User],
    marker: str,
    close_in_minutes: int = 30,
) -> Auction:
    now = datetime.now(timezone.utc)
    buyer = db.scalar(select(User).where(User.name == f"{marker}-buyer-user"))
    rfq = RFQ(
        buyer_organization_id=buyer.organization_id,
        reference=f"{marker}-{uuid4().hex}",
        name="PostgreSQL concurrency RFQ",
        service_date=now + timedelta(days=7),
        currency="USD",
    )
    auction = Auction(
        status="active",
        starts_at=now - timedelta(minutes=1),
        initial_close_at=now + timedelta(minutes=close_in_minutes),
        close_at=now + timedelta(minutes=close_in_minutes),
        forced_close_at=now + timedelta(minutes=close_in_minutes + 10),
        trigger_window_minutes=5,
        extension_minutes=2,
        triggers=["bid_received", "rank_change", "l1_change"],
        invitations=[
            Invitation(supplier_organization_id=supplier.organization_id)
            for supplier in supplier_users
        ],
    )
    rfq.auction = auction
    db.add(rfq)
    db.flush()
    db.commit()
    return auction


def create_test_auction(session_factory, supplier_user_ids, marker: str) -> int:
    with session_factory() as db:
        suppliers = db.scalars(
            select(User)
            .options(joinedload(User.organization))
            .where(User.id.in_(supplier_user_ids))
            .order_by(User.id)
        ).all()
        return make_auction(db, suppliers, marker).id


def load_supplier(db: Session, supplier_user_id: int) -> User:
    return db.scalar(
        select(User)
        .options(joinedload(User.organization))
        .where(User.id == supplier_user_id)
    )


def bid_payload(total: int, now: datetime) -> BidCreate:
    return BidCreate(
        freight=Decimal(total),
        origin=Decimal("0"),
        destination=Decimal("0"),
        transit_days=2,
        valid_until=now + timedelta(days=30),
    )


def test_postgres_simultaneous_supplier_bids(postgres_db):
    _, session_factory, supplier_ids, _, marker = postgres_db
    auction_id = create_test_auction(session_factory, supplier_ids, marker)
    now = datetime.now(timezone.utc)
    errors = []
    accepted = []
    barrier = threading.Barrier(3)

    def submit(supplier_id, total):
        try:
            with session_factory() as thread_db:
                supplier = load_supplier(thread_db, supplier_id)
                barrier.wait(timeout=10)
                bid = submit_bid(
                    thread_db,
                    supplier,
                    auction_id,
                    bid_payload(total, now),
                )
                accepted.append(bid.sequence)
        except Exception as error:
            errors.append(error)

    threads = [
        threading.Thread(target=submit, args=(supplier_ids[0], 90)),
        threading.Thread(target=submit, args=(supplier_ids[1], 85)),
    ]
    for thread in threads:
        thread.start()
    barrier.wait(timeout=10)
    for thread in threads:
        thread.join()

    assert all(not thread.is_alive() for thread in threads)
    assert not errors
    assert sorted(accepted) == [1, 1]
    with session_factory() as verify_db:
        bids = verify_db.scalars(
            select(Bid).where(Bid.auction_id == auction_id)
        ).all()
        assert len(bids) == 2


def test_postgres_concurrent_revisions(postgres_db):
    _, session_factory, supplier_ids, supplier_organization_ids, marker = postgres_db
    auction_id = create_test_auction(session_factory, supplier_ids, marker)
    now = datetime.now(timezone.utc)
    barrier = threading.Barrier(3)
    accepted = []
    rejected = []
    errors = []

    def revise(total):
        try:
            with session_factory() as thread_db:
                supplier = load_supplier(thread_db, supplier_ids[0])
                barrier.wait(timeout=10)
                bid = submit_bid(
                    thread_db,
                    supplier,
                    auction_id,
                    bid_payload(total, now),
                )
                accepted.append(bid.sequence)
        except HTTPException as error:
            rejected.append(error.status_code)
        except Exception as error:
            errors.append(error)

    threads = [
        threading.Thread(target=revise, args=(90,)),
        threading.Thread(target=revise, args=(80,)),
    ]
    for thread in threads:
        thread.start()
    barrier.wait(timeout=10)
    for thread in threads:
        thread.join()

    assert all(not thread.is_alive() for thread in threads)
    assert not errors
    assert all(status == 400 for status in rejected)
    with session_factory() as verify_db:
        bids = verify_db.scalars(
            select(Bid)
            .where(
                Bid.auction_id == auction_id,
                Bid.supplier_organization_id == supplier_organization_ids[0],
            )
            .order_by(Bid.sequence)
        ).all()
        expected_sequences = list(range(1, len(bids) + 1))
        assert len(bids) in {1, 2}
        assert [bid.sequence for bid in bids] == expected_sequences
        assert sorted(accepted) == expected_sequences


def test_postgres_bid_and_close_race(postgres_db):
    engine, session_factory, supplier_ids, _, marker = postgres_db
    auction_id = create_test_auction(session_factory, supplier_ids, marker)
    with session_factory() as db:
        auction = db.get(Auction, auction_id)
        auction.close_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        auction.forced_close_at = datetime.now(timezone.utc) - timedelta(seconds=2)
        db.commit()

    now = datetime.now(timezone.utc)
    closure_lock_held = threading.Event()
    release_closer = threading.Event()
    bid_lock_waiting = threading.Event()
    bidder_backend_pid = []
    outcomes = []
    errors = []

    def hold_close_lock(_conn, _cursor, statement, _parameters, _context, _executemany):
        if (
            threading.current_thread().name == "auction-closer"
            and "FOR UPDATE SKIP LOCKED" in statement.upper()
        ):
            closure_lock_held.set()
            if not release_closer.wait(timeout=15):
                errors.append(TimeoutError("Timed out waiting to release the closure lock."))

    def close():
        try:
            close_finished_auctions(
                session_factory=session_factory,
                auction_ids={auction_id},
            )
        except Exception as error:
            errors.append(error)

    def bid():
        try:
            with session_factory() as thread_db:
                supplier = load_supplier(thread_db, supplier_ids[0])
                bidder_backend_pid.append(
                    thread_db.scalar(text("SELECT pg_backend_pid()"))
                )
                try:
                    submit_bid(
                        thread_db,
                        supplier,
                        auction_id,
                        bid_payload(70, now),
                    )
                    outcomes.append("accepted")
                except HTTPException as error:
                    outcomes.append(("rejected", error.status_code))
        except Exception as error:
            errors.append(error)

    event.listen(engine, "after_cursor_execute", hold_close_lock)
    closer = threading.Thread(target=close, name="auction-closer")
    bidder = threading.Thread(target=bid, name="auction-bidder")
    waiting_for_lock = False
    try:
        closer.start()
        assert closure_lock_held.wait(timeout=10), "Closer did not acquire the auction row lock."
        bidder.start()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if bidder_backend_pid:
                with engine.connect() as monitor:
                    waiting_for_lock = monitor.scalar(
                        text(
                            """
                            SELECT EXISTS (
                                SELECT 1
                                FROM pg_stat_activity
                                WHERE pid = :pid
                                  AND wait_event_type = 'Lock'
                                  AND query ILIKE '%FOR UPDATE%'
                            )
                            """
                        ),
                        {"pid": bidder_backend_pid[0]},
                    )
                if waiting_for_lock:
                    bid_lock_waiting.set()
                    break
            time.sleep(0.025)
    finally:
        release_closer.set()
        if closer.ident is not None:
            closer.join()
        if bidder.ident is not None:
            bidder.join()
        event.remove(engine, "after_cursor_execute", hold_close_lock)

    assert not closer.is_alive()
    assert not bidder.is_alive()
    assert bid_lock_waiting.is_set(), "Bid did not wait for the closure transaction's row lock."
    assert not errors
    assert outcomes == [("rejected", 400)]

    with session_factory() as verify_db:
        auction = verify_db.get(Auction, auction_id)
        assert auction.status == "force_closed"
        assert verify_db.scalar(
            select(Bid.id).where(Bid.auction_id == auction_id)
        ) is None
        closure_events = verify_db.scalars(
            select(AuctionEvent).where(
                AuctionEvent.auction_id == auction_id,
                AuctionEvent.event_type == "closed",
            )
        ).all()
        assert len(closure_events) == 1
