"""Storage with idempotent upserts over two backends sharing one interface.

DuckDB (file or :memory:) is for local dev and fast tests; Postgres (Neon) is production.
`Db.execute` accepts `?` placeholders for both; results expose `.fetchall()`.
Re-running any load is safe: all writes are upserts on the table's primary key.
"""
from __future__ import annotations

import os

import duckdb
import polars as pl

# Logical schema (DuckDB spelling). Postgres types are derived in _pg_schema().
_TABLES = """
CREATE TABLE IF NOT EXISTS price_5min (
  settlement_ts TIMESTAMP NOT NULL, ts_utc TIMESTAMP NOT NULL, region VARCHAR NOT NULL,
  intervention TINYINT NOT NULL, rrp DOUBLE, rop DOUBLE, apc_flag TINYINT,
  price_status VARCHAR, last_changed TIMESTAMP,
  PRIMARY KEY (settlement_ts, region, intervention));
CREATE TABLE IF NOT EXISTS demand_5min (
  settlement_ts TIMESTAMP NOT NULL, ts_utc TIMESTAMP NOT NULL, region VARCHAR NOT NULL,
  intervention TINYINT NOT NULL, total_demand_mw DOUBLE, available_generation_mw DOUBLE,
  demand_forecast_mw DOUBLE, net_interchange_mw DOUBLE, solar_mw DOUBLE, wind_mw DOUBLE,
  intermittent_gen_mw DOUBLE, last_changed TIMESTAMP,
  PRIMARY KEY (settlement_ts, region, intervention));
CREATE TABLE IF NOT EXISTS weather_hourly (
  settlement_ts TIMESTAMP NOT NULL, ts_utc TIMESTAMP NOT NULL, region VARCHAR NOT NULL,
  temperature_c DOUBLE, apparent_temp_c DOUBLE, solar_radiation_wm2 DOUBLE,
  wind_speed_kmh DOUBLE, PRIMARY KEY (settlement_ts, region));
CREATE TABLE IF NOT EXISTS dq_results (
  run_ts TIMESTAMP, check_name VARCHAR, passed BOOLEAN, severity VARCHAR, detail VARCHAR);
CREATE TABLE IF NOT EXISTS app_visits (
  visited_at TIMESTAMP DEFAULT current_timestamp, user_hash VARCHAR NOT NULL);
CREATE TABLE IF NOT EXISTS app_feedback (
  created_at TIMESTAMP DEFAULT current_timestamp, user_hash VARCHAR, rating INTEGER,
  comment VARCHAR);
CREATE TABLE IF NOT EXISTS load_log (
  run_ts TIMESTAMP DEFAULT current_timestamp, source VARCHAR, price_rows INTEGER,
  demand_rows INTEGER);
"""

PRIMARY_KEYS = {
    "price_5min": ("settlement_ts", "region", "intervention"),
    "demand_5min": ("settlement_ts", "region", "intervention"),
    "weather_hourly": ("settlement_ts", "region"),
}


def _pg_schema() -> str:
    return _TABLES.replace("TINYINT", "SMALLINT").replace("DOUBLE", "DOUBLE PRECISION")


class Db:
    def __init__(self, con, dialect: str):
        self.con, self.dialect = con, dialect

    def _sql(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.dialect == "postgres" else sql

    def execute(self, sql: str, params=None):
        return self.con.execute(self._sql(sql), params or [])

    def executemany(self, sql: str, rows) -> None:
        if self.dialect == "postgres":
            with self.con.cursor() as cur:
                cur.executemany(self._sql(sql), rows)
            self.con.commit()
        else:
            self.con.executemany(sql, rows)

    def commit(self) -> None:
        if self.dialect == "postgres":
            self.con.commit()

    def close(self) -> None:
        self.con.close()


def connect(target: str = "data/energy.duckdb", ensure_schema: bool = True) -> Db:
    """`target`: a DuckDB path / ':memory:', a postgres:// URL, or 'postgres' to read
    the URL from $DATABASE_URL (keeps the secret off the command line and out of logs).
    ensure_schema=False skips CREATE TABLE (read-only roles lack that privilege)."""
    if target == "postgres":
        target = os.environ.get("DATABASE_URL", "")
        if not target:
            raise RuntimeError("DATABASE_URL is not set")
    if target.startswith(("postgres://", "postgresql://")):
        import psycopg

        con = psycopg.connect(target, connect_timeout=30)
        db = Db(con, "postgres")
        if ensure_schema:
            con.execute(_pg_schema())
            con.commit()
        return db
    db = Db(duckdb.connect(target), "duckdb")
    if ensure_schema:
        db.con.execute(_TABLES)
    return db


def upsert(db: Db, table: str, df: pl.DataFrame) -> int:
    """Insert or update on primary key. Returns rows offered."""
    if df.is_empty():
        return 0
    cols = df.columns
    col_sql = ", ".join(cols)
    if db.dialect == "duckdb":
        db.con.register("_incoming", df.to_arrow())
        try:
            db.con.execute(
                f"INSERT OR REPLACE INTO {table} ({col_sql}) SELECT {col_sql} FROM _incoming")
        finally:
            db.con.unregister("_incoming")
        return df.height
    pk = PRIMARY_KEYS[table]
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols if c not in pk)
    with db.con.cursor() as cur:
        cur.execute(f"CREATE TEMP TABLE _incoming (LIKE {table}) ON COMMIT DROP")
        with cur.copy(f"COPY _incoming ({col_sql}) FROM STDIN") as copy:
            for row in df.iter_rows():
                copy.write_row(row)
        cur.execute(
            f"INSERT INTO {table} ({col_sql}) SELECT {col_sql} FROM _incoming "
            f"ON CONFLICT ({', '.join(pk)}) DO UPDATE SET {updates}")
    db.con.commit()
    return df.height


def max_ts(db: Db, table: str = "price_5min"):
    return db.execute(f"SELECT max(settlement_ts) FROM {table}").fetchall()[0][0]
