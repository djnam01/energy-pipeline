"""Parse AEMO's multi-table CSV ("MMS") format.

One file holds many tables. Row type in column 0:
  C = comment / file header+footer, I = column header for a table, D = data row.
Columns 1-2 name the table (e.g. DISPATCH, PRICE). We map each D row to the most
recent matching I row *by name*, so added/reordered columns in new AEMO schema
versions do not break us.
"""
from __future__ import annotations

import csv
import io
import zipfile
from collections.abc import Iterator

import polars as pl

# table -> columns we keep (all read as strings; typed in clean.py)
WANTED: dict[str, list[str]] = {
    "PRICE": ["SETTLEMENTDATE", "REGIONID", "INTERVENTION", "RRP", "ROP", "APCFLAG",
              "PRICE_STATUS", "LASTCHANGED"],
    "REGIONSUM": ["SETTLEMENTDATE", "REGIONID", "INTERVENTION", "TOTALDEMAND",
                  "AVAILABLEGENERATION", "DEMANDFORECAST", "NETINTERCHANGE",
                  "SS_SOLAR_CLEAREDMW", "SS_WIND_CLEAREDMW", "TOTALINTERMITTENTGENERATION",
                  "LASTCHANGED"],
}


def iter_csv_texts(blob: bytes, _depth: int = 0) -> Iterator[str]:
    """Yield CSV text from a zip (recursively: archive zips contain 5-minute zips)."""
    if _depth > 3:
        raise ValueError("zip nesting too deep")
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        for name in zf.namelist():
            data = zf.read(name)
            low = name.lower()
            if low.endswith(".zip"):
                yield from iter_csv_texts(data, _depth + 1)
            elif low.endswith(".csv"):
                yield data.decode("utf-8", errors="replace")


def parse_tables(text: str, group: str = "DISPATCH") -> dict[str, pl.DataFrame]:
    """Return {table_name: DataFrame of string columns} for tables in WANTED."""
    headers: dict[str, list[str]] = {}
    rows: dict[str, list[dict[str, str]]] = {t: [] for t in WANTED}
    for rec in csv.reader(io.StringIO(text)):
        if len(rec) < 4:
            continue
        kind, grp, table = rec[0], rec[1], rec[2]
        if grp != group or table not in WANTED:
            continue
        if kind == "I":
            headers[table] = rec[4:]
        elif kind == "D" and table in headers:
            hdr = headers[table]
            vals = rec[4:]
            if len(vals) != len(hdr):  # malformed row: skip, counted by caller via row totals
                continue
            row = dict(zip(hdr, vals, strict=True))
            rows[table].append({c: row.get(c, "") for c in WANTED[table]})
    return {
        t: pl.DataFrame(r, schema={c: pl.Utf8 for c in WANTED[t]}) if r
        else pl.DataFrame(schema={c: pl.Utf8 for c in WANTED[t]})
        for t, r in rows.items()
    }
