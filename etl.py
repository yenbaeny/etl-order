"""ETL pipeline for customer order CSVs.

Usage:
    python etl.py load data/orders.csv [more.csv ...] [--db-path PATH]
    python etl.py show-stats [--db-path PATH]
"""
from __future__ import annotations

import argparse
import logging
import os
import sqlite3
import datetime
import sys
from pathlib import Path

import pandas as pd

logger = logging.getLogger("orders_etl")

# Constants & config
DEFAULT_DB_PATH = "data/orders.db"
DEFAULT_CURRENCY = "USD"
CURRENCY_RATES = {"USD": 1.0, "EUR": 1.1}

DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%d-%m-%Y", "%m/%d/%Y")
REQUIRED_COLUMNS = ["order_id", "customer_id", "order_date", "amount", "currency"]

# Helper functions
def get_db_path() -> str:
    return os.environ.get("DB_PATH", DEFAULT_DB_PATH)

def parse_date(raw_date: str | None) -> str | None:
    """ Normalize dates into ISO 8601 format (YYYY-MM-DD). """
    if not raw_date:
        return None

    cleaned = raw_date.strip()
    if not cleaned:
        return None

    for fmt in DATE_FORMATS:
        try:
            return datetime.datetime.strptime(cleaned, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None

def init_db(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS orders (
            order_id TEXT PRIMARY KEY,
            customer_id TEXT NOT NULL,
            order_date TEXT NOT NULL,
            amount_usd REAL NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_customer_id ON orders (customer_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_order_date ON orders (order_date)")

# ETL pipeline
def extract(path: str | Path) -> pd.DataFrame:
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    df.columns = df.columns.str.strip()
    missing = set(REQUIRED_COLUMNS) - set(df.columns)
    if missing:
        raise ValueError(f"Missing required columns: {missing}")
    return df

OUTPUT_COLUMNS = ["order_id", "customer_id", "order_date", "amount_usd"]
def transform(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    n_read = len(out)

    # Clean IDs and drop rows missing order_id or customer_id
    out['order_id'] = out['order_id'].fillna("").str.strip()
    out['customer_id'] = out['customer_id'].fillna("").str.strip().str.upper()
    missing_id = (out['order_id'] == "") | (out['customer_id'] == "")
    if missing_id.any():
        logger.warning("Dropped %d rows with missing order_id or customer_id", missing_id.sum())
    out = out[~missing_id].copy()

    # Parse dates
    parsed = out['order_date'].map(parse_date)
    bad_date = parsed.isna()
    if bad_date.any():
        logger.warning(
            "Dropped %d rows with unparseable order_date, e.g. %s",
            bad_date.sum(), out.loc[bad_date, 'order_date'].head(5).tolist(),
        )
    out['order_date'] = parsed
    out = out[~bad_date].copy()

    # Clean amount (missing set to 0)
    amount = pd.to_numeric(out['amount'].fillna('').str.strip(), errors='coerce')
    n_zeroed = amount.isna().sum()
    if n_zeroed:
        logger.info("Set %d missing or non-numeric amounts to 0", n_zeroed)
    out['amount'] = amount.fillna(0.0)

    # normalise currency (missing -> USD), convert to USD
    out['currency'] = out['currency'].fillna('').str.strip().str.upper().replace('', DEFAULT_CURRENCY)
    out['rate'] = out['currency'].map(CURRENCY_RATES)
    unknown = out['rate'].isna()
    if unknown.any():
        logger.warning(
            "Dropped %d rows with unsupported currency %s",
            unknown.sum(), sorted(out.loc[unknown, 'currency'].unique()),
        )
    out = out[~unknown].copy()
    out['amount_usd'] = (out["amount"] * out["rate"]).round(2)

    logger.info("Transform: %d rows read, %d kept, %d dropped", n_read, len(out), n_read - len(out))
    return out[OUTPUT_COLUMNS].reset_index(drop=True)

def load(df: pd.DataFrame, db_path: str | Path = DEFAULT_DB_PATH) -> int:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        with conn:
            init_db(conn)
            conn.executemany(
                "INSERT OR REPLACE INTO orders (order_id, customer_id, order_date, amount_usd) VALUES (?, ?, ?, ?)",
                df[OUTPUT_COLUMNS].itertuples(index=False, name=None),
            )
    finally:
        conn.close()
    logger.info("Loaded %d orders into %s", len(df), db_path)
    return len(df)

def get_stats(db_path: str | Path = DEFAULT_DB_PATH) -> dict[str, object]:
    path = Path(db_path)
    if not path.exists():
        raise FileNotFoundError(f"No database at {path}. Run `python etl.py load <csv>` first.")

    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        count, total = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(amount_usd), 0.0) FROM orders"
        ).fetchone()
        daily = conn.execute(
            "SELECT order_date, COUNT(*) FROM orders GROUP BY order_date ORDER BY order_date"
        ).fetchall()
    finally:
        conn.close()

    avg = total / count if count else 0.0
    return {
        "order_count": int(count),
        "total_revenue": round(float(total), 2),
        "avg_order_value": round(float(avg), 2),
        "orders_per_day": dict(daily),
    }

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Customer orders ETL")
    subparsers = parser.add_subparsers(dest="command", required=True)

    load_parser = subparsers.add_parser("load", help="Load one or more CSV files into SQLite.")
    load_parser.add_argument("csv_paths", nargs="+", help="Path(s) to input CSV files.")
    load_parser.add_argument("--db-path", help="Path to SQLite database.")

    stats_parser = subparsers.add_parser("show-stats", help="Print total revenue and average order value.")
    stats_parser.add_argument("--db-path", help="Path to SQLite database.")

    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    db_path = args.db_path or get_db_path()

    if args.command == "load":
        total_loaded = 0
        for csv_path in args.csv_paths:
            try:
                clean_df = transform(extract(csv_path))
            except (FileNotFoundError, ValueError) as exc:
                logger.error("Cannot load %s: %s", csv_path, exc)
                return 1
            total_loaded += load(clean_df, db_path)
        if len(args.csv_paths) > 1:
            logger.info("ETL complete: %d total rows loaded from %d files into %s", total_loaded, len(args.csv_paths), db_path)
        return 0

    try:
        stats = get_stats(db_path)
    except (FileNotFoundError, sqlite3.OperationalError) as exc:
        logger.error("Cannot read stats from %s: %s", db_path, exc)
        return 1
    print(f"orders:          {stats['order_count']}")
    print(f"total revenue:   ${stats['total_revenue']:,.2f}")
    print(f"avg order value: ${stats['avg_order_value']:,.2f}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
