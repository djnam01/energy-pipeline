"""Dashboard tests: SQL on both backends + headless Streamlit smoke tests."""
import math
import sys
from datetime import datetime, timedelta
from pathlib import Path

import polars as pl
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))

import queries

from pipeline import store

REGIONS = ["NSW1", "QLD1", "SA1", "TAS1", "VIC1"]
END = datetime(2026, 12, 19, 12, 0)


def synthetic(db, days=3):
    """Deterministic data: price spike at one interval; demand rises with temperature."""
    n = days * 288
    ts = [END - timedelta(minutes=5 * i) for i in range(n)]
    rows_p, rows_d = [], []
    for r in REGIONS:
        for t in ts:
            spike = r == "VIC1" and t == END - timedelta(hours=2)
            rows_p.append((t, t - timedelta(hours=10), r, 0, 20000.0 if spike else 50.0,
                           50.0, 0, "FIRM", t))
            temp = 20 + 10 * math.sin(((t - timedelta(minutes=5)).hour - 8) / 24 * 6.283)
            rows_d.append((t, t - timedelta(hours=10), r, 0, 5000 + 100 * temp, 6000.0,
                           5000.0, 0.0, 300.0, 400.0, 700.0, t))
    store.upsert(db, "price_5min", pl.DataFrame(
        rows_p, orient="row", schema=["settlement_ts", "ts_utc", "region", "intervention", "rrp",
                                      "rop", "apc_flag", "price_status", "last_changed"]))
    store.upsert(db, "demand_5min", pl.DataFrame(
        rows_d, orient="row", schema=["settlement_ts", "ts_utc", "region", "intervention",
                                      "total_demand_mw", "available_generation_mw",
                                      "demand_forecast_mw", "net_interchange_mw", "solar_mw",
                                      "wind_mw", "intermittent_gen_mw", "last_changed"]))
    hours = sorted({t.replace(minute=0, second=0, microsecond=0) for t in ts})
    wx = [(h, h - timedelta(hours=10), r,
           20 + 10 * math.sin((h.hour - 8) / 24 * 6.283), 20.0, 0.0, 10.0)
          for r in REGIONS for h in hours]
    store.upsert(db, "weather_hourly", pl.DataFrame(
        wx, orient="row", schema=["settlement_ts", "ts_utc", "region", "temperature_c",
                                  "apparent_temp_c", "solar_radiation_wm2", "wind_speed_kmh"]))
    db.commit()


@pytest.fixture()
def db():
    d = store.connect(":memory:")
    synthetic(d)
    return d


def test_snapshot_has_all_regions_and_latest_values(db):
    s = queries.snapshot(db)
    assert sorted(s["region"]) == REGIONS
    assert (s["settlement_ts"] == END).all() and s["temperature_c"].notna().all()


def test_recent_series_covers_24h(db):
    s = queries.recent_series(db, 24)
    assert s["settlement_ts"].min() > END - timedelta(hours=24)
    assert len(s) == 24 * 12 * 5


def test_daily_prices_counts_spike(db):
    d = queries.daily_prices(db, 3)
    vic = d[d["region"] == "VIC1"]
    assert vic["spike_intervals"].sum() == 1 and vic["max_rrp"].max() == 20000.0
    assert d[d["region"] == "NSW1"]["spike_intervals"].sum() == 0


def test_demand_vs_temperature_join_aligns_hours(db):
    df = queries.demand_vs_temperature(db, "SA1")
    assert df["temperature_c"].notna().all() and len(df) > 60
    # demand was built as 5000 + 100*temp, so they must correlate perfectly
    assert df["demand_mw"].corr(df["temperature_c"]) > 0.99


def test_band_table_groups_and_counts(db):
    from views.weather import band_table
    df = queries.demand_vs_temperature(db, "SA1")
    t = band_table(df, range(24))
    assert t["hours"].sum() == len(df) and t["mean_demand_mw"].is_monotonic_increasing


