# Market Data Pipeline

A small batch ETL (extract, transform, load) service for financial price snapshots. It imports CSV data into PostgreSQL and exposes a read-only FastAPI interface for retrieving the latest and historical observations.

```
Local / HTTPS CSV
       |
       v
 Python ingestion (validate + normalize)
       |
       v
 PostgreSQL (transactional upsert + composite index)
       |
       v
 FastAPI (latest price / historical prices)
```

## Quick start (Docker Compose)

```bash
docker compose up --build -d
docker compose exec api python ingest.py
curl http://localhost:8000/prices/DEMO/latest
curl "http://localhost:8000/prices/DEMO?limit=3"
```

Interactive API documentation: http://localhost:8000/docs

The repository contains **10 synthetic price snapshots** for two fictional symbols, DEMO and BETA. They are for demonstration only and do not represent actual market prices or real-time trading data.

Example response:

```json
{
  "symbol": "DEMO",
  "ts": "2026-01-05T14:34:00Z",
  "price": "100.800000",
  "volume": 600
}
```

Price is returned as a decimal string to preserve precision. Timestamps are normalized to UTC.

## Input and automation

Import any local CSV, or an explicitly supplied HTTPS CSV endpoint with the same header:

```csv
symbol,timestamp,price,volume
DEMO,2026-01-05T14:30:00Z,100.25,1200
```

```bash
python ingest.py --source path/to/export.csv
# Alternatively: python ingest.py --source YOUR_HTTPS_CSV_URL
```

The pipeline validates symbols, timestamps, positive decimal prices and non-negative volumes before writing anything. Imports run as one transaction. Re-running the same file updates existing observations rather than duplicating them.

The CLI is suitable for a scheduled batch job (e.g. cron); no scheduler or provider-specific live feed is included.

## API

| Endpoint | Description |
| --- | --- |
| GET /prices/{symbol}/latest | Most recent price; 404 if none exists |
| GET /prices/{symbol} | Historical prices, newest first |
| Query parameters | limit (1–1000), start and end (ISO 8601 with timezone) |

## PostgreSQL design

The table stores a symbol, timestamp, fixed-precision price and volume. The composite primary key `(symbol, ts)` creates a B-tree index and provides a unique identity for each snapshot.

- **Idempotence:** `INSERT ... ON CONFLICT (symbol, ts) DO UPDATE` prevents duplicate snapshots and allows corrected values.
- **Indexing:** the primary-key index supports equality filters on symbol and backward scans by timestamp for latest-price queries; PostgreSQL chooses the plan based on available statistics and table size.
- **Data integrity:** SQL CHECK constraints and one transaction per batch complement input validation.
- **SQL injection prevention:** symbols, time filters and limits are bound as query parameters.

To inspect the query plan from the Docker database:

```bash
docker compose exec db psql -U market -d market -c "EXPLAIN (ANALYZE, BUFFERS) SELECT * FROM market_prices WHERE symbol = 'DEMO' ORDER BY ts DESC LIMIT 10;"
```

For this tiny sample PostgreSQL may choose a sequential scan; indexing becomes more useful as the table grows.

## Tests

```bash
pip install -r requirements.txt
python -m unittest -v
```

Set `TEST_DATABASE_URL` to a disposable PostgreSQL database connection string to include the integration tests. For example, with a locally running PostgreSQL test database:

```bash
TEST_DATABASE_URL=postgresql://market:market@localhost:5432/market_test python -m unittest -v
```

The integration suite creates and removes its own temporary schema. GitHub Actions is configured to run all tests against PostgreSQL 16.

**Local verification:** 13/13 tests passed with Python 3.12 and PostgreSQL 16.2, including real database and API integration. Importing the 10-row fixture twice left exactly 10 unique database rows.

## Files and trade-offs

- `market_data.py`: validation, data model and parameterized database queries.
- `ingest.py`: local or HTTPS CSV batch import.
- `api.py`: two endpoints and input validation.
- `test_pipeline.py`: CSV, API and PostgreSQL integration tests.
- `compose.yml`: PostgreSQL and FastAPI containers.

The project intentionally uses a simple in-memory CSV batch and opens a DB connection per operation. Large files could be processed in chunks using COPY; a bus, connection pool, scheduling and retry policies could be added if needed. The bundled Docker credentials are for local development only; use a secret and access controls in a real deployment.
