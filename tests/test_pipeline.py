import re
from datetime import datetime, timedelta
from pathlib import Path

import polars as pl

from pipeline import clean, parse, quality, store

FIX = Path(__file__).parent / "fixtures" / "dispatchis_sample.csv"


def tables():
    return parse.parse_tables(FIX.read_text())


def test_parse_finds_all_regions():
    t = tables()
    assert set(t["PRICE"]["REGIONID"]) == {"NSW1", "QLD1", "SA1", "TAS1", "VIC1"}
    assert t["REGIONSUM"].height == 5


def test_parse_ignores_other_tables_and_comments():
    assert set(tables()) == {"PRICE", "REGIONSUM"}


def test_parse_maps_by_header_name_not_position():
    text = (
        "I,DISPATCH,PRICE,5,REGIONID,SETTLEMENTDATE,INTERVENTION,RRP\n"  # reordered cols
        "D,DISPATCH,PRICE,5,VIC1,2026/01/01 00:05:00,0,55.5\n"
    )
    df = parse.parse_tables(text)["PRICE"]
    assert df["REGIONID"][0] == "VIC1" and df["RRP"][0] == "55.5"
    assert df["ROP"][0] == ""  # missing column filled, not crashed


def test_parse_skips_malformed_rows():
    text = ("I,DISPATCH,PRICE,5,SETTLEMENTDATE,REGIONID,INTERVENTION,RRP\n"
            "D,DISPATCH,PRICE,5,2026/01/01 00:05:00,VIC1,0\n")  # one field short
    assert parse.parse_tables(text)["PRICE"].is_empty()


def test_clean_types_and_utc_conversion():
    p = clean.clean_prices(tables()["PRICE"])
    vic = p.filter(pl.col("region") == "VIC1").row(0, named=True)
    assert vic["rrp"] == -24.93
    assert vic["settlement_ts"] == datetime(2026, 12, 19, 14, 10)
    assert vic["ts_utc"] == datetime(2026, 12, 19, 4, 10)  # NEM time is UTC+10


def test_clean_blank_becomes_null_not_error():
    raw = pl.DataFrame({"SETTLEMENTDATE": ["2026/01/01 00:05:00"], "REGIONID": ["SA1"],
                        "INTERVENTION": ["0"], "RRP": [""], "ROP": ["x"], "APCFLAG": ["0"],
                        "PRICE_STATUS": ["FIRM"], "LASTCHANGED": ["2026/01/01 00:00:03"]})
    p = clean.clean_prices(raw)
    assert p["rrp"][0] is None and p["rop"][0] is None


def test_clean_drops_unparseable_timestamps():
    raw = pl.DataFrame({"SETTLEMENTDATE": ["garbage"], "REGIONID": ["SA1"],
                        "INTERVENTION": ["0"], "RRP": ["1"], "ROP": ["1"], "APCFLAG": ["0"],
                        "PRICE_STATUS": ["FIRM"], "LASTCHANGED": [""]})
    assert clean.clean_prices(raw).is_empty()


def test_dedupe_keeps_latest_revision():
    raw = pl.DataFrame({"SETTLEMENTDATE": ["2026/01/01 00:05:00"] * 2, "REGIONID": ["SA1"] * 2,
                        "INTERVENTION": ["0"] * 2, "RRP": ["10", "99"], "ROP": ["10", "99"],
                        "APCFLAG": ["0"] * 2, "PRICE_STATUS": ["FIRM"] * 2,
                        "LASTCHANGED": ["2026/01/01 00:05:10", "2026/01/01 00:20:00"]})
    p = clean.clean_prices(raw)
    assert p.height == 1 and p["rrp"][0] == 99.0


def mem():
    return store.connect(":memory:")


def load_fixture(con):
    t = tables()
    store.upsert(con, "price_5min", clean.clean_prices(t["PRICE"]))
    store.upsert(con, "demand_5min", clean.clean_demand(t["REGIONSUM"]))


def test_upsert_is_idempotent():
    con = mem()
    load_fixture(con)
    load_fixture(con)
    assert con.execute("SELECT count(*) FROM price_5min").fetchone()[0] == 5


def test_upsert_replaces_revised_value():
    con = mem()
    load_fixture(con)
    p = clean.clean_prices(tables()["PRICE"]).with_columns(rrp=pl.lit(123.0))
    store.upsert(con, "price_5min", p)
    assert con.execute("SELECT DISTINCT rrp FROM price_5min").fetchall() == [(123.0,)]


NOW = datetime(2026, 12, 19, 14, 15)


def failed(checks):
    return {c.name for c in checks if not c.passed}


def test_quality_passes_on_good_data():
    con = mem()
    load_fixture(con)
    wx = pl.DataFrame({"settlement_ts": [datetime(2026, 12, 19, 14)] * 5,
                       "ts_utc": [datetime(2026, 12, 19, 4)] * 5,
                       "region": ["NSW1", "QLD1", "SA1", "TAS1", "VIC1"],
                       "temperature_c": [20.0] * 5, "apparent_temp_c": [20.0] * 5,
                       "solar_radiation_wm2": [0.0] * 5, "wind_speed_kmh": [5.0] * 5})
    store.upsert(con, "weather_hourly", wx)
    assert failed(quality.run_checks(con, now_nem=NOW)) == set()


