# GoComet RFQ British Auction

## High-level design

![High-level design](HLD.png)

```mermaid
flowchart LR
  Buyer[Buyer React view] --> API[FastAPI endpoints]
  Supplier[Supplier React view] --> API
  API --> Rules[Quote and auction rules]
  Rules --> DB[(PostgreSQL)]
  Timer[5-second close checker] --> DB
  API --> Buyer
  API --> Supplier
```

The React app requests auction data from FastAPI. The API validates RFQ and quote input, calculates quote totals and ranks, checks extension and close rules, and saves updates with SQLAlchemy. PostgreSQL is the source of truth. A small background task closes auctions that have reached their current close time. The frontend refreshes visible auction data every five seconds.

The close checker runs inside the FastAPI application lifespan and attempts a database check every five seconds. It logs database and unexpected worker failures and continues retrying. PostgreSQL auction rows are locked during closure and bid submission.

## Database schema

![ER diagram](ER_diagram.png)

| Table | Important fields | Purpose |
|---|---|---|
| `organizations` | `id`, `name`, `role` | Buyer and supplier companies. |
| `users` | `id`, `organization_id`, `name`, `role` | Demo users to switch between buyer and supplier views. |
| `rfqs` | `id`, `buyer_organization_id`, `reference`, `name`, `service_date`, `currency` | RFQ details. |
| `auctions` | `id`, `rfq_id`, `status`, `starts_at`, `initial_close_at`, `close_at`, `forced_close_at`, `trigger_window_minutes`, `extension_minutes`, `triggers` | Schedule and British auction configuration. |
| `invitations` | `id`, `auction_id`, `supplier_organization_id` | Supplier organizations allowed to bid. |
| `bids` | `id`, `auction_id`, `supplier_organization_id`, `sequence`, charge amounts, `total`, `transit_days`, `valid_until`, `submitted_at` | Immutable quote versions; later quotes do not overwrite earlier ones. The supplier organization name is the Carrier Name for supplier submissions. |
| `auction_events` | `id`, `auction_id`, `event_type`, `description`, `created_at` | Human-readable history of bids, extensions, starts and closures. |

```mermaid
erDiagram
  organizations {
    INTEGER id PK
    VARCHAR name UK "VARCHAR(120), NOT NULL"
    VARCHAR role "VARCHAR(20), NOT NULL"
  }

  users {
    INTEGER id PK
    INTEGER organization_id FK "NOT NULL"
    VARCHAR name "VARCHAR(100), NOT NULL"
    VARCHAR role "VARCHAR(20), NOT NULL"
  }

  rfqs {
    INTEGER id PK
    INTEGER buyer_organization_id FK "NOT NULL"
    VARCHAR reference UK "VARCHAR(50), NOT NULL"
    VARCHAR name "VARCHAR(160), NOT NULL"
    TIMESTAMPTZ service_date "TIMESTAMP WITH TIME ZONE, NOT NULL, UTC"
    VARCHAR currency "VARCHAR(3), NOT NULL"
    TIMESTAMPTZ created_at "TIMESTAMP WITH TIME ZONE, NOT NULL, UTC"
  }

  auctions {
    INTEGER id PK
    INTEGER rfq_id FK "UNIQUE, NOT NULL"
    VARCHAR status "VARCHAR(20), NOT NULL"
    TIMESTAMPTZ starts_at "TIMESTAMP WITH TIME ZONE, NOT NULL, UTC"
    TIMESTAMPTZ initial_close_at "TIMESTAMP WITH TIME ZONE, NOT NULL, UTC"
    TIMESTAMPTZ close_at "TIMESTAMP WITH TIME ZONE, NOT NULL, UTC"
    TIMESTAMPTZ forced_close_at "TIMESTAMP WITH TIME ZONE, NOT NULL, UTC"
    INTEGER trigger_window_minutes "NOT NULL"
    INTEGER extension_minutes "NOT NULL"
    JSON triggers "NOT NULL"
  }

  invitations {
    INTEGER id PK
    INTEGER auction_id FK "NOT NULL"
    INTEGER supplier_organization_id FK "NOT NULL"
  }

  bids {
    INTEGER id PK
    INTEGER auction_id FK "NOT NULL"
    INTEGER supplier_organization_id FK "NOT NULL"
    INTEGER sequence "NOT NULL, unique with auction_id and supplier_organization_id"
    NUMERIC freight "NUMERIC(12, 2), NOT NULL"
    NUMERIC origin "NUMERIC(12, 2), NOT NULL"
    NUMERIC destination "NUMERIC(12, 2), NOT NULL"
    NUMERIC total "NUMERIC(12, 2), NOT NULL"
    INTEGER transit_days "NOT NULL"
    TIMESTAMPTZ valid_until "TIMESTAMP WITH TIME ZONE, NOT NULL, UTC"
    TIMESTAMPTZ submitted_at "TIMESTAMP WITH TIME ZONE, NOT NULL, UTC"
  }

  auction_events {
    INTEGER id PK
    INTEGER auction_id FK "NOT NULL"
    VARCHAR event_type "VARCHAR(30), NOT NULL"
    VARCHAR description "VARCHAR(255), NOT NULL"
    TIMESTAMPTZ created_at "TIMESTAMP WITH TIME ZONE, NOT NULL, UTC"
  }

  organizations ||--o{ users : "organization_id"
  organizations ||--o{ rfqs : "buyer_organization_id"
  rfqs ||--|| auctions : "rfq_id"
  auctions ||--o{ invitations : "auction_id"
  organizations ||--o{ invitations : "supplier_organization_id"
  auctions ||--o{ bids : "auction_id"
  organizations ||--o{ bids : "supplier_organization_id"
  auctions ||--o{ auction_events : "auction_id"
```

