"""Same behaviour on DuckDB and Postgres. Postgres runs only if TEST_PG_URL is set
(CI provides a service container; locally point it at a throwaway database)."""
import os
from datetime import datetime, timedelta

import polars as pl
import pytest

from pipeline import clean, quality, store
from test_pipeline import load_fixture, tables

PG = os.environ.get("TEST_PG_URL")
NOW = datetime(2026, 12, 19, 14, 15)


@pytest.fixture(params=["duckdb", pytest.param("postgres", marks=pytest.mark.skipif(
    not PG, reason="TEST_PG_URL not set"))])
def db(request):
    if request.param == "duckdb":
        yield store.connect(":memory:")
        return
    d = store.connect(PG)
    for t in ("price_5min", "demand_5min", "weather_hourly", "dq_results", "load_log"):
        d.execute(f"DROP TABLE IF EXISTS {t}")
    d.commit()
    d.close()
    d = store.connect(PG)
    yield d
    d.close()


def count(db, table="price_5min"):
    return db.execute(f"SELECT count(*) FROM {table}").fetchall()[0][0]


def test_upsert_idempotent(db):
    load_fixture(db)
    load_fixture(db)
    assert count(db) == 5 and count(db, "demand_5min") == 5


def test_upsert_overwrites_revision(db):
    load_fixture(db)
    p = clean.clean_prices(tables()["PRICE"]).with_columns(rrp=pl.lit(123.0))
    store.upsert(db, "price_5min", p)
    assert db.execute("SELECT DISTINCT rrp FROM price_5min").fetchall() == [(123.0,)]
    assert count(db) == 5


def test_roundtrip_types(db):
    load_fixture(db)
    ts, utc, itv = db.execute(
        "SELECT settlement_ts, ts_utc, intervention FROM price_5min WHERE region = 'VIC1'"
    ).fetchall()[0]
    assert ts == datetime(2026, 12, 19, 14, 10) and utc == ts - timedelta(hours=10) and itv == 0


def test_quality_good_and_gap(db):
    load_fixture(db)
    ok = {c.name for c in quality.run_checks(db, now_nem=NOW) if not c.passed}
    assert ok <= {"weather_present"}  # no weather loaded in this test
    base = clean.clean_prices(tables()["PRICE"])
    later = base.with_columns(settlement_ts=pl.col("settlement_ts") + timedelta(minutes=20),
                              ts_utc=pl.col("ts_utc") + timedelta(minutes=20))
    store.upsert(db, "price_5min", later)
    checks = {c.name: c for c in quality.run_checks(db, now_nem=NOW + timedelta(minutes=20))}
    assert not checks["no_interval_gaps"].passed and "3" in checks["no_interval_gaps"].detail


def test_persist_and_load_log(db):
    quality.persist(db, quality.run_checks(db, now_nem=NOW))
    db.commit()
    assert count(db, "dq_results") >= 1
