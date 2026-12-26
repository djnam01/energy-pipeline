"""Data-quality checks. Each returns a Check; failures of severity 'error' fail the run."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import duckdb


def utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def nem_now() -> datetime:
    """Current NEM time (fixed UTC+10), naive."""
    return utc_now() + timedelta(hours=10)


REGIONS = {"NSW1", "QLD1", "SA1", "TAS1", "VIC1"}
# Market price floor is -$1000/MWh; cap is ~$20k, so 30k flags corruption not spikes.
RRP_MIN, RRP_MAX = -1000.0, 30000.0
# MW, per region. The floor is negative on purpose: AEMO's TOTALDEMAND (scheduled +
# semi-scheduled demand) goes slightly negative in SA when non-scheduled solar exceeds
# demand (observed down to -238 MW). -1000 still catches sign errors and corruption.
DEMAND_MIN, DEMAND_MAX = -1000.0, 20000.0
FRESHNESS_LIMIT = timedelta(minutes=45)


@dataclass
class Check:
    name: str
    passed: bool
    severity: str  # 'error' | 'warn'
    detail: str


def _scalar(con, sql, *args):  # con: store.Db
    return con.execute(sql, list(args)).fetchall()[0][0]


def run_checks(con: duckdb.DuckDBPyConnection, now_nem: datetime | None = None,
               window_days: int = 7) -> list[Check]:
    """Checks run over the trailing `window_days` of stored data."""
    now_nem = now_nem or (nem_now())
    since = now_nem - timedelta(days=window_days)
    out: list[Check] = []

    n = _scalar(con, "SELECT count(*) FROM price_5min WHERE settlement_ts >= ?", since)
    out.append(Check("non_empty", n > 0, "error", f"{n} price rows in window"))
    if n == 0:
        return out

    nulls = _scalar(con, "SELECT count(*) FROM price_5min WHERE rrp IS NULL "
                         "AND settlement_ts >= ?", since)
    out.append(Check("price_not_null", nulls == 0, "error", f"{nulls} null RRP"))

    bad = _scalar(con, "SELECT count(*) FROM price_5min WHERE settlement_ts >= ? AND "
                       "(rrp < ? OR rrp > ?)", since, RRP_MIN, RRP_MAX)
    out.append(Check("price_in_range", bad == 0, "error",
                     f"{bad} rows outside [{RRP_MIN}, {RRP_MAX}]"))

    bad = _scalar(con, "SELECT count(*) FROM demand_5min WHERE settlement_ts >= ? AND "
                       "(total_demand_mw < ? OR total_demand_mw > ?)", since,
                  DEMAND_MIN, DEMAND_MAX)
    out.append(Check("demand_in_range", bad == 0, "error", f"{bad} rows outside range"))

    # Gaps: per region, expect one non-intervention row every 5 minutes.
    gaps = con.execute("""
        SELECT region, count(*) AS have,
               (extract(epoch FROM max(settlement_ts)) - extract(epoch FROM min(settlement_ts)))
                 / 300 + 1 AS expected
        FROM price_5min WHERE intervention = 0 AND settlement_ts >= ? GROUP BY region
    """, [since]).fetchall()
    missing = {r: int(e - h) for r, h, e in gaps if e - h > 0}
    out.append(Check("no_interval_gaps", not missing, "warn",
                     f"missing intervals by region: {missing}" if missing else "none"))

    seen = {r for r, *_ in gaps}
    out.append(Check("all_regions_present", REGIONS <= seen, "error",
                     f"missing regions: {sorted(REGIONS - seen)}" if REGIONS - seen else "5/5"))

    # Price rows without matching demand row (join integrity).
    orphans = _scalar(con, """SELECT count(*) FROM price_5min p LEFT JOIN demand_5min d
        USING (settlement_ts, region, intervention)
        WHERE p.settlement_ts >= ? AND d.region IS NULL""", since)
    out.append(Check("price_demand_aligned", orphans == 0, "warn", f"{orphans} orphan price rows"))

    out.extend(_weather_checks(con, now_nem, since))

    latest = _scalar(con, "SELECT max(settlement_ts) FROM price_5min")
    age = now_nem - latest
    out.append(Check("fresh", age <= FRESHNESS_LIMIT, "error",
                     f"latest interval {latest}, age {age}"))
    return out


TEMP_MIN, TEMP_MAX = -15.0, 55.0
WEATHER_FRESHNESS = timedelta(hours=6)


def _weather_checks(con, now_nem: datetime, since: datetime) -> list[Check]:
    n = _scalar(con, "SELECT count(*) FROM weather_hourly WHERE settlement_ts >= ?", since)
    if n == 0:
        return [Check("weather_present", False, "warn", "no weather rows in window")]
    out = [Check("weather_present", True, "warn", f"{n} rows")]
    bad = _scalar(con, "SELECT count(*) FROM weather_hourly WHERE settlement_ts >= ? AND "
                       "(temperature_c < ? OR temperature_c > ?)", since, TEMP_MIN, TEMP_MAX)
    out.append(Check("temp_in_range", bad == 0, "error", f"{bad} rows outside range"))
    regions = _scalar(con, "SELECT count(DISTINCT region) FROM weather_hourly "
                           "WHERE settlement_ts >= ?", since)
    out.append(Check("weather_all_regions", regions == len(REGIONS), "warn",
                     f"{regions}/{len(REGIONS)} regions"))
    latest = _scalar(con, "SELECT max(settlement_ts) FROM weather_hourly")
    age = now_nem - latest
    out.append(Check("weather_fresh", age <= WEATHER_FRESHNESS, "warn",
                     f"latest {latest}, age {age}"))
    return out


def persist(con: duckdb.DuckDBPyConnection, checks: list[Check]) -> None:
    now = utc_now()
    con.executemany("INSERT INTO dq_results VALUES (?, ?, ?, ?, ?)",
                    [(now, c.name, c.passed, c.severity, c.detail) for c in checks])


def has_errors(checks: list[Check]) -> bool:
    return any(not c.passed and c.severity == "error" for c in checks)
