import sqlite3

import pandas as pd
import pytest

import etl

# parse date
@pytest.mark.parametrize("raw, expected", [
    ("2026-11-29", "2026-11-29"),
    ("2026/11/29", "2026-11-29"), 
    ("29-11-2026", "2026-11-29"),
    (" 2026-11-29 ", "2026-11-29"),
    ("2026-02-29", None),
    ("bad-date", None),
    ("", None),
    (None, None),
])
def test_parse_date(raw, expected):
    assert etl.parse_date(raw) == expected

# test transform
def test_extract_and_transform(tmp_path):
    csv_file = tmp_path / "orders.csv"
    csv_file.write_text(
        "order_id,customer_id,order_date,amount,currency\n"
        "100006,C1,2024-09-07,200,USD\n"     
        "100007,C2,23-11-2024,129.44,EUR\n"
        "100008,C3,2024/05/25,,\n"
        ",EH-14125, 2024-10-19,321.55,USD\n" 
        "10009,,2024-01-01,50,USD\n"
        "100010,C6,bad-date,50,USD\n",
    )
    result = etl.transform(etl.extract(csv_file))

    assert result.to_dict(orient='records') == [
        {"order_id": "100006", "customer_id": "C1", "order_date": "2024-09-07", "amount_usd": 200.0},
        {"order_id": "100007", "customer_id": "C2", "order_date": "2024-11-23", "amount_usd": 142.38},
        {"order_id": "100008", "customer_id": "C3", "order_date": "2024-05-25", "amount_usd": 0.0},
    ]
