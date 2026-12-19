"""Download from NEMweb with retries. Pure I/O; parsing lives in parse.py."""
from __future__ import annotations

import re
import time
from datetime import date, datetime

import httpx

BASE = "https://www.nemweb.com.au"
CURRENT = f"{BASE}/Reports/CURRENT/DispatchIS_Reports/"
ARCHIVE = f"{BASE}/Reports/ARCHIVE/DispatchIS_Reports/"
# NEMweb answers bursts with 403 as well as 429, so both are treated as transient.
RETRYABLE = {403, 429}
HEADERS = {"User-Agent": "energy-pipeline-portfolio/0.1 (personal project)"}

CURRENT_RE = re.compile(r"PUBLIC_DISPATCHIS_(\d{12})_\d+\.zip")
ARCHIVE_RE = re.compile(r"PUBLIC_DISPATCHIS_(\d{8})\.zip")


MIN_GAP_S = 0.25  # politeness: at most ~4 requests/second to NEMweb
_last_request = 0.0


def _pace() -> None:
    global _last_request
    wait = MIN_GAP_S - (time.monotonic() - _last_request)
    if wait > 0:
        time.sleep(wait)
    _last_request = time.monotonic()


def get_bytes(client: httpx.Client, url: str, retries: int = 6) -> bytes:
    """GET with pacing and exponential backoff (capped) on network errors, 403/429, 5xx.
    Honours Retry-After when the server sends it."""
    delay = 1.0
    for attempt in range(retries + 1):
        retry_after = None
        _pace()
        try:
            r = client.get(url, timeout=60)
        except httpx.TransportError:
            if attempt == retries:
                raise
        else:
            if r.status_code not in RETRYABLE and r.status_code < 500:
                r.raise_for_status()  # other 4xx (e.g. 404) are permanent: raise, no retry
                return r.content
            if attempt == retries:
                r.raise_for_status()
            ra = r.headers.get("Retry-After", "")
            retry_after = float(ra) if ra.isdigit() else None
        time.sleep(min(retry_after or delay, 60))
        delay = min(delay * 2, 30)
    raise AssertionError("unreachable")


def list_current(client: httpx.Client) -> dict[datetime, str]:
    """{interval_end_nem_time: url} for the rolling ~2 days of 5-minute files."""
    html = get_bytes(client, CURRENT).decode("utf-8", errors="replace")
    out = {}
    for name in sorted(set(re.findall(r"PUBLIC_DISPATCHIS_\d{12}_\d+\.zip", html))):
        m = CURRENT_RE.fullmatch(name)
        out[datetime.strptime(m.group(1), "%Y%m%d%H%M")] = CURRENT + name
    return out


def list_archive(client: httpx.Client) -> dict[date, str]:
    html = get_bytes(client, ARCHIVE).decode("utf-8", errors="replace")
    return {
        datetime.strptime(d, "%Y%m%d").date(): f"{ARCHIVE}PUBLIC_DISPATCHIS_{d}.zip"
        for d in sorted(set(ARCHIVE_RE.findall(html)))
    }
