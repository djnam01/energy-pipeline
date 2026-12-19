"""energy CLI: `energy load-current`, `energy backfill --days 90`, `energy check`."""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timedelta

import httpx
import polars as pl

from . import clean, ingest, parse, quality, store, weather
from .quality import nem_now


def _process(blob: bytes) -> tuple[pl.DataFrame, pl.DataFrame]:
    prices, demand = [], []
    for text in parse.iter_csv_texts(blob):
        t = parse.parse_tables(text)
        prices.append(clean.clean_prices(t["PRICE"]))
        demand.append(clean.clean_demand(t["REGIONSUM"]))
    return (pl.concat(prices) if prices else pl.DataFrame(),
            pl.concat(demand) if demand else pl.DataFrame())


def _load_many(con, blobs: list[tuple[str, bytes]], source: str) -> None:
    """Parse all blobs, dedupe across them, then ONE upsert per table.
    Round trips to the database dominate runtime (esp. Neon from a distant runner),
    so batching matters far more than parsing speed."""
    prices, demand = [], []
    for _name, blob in blobs:
        p, d = _process(blob)
        if not p.is_empty():
            prices.append(p)
            demand.append(d)
    if not prices:
        print(f"{source}: nothing to load")
        return
    p, d = clean._dedupe(pl.concat(prices)), clean._dedupe(pl.concat(demand))
    np_, nd = store.upsert(con, "price_5min", p), store.upsert(con, "demand_5min", d)
    con.execute("INSERT INTO load_log (source, price_rows, demand_rows) VALUES (?, ?, ?)",
                [source, np_, nd])
    con.commit()
    print(f"loaded {source}: {len(blobs)} files, {np_} price rows, {nd} demand rows")


def load_current(con, client) -> None:
    files = ingest.list_current(client)
    last = store.max_ts(con)
    # Re-fetch a 1h overlap so late revisions are picked up; upsert makes this safe.
    cutoff = (last - timedelta(hours=1)) if last else datetime.min
    todo = {ts: u for ts, u in files.items() if ts > cutoff}
    print(f"{len(todo)}/{len(files)} current files to fetch")
    blobs = []
    for url in todo.values():
        try:
            blobs.append((url, ingest.get_bytes(client, url)))
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:  # rolled off the 2-day window since listing
                print(f"skip (404, rolled off window): {url.rsplit('/', 1)[-1]}")
                continue
            raise
    _load_many(con, blobs, "current")


def backfill(con, client, days: int) -> None:
    archive = ingest.list_archive(client)
    cutoff = (nem_now()).date() - timedelta(days=days)
    for d, url in archive.items():
        if d >= cutoff:
            _load_many(con, [(url, ingest.get_bytes(client, url))], url.rsplit("/", 1)[-1])


def load_weather(con, client, past_days: int = 92) -> None:
    df = weather.to_frame(weather.fetch(client, past_days), nem_now())
    n = store.upsert(con, "weather_hourly", df)
    con.execute("INSERT INTO load_log (source, price_rows, demand_rows) VALUES (?, ?, 0)",
                ["open-meteo", n])
    con.commit()
    print(f"loaded open-meteo: {n} weather rows")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="energy")
    ap.add_argument("--db", default="data/energy.duckdb",
                    help="DuckDB path, or 'postgres' to use $DATABASE_URL")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("load-current")
    bf = sub.add_parser("backfill")
    bf.add_argument("--days", type=int, default=90)
    wx = sub.add_parser("load-weather")
    wx.add_argument("--past-days", type=int, default=92)
    sub.add_parser("refresh", help="load-current + load-weather (3 days) + checks")
    sub.add_parser("check")
    args = ap.parse_args(argv)

    if not args.db.startswith(("postgres",)):
        os.makedirs(os.path.dirname(args.db) or ".", exist_ok=True)
    con = store.connect(args.db)
    with httpx.Client(headers=ingest.HEADERS, follow_redirects=True) as client:
        if args.cmd == "load-current":
            load_current(con, client)
        elif args.cmd == "refresh":
            load_current(con, client)
            load_weather(con, client, past_days=3)
        elif args.cmd == "load-weather":
            load_weather(con, client, args.past_days)
        elif args.cmd == "backfill":
            backfill(con, client, args.days)
    if args.cmd == "backfill":
        # Archive data lags ~2 days, so freshness checks are meaningless here.
        # `refresh` runs right after in the workflow and does the checking.
        return 0
    checks = quality.run_checks(con)
    quality.persist(con, checks)
    for c in checks:
        print(f"[{'PASS' if c.passed else c.severity.upper()}] {c.name}: {c.detail}")
    return 1 if quality.has_errors(checks) else 0


if __name__ == "__main__":
    sys.exit(main())
