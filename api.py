"""Read-only REST API for market snapshots."""

from contextlib import asynccontextmanager
from datetime import datetime
from decimal import Decimal

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel

from market_data import MarketStore, normalize_symbol


class PriceResponse(BaseModel):
    symbol: str
    ts: datetime
    price: Decimal
    volume: int


def create_app(store: MarketStore | None = None) -> FastAPI:
    store = store or MarketStore()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        store.initialize()
        yield

    app = FastAPI(title="Market Data Pipeline", lifespan=lifespan)

    def checked_symbol(value: str) -> str:
        try:
            return normalize_symbol(value)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/prices/{symbol}", response_model=list[PriceResponse])
    def history(symbol: str, limit: int = Query(100, ge=1, le=1000),
                start: datetime | None = None, end: datetime | None = None):
        if any(t is not None and t.tzinfo is None for t in (start, end)):
            raise HTTPException(422, "Timestamps must include a timezone")
        if start is not None and end is not None and start > end:
            raise HTTPException(422, "start must be <= end")
        return store.history(checked_symbol(symbol), limit, start, end)

    @app.get("/prices/{symbol}/latest", response_model=PriceResponse)
    def latest(symbol: str):
        rows = store.history(checked_symbol(symbol), limit=1)
        if not rows:
            raise HTTPException(404, "No data for this symbol")
        return rows[0]

    return app


app = create_app()