def test_hash_user_is_stable_and_not_email():
    h = queries.hash_user(" A@b.com ")
    assert h == queries.hash_user("a@b.com") and "@" not in h and len(h) == 16


def test_visit_and_feedback_roundtrip(db):
    queries.log_visit(db, "abc")
    queries.add_feedback(db, "abc", 5, "x" * 2000)
    assert db.execute("SELECT count(DISTINCT user_hash) FROM app_visits").fetchall()[0][0] == 1
    assert len(db.execute("SELECT comment FROM app_feedback").fetchall()[0][0]) == 1000


def test_empty_database_does_not_crash():
    d = store.connect(":memory:")
    assert queries.snapshot(d).empty and queries.recent_series(d).empty
    assert queries.daily_prices(d).empty and queries.latest_quality(d).empty


# ---- headless Streamlit ----

@pytest.fixture()
def app_db(tmp_path, monkeypatch):
    path = str(tmp_path / "dash.duckdb")
    d = store.connect(path)
    synthetic(d)
    d.execute("INSERT INTO dq_results VALUES (?, 'fresh', true, 'error', 'ok')",
              [datetime(2026, 12, 19, 2, 0)])
    d.execute("INSERT INTO load_log (source, price_rows, demand_rows) VALUES ('x', 5, 5)")
    d.commit()
    d.close()
    import streamlit as st
    st.cache_resource.clear()  # app caches its DB connection process-wide
    st.cache_data.clear()
    monkeypatch.setenv("DASHBOARD_DB", path)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    return path


PAGES = ["market", "history", "weather", "health", "feedback"]


def view_app(name):
    """Headless app that renders a single view module, as app.py's navigation would."""
    from streamlit.testing.v1 import AppTest
    lines = ["import sys",
             f"sys.path.insert(0, {str(ROOT)!r})",
             f"sys.path.insert(0, {str(ROOT / 'dashboard')!r})",
             f"from views import {name}",
             f"{name}.render()"]
    return AppTest.from_string("\n".join(lines), default_timeout=60)


@pytest.mark.parametrize("page", PAGES)
def test_each_page_renders_without_exception(app_db, page):
    at = view_app(page)
    at.run()
    assert not at.exception, at.exception
    assert at.title


def test_app_entrypoint_renders_default_page(app_db):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "dashboard" / "app.py"), default_timeout=60)
    at.run()
    assert not at.exception, at.exception


def test_market_page_shows_one_metric_per_region(app_db):
    at = view_app("market")
    at.run()
    assert len(at.metric) == 5


def test_feedback_submission_is_stored(app_db):
    import data
    at = view_app("feedback")
    at.run()
    at.text_area[0].set_value("nice")
    at.button[0].click().run()
    assert not at.exception, at.exception
    assert at.success, "expected success message"
    # same process-wide cached connection the app used (DuckDB forbids a 2nd config)
    assert data.db().execute("SELECT count(*) FROM app_feedback WHERE comment='nice'"
                             ).fetchall()[0][0] == 1


def test_auth_gate_blocks_anonymous_visitors(app_db):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "dashboard" / "app.py"), default_timeout=60)
    at.secrets["auth"] = {"redirect_uri": "http://x/oauth2callback", "cookie_secret": "s",
                          "client_id": "id", "client_secret": "secret",
                          "server_metadata_url": "http://x/.well-known/openid-configuration"}
    at.run()
    assert not at.exception, at.exception
    assert [b.label for b in at.button] == ["Sign in with Google"]
    assert len(at.metric) == 0  # no market data leaked before login


def test_open_mode_counts_one_anonymous_session_per_visit(app_db):
    import data
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "dashboard" / "app.py"), default_timeout=60)
    at.run()
    at.run()  # a rerun inside the same session must not log again
    assert not at.exception, at.exception
    rows = data.db().execute("SELECT user_hash FROM app_visits").fetchall()
    assert len(rows) == 1 and rows[0][0].startswith("anon-")
