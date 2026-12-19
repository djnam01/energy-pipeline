"""Download from NEMweb with retries. Pure I/O; parsing lives in parse.py."""
from __future__ import annotations

import re
import time
from datetime import date, datetime

import httpx

BASE = "https://www.nemweb.com.au"
CURRENT = f"{BASE}/Reports/CURRENT/DispatchIS_Reports/"
ARCHIVE = f"{BASE}/Reports/ARCHIVE/DispatchIS_Reports/"
HEADERS = {"User-Agent": "energy-pipeline-portfolio/0.1 (personal project)"}

CURRENT_RE = re.compile(r"PUBLIC_DISPATCHIS_(\d{12})_\d+\.zip")
ARCHIVE_RE = re.compile(r"PUBLIC_DISPATCHIS_(\d{8})\.zip")


def get_bytes(client: httpx.Client, url: str, retries: int = 4) -> bytes:
    """GET with exponential backoff on network errors, 429 and 5xx."""
    delay = 1.0
    for attempt in range(retries + 1):
        try:
            r = client.get(url, timeout=60)
            if r.status_code == 429 or r.status_code >= 500:
                raise httpx.HTTPStatusError("retryable", request=r.request, response=r)
            r.raise_for_status()
            return r.content
        except (httpx.TransportError, httpx.HTTPStatusError):
            if attempt == retries:
                raise
            time.sleep(delay)
            delay *= 2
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
