import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import models
from app.api import router
from app.config import CORS_ORIGINS
from app.database import Base, engine, ensure_bid_sequence_unique_index
from app.services import close_finished_auctions


logger = logging.getLogger(__name__)


async def close_auctions_in_background() -> None:
    while True:
        try:
            await asyncio.to_thread(close_finished_auctions)
        except Exception:
            logger.exception("Auction close worker failed; retrying in 5 seconds.")
        finally:
            await asyncio.sleep(5)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    Base.metadata.create_all(bind=engine)
    ensure_bid_sequence_unique_index()
    task = asyncio.create_task(close_auctions_in_background())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="RFQ British Auction", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in CORS_ORIGINS if origin.strip()],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(router, prefix="/api")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
