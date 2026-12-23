from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.database import Base
from app.models import Auction, AuctionEvent, Bid, Invitation, Organization, RFQ, User
from app.schemas import BidCreate
from app.services import get_latest_bids, get_ranks, submit_bid


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        yield session
    engine.dispose()


def create_auction(
    db: Session,
    now: datetime,
    totals: list[int],
    triggers: list[str],
    close_in_minutes: int = 2,
    forced_in_minutes: int = 4,
):
    buyer_company = Organization(name="Test buyer", role="buyer")
    companies = [
        Organization(name=f"Supplier {index}", role="supplier")
        for index in range(len(totals))
    ]
    db.add_all([buyer_company, *companies])
    db.flush()
    buyer = User(name="Buyer", role="buyer", organization_id=buyer_company.id)
    suppliers = [
        User(name=f"User {index}", role="supplier", organization_id=company.id)
        for index, company in enumerate(companies)
    ]
    db.add_all([buyer, *suppliers])
    db.flush()
    rfq = RFQ(
        buyer_organization_id=buyer_company.id,
        reference=f"TEST-{buyer_company.id}",
        name="Test freight",
        service_date=now + timedelta(days=3),
        currency="USD",
    )
    auction = Auction(
        status="active",
        starts_at=now - timedelta(hours=1),
        initial_close_at=now + timedelta(minutes=close_in_minutes),
        close_at=now + timedelta(minutes=close_in_minutes),
        forced_close_at=now + timedelta(minutes=forced_in_minutes),
        trigger_window_minutes=10,
        extension_minutes=5,
        triggers=triggers,
        invitations=[
            Invitation(supplier_organization_id=company.id) for company in companies
        ],
    )
    rfq.auction = auction
    db.add(rfq)
    db.flush()
    for index, total in enumerate(totals):
        db.add(
            Bid(
                auction_id=auction.id,
                supplier_organization_id=companies[index].id,
                sequence=1,
                freight=Decimal(total),
                origin=Decimal("0"),
                destination=Decimal("0"),
                total=Decimal(total),
                transit_days=2,
                valid_until=now + timedelta(days=5),
                submitted_at=now - timedelta(minutes=1, seconds=index),
            )
        )
    db.commit()
    return auction, suppliers


class FrozenDateTime:
    value = datetime.now(timezone.utc)

    @classmethod
    def now(cls, tz=None):
        return cls.value.astimezone(tz) if tz else cls.value


def freeze_time(monkeypatch, now: datetime) -> None:
    FrozenDateTime.value = now
    monkeypatch.setattr("app.services.datetime", FrozenDateTime)


def bid_data(total: int, now: datetime) -> BidCreate:
    return BidCreate(
        freight=Decimal(total),
        origin=Decimal("0"),
        destination=Decimal("0"),
        transit_days=3,
        valid_until=now + timedelta(days=5),
    )


def test_latest_quote_only_is_used_for_current_ranking(db: Session) -> None:
    now = datetime.now(timezone.utc)
    auction, suppliers = create_auction(db, now, [100, 120], [], close_in_minutes=20, forced_in_minutes=30)
    old_quote = db.scalar(
        select(Bid).where(Bid.auction_id == auction.id, Bid.supplier_organization_id == suppliers[0].organization_id)
    )
    db.add(
        Bid(
            auction_id=auction.id,
            supplier_organization_id=suppliers[0].organization_id,
            sequence=2,
            freight=Decimal("90"),
            origin=Decimal("0"),
            destination=Decimal("0"),
            total=Decimal("90"),
            transit_days=3,
            valid_until=now + timedelta(days=5),
            submitted_at=now,
        )
    )
    db.commit()

    latest = get_latest_bids(db, auction.id)
    ranks = get_ranks(latest)
    history = db.scalars(
        select(Bid)
        .where(Bid.auction_id == auction.id)
        .order_by(Bid.sequence)
    ).all()

    assert len(latest) == 2
    assert len(history) == 3
    assert old_quote is not None
    assert old_quote in history
    assert next(bid for bid in latest if bid.supplier_organization_id == suppliers[0].organization_id).total == Decimal("90")
    assert ranks[suppliers[0].organization_id] == 1


def test_equal_latest_quotes_share_l1(db: Session) -> None:
    now = datetime.now(timezone.utc)
    auction, _ = create_auction(db, now, [100, 100, 125], [])

    ranks = get_ranks(get_latest_bids(db, auction.id))

    assert sorted(ranks.values()) == [1, 1, 3]


@pytest.mark.parametrize(
    ("trigger", "totals", "supplier_index", "new_total"),
    [
        ("bid_received", [80, 100, 120], 1, 95),
        ("rank_change", [80, 100, 120], 2, 90),
        ("l1_change", [80, 100, 120], 1, 70),
    ],
)
def test_each_extension_trigger(
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    trigger: str,
    totals: list[int],
    supplier_index: int,
    new_total: int,
) -> None:
    now = datetime.now(timezone.utc)
    auction, suppliers = create_auction(
        db, now, totals, [trigger], close_in_minutes=2, forced_in_minutes=20
    )
    freeze_time(monkeypatch, now)

    submit_bid(db, suppliers[supplier_index], auction.id, bid_data(new_total, now))
    db.refresh(auction)

    assert auction.close_at == auction.initial_close_at + timedelta(minutes=5)
    assert db.scalar(select(AuctionEvent).where(AuctionEvent.event_type == "extended")) is not None


