# NEMweb spike (2026-12-19)
- CURRENT/DispatchIS_Reports: ~576 zips = rolling 2 days, one zip per 5 min. Name: PUBLIC_DISPATCHIS_<yyyymmddHHMM>_<seq>.zip
- ARCHIVE/DispatchIS_Reports: daily zips (PUBLIC_DISPATCHIS_<yyyymmdd>.zip) from 2025-12-08 onward = ~1yr backfill. Nested 5-min zips inside.
- Each CSV is multi-table: rows tagged I (header) / D (data) / C (comment); tables of interest: DISPATCH.PRICE (RRP per region) and DISPATCH.REGIONSUM (TOTALDEMAND etc.).
- Mess to handle: different column counts per table version, blank fields, INTERVENTION flag (0/1 duplicates), settlement time is NEM time (AEST, UTC+10, no DST), non-UTF quirks.
- Open-Meteo works without key; use timezone Australia/Brisbane to align to NEM time.
