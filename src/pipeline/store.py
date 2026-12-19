"""DuckDB storage with idempotent upserts. Re-running any load is safe."""
from __future__ import annotations

import duckdb
import polars as pl

SCHEMA = """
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
CREATE TABLE IF NOT EXISTS load_log (
  run_ts TIMESTAMP DEFAULT current_timestamp, source VARCHAR, price_rows INTEGER,
  demand_rows INTEGER);
"""


def connect(path: str = "data/energy.duckdb") -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(path)
    con.execute(SCHEMA)
    return con


def upsert(con: duckdb.DuckDBPyConnection, table: str, df: pl.DataFrame) -> int:
    """INSERT OR REPLACE keyed on the primary key. Returns rows offered."""
    if df.is_empty():
        return 0
    cols = ", ".join(df.columns)
    con.register("_incoming", df.to_arrow())
    try:
        con.execute(f"INSERT OR REPLACE INTO {table} ({cols}) SELECT {cols} FROM _incoming")
    finally:
        con.unregister("_incoming")
    return df.height


def max_ts(con: duckdb.DuckDBPyConnection, table: str = "price_5min"):
    return con.execute(f"SELECT max(settlement_ts) FROM {table}").fetchall()[0][0]
