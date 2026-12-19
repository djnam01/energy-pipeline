import pytest


@pytest.fixture(autouse=True)
def _never_touch_real_databases(monkeypatch):
    """Tests must not reach Neon even if a local secrets file or DATABASE_URL exists."""
    monkeypatch.setenv("DASHBOARD_DB", ":memory:")
    monkeypatch.delenv("DATABASE_URL", raising=False)