def test_quality_detects_stale_data():
    con = mem()
    load_fixture(con)
    assert "fresh" in failed(quality.run_checks(con, now_nem=NOW + timedelta(hours=3)))


def test_quality_detects_out_of_range_price():
    con = mem()
    load_fixture(con)
    con.execute("UPDATE price_5min SET rrp = 999999 WHERE region = 'SA1'")
    assert "price_in_range" in failed(quality.run_checks(con, now_nem=NOW))


def test_quality_detects_missing_region():
    con = mem()
    load_fixture(con)
    con.execute("DELETE FROM price_5min WHERE region = 'TAS1'")
    assert "all_regions_present" in failed(quality.run_checks(con, now_nem=NOW))


def test_quality_detects_gap():
    con = mem()
    load_fixture(con)
    base = clean.clean_prices(tables()["PRICE"])
    later = base.with_columns(settlement_ts=pl.col("settlement_ts") + timedelta(minutes=20),
                              ts_utc=pl.col("ts_utc") + timedelta(minutes=20))
    store.upsert(con, "price_5min", later)  # 3 intervals missing in between
    checks = {c.name: c for c in quality.run_checks(con, now_nem=NOW + timedelta(minutes=20))}
    assert not checks["no_interval_gaps"].passed and "3" in checks["no_interval_gaps"].detail


def test_quality_empty_db_is_error():
    assert quality.has_errors(quality.run_checks(mem(), now_nem=NOW))



def test_load_current_skips_file_that_rolled_off(httpx_mock):
    import httpx

    from pipeline import cli, ingest

    listing = ('<A HREF="/x/PUBLIC_DISPATCHIS_202612191400_0000000000000001.zip">'
               '<A HREF="/x/PUBLIC_DISPATCHIS_202612191405_0000000000000002.zip">')
    httpx_mock.add_response(url=ingest.CURRENT, content=listing.encode())
    httpx_mock.add_response(url=re.compile(r".*\.zip$"), status_code=404, is_reusable=True)
    con = store.connect(":memory:")
    with httpx.Client() as client:
        cli.load_current(con, client)  # must not raise
    assert con.execute("SELECT count(*) FROM price_5min").fetchall()[0][0] == 0


def test_get_bytes_retries_5xx_but_not_404(httpx_mock, monkeypatch):
    import httpx
    import pytest

    from pipeline import ingest

    monkeypatch.setattr(ingest.time, "sleep", lambda s: None)
    monkeypatch.setattr(ingest, "MIN_GAP_S", 0)
    httpx_mock.add_response(url="https://x/a", status_code=503)
    httpx_mock.add_response(url="https://x/a", status_code=403)  # NEMweb burst throttling
    httpx_mock.add_response(url="https://x/a", content=b"ok")
    httpx_mock.add_response(url="https://x/b", status_code=404)
    with httpx.Client() as c:
        assert ingest.get_bytes(c, "https://x/a") == b"ok"  # retried once
        with pytest.raises(httpx.HTTPStatusError):
            ingest.get_bytes(c, "https://x/b")
    assert len(httpx_mock.get_requests(url="https://x/b")) == 1  # no retry on 404


def test_backfill_command_does_not_fail_on_stale_data(monkeypatch, tmp_path):
    """Regression: backfill loads archive data that is ~2 days old; it must exit 0."""
    from pipeline import cli

    monkeypatch.setattr(cli, "backfill", lambda con, client, days: None)
    assert cli.main(["--db", str(tmp_path / "t.duckdb"), "backfill", "--days", "1"]) == 0
    assert cli.main(["--db", str(tmp_path / "t.duckdb"), "check"]) == 1  # empty DB still errors


def test_quality_allows_small_negative_demand_but_flags_corruption():
    """Regression: SA demand legitimately dips below 0 (seen to -238 MW); that failed
    the scheduled refresh for a week. Real negatives pass, absurd values still fail."""
    con = mem()
    load_fixture(con)
    wx = pl.DataFrame({"settlement_ts": [datetime(2026, 12, 19, 14)] * 5,
                       "ts_utc": [datetime(2026, 12, 19, 4)] * 5,
                       "region": ["NSW1", "QLD1", "SA1", "TAS1", "VIC1"],
                       "temperature_c": [20.0] * 5, "apparent_temp_c": [20.0] * 5,
                       "solar_radiation_wm2": [0.0] * 5, "wind_speed_kmh": [5.0] * 5})
    store.upsert(con, "weather_hourly", wx)
    con.execute("UPDATE demand_5min SET total_demand_mw = -238 WHERE region = 'SA1'")
    assert "demand_in_range" not in failed(quality.run_checks(con, now_nem=NOW))
    con.execute("UPDATE demand_5min SET total_demand_mw = -5000 WHERE region = 'SA1'")
    assert "demand_in_range" in failed(quality.run_checks(con, now_nem=NOW))
