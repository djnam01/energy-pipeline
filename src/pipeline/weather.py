"""Hourly weather per NEM region from Open-Meteo (no API key).

Each region is represented by its capital city, which is where most demand sits.
We request timezone=Australia/Brisbane (fixed UTC+10, no DST) so timestamps are
already in NEM time and join directly to settlement_ts.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import httpx
import polars as pl

URL = "https://api.open-meteo.com/v1/forecast"
# region -> (city, lat, lon)
CITIES = {
    "NSW1": ("Sydney", -33.87, 151.21),
    "QLD1": ("Brisbane", -27.47, 153.03),
    "SA1": ("Adelaide", -34.93, 138.60),
    "TAS1": ("Hobart", -42.88, 147.33),
    "VIC1": ("Melbourne", -37.81, 144.96),
}
VARS = {
    "temperature_2m": "temperature_c",
    "apparent_temperature": "apparent_temp_c",
    "shortwave_radiation": "solar_radiation_wm2",
    "wind_speed_10m": "wind_speed_kmh",
}
SCHEMA = {"settlement_ts": pl.Datetime, "region": pl.Utf8, **{v: pl.Float64 for v in VARS.values()}}


def fetch(client: httpx.Client, past_days: int = 92) -> list[dict]:
    """One request for all regions. past_days max is 92 on this endpoint."""
    regions = list(CITIES)
    params = {
        "latitude": ",".join(str(CITIES[r][1]) for r in regions),
        "longitude": ",".join(str(CITIES[r][2]) for r in regions),
        "hourly": ",".join(VARS),
        "past_days": past_days,
        "forecast_days": 1,
        "timezone": "Australia/Brisbane",
    }
    r = client.get(URL, params=params, timeout=60)
    r.raise_for_status()
    payload = r.json()
    payload = payload if isinstance(payload, list) else [payload]
    if len(payload) != len(regions):
        raise ValueError(f"expected {len(regions)} locations, got {len(payload)}")
    return [{"region": reg, **p} for reg, p in zip(regions, payload, strict=True)]


def to_frame(payload: list[dict], now_nem: datetime) -> pl.DataFrame:
    """Flatten API payload; drop future hours (forecast) and rows with no temperature."""
    frames = []
    for loc in payload:
        h = loc["hourly"]
        n = len(h["time"])
        frames.append(pl.DataFrame({
            "settlement_ts": h["time"],
            "region": [loc["region"]] * n,
            **{v: h.get(k, [None] * n) for k, v in VARS.items()},
        }, schema={"settlement_ts": pl.Utf8, "region": pl.Utf8,
                   **{v: pl.Float64 for v in VARS.values()}}))
    if not frames:
        return pl.DataFrame(schema=SCHEMA)
    df = pl.concat(frames).with_columns(
        pl.col("settlement_ts").str.to_datetime("%Y-%m-%dT%H:%M", strict=False))
    return df.filter(
        pl.col("settlement_ts").is_not_null()
        & pl.col("temperature_c").is_not_null()
        & (pl.col("settlement_ts") <= now_nem.replace(minute=0, second=0, microsecond=0))
    ).with_columns(ts_utc=pl.col("settlement_ts") - timedelta(hours=10))
