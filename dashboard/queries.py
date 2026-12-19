"""All dashboard SQL. Works on DuckDB and Postgres via store.Db (`?` placeholders).

Aggregation happens in SQL so the app only pulls small result sets from Neon.
Times are NEM time (fixed UTC+10, no daylight saving). SETTLEMENTDATE marks the END of a
5-minute interval; weather rows mark the START of an hour, so demand is bucketed with
`settlement_ts - 5 minutes` before joining to weather.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta

import pandas as pd

SPIKE_THRESHOLD = 300.0  # $/MWh, used for the "price spikes" count


def _df(db, sql: str, params=None) -> pd.DataFrame:
    cur = db.execute(sql, params)
    cols = [d[0] for d in cur.description]
    return pd.DataFrame(cur.fetchall(), columns=cols)


def latest_ts(db) -> datetime | None:
    return db.execute("SELECT max(settlement_ts) FROM price_5min WHERE intervention = 0"
                      ).fetchall()[0][0]


def snapshot(db) -> pd.DataFrame:
    """Latest price/demand/solar/wind per region (+ latest temperature)."""
    snap = _df(db, """
        SELECT p.region, p.settlement_ts, p.rrp, d.total_demand_mw, d.solar_mw, d.wind_mw
        FROM price_5min p
        JOIN demand_5min d ON d.settlement_ts = p.settlement_ts AND d.region = p.region
                          AND d.intervention = p.intervention
        JOIN (SELECT region, max(settlement_ts) AS m FROM price_5min
              WHERE intervention = 0 GROUP BY region) l
          ON l.region = p.region AND l.m = p.settlement_ts
        WHERE p.intervention = 0 ORDER BY p.region""")
    temp = _df(db, """
        SELECT w.region, w.temperature_c FROM weather_hourly w
        JOIN (SELECT region, max(settlement_ts) AS m FROM weather_hourly GROUP BY region) l
          ON l.region = w.region AND l.m = w.settlement_ts""")
    return snap.merge(temp, on="region", how="left")


def recent_series(db, hours: int = 24) -> pd.DataFrame:
    end = latest_ts(db)
    if end is None:
        return pd.DataFrame(columns=["settlement_ts", "region", "rrp", "total_demand_mw"])
    return _df(db, """
        SELECT p.settlement_ts, p.region, p.rrp, d.total_demand_mw
        FROM price_5min p JOIN demand_5min d
          ON d.settlement_ts = p.settlement_ts AND d.region = p.region
         AND d.intervention = p.intervention
        WHERE p.intervention = 0 AND p.settlement_ts > ? ORDER BY p.settlement_ts""",
        [end - timedelta(hours=hours)])


def daily_prices(db, days: int = 90) -> pd.DataFrame:
    end = latest_ts(db)
    if end is None:
        return pd.DataFrame()
    return _df(db, f"""
        SELECT date_trunc('day', settlement_ts - interval '5 minutes') AS day, region,
               avg(rrp) AS avg_rrp, max(rrp) AS max_rrp, min(rrp) AS min_rrp,
               sum(CASE WHEN rrp > {SPIKE_THRESHOLD} THEN 1 ELSE 0 END) AS spike_intervals,
               sum(CASE WHEN rrp < 0 THEN 1 ELSE 0 END) AS negative_intervals
        FROM price_5min WHERE intervention = 0 AND settlement_ts > ?
        GROUP BY 1, 2 ORDER BY 1, 2""", [end - timedelta(days=days)])


def demand_vs_temperature(db, region: str) -> pd.DataFrame:
    """One row per hour: mean demand (MW) and temperature, with hour-of-day."""
    return _df(db, """
        WITH d AS (
          SELECT region, date_trunc('hour', settlement_ts - interval '5 minutes') AS hr,
                 avg(total_demand_mw) AS demand_mw
          FROM demand_5min WHERE intervention = 0 AND region = ? GROUP BY 1, 2)
        SELECT d.hr, extract(hour FROM d.hr) AS hour_of_day, w.temperature_c, d.demand_mw
        FROM d JOIN weather_hourly w ON w.region = d.region AND w.settlement_ts = d.hr
        ORDER BY d.hr""", [region])


def latest_quality(db) -> pd.DataFrame:
    return _df(db, """SELECT check_name, passed, severity, detail, run_ts FROM dq_results
                      WHERE run_ts = (SELECT max(run_ts) FROM dq_results) ORDER BY check_name""")


def recent_loads(db, n: int = 10) -> pd.DataFrame:
    return _df(db, "SELECT run_ts, source, price_rows FROM load_log ORDER BY run_ts DESC LIMIT "
                   + str(int(n)))


def table_stats(db) -> pd.DataFrame:
    rows = []
    for t in ("price_5min", "demand_5min", "weather_hourly"):
        n, lo, hi = db.execute(
            f"SELECT count(*), min(settlement_ts), max(settlement_ts) FROM {t}").fetchall()[0]
        rows.append({"table": t, "rows": n, "from": lo, "to": hi})
    return pd.DataFrame(rows)


# ---- app usage (insert-only for the dashboard role) ----

def hash_user(email: str) -> str:
    """Store only a hash so the database holds no email addresses."""
    return hashlib.sha256(email.strip().lower().encode()).hexdigest()[:16]


def log_visit(db, user_hash: str) -> None:
    db.execute("INSERT INTO app_visits (user_hash) VALUES (?)", [user_hash])
    db.commit()


def add_feedback(db, user_hash: str | None, rating: int, comment: str) -> None:
    db.execute("INSERT INTO app_feedback (user_hash, rating, comment) VALUES (?, ?, ?)",
               [user_hash, int(rating), comment[:1000]])
    db.commit()
