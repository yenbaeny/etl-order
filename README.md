# Customer Orders ETL and Query Service

A solution to the technical exercise (DS Expert path: Parts 1-3 + bonus items).

## Quick Start

Requires Python 3.9+.

```sh
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

python etl.py load data/orders.csv
python etl.py show-stats   
uvicorn app:app --reload 
pytest 
```

The database location is `data/orders.db` by default. Override it with the `DB_PATH` environment variable, or with `--db-path` on either etl.py command.

---

## Project Layout

```
etl.py                 Part 1: extract → transform → load into SQLite; `show-stats` CLI
app.py                 Part 2: FastAPI read-only query service
tests/test_etl.py      unit tests for date parsing and cleaning rules
data/orders.csv        input data
requirements.txt       runtime dependencies
requirements-dev.txt   test dependencies
pytest.ini             lets `pytest` import etl.py from the project root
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


---

## Design Decisions and Assumptions

### ETL (Part 1)
 
- Read everything as text/str: so pandas doesn't guess types or turn `N/A` into NaN
- **Dates**: Date formats are tried in order (`%Y-%m-%d`, `%Y/%m/%d`, `%d-%m-%Y`, `%m/%d/%Y`) instead of
`dateutil`-style guessing. Dashed dates are day-first (see Data Findings). Unparseable or impossible dates are dropped.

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
- **Case-insensitive lookup.** `/orders/customer/xy-12345` finds `XY-12345`.

### Bonus

### Deployment (Part 3)

### Limits and Future Work

- Tests cover date parsing and some of the cleaning rules. With more time, I'd like to have tested 