from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.models import Auction, AuctionEvent, Bid, Invitation, Organization, RFQ, User
from app.schemas import BidCreate, RFQCreate
from app.services import create_rfq, get_latest_bids, get_ranks, readable_utc, submit_bid


router = APIRouter()


def current_user(
    x_user_id: int = Header(),
    db: Session = Depends(get_db),
) -> User:
    user = db.scalar(
        select(User).options(joinedload(User.organization)).where(User.id == x_user_id)
    )
    if user is None:
        raise HTTPException(status_code=401, detail="Select a valid demo user.")
    return user


def require_role(user: User, role: str) -> None:
    if user.role != role:
        raise HTTPException(status_code=403, detail=f"This action is for {role}s.")


def auction_for_user(db: Session, auction_id: int, user: User) -> Auction:
    auction = db.scalar(
        select(Auction)
        .options(
            joinedload(Auction.rfq),
            joinedload(Auction.invitations).joinedload(Invitation.supplier),
        )
        .where(Auction.id == auction_id)
    )
    if auction is None:
        raise HTTPException(status_code=404, detail="Auction not found.")
    if user.role == "buyer":
        if auction.rfq.buyer_organization_id != user.organization_id:
            raise HTTPException(status_code=404, detail="Auction not found.")
    elif not any(
        invitation.supplier_organization_id == user.organization_id
        for invitation in auction.invitations
    ):
        raise HTTPException(status_code=404, detail="Auction not found.")
    return auction


def auction_summary(db: Session, auction: Auction, user: User) -> dict:
    bids = get_latest_bids(db, auction.id)
    ranks = get_ranks(bids)
    lowest = min((bid.total for bid in bids), default=None)
    return {
        "id": auction.id,
        "rfq_id": auction.rfq.id,
        "reference": auction.rfq.reference,
        "name": auction.rfq.name,
        "service_date": auction.rfq.service_date,
        "currency": auction.rfq.currency,
        "status": auction.status,
        "starts_at": auction.starts_at,
        "close_at": auction.close_at,
        "forced_close_at": auction.forced_close_at,
        "trigger_window_minutes": auction.trigger_window_minutes,
        "extension_minutes": auction.extension_minutes,
        "triggers": auction.triggers,
        "bid_count": db.query(Bid).filter(Bid.auction_id == auction.id).count(),
        "supplier_count": len(auction.invitations),
        "lowest_bid": lowest if user.role == "buyer" else None,
        "my_rank": ranks.get(user.organization_id) if user.role == "supplier" else None,
    }


@router.get("/demo-users")
def demo_users(db: Session = Depends(get_db)) -> list[dict]:
    users = db.scalars(
        select(User).options(joinedload(User.organization)).order_by(User.id)
    ).all()
    return [
        {
            "id": user.id,
            "name": user.name,
            "role": user.role,
            "organization_id": user.organization_id,
            "organization_name": user.organization.name,
        }
        for user in users
    ]


@router.get("/suppliers")
def suppliers(
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> list[dict]:
    require_role(user, "buyer")
    companies = db.scalars(
        select(Organization).where(Organization.role == "supplier").order_by(Organization.name)
    ).all()
    return [{"id": company.id, "name": company.name} for company in companies]


@router.get("/auctions")
def list_auctions(
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> list[dict]:
    query = select(Auction).options(joinedload(Auction.rfq), joinedload(Auction.invitations))
    if user.role == "buyer":
        query = query.join(RFQ).where(RFQ.buyer_organization_id == user.organization_id)
    else:
        query = query.join(Invitation).where(
            Invitation.supplier_organization_id == user.organization_id
        )
    auctions = db.scalars(query.order_by(Auction.close_at)).unique().all()
    return [auction_summary(db, auction, user) for auction in auctions]


@router.get("/auctions/{auction_id}")
def auction_details(
    auction_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict:
    auction = auction_for_user(db, auction_id, user)
    data = auction_summary(db, auction, user)
    all_bids = db.scalars(
        select(Bid)
        .options(joinedload(Bid.supplier))
        .where(Bid.auction_id == auction.id)
        .order_by(Bid.submitted_at.desc(), Bid.id.desc())
    ).all()
    current_bids = get_latest_bids(db, auction.id)
    ranks = get_ranks(current_bids)
    current_bid_ids = {bid.id for bid in current_bids}
    data["bids"] = [
        {
            "id": bid.id,
            "sequence": bid.sequence,
            "supplier_name": bid.supplier.name if user.role == "buyer" else None,
            "supplier_organization_id": bid.supplier_organization_id if user.role == "buyer" else None,
            "total": bid.total,
            "freight": bid.freight,
            "origin": bid.origin,
            "destination": bid.destination,
            "transit_days": bid.transit_days,
            "valid_until": bid.valid_until,
            "submitted_at": bid.submitted_at,
            "rank": ranks[bid.supplier_organization_id],
            "is_mine": bid.supplier_organization_id == user.organization_id,
        }
        for bid in current_bids
    ]
    visible_history = (
        all_bids
        if user.role == "buyer"
        else [
            bid for bid in all_bids
            if bid.supplier_organization_id == user.organization_id
        ]
    )
    data["bid_history"] = [
        {
            "id": bid.id,
            "sequence": bid.sequence,
            "supplier_name": bid.supplier.name if user.role == "buyer" else None,
            "freight": bid.freight,
            "origin": bid.origin,
            "destination": bid.destination,
            "total": bid.total,
            "transit_days": bid.transit_days,
            "valid_until": bid.valid_until,
            "submitted_at": bid.submitted_at,
            "is_current": bid.id in current_bid_ids,
        }
        for bid in visible_history
    ]
    data["my_bids"] = [
        {
            "id": bid.id,
            "sequence": bid.sequence,
            "total": bid.total,
            "freight": bid.freight,
            "origin": bid.origin,
            "destination": bid.destination,
            "transit_days": bid.transit_days,
            "valid_until": bid.valid_until,
            "submitted_at": bid.submitted_at,
        }
        for bid in all_bids
        if bid.supplier_organization_id == user.organization_id
    ]
    events = db.scalars(
        select(AuctionEvent)
        .where(AuctionEvent.auction_id == auction.id)
        .order_by(AuctionEvent.created_at.desc())
    ).all()
    data["events"] = [
        {
            "type": event.event_type,
            "description": (
                "A supplier submitted a quote."
                if user.role == "supplier" and event.event_type == "bid"
                else event.description
            ),
            "created_at": event.created_at,
            "display_time": readable_utc(event.created_at),
        }
        for event in events
    ]
    return data


@router.post("/rfqs")
def create_rfq_endpoint(
    data: RFQCreate,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict:
    require_role(user, "buyer")
    auction = create_rfq(db, user, data)
    return auction_details(auction.id, db, user)


@router.post("/auctions/{auction_id}/bids")
def add_bid(
    auction_id: int,
    data: BidCreate,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict:
    require_role(user, "supplier")
    bid = submit_bid(db, user, auction_id, data)
    return {"id": bid.id, "total": bid.total, "sequence": bid.sequence}
