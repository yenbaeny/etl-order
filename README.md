# Customer Orders ETL and Query Service

A solution to the technical exercise (DS Expert path: Parts 1-3 + bonus items).

Cleans a customer orders csv, loads it into SQLite, and serves it through a read-only FastAPI service, packaged as a Docker image with Kubernetes manifests.

## Quick Start

Requires Python 3.9+ (developed on 3.9; the Docker image and CI use 3.11).

```sh
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

python etl.py load data/orders.csv
python etl.py show-stats
uvicorn app:app --reload                             # API docs at http://127.0.0.1:8000/docs
pytest
```

The database location is `data/orders.db` by default. Override it with the `DB_PATH` environment variable, or with `--db-path` on either etl.py command.

### Docker
```sh
docker build -t orders-api:local .
docker run --rm -p 8000:8000 orders-api:local       # http://localhost:8000/docs
```

### Kubernetes
```sh
kind create cluster
docker build -t orders-api:local .
kind load docker-image orders-api:local
kubectl apply -f k8s/
kubectl rollout status deployment/orders-api
kubectl port-forward service/orders-api 8000:8000   # then http://localhost:8000/docs
```

### Endpoints

| Endpoint | Returns |
| --- | --- |
| `GET /orders/customer/{customer_id}` | All orders for a customer (case-insensitive); 404 if none |
| `GET /orders/stats` | `total_revenue`, `avg_order_value`, `orders_per_day` (cached 60 s) |
| `GET /orders/recent?days=N` | Orders from today and the N−1 days before; `1 ≤ N ≤ 3650` |
| `GET /healthz` | `"ok"`: liveness |
| `GET /readyz` | `"ready"` once the database can be queried: readiness |
| `GET /metrics` | Prometheus metrics |

---

## Project Layout

```
etl.py                    Part 1: extract → transform → load into SQLite; `show-stats` CLI
app.py                    Part 2: FastAPI read-only query service
tests/test_etl.py         unit tests for date parsing and cleaning rules
data/orders.csv           input data
Dockerfile                Part 3: multi-stage image, non-root, healthcheck
.dockerignore             keeps the venv, git data and local db out of the image
k8s/                      Part 3: Deployment, Service, ConfigMap
requirements.txt          runtime dependencies
requirements-dev.txt      runtime + test dependencies
pytest.ini                lets `pytest` import etl.py from the project root
.github/workflows/ci.yml  CI: pytest, Docker build test, Kubernetes cluster test
```
---

## Data Findings

| Check | Result | Handling |
| --- | --- | --- |
| Size | 5,009 rows, 5 columns | - |
| Blank `order_id` / `customer_id` | 30 / 30 | Dropped |
| Mixed-case `customer_id` | 3 unique IDs (21 rows) were not fully upper-case | upper-cased - none matched an existing uppercase ID |
| Blank `order_date` | 0 | - |
| Missing amounts | 40 blank and 15 N/A | Set to 0 |
| Currency | 30 blank (2,976 USD, 2,003 EUR) | Blank to USD, EUR * 1.1 |
| Date format | 4,203 ISO format `YYYY-MM-DD`, 344 as `YYYY/MM/DD`, 462 `NN-NN-YYYY` (256 rows have first field above 12 and none of the second field is above 12 -> likely the first field is the day) | Parsed to ISO 8601 format (`YYYY-MM-DD`), 1 row dropped due to it being not a real date (`2026-02-29`) |
| Result | 5,009 read → 4,948 loaded, 61 dropped | Total revenue $2,337,364.74 |

---

## Design Notes and Assumptions

### ETL (Part 1)

- **Read everything as text/str:** so pandas doesn't guess types or turn `N/A` into NaN
- **Dates**: Date formats are tried in order (`%Y-%m-%d`, `%Y/%m/%d`, `%d-%m-%Y`, `%m/%d/%Y`) instead of
`dateutil`-style guessing. Dashed dates are day-first (see Data Findings). Unparseable or impossible dates are dropped.
- **Storage: SQLite.** One file built into Python. The API looks up by customer and by date, so `order_id` is the primary key and `customer_id`/`order_date` are indexed. Parquet suits large analytical scans; CSV has no types or keys.
- **Re-runnable loads.** Rows are written with `INSERT OR REPLACE` on the primary key, so loading the same file twice gives the same table.

#### Assumptions
- `order_id` uniquely identifies an order across files; a later file's row replaces an earlier one.
- Blank currency means USD. Currencies other than USD and EUR are dropped
- Customer IDs are case-insensitive.

### API (Part 2)
- **Read-only**: Every API query opens the database in strict read-only mode. Only `etl.py` writes.
- **Status codes.**
  - `404`: a customer with no orders.
  - `422`: an invalid `days` value.
  - `503`: the database hasn't been loaded yet.
- **Recent orders.** "Last N days" = today and the N−1 days before, by server date; future-dated orders are excluded.

### Bonus

- **`python etl.py show-stats`** prints order count, total revenue and average order value.
- **Caching.** `/orders/stats` results are kept in memory for 60 seconds.
- **Metrics.** `/metrics` exposes Prometheus counters (requests, errors, processing time).

### Deployment (Part 3)

- **Non-root numeric user**: The container runs as a dedicated non-root user instead of root -> ensures compatibility with Kubernetes
- **Pre-loaded SQLite database**: `etl.py load data/orders.csv` runs during the image build
- **CI.** GitHub Actions runs the tests, builds the image and smoke-tests the container on every push.
- **Multi-stage build.** The builder stage installs dependencies into a virtual environment; the runtime stage copies only that environment and the code.
- **Kubernetes.** A Deployment runs 2 replicas behind a ClusterIP Service; `DB_PATH` comes from a ConfigMap. Each Pod has its own read-only copy of the database inside the image.
- **Probes.** Liveness → `/healthz` (restart if the process stops responding); readiness → `/readyz` (no traffic until the database can be queried).

### Limits and Future Work
- **Testing**. Unit tests cover date parsing and the cleaning rules. The API is checked by CI smoke tests and by hand through `/docs`. Next I'd add TestClient tests for each endpoint (200 / 404 / 422 / 503), multi-file loads, and the cache.
- **Imputed amounts.** 55 orders with a missing amount are stored as 0, as required. They count towards avg_order_value, which pulls it down slightly.