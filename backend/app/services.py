from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.database import SessionLocal
from app.models import Auction, AuctionEvent, Bid, Invitation, Organization, RFQ, User
from app.schemas import BidCreate, RFQCreate


TRIGGERS = {"bid_received", "rank_change", "l1_change"}


def get_latest_bids(db: Session, auction_id: int) -> list[Bid]:
    bids = db.scalars(
        select(Bid)
        .options(joinedload(Bid.supplier))
        .where(Bid.auction_id == auction_id)
        .order_by(
            Bid.supplier_organization_id,
            Bid.sequence.desc(),
            Bid.submitted_at.desc(),
            Bid.id.desc(),
        )
    ).all()
    latest = {}
    for bid in bids:
        latest.setdefault(bid.supplier_organization_id, bid)
    return sorted(latest.values(), key=lambda bid: (bid.total, bid.submitted_at, bid.id))


def get_ranks(bids: list[Bid]) -> dict[int, int]:
    sorted_bids = sorted(bids, key=lambda bid: (bid.total, bid.submitted_at, bid.id))
    ranks = {}
    previous_total = None
    current_rank = 0
    for position, bid in enumerate(sorted_bids, start=1):
        if bid.total != previous_total:
            current_rank = position
            previous_total = bid.total
        ranks[bid.supplier_organization_id] = current_rank
    return ranks


def lowest_bidder_ids(bids: list[Bid]) -> set[int]:
    if not bids:
        return set()
    lowest_total = min(bid.total for bid in bids)
    return {
        bid.supplier_organization_id
        for bid in bids
        if bid.total == lowest_total
    }


def readable_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%d %b %Y, %H:%M UTC")


def create_rfq(db: Session, buyer: User, data: RFQCreate) -> Auction:
    if not data.starts_at < data.close_at < data.forced_close_at:
        raise HTTPException(
            status_code=400,
            detail="Start time must be before bid close, and forced close must be later than bid close.",
        )
    if set(data.triggers) - TRIGGERS:
        raise HTTPException(status_code=400, detail="Choose a valid auction extension trigger.")
    if len(set(data.supplier_organization_ids)) != len(data.supplier_organization_ids):
        raise HTTPException(status_code=400, detail="A supplier can only be invited once.")
    if db.scalar(select(RFQ.id).where(RFQ.reference == data.reference.strip())) is not None:
        raise HTTPException(status_code=400, detail="This RFQ reference is already in use.")

    suppliers = db.scalars(
        select(Organization).where(
            Organization.id.in_(data.supplier_organization_ids),
            Organization.role == "supplier",
        )
    ).all()
    if len(suppliers) != len(data.supplier_organization_ids):
        raise HTTPException(status_code=400, detail="Select valid supplier organizations.")

    rfq = RFQ(
        buyer_organization_id=buyer.organization_id,
        reference=data.reference.strip(),
        name=data.name.strip(),
        service_date=data.service_date,
        currency=data.currency.upper(),
    )
    auction = Auction(
        status="active" if data.starts_at <= datetime.now(timezone.utc) else "scheduled",
        starts_at=data.starts_at,
        initial_close_at=data.close_at,
        close_at=data.close_at,
        forced_close_at=data.forced_close_at,
        trigger_window_minutes=data.trigger_window_minutes,
        extension_minutes=data.extension_minutes,
        triggers=list(dict.fromkeys(data.triggers)),
        invitations=[
            Invitation(supplier_organization_id=supplier.id) for supplier in suppliers
        ],
    )
    rfq.auction = auction
    db.add(rfq)
    db.flush()
    db.add(AuctionEvent(auction_id=auction.id, event_type="created", description="Auction created."))
    db.commit()
    db.refresh(auction)
    return auction


def submit_bid(db: Session, supplier: User, auction_id: int, data: BidCreate) -> Bid:
    try:
        return _submit_bid(db, supplier, auction_id, data)
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="A quote revision conflict occurred; please refresh and submit again.",
        ) from error


