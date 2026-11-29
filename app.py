"""Read-only API over the orders database built by etl.py.

Endpoints:
    GET /healthz                            liveness check, returns "ok"
    GET /orders/customer/{customer_id}      all orders for a given customer (case-insensitive)
    GET /orders/stats                       returns total revenue, average order value, orders per day
    GET /orders/recent?days=N               orders from the last N days, including today
    GET /readyz                             readiness check
    GET /metrics                            Prometheus metrics (requests, errors, latency)

Run:
    python etl.py load data/orders.csv
    uvicorn app:app --reload
    open http://127.0.0.1:8000/docs
"""

import datetime
import sqlite3
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel

from etl import get_db_path, get_stats

app = FastAPI(title="Orders API")

ORDER_COLUMNS = "order_id, customer_id, order_date, amount_usd"


STATS_TTL_SECONDS = 60
_stats_cache = {"db_path": None, "value": None, "expires_at": 0.0}


REQUESTS = Counter("http_requests_total", "HTTP requests", ["method", "path", "status"])
ERRORS = Counter("http_errors_total", "HTTP requests that failed with a 5xx", ["method", "path"])
LATENCY = Histogram("http_request_duration_seconds", "Request processing time in seconds", ["method", "path"])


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


@app.middleware("http")
async def record_metrics(request: Request, call_next):
    start = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        route = request.scope.get("route")
        path = route.path if route else "unmatched"
        LATENCY.labels(request.method, path).observe(time.perf_counter() - start)
        REQUESTS.labels(request.method, path, str(status)).inc()
        if status >= 500:
            ERRORS.labels(request.method, path).inc()


@app.get("/healthz")
def healthz():
    return "ok"


@app.get("/metrics", include_in_schema=False)
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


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
    db_path = get_db_path()
    now = time.monotonic()
    cached = _stats_cache
    if cached["db_path"] == db_path and now < cached["expires_at"]:
        return cached["value"]

    try:
        stats = get_stats(db_path)
    except FileNotFoundError:
        raise HTTPException(status_code=503, detail="Database not loaded yet. Run `python etl.py load` first.")

    _stats_cache.update(db_path=db_path, value=stats, expires_at=now + STATS_TTL_SECONDS)
    return stats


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
