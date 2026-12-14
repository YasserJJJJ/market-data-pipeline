"""Import market snapshots from a local CSV or a compatible HTTPS CSV feed."""

import argparse
from io import TextIOWrapper
from pathlib import Path
from urllib.request import urlopen

from market_data import MarketStore, read_csv


def load(source: str):
    if source.startswith("https://"):
        # CLI only: callers explicitly choose the source URL; no HTTP ingest endpoint.
        with urlopen(source, timeout=15) as response:
            with TextIOWrapper(response, encoding="utf-8-sig") as stream:
                return read_csv(stream)
    with Path(source).open(encoding="utf-8-sig", newline="") as stream:
        return read_csv(stream)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default="data/sample_prices.csv")
    args = parser.parse_args()
    records = load(args.source)
    store = MarketStore()
    store.initialize()
    count = store.upsert(records)
    print(f"Processed {count} validated price snapshots (inserted or updated).")


if __name__ == "__main__":
    main()
