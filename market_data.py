"""Validate CSV market snapshots and store them in PostgreSQL."""

import csv
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import TextIO

import psycopg
from psycopg.rows import dict_row

SYMBOL = re.compile(r"[A-Z0-9][A-Z0-9.:-]{0,19}")
SCHEMA = """
CREATE TABLE IF NOT EXISTS market_prices (
    symbol TEXT NOT NULL,
    ts TIMESTAMPTZ NOT NULL,
    price NUMERIC(18, 6) NOT NULL CHECK (price > 0),
    volume BIGINT NOT NULL CHECK (volume >= 0),
    PRIMARY KEY (symbol, ts)
)
"""
UPSERT = """
INSERT INTO market_prices (symbol, ts, price, volume)
VALUES (%s, %s, %s, %s)
ON CONFLICT (symbol, ts) DO UPDATE
SET price = EXCLUDED.price, volume = EXCLUDED.volume
"""


@dataclass(frozen=True)
class Price:
    symbol: str
    ts: datetime
    price: Decimal
    volume: int


def normalize_symbol(value: str) -> str:
    symbol = value.strip().upper()
    if not SYMBOL.fullmatch(symbol):
        raise ValueError("Invalid symbol")
    return symbol


def parse_timestamp(value: str) -> datetime:
    timestamp = datetime.fromisoformat(value.strip())
    if timestamp.tzinfo is None:
        raise ValueError("Timestamp must include a timezone")
    return timestamp.astimezone(timezone.utc)


def read_csv(stream: TextIO) -> list[Price]:
    """Validate the entire input before any database write."""
    reader = csv.DictReader(stream)
    required = {"symbol", "timestamp", "price", "volume"}
    if reader.fieldnames is None or not required.issubset(reader.fieldnames):
        raise ValueError("CSV must contain symbol,timestamp,price,volume")
    records = []
    for row in reader:
        try:
            price = Decimal(row["price"])
            volume = int(row["volume"])
            if not price.is_finite() or not (0 < price < Decimal("1000000000000")):
                raise ValueError("Price out of range")
            if price != price.quantize(Decimal("0.000001")):
                raise ValueError("Price has more than six decimal places")
            if not 0 <= volume <= 2**63 - 1:
                raise ValueError("Volume out of range")
            records.append(Price(
                normalize_symbol(row["symbol"]),
                parse_timestamp(row["timestamp"]),
                price,
                volume,
            ))
        except (ValueError, TypeError, InvalidOperation, AttributeError) as exc:
            raise ValueError(f"Invalid CSV row {reader.line_num}: {exc}") from exc
    return records


class MarketStore:
    def __init__(self, dsn: str | None = None):
        self.dsn = dsn or os.getenv(
            "DATABASE_URL", "postgresql://market:market@localhost:5432/market"
        )

    def initialize(self) -> None:
        with psycopg.connect(self.dsn) as conn:
            conn.execute(SCHEMA)

    def upsert(self, records: list[Price]) -> int:
        """One transaction; rerunning a file cannot duplicate observations."""
        with psycopg.connect(self.dsn) as conn:
            with conn.cursor() as cur:
                cur.executemany(UPSERT, [
                    (r.symbol, r.ts, r.price, r.volume) for r in records
                ])
        return len(records)

    def history(self, symbol: str, limit: int = 100,
                start: datetime | None = None, end: datetime | None = None):
        # Bind all values as parameters, never interpolate user input into SQL.
        query = "SELECT symbol, ts, price, volume FROM market_prices WHERE symbol = %s"
        params = [normalize_symbol(symbol)]
        if start is not None:
            query += " AND ts >= %s"
            params.append(start)
        if end is not None:
            query += " AND ts <= %s"
            params.append(end)
        query += " ORDER BY ts DESC LIMIT %s"
        params.append(limit)
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            rows = conn.execute(query, params).fetchall()
        for row in rows:
            row["ts"] = row["ts"].astimezone(timezone.utc)
        return rows
