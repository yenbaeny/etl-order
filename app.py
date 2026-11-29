"""Read-only API over the orders database built by etl.py.

Endpoints:
    GET /healthz                          liveness check, returns "ok"
    GET /orders/customer/{customer_id}    all orders for a given customer (case-insensitive)
    GET /orders/stats                     returns total revenue, average order value, orders per day
    GET /orders/recent?days=N             orders from the last N days, including today

Run:
    python etl.py load data/orders.csv
    uvicorn app:app --reload
    open http://127.0.0.1:8000/docs
"""

import datetime
import sqlite3
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel

from etl import get_db_path, get_stats

app = FastAPI(title="Orders API")

ORDER_COLUMNS = "order_id, customer_id, order_date, amount_usd"


class Order(BaseModel):
    order_id: str
    customer_id: str
    order_date: str
    amount_usd: float


class Stats(BaseModel):
    total_revenue: float
    avg_order_value: float
    orders_per_day: dict[str, int]


def run_query(sql: str, params: tuple = ()) -> list:
    path = Path(get_db_path())
    if not path.exists():
        raise HTTPException(status_code=503, detail="Database not loaded yet. Run `python etl.py load` first.")

    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    return [dict(row) for row in rows]


@app.get("/healthz")
def healthz():
    return "ok"


@app.get("/orders/customer/{customer_id}", response_model=list[Order])
def orders_for_customer(customer_id: str):
    rows = run_query(
        f"SELECT {ORDER_COLUMNS} FROM orders WHERE customer_id = ? ORDER BY order_date",
        (customer_id.strip().upper(),),
    )
    if not rows:
        raise HTTPException(status_code=404, detail=f"No orders found for customer {customer_id}")
    return rows


@app.get("/orders/stats", response_model=Stats)
def orders_stats():
    try:
        return get_stats(get_db_path())
    except FileNotFoundError:
        raise HTTPException(status_code=503, detail="Database not loaded yet. Run `python etl.py load` first.")


@app.get("/orders/recent", response_model=list[Order])
def recent_orders(days: int = Query(7, ge=1, le=3650, description="How many days back from today")):
    today = datetime.date.today()
    start = today - datetime.timedelta(days=days - 1)
    return run_query(
        f"SELECT {ORDER_COLUMNS} FROM orders WHERE order_date BETWEEN ? AND ? ORDER BY order_date DESC",
        (start.isoformat(), today.isoformat()),
    )


@app.get("/readyz")
def readyz():
    run_query("SELECT 1 FROM orders LIMIT 1")
    return "ready"
