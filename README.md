# RFQ British Auction System

A web-based RFQ (Request for Quotation) platform implementing a British-style reverse auction, where suppliers compete by submitting progressively lower quotes.

## Tech Stack

- **Frontend:** React, Vite
- **Backend:** Python, FastAPI
- **Database:** PostgreSQL
- **ORM:** SQLAlchemy

## Key Features

- Create RFQs and invite suppliers.
- Submit and revise supplier quotations.
- Real-time-style auction updates through periodic polling.
- Automatic supplier ranking based on total quotation value.
- Automatic auction extensions based on configurable triggers.
- Forced auction closure at a predefined deadline.
- Activity history and separate buyer/supplier views.

## Architecture

**High-Level Design**

![HLD](docs/HLD.png)

**Entity Relationship Diagram**

![ER Diagram](docs/ER_diagram.png)

## Setup

Refer to [SETUP.md](SETUP.md) for installation and execution instructions.

## Testing

- Backend: `pytest`
- PostgreSQL concurrency tests
- Frontend production build: `npm run build`