def test_simultaneous_triggers_extend_only_once(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime.now(timezone.utc)
    auction, suppliers = create_auction(
        db,
        now,
        [80, 100, 120],
        ["bid_received", "rank_change", "l1_change"],
        close_in_minutes=2,
        forced_in_minutes=20,
    )
    freeze_time(monkeypatch, now)

    submit_bid(db, suppliers[1], auction.id, bid_data(70, now))
    db.refresh(auction)
    extensions = db.scalars(
        select(AuctionEvent).where(AuctionEvent.event_type == "extended")
    ).all()

    assert auction.close_at == auction.initial_close_at + timedelta(minutes=5)
    assert len(extensions) == 1
    assert "bid was received" in extensions[0].description.lower()
    assert "ranking changed" in extensions[0].description.lower()
    assert "lowest-priced supplier changed" in extensions[0].description.lower()
    assert "UTC" in extensions[0].description


def test_repeated_extensions_stop_at_forced_close(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime.now(timezone.utc)
    auction, suppliers = create_auction(
        db,
        now,
        [100, 120],
        ["bid_received"],
        close_in_minutes=2,
        forced_in_minutes=4,
    )
    freeze_time(monkeypatch, now)

    submit_bid(db, suppliers[0], auction.id, bid_data(90, now))
    db.refresh(auction)
    assert auction.close_at == auction.forced_close_at

    submit_bid(db, suppliers[0], auction.id, bid_data(80, now))
    db.refresh(auction)
    events = db.scalars(select(AuctionEvent).where(AuctionEvent.auction_id == auction.id)).all()

    assert auction.close_at == auction.forced_close_at
    assert sum(event.event_type == "extended" for event in events) == 1
    assert sum(event.event_type == "extension_blocked" for event in events) == 1


@pytest.mark.parametrize(
    ("close_in", "forced_in", "expected_status", "message"),
    [
        (0, 5, "closed", "Bidding is closed"),
        (-5, 0, "force_closed", "Forced close time has passed"),
    ],
)
def test_bids_are_rejected_after_close_deadlines(
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    close_in: int,
    forced_in: int,
    expected_status: str,
    message: str,
) -> None:
    now = datetime.now(timezone.utc)
    auction, suppliers = create_auction(
        db,
        now,
        [100, 120],
        ["bid_received"],
        close_in_minutes=5,
        forced_in_minutes=10,
    )
    auction.close_at = now + timedelta(minutes=close_in)
    auction.forced_close_at = now + timedelta(minutes=forced_in)
    db.commit()
    existing_bid_count = len(
        db.scalars(select(Bid).where(Bid.auction_id == auction.id)).all()
    )
    freeze_time(monkeypatch, now)

    with pytest.raises(HTTPException, match=message):
        submit_bid(db, suppliers[0], auction.id, bid_data(90, now))

    db.refresh(auction)
    assert auction.status == expected_status
    assert len(db.scalars(select(Bid).where(Bid.auction_id == auction.id)).all()) == existing_bid_count
    closure = db.scalar(
        select(AuctionEvent).where(
            AuctionEvent.auction_id == auction.id,
            AuctionEvent.event_type == "closed",
        )
    )
    assert closure is not None
    assert "closed" in closure.description.lower()
    assert "utc" in closure.description.lower()


def test_bid_event_has_readable_quote_details(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime.now(timezone.utc)
    auction, suppliers = create_auction(db, now, [100, 120], ["bid_received"])
    freeze_time(monkeypatch, now)

    submit_bid(db, suppliers[0], auction.id, bid_data(90, now))
    event = db.scalar(
        select(AuctionEvent).where(
            AuctionEvent.auction_id == auction.id,
            AuctionEvent.event_type == "bid",
        )
    )

    assert event is not None
    assert "submitted Quote #2" in event.description
    assert "USD 90.00" in event.description


def test_already_closed_auction_does_not_create_duplicate_closure_event(
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(timezone.utc)
    auction, suppliers = create_auction(
        db,
        now,
        [100, 120],
        ["bid_received"],
        close_in_minutes=5,
        forced_in_minutes=10,
    )
    auction.status = "closed"
    db.add(
        AuctionEvent(
            auction_id=auction.id,
            event_type="closed",
            description="Auction closed for bidding.",
        )
    )
    db.commit()
    freeze_time(monkeypatch, now)
    existing_count = len(
        db.scalars(
            select(AuctionEvent).where(
                AuctionEvent.auction_id == auction.id,
                AuctionEvent.event_type == "closed",
            )
        ).all()
    )

    with pytest.raises(HTTPException, match="Bidding is closed"):
        submit_bid(db, suppliers[0], auction.id, bid_data(90, now))

    closure_count = len(
        db.scalars(
            select(AuctionEvent).where(
                AuctionEvent.auction_id == auction.id,
                AuctionEvent.event_type == "closed",
            )
        ).all()
    )
    assert closure_count == existing_count
