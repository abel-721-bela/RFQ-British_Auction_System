from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select

from app.database import Base, SessionLocal, engine
from app.models import Auction, AuctionEvent, Bid, Invitation, Organization, RFQ, User


def seed() -> None:
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        if db.scalar(select(User.id).limit(1)) is not None:
            print("Demo data already exists.")
            return

        buyer_company = Organization(name="Northstar Logistics", role="buyer")
        supplier_one = Organization(name="BluePeak Freight", role="supplier")
        supplier_two = Organization(name="Harborline Transport", role="supplier")
        db.add_all([buyer_company, supplier_one, supplier_two])
        db.flush()

        buyer = User(name="Morgan Buyer", role="buyer", organization_id=buyer_company.id)
        user_one = User(name="Avery Supplier", role="supplier", organization_id=supplier_one.id)
        user_two = User(name="Riley Supplier", role="supplier", organization_id=supplier_two.id)
        db.add_all([buyer, user_one, user_two])
        db.flush()

        now = datetime.now(timezone.utc)
        rfq = RFQ(
            buyer_organization_id=buyer_company.id,
            reference="GC-DEMO-001",
            name="Delhi to Mumbai freight",
            service_date=now + timedelta(days=14),
            currency="USD",
        )
        auction = Auction(
            status="active",
            starts_at=now - timedelta(hours=1),
            initial_close_at=now + timedelta(minutes=20),
            close_at=now + timedelta(minutes=20),
            forced_close_at=now + timedelta(minutes=50),
            trigger_window_minutes=10,
            extension_minutes=5,
            triggers=["bid_received", "rank_change", "l1_change"],
            invitations=[
                Invitation(supplier_organization_id=supplier_one.id),
                Invitation(supplier_organization_id=supplier_two.id),
            ],
        )
        rfq.auction = auction
        db.add(rfq)
        db.flush()
        db.add_all(
            [
                Bid(
                    auction_id=auction.id,
                    supplier_organization_id=supplier_one.id,
                    sequence=1,
                    freight=Decimal("1850"),
                    origin=Decimal("150"),
                    destination=Decimal("100"),
                    total=Decimal("2100"),
                    transit_days=3,
                    valid_until=now + timedelta(days=30),
                    submitted_at=now - timedelta(minutes=30),
                ),
                Bid(
                    auction_id=auction.id,
                    supplier_organization_id=supplier_two.id,
                    sequence=1,
                    freight=Decimal("1950"),
                    origin=Decimal("100"),
                    destination=Decimal("100"),
                    total=Decimal("2150"),
                    transit_days=2,
                    valid_until=now + timedelta(days=30),
                    submitted_at=now - timedelta(minutes=25),
                ),
            ]
        )
        db.add(AuctionEvent(auction_id=auction.id, event_type="created", description="Demo auction created."))
        db.commit()
        print("Created demo users and one example auction.")


if __name__ == "__main__":
    seed()