def _submit_bid(db: Session, supplier: User, auction_id: int, data: BidCreate) -> Bid:
    auction = db.scalar(
        select(Auction).where(Auction.id == auction_id).with_for_update()
    )
    if auction is None:
        raise HTTPException(status_code=404, detail="Auction not found.")

    now = datetime.now(timezone.utc)
    if auction.status == "scheduled" and now >= auction.starts_at:
        auction.status = "active"
    if auction.status == "force_closed":
        raise HTTPException(status_code=400, detail="Forced close time has passed.")
    if auction.status == "closed":
        raise HTTPException(status_code=400, detail="Bidding is closed.")
    if auction.status != "active" or now < auction.starts_at:
        raise HTTPException(status_code=400, detail="Auction is not open for bidding.")
    if now >= auction.forced_close_at:
        auction.status = "force_closed"
        db.add(
            AuctionEvent(
                auction_id=auction.id,
                event_type="closed",
                description=(
                    "Auction force-closed at its hard deadline "
                    f"({readable_utc(auction.forced_close_at)}). No further bids are accepted."
                ),
            )
        )
        db.commit()
        raise HTTPException(status_code=400, detail="Forced close time has passed.")
    if now >= auction.close_at:
        auction.status = "closed"
        db.add(
            AuctionEvent(
                auction_id=auction.id,
                event_type="closed",
                description=f"Auction closed for bidding at {readable_utc(auction.close_at)}.",
            )
        )
        db.commit()
        raise HTTPException(status_code=400, detail="Bidding is closed.")

    invited = db.scalar(
        select(Invitation).where(
            Invitation.auction_id == auction.id,
            Invitation.supplier_organization_id == supplier.organization_id,
        )
    )
    if invited is None:
        raise HTTPException(status_code=403, detail="Your organization was not invited.")
    if data.valid_until <= now:
        raise HTTPException(status_code=400, detail="Quote validity must be in the future.")

    old_bids = get_latest_bids(db, auction.id)
    old_ranks = get_ranks(old_bids)
    old_l1 = lowest_bidder_ids(old_bids)
    own_bids = [bid for bid in old_bids if bid.supplier_organization_id == supplier.organization_id]
    total = data.freight + data.origin + data.destination
    if total <= 0:
        raise HTTPException(status_code=400, detail="Quote total must be greater than zero.")
    if own_bids and total >= own_bids[0].total:
        raise HTTPException(status_code=400, detail="Your new quote must be lower than your previous quote.")

    bid = Bid(
        auction_id=auction.id,
        supplier_organization_id=supplier.organization_id,
        sequence=(own_bids[0].sequence + 1) if own_bids else 1,
        freight=data.freight,
        origin=data.origin,
        destination=data.destination,
        total=total,
        transit_days=data.transit_days,
        valid_until=data.valid_until,
        submitted_at=now,
    )
    db.add(bid)
    db.flush()
    db.add(
        AuctionEvent(
            auction_id=auction.id,
            event_type="bid",
            description=(
                f"{supplier.organization.name} submitted Quote #{bid.sequence}. "
                f"Total: {auction.rfq.currency} {total:,.2f}."
            ),
        )
    )

    new_bids = [item for item in old_bids if item.supplier_organization_id != supplier.organization_id]
    new_bids.append(bid)
    new_ranks = get_ranks(new_bids)
    new_l1 = lowest_bidder_ids(new_bids)
    changed = any(old_ranks.get(org_id) != new_ranks.get(org_id) for org_id in new_ranks)
    in_window = auction.close_at - timedelta(minutes=auction.trigger_window_minutes) <= now < auction.close_at

    reasons = []
    if in_window and "bid_received" in auction.triggers:
        reasons.append("A bid was received in the trigger window.")
    if in_window and changed and "rank_change" in auction.triggers:
        reasons.append("Supplier ranking changed in the trigger window.")
    if in_window and old_l1 != new_l1 and "l1_change" in auction.triggers:
        reasons.append("The lowest-priced supplier changed in the trigger window.")
    if reasons:
        old_close = auction.close_at
        new_close = min(
            old_close + timedelta(minutes=auction.extension_minutes),
            auction.forced_close_at,
        )
        matched_reasons = " ".join(reasons)
        if new_close == old_close:
            db.add(
                AuctionEvent(
                    auction_id=auction.id,
                    event_type="extension_blocked",
                    description=(
                        f"{matched_reasons} No extension was possible because the forced-close "
                        f"limit is {readable_utc(auction.forced_close_at)}."
                    ),
                )
            )
        else:
            auction.close_at = new_close
            db.add(
                AuctionEvent(
                    auction_id=auction.id,
                    event_type="extended",
                    description=(
                        f"{matched_reasons} Bid close moved from "
                        f"{readable_utc(old_close)} to {readable_utc(auction.close_at)}. "
                        f"Forced close: {readable_utc(auction.forced_close_at)}."
                    ),
                )
            )
    db.commit()
    db.refresh(bid)
    return bid


def close_finished_auctions(
    session_factory: Callable[[], Session] | None = None,
    auction_ids: set[int] | None = None,
) -> None:
    import logging

    logger = logging.getLogger(__name__)

    now = datetime.now(timezone.utc)
    factory = session_factory if session_factory is not None else SessionLocal
    with factory() as db:
        try:
            query = select(Auction).where(Auction.status.in_(["active", "scheduled"]))
            if auction_ids is not None:
                query = query.where(Auction.id.in_(auction_ids))
            auctions = db.scalars(query.with_for_update(skip_locked=True)).all()
            for auction in auctions:
                if auction.status == "scheduled" and now >= auction.starts_at:
                    auction.status = "active"
                    db.add(
                        AuctionEvent(
                            auction_id=auction.id,
                            event_type="started",
                            description=f"Auction started at {readable_utc(auction.starts_at)}.",
                        )
                    )
                if now >= auction.forced_close_at:
                    auction.status = "force_closed"
                    db.add(
                        AuctionEvent(
                            auction_id=auction.id,
                            event_type="closed",
                            description=(
                                "Auction force-closed at its hard deadline "
                                f"({readable_utc(auction.forced_close_at)}). "
                                "No further bids are accepted."
                            ),
                        )
                    )
                elif now >= auction.close_at:
                    auction.status = "closed"
                    db.add(
                        AuctionEvent(
                            auction_id=auction.id,
                            event_type="closed",
                            description=f"Auction closed for bidding at {readable_utc(auction.close_at)}.",
                        )
                    )
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("Failed to close expired auctions; the transaction was rolled back.")
            raise