The unique constraints are `organizations.name`, `rfqs.reference`, `auctions.rfq_id`, and the composite `(auction_id, supplier_organization_id, sequence)` on `bids`. All model columns are non-nullable.

No schema migration or database reset is part of these fixes. Existing records remain in place. The API reads all saved bids as quote history and derives each supplier’s current quote at request time.

Bid revisions also use a database uniqueness constraint for `(auction_id, supplier_organization_id, sequence)`. Fresh databases receive this constraint through SQLAlchemy metadata. The application startup creates the equivalent unique PostgreSQL index only when existing rows contain no duplicate sequences, preserving existing data.

## Quote and ranking rules

1. A quote total is `freight + origin + destination`.
2. The assignment's Carrier Name is represented by the supplier organization's name. Each accepted quote revision keeps that supplier identity through `supplier_organization_id`; no separate bid-level carrier field is needed.
3. The database keeps every accepted quote revision as a separate `bids` row with an increasing supplier sequence.
4. Only the supplier’s latest accepted quote is used in the current ranking. Latest is selected by quote sequence, then submission time and bid ID for stable ordering.
5. Earlier quotes remain available in `bid_history`. They do not receive a current rank.
6. Current ranks use competition ranking: equal totals share a rank (`L1`, `L1`, `L3`). A new quote must be lower than that supplier’s previous total.
7. The buyer sees supplier names and complete quote details. Supplier view shows current ranks and quote totals without competitor names and highlights that supplier’s own row. Suppliers can see only their own quote history.

## Extension and forced-close rules

1. The buyer configures trigger window X, extension duration Y, and one or more triggers: bid received, rank changed, or lowest-priced supplier changed.
2. A trigger is checked when a valid bid arrives during the X minutes before the auction’s **current** close time.
3. “Lowest bidder changed” compares the set of suppliers at the lowest total. Equal L1 bids are treated as joint lowest bidders; no supplier wins an arbitrary tie based on database ordering.
4. All satisfied triggers for one accepted bid are collected into one event and cause at most one extension of Y minutes.
5. The proposed close is `min(current close + Y, forced close)`. If the forced close leaves no time to extend, the event log records that the trigger was blocked by the hard limit.
6. The bid endpoint checks auction status and both deadline timestamps on the server. It rejects bids at or after the current close or forced close, even if a browser still displays the auction as open.
7. The close checker marks the auction `closed` at its current close or `force_closed` at the forced deadline. The forced deadline takes precedence if both deadlines have passed.

## Activity history

Activity is stored in `auction_events` with readable UTC times. Bid events identify the quote sequence and total. Extension events list their reasons and the old, new and forced close times. Closure events say whether the normal close or forced hard deadline ended bidding.

## API endpoints

- `GET /api/demo-users` — demo buyer/supplier choices.
- `GET /api/suppliers` — available suppliers for invitations.
- `GET /api/auctions` — auctions visible to the selected user.
- `GET /api/auctions/{id}` — current ranked quotes, separate quote history and activity.
- `POST /api/rfqs` — validate and create the RFQ, auction configuration and invitations.
- `POST /api/auctions/{id}/bids` — validate and save a quote, update the current ranking and check extensions.

The auction-list bid count is the number of historical bid submissions, including earlier quote revisions.

The demo identifies a user with the `X-User-Id` header; it is only a classroom convenience, not production authentication.
