from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import router
from app.database import Base, get_db
from app.models import Auction, Bid, Invitation, Organization, RFQ, User


@pytest.fixture
def api_setup():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    test_sessions = sessionmaker(bind=engine, expire_on_commit=False)

    def override_get_db():
        with test_sessions() as session:
            yield session

    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.dependency_overrides[get_db] = override_get_db

    with test_sessions() as db:
        buyer_company = Organization(name="API buyer", role="buyer")
        supplier_company = Organization(name="API supplier", role="supplier")
        db.add_all([buyer_company, supplier_company])
        db.flush()
        buyer = User(name="API Buyer", role="buyer", organization_id=buyer_company.id)
        supplier = User(
            name="API Supplier",
            role="supplier",
            organization_id=supplier_company.id,
        )
        db.add_all([buyer, supplier])
        db.commit()
        user_ids = (buyer.id, supplier.id, supplier_company.id)

    with TestClient(app) as client:
        yield client, test_sessions, user_ids

    engine.dispose()


def test_api_requires_a_demo_user(api_setup) -> None:
    client, _, _ = api_setup

    response = client.get("/api/auctions")

    assert response.status_code == 422


def test_api_rejects_invalid_quote_fields(api_setup) -> None:
    client, _, (_, supplier_id, _) = api_setup
    response = client.post(
        "/api/auctions/1/bids",
        headers={"X-User-Id": str(supplier_id)},
        json={
            "freight": -1,
            "origin": 0,
            "destination": 0,
            "transit_days": 1,
            "valid_until": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
        },
    )

    assert response.status_code == 422


def test_api_creates_rfq_and_keeps_bid_history_persisted(api_setup) -> None:
    client, test_sessions, (buyer_id, supplier_id, supplier_org_id) = api_setup
    now = datetime.now(timezone.utc)
    rfq_response = client.post(
        "/api/rfqs",
        headers={"X-User-Id": str(buyer_id)},
        json={
            "reference": "API-RFQ-001",
            "name": "API freight request",
            "service_date": (now + timedelta(days=7)).isoformat(),
            "starts_at": (now - timedelta(minutes=1)).isoformat(),
            "close_at": (now + timedelta(minutes=5)).isoformat(),
            "forced_close_at": (now + timedelta(minutes=10)).isoformat(),
            "currency": "USD",
            "trigger_window_minutes": 5,
            "extension_minutes": 2,
            "triggers": ["bid_received", "rank_change", "l1_change"],
            "supplier_organization_ids": [supplier_org_id],
        },
    )
    assert rfq_response.status_code == 200, rfq_response.text
    auction_id = rfq_response.json()["id"]

    with test_sessions() as db:
        auction = db.get(Auction, auction_id)
        assert auction is not None
        db.add(
            Bid(
                auction_id=auction_id,
                supplier_organization_id=supplier_org_id,
                sequence=1,
                freight=Decimal("100"),
                origin=Decimal("10"),
                destination=Decimal("5"),
                total=Decimal("115"),
                transit_days=3,
                valid_until=now + timedelta(days=30),
                submitted_at=now - timedelta(minutes=1),
            )
        )
        db.commit()

    bid_response = client.post(
        f"/api/auctions/{auction_id}/bids",
        headers={"X-User-Id": str(supplier_id)},
        json={
            "freight": 90,
            "origin": 10,
            "destination": 5,
            "transit_days": 2,
            "valid_until": (now + timedelta(days=30)).isoformat(),
        },
    )
    assert bid_response.status_code == 200, bid_response.text

    buyer_view = client.get(
        f"/api/auctions/{auction_id}",
        headers={"X-User-Id": str(buyer_id)},
    )
    supplier_view = client.get(
        f"/api/auctions/{auction_id}",
        headers={"X-User-Id": str(supplier_id)},
    )
    assert buyer_view.status_code == 200
    assert len(buyer_view.json()["bids"]) == 1
    assert buyer_view.json()["bids"][0]["sequence"] == 2
    assert buyer_view.json()["bids"][0]["rank"] == 1
    assert [item["sequence"] for item in buyer_view.json()["bid_history"]] == [2, 1]
    assert "rank" not in buyer_view.json()["bid_history"][1]
    assert [item["sequence"] for item in supplier_view.json()["bid_history"]] == [2, 1]
    assert supplier_view.json()["bids"][0]["is_mine"] is True
    assert supplier_view.json()["bids"][0]["supplier_name"] is None

    with test_sessions() as db:
        saved_bids = db.scalars(
            select(Bid).where(Bid.auction_id == auction_id).order_by(Bid.sequence)
        ).all()
        assert len(saved_bids) == 2
        assert [bid.sequence for bid in saved_bids] == [1, 2]


def test_api_rejects_close_order_validation(api_setup) -> None:
    client, _, (buyer_id, _, supplier_org_id) = api_setup
    now = datetime.now(timezone.utc)
    response = client.post(
        "/api/rfqs",
        headers={"X-User-Id": str(buyer_id)},
        json={
            "reference": "API-RFQ-BAD",
            "name": "Bad time order",
            "service_date": (now + timedelta(days=7)).isoformat(),
            "starts_at": (now + timedelta(minutes=10)).isoformat(),
            "close_at": (now + timedelta(minutes=5)).isoformat(),
            "forced_close_at": (now + timedelta(minutes=15)).isoformat(),
            "currency": "USD",
            "trigger_window_minutes": 5,
            "extension_minutes": 2,
            "triggers": ["bid_received"],
            "supplier_organization_ids": [supplier_org_id],
        },
    )

    assert response.status_code == 400
    assert "Start time must be before bid close" in response.json()["detail"]


def test_bid_endpoint_rejects_bids_after_forced_close(api_setup) -> None:
    client, test_sessions, (buyer_id, supplier_id, supplier_org_id) = api_setup
    now = datetime.now(timezone.utc)
    with test_sessions() as db:
        buyer = db.get(User, buyer_id)
        rfq = RFQ(
            buyer_organization_id=buyer.organization_id,
            reference="API-RFQ-CLOSED",
            name="Closed freight RFQ",
            service_date=now + timedelta(days=5),
            currency="USD",
        )
        auction = Auction(
            status="active",
            starts_at=now - timedelta(hours=1),
            initial_close_at=now - timedelta(minutes=2),
            close_at=now - timedelta(minutes=1),
            forced_close_at=now - timedelta(seconds=1),
            trigger_window_minutes=5,
            extension_minutes=2,
            triggers=["bid_received"],
            invitations=[Invitation(supplier_organization_id=supplier_org_id)],
        )
        rfq.auction = auction
        db.add(rfq)
        db.commit()
        auction_id = auction.id

    response = client.post(
        f"/api/auctions/{auction_id}/bids",
        headers={"X-User-Id": str(supplier_id)},
        json={
            "freight": 90,
            "origin": 0,
            "destination": 0,
            "transit_days": 2,
            "valid_until": (now + timedelta(days=5)).isoformat(),
        },
    )

    assert response.status_code == 400
    assert "Forced close time has passed" in response.json()["detail"]
    with test_sessions() as db:
        assert db.scalar(select(Bid).where(Bid.auction_id == auction_id)) is None
