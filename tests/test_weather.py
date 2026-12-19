from datetime import datetime

from pipeline import quality, store, weather

NOW = datetime(2026, 12, 19, 14, 20)


def payload(times, temps, region="VIC1"):
    n = len(times)
    return [{"region": region, "hourly": {
        "time": times, "temperature_2m": temps, "apparent_temperature": temps,
        "shortwave_radiation": [0.0] * n, "wind_speed_10m": [10.0] * n}}]


def test_to_frame_drops_future_hours_and_null_temps():
    p = payload(["2026-12-19T13:00", "2026-12-19T14:00", "2026-12-19T15:00", "2026-12-19T12:00"],
                [20.0, 21.0, 22.0, None])
    df = weather.to_frame(p, NOW)
    assert df["settlement_ts"].to_list() == [datetime(2026, 12, 19, 13), datetime(2026, 12, 19, 14)]


def test_to_frame_utc_offset_is_ten_hours():
    df = weather.to_frame(payload(["2026-12-19T10:00"], [18.0]), NOW)
    assert df["ts_utc"][0] == datetime(2026, 12, 19, 0, 0)


def test_to_frame_empty_payload_ok():
    assert weather.to_frame([], NOW).is_empty()


def test_fetch_requests_all_regions_and_validates_count(httpx_mock):
    import httpx
    import pytest

    httpx_mock.add_response(json=payload(["2026-12-19T10:00"], [18.0]))  # only 1 of 5
    with httpx.Client() as c, pytest.raises(ValueError):
        weather.fetch(c)


def test_upsert_weather_idempotent():
    con = store.connect(":memory:")
    df = weather.to_frame(payload(["2026-12-19T10:00"], [18.0]), NOW)
    store.upsert(con, "weather_hourly", df)
    store.upsert(con, "weather_hourly", df)
    assert con.execute("SELECT count(*) FROM weather_hourly").fetchall()[0][0] == 1


def test_weather_quality_flags_impossible_temperature():
    con = store.connect(":memory:")
    # need price rows so the main checks proceed
    from test_pipeline import load_fixture
    load_fixture(con)
    df = weather.to_frame(payload(["2026-12-19T13:00"], [99.0]), NOW)
    store.upsert(con, "weather_hourly", df)
    failed = {c.name for c in quality.run_checks(con, now_nem=NOW) if not c.passed}
    assert "temp_in_range" in failed

