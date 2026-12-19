"""Type casting + normalisation. Raw strings in, typed frames out.

Timestamps: AEMO uses NEM time = fixed UTC+10 (no daylight saving). We keep
`settlement_ts` as naive NEM time and add `ts_utc` for unambiguous joins.
SETTLEMENTDATE is the END of the 5-minute interval.
"""
from __future__ import annotations

import polars as pl

TS_FMT = "%Y/%m/%d %H:%M:%S"
NEM_OFFSET = pl.duration(hours=10)

PRICE_COLS = {"RRP": "rrp", "ROP": "rop"}
DEMAND_COLS = {
    "TOTALDEMAND": "total_demand_mw",
    "AVAILABLEGENERATION": "available_generation_mw",
    "DEMANDFORECAST": "demand_forecast_mw",
    "NETINTERCHANGE": "net_interchange_mw",
    "SS_SOLAR_CLEAREDMW": "solar_mw",
    "SS_WIND_CLEAREDMW": "wind_mw",
    "TOTALINTERMITTENTGENERATION": "intermittent_gen_mw",
}


def _base(df: pl.DataFrame) -> pl.DataFrame:
    return df.with_columns(
        settlement_ts=pl.col("SETTLEMENTDATE").str.strip_chars().str.to_datetime(
            TS_FMT, strict=False),
        region=pl.col("REGIONID").str.strip_chars(),
        intervention=pl.col("INTERVENTION").cast(pl.Int8, strict=False),
        last_changed=pl.col("LASTCHANGED").str.to_datetime(TS_FMT, strict=False),
    ).with_columns(ts_utc=pl.col("settlement_ts") - NEM_OFFSET)


def clean_prices(raw: pl.DataFrame) -> pl.DataFrame:
    df = _base(raw).with_columns(
        *[pl.col(k).cast(pl.Float64, strict=False).alias(v) for k, v in PRICE_COLS.items()],
        apc_flag=pl.col("APCFLAG").cast(pl.Int8, strict=False),
        price_status=pl.col("PRICE_STATUS").str.strip_chars(),
    )
    keep = ["settlement_ts", "ts_utc", "region", "intervention", *PRICE_COLS.values(),
            "apc_flag", "price_status", "last_changed"]
    return _dedupe(df.select(keep).drop_nulls(["settlement_ts", "region", "intervention"]))


def clean_demand(raw: pl.DataFrame) -> pl.DataFrame:
    df = _base(raw).with_columns(
        *[pl.col(k).cast(pl.Float64, strict=False).alias(v) for k, v in DEMAND_COLS.items()]
    )
    keep = ["settlement_ts", "ts_utc", "region", "intervention", *DEMAND_COLS.values(),
            "last_changed"]
    return _dedupe(df.select(keep).drop_nulls(["settlement_ts", "region", "intervention"]))


def _dedupe(df: pl.DataFrame) -> pl.DataFrame:
    """AEMO republishes intervals (revisions). Keep the latest by last_changed per key."""
    return (df.sort("last_changed", nulls_last=False)
              .unique(subset=["settlement_ts", "region", "intervention"], keep="last",
                      maintain_order=True))
