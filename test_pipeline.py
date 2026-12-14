import os
import unittest
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from io import StringIO
from unittest.mock import Mock

import psycopg
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from api import create_app
from market_data import MarketStore, Price, read_csv

HEADER = "symbol,timestamp,price,volume\n"
TIME = datetime(2026, 1, 5, 14, 30, tzinfo=timezone.utc)


class CSVTests(unittest.TestCase):
    def test_normalizes_symbol_and_timezone(self):
        records = read_csv(StringIO(HEADER + " demo ,2026-01-05T09:30:00-05:00,100.25,10\n"))
        self.assertEqual(records, [Price("DEMO", TIME, Decimal("100.25"), 10)])

    def test_rejects_missing_header(self):
        with self.assertRaises(ValueError):
            read_csv(StringIO("symbol,price\nDEMO,100\n"))

    def test_rejects_invalid_rows(self):
        for row in [
            "DE MO,2026-01-05T14:30:00Z,100,10",
            "DEMO,2026-01-05T14:30:00,100,10",
            "DEMO,2026-01-05T14:30:00Z,0,10",
            "DEMO,2026-01-05T14:30:00Z,NaN,10",
            "DEMO,2026-01-05T14:30:00Z,100.1234567,10",
            "DEMO,2026-01-05T14:30:00Z,100,-1",
            "DEMO,2026-01-05T14:30:00Z,100",
            "DEMO,2026-01-05T14:30:00Z,1000000000000,10",
        ]:
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, "row 2"):
                read_csv(StringIO(HEADER + row + "\n"))

    def test_empty_valid_file(self):
        self.assertEqual(read_csv(StringIO(HEADER)), [])


class APITests(unittest.TestCase):
    def setUp(self):
        self.store = Mock(spec=MarketStore)
        self.store.history.return_value = [
            {"symbol": "DEMO", "ts": TIME, "price": Decimal("100.25"), "volume": 10}
        ]
        self.client = TestClient(create_app(self.store))

    def test_latest(self):
        response = self.client.get("/prices/demo/latest")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["price"], "100.25")
        self.store.history.assert_called_once_with("DEMO", limit=1)

    def test_latest_unknown_symbol(self):
        self.store.history.return_value = []
        self.assertEqual(self.client.get("/prices/UNKNOWN/latest").status_code, 404)

    def test_history(self):
        response = self.client.get("/prices/DEMO", params={"limit": 3})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()), 1)
        self.store.history.assert_called_once_with("DEMO", 3, None, None)

    def test_bad_limit_and_symbol(self):
        self.assertEqual(self.client.get("/prices/DEMO?limit=1001").status_code, 422)
        self.assertEqual(self.client.get("/prices/DE%20MO").status_code, 422)
        self.store.history.assert_not_called()

    def test_invalid_time_range(self):
        params = {"start": "2026-01-06T00:00:00Z", "end": "2026-01-05T00:00:00Z"}
        self.assertEqual(self.client.get("/prices/DEMO", params=params).status_code, 422)
        self.assertEqual(self.client.get("/prices/DEMO", params={"start": "2026-01-05T00:00:00"}).status_code, 422)
        self.store.history.assert_not_called()


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Set TEST_DATABASE_URL for PostgreSQL integration tests")
class PostgreSQLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ["TEST_DATABASE_URL"]
        # Each run gets its own schema, so it never truncates an existing table.
        cls.schema = "test_" + uuid.uuid4().hex
        with psycopg.connect(cls.dsn) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(cls.schema)))
        cls.store = MarketStore(make_conninfo(cls.dsn, options=f"-c search_path={cls.schema}"))
        cls.store.initialize()

    @classmethod
    def tearDownClass(cls):
        with psycopg.connect(cls.dsn) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(cls.schema)))

    def setUp(self):
        with psycopg.connect(self.store.dsn) as conn:
            conn.execute("TRUNCATE market_prices")

    def test_upsert_rerun_and_update(self):
        first = Price("DEMO", TIME, Decimal("100.25"), 10)
        updated = Price("DEMO", TIME, Decimal("100.50"), 12)
        self.store.upsert([first])
        self.store.upsert([first])
        self.store.upsert([updated])
        rows = self.store.history("DEMO")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["price"], Decimal("100.50"))
        self.assertEqual(rows[0]["volume"], 12)
        self.assertEqual(rows[0]["ts"].utcoffset().total_seconds(), 0)

    def test_query_range_order_limit_and_symbol(self):
        records = read_csv(StringIO(HEADER +
            "DEMO,2026-01-05T14:30:00Z,100,1\n"
            "DEMO,2026-01-05T14:31:00Z,101,2\n"
            "DEMO,2026-01-05T14:32:00Z,102,3\n"
            "BETA,2026-01-05T14:32:00Z,50,4\n"))
        self.store.upsert(records)
        rows = self.store.history("DEMO", limit=2, start=TIME)
        self.assertEqual([row["price"] for row in rows], [Decimal("102"), Decimal("101")])
        self.assertEqual(len(self.store.history("DEMO", end=TIME)), 1)

    def test_transaction_rolls_back_invalid_record(self):
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.store.upsert([Price("DEMO", TIME, Decimal("100"), 1),
                               Price("BAD", TIME, Decimal("-1"), 1)])
        self.assertEqual(self.store.history("DEMO"), [])

    def test_real_api_with_postgres(self):
        with TestClient(create_app(self.store)) as client:
            self.store.upsert([Price("DEMO", TIME, Decimal("100.25"), 10)])
            response = client.get("/prices/DEMO/latest")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(Decimal(response.json()["price"]), Decimal("100.25"))


if __name__ == "__main__":
    unittest.main()
