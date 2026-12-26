# Australian Electricity Market Pipeline & Dashboard

**Live dashboard: https://energy-pipeline-ssuuzg86amkpj5crmezcn9.streamlit.app/**
(free hosting: if nobody has visited recently, the first load takes a few seconds)

![Market now](docs/images/dashboard_market.png)

## Outline

Electricity prices in Australia change every five minutes and can swing from below zero to over $20,000 per megawatt-hour, but the raw data is published as a stream of messy files that are hard for anyone to use. I built an automated system that collects this data from the national market operator (AEMO), along with weather data, cleans it, checks it for errors, and stores it in a database. It refreshes itself automatically every few hours without anyone touching it, and it currently holds three months of history across five regions (about 130,000 price readings per table). A public dashboard shows live prices, price spikes over time, and how weather affects demand. For example, Victorians use more electricity on both very cold and very hot days. Automated tests and 12 data-quality checks catch bad data before anyone sees it.

## What it does

- **Ingests** AEMO NEMweb 5-minute dispatch files (price, demand, solar, wind) for all five NEM regions, plus hourly weather from Open-Meteo.
- **Cleans** a multi-table CSV format with ~70-130 columns per table, blank fields, revisions and an intervention flag.
- **Stores** everything in Postgres (Neon) using idempotent upserts, so any run can be repeated safely.
- **Validates** every run with 12 data-quality checks (nulls, ranges, gaps, missing regions, freshness, join integrity).
- **Refreshes** on a GitHub Actions schedule (requested every 30 minutes; in practice every ~3-10 hours on GitHub's free tier, see Learnings) and can backfill history from AEMO's archive.
- **Serves** a Streamlit dashboard through a read-only database role, with optional Google sign-in and an in-app feedback form.

| | |
|---|---|
| ![Weather and demand](docs/images/dashboard_weather.png) | ![Price history](docs/images/dashboard_history.png) |
| ![Pipeline health](docs/images/dashboard_health.png) | |

## Architecture

```mermaid
flowchart LR
    A[AEMO NEMweb<br/>5-min dispatch zips] --> P
    W[Open-Meteo<br/>hourly weather] --> P
    subgraph GH[GitHub Actions - scheduled]
        P[fetch with pacing + retries] --> C[parse + clean<br/>Polars]
        C --> U[batched upsert]
        U --> Q[12 data-quality checks]
    end
    U --> DB[(Neon Postgres)]
    Q --> DB
    DB -->|read-only role| S[Streamlit dashboard]
    S -->|insert-only| DB
    S --> V[Visitors]
    CI[CI: ruff + pytest<br/>incl. Postgres service] -.-> GH
```

**Data flow.** `ingest.py` downloads files (paced, with backoff for transient errors) -> `parse.py` reads AEMO's `C/I/D` multi-table format by column name, not position -> `clean.py` types the values, converts times and keeps the latest revision of each interval -> `store.py` upserts into DuckDB (local/tests) or Postgres (production) behind one interface -> `quality.py` runs the checks and stores results, which the dashboard's health page reads.

## Design decisions

| Decision | Why | Cost / what I gave up |
|---|---|---|
| **GitHub Actions cron** instead of Airflow/Dagster | Free, nothing to host, easy to explain | Schedules are best-effort: observed every ~3-10 hours, not the 30 minutes requested, with no retry or backfill UI |
| **One interface, two databases** (DuckDB + Postgres) | Fast tests and local dev, real Postgres in production, CI runs the same tests on both | Two SQL dialects to keep compatible (`INSERT OR REPLACE` vs `ON CONFLICT`, type names) |
| **Idempotent upserts on primary key** | Re-running or overlapping loads can never duplicate data, so catching up after a long gap is safe | Slightly slower than plain inserts |
| **Parse by column name** | AEMO adds and reorders columns between schema versions | Slightly slower than index-based parsing |
| **Keep `intervention` in the key** | Intervention re-runs must never overwrite normal prices | One extra column in every query (dashboard uses `intervention = 0`) |
| **NEM time stored as naive timestamps, plus `ts_utc`** | AEMO uses fixed UTC+10 with no daylight saving; one clear convention | Dashboard times differ from Melbourne clocks in summer |
| **Capital-city weather per region** | One free API call covers all five regions | Approximation: a region's demand is not exactly its capital's weather |
| **Read-only DB role for the app** | A public app should never hold owner credentials | One more thing to set up and re-grant when tables are added |
| **Optional sign-in**; open mode counts anonymous sessions | Keeps the app usable without OAuth setup | Open mode counts sessions, not unique people |
| **Streamlit Community Cloud** | Free and fast to build | Sleeps when idle, so the first visit is slow |
| **Quality checks that fail the run** | Bad data should stop the pipeline loudly, not reach the dashboard | A wrong assumption in a check (see Learnings 10) halts refreshes until fixed |

## Learnings

These are things I assumed that the real data or real infrastructure contradicted.

1. **Price spikes exceed the "cap" I assumed.** I expected a ceiling near $20k/MWh. Real data reached **$23,200** in three regions, so my first sanity range would have flagged genuine market events as corruption. The check now uses -$1,000 to $30,000, which catches corrupt values but lets real spikes through.
2. **Demand vs temperature is not a line.** Correlations came out weak and inconsistent (+0.22 in NSW, -0.38 in Tasmania, -0.10 in Victoria) because demand rises in both cold and hot weather. The dashboard shows mean demand per temperature band instead: Victoria's demand is about 5,800 MW at 4-6 degrees, about 4,500 MW in the mild range, and about 5,500 MW at 28-30 degrees.
3. **AEMO timestamps mark the end of an interval; weather marks the start of an hour.** Joining them naively shifts every match by five minutes. Demand is bucketed with `settlement_ts - 5 minutes` before joining.
4. **NEMweb throttles with `403 Forbidden`, not `429`.** A burst of requests got permanent-looking 403s on files that returned 200 moments later. The client now paces itself (about 4 requests/s), treats 403/429/5xx as retryable with capped backoff, and honours `Retry-After`. It does not retry real 404s: files age out of the two-day window between listing and download, and the run skips them.
5. **A slow load was a network-round-trip problem, not a parsing problem.** Loading one file at a time from a GitHub runner to Neon cost about 3 seconds per file; a catch-up of about 470 files took roughly 20 minutes. Batching to one upsert per table brought a normal refresh (20 files plus weather) to about 1.5 minutes in Actions.
6. **A backfill "failed" on a correct run.** The archive lags about two days, so the freshness check always failed after a backfill-only run and skipped the steps after it. Freshness is now only checked on `refresh`, with a regression test.
7. **A DuckDB result left unfinished blocked the next write.** Fixed by fully fetching results; found by running against real data, not the unit tests.
8. **My own test run nearly polluted production.** Once a local secrets file existed, headless dashboard tests picked it up and wrote 3 rows into the live database. I removed the rows and added a test-suite guard that forces an in-memory database, so no test can reach a real one.
9. **Fail closed on auth.** A test showed that a missing login state raised an error instead of showing the sign-in page. The app now treats "unknown" as "not signed in".
10. **Demand can be negative.** South Australia's reported demand (`TOTALDEMAND`, scheduled plus semi-scheduled) dips below zero when non-scheduled solar exceeds demand, down to -238 MW in this data (492 intervals in 90 days). My range check assumed demand >= 0. It only looks at the trailing 7 days, so it passed for two months and then, on 25 December, started failing every scheduled refresh. The floor is now -1,000 MW, which keeps real negatives and still catches sign errors, with a regression test for both cases. Lesson: a check that fails on real market behaviour is a wrong assumption, not bad data, but only investigating the rows could show which.
11. **GitHub's free scheduler is not a 30-minute clock.** I asked for every 30 minutes. Over 7 days it ran 30 times, with gaps from 2.9 to 10.1 hours (mean about 5.7). The first scheduled run arrived about 7 hours after the workflow went live, and even after I moved the schedule to the quieter `:11`/`:41` minutes it never came close to every 30 minutes. I chose to accept and document this rather than add an external trigger: the data is public market data, each run catches up on the missing files, and the health page shows data age. Because each run backfills from the last stored interval, a long gap delays the dashboard but does not create a hole in the data, as long as the gap stays under NEMweb's two-day window (the longest observed was 10 hours).

## Quality and testing

- **54 tests**: parser, cleaning rules, upsert idempotency, retry/backoff behaviour, each quality check on good and bad data, dashboard SQL, headless Streamlit pages, the auth gate, and regression tests for the bugs above. 49 run on DuckDB locally; the 5 Postgres variants run in CI against a Postgres 17 service container.
- **CI** runs `ruff` and `pytest` on every push and pull request.
- **12 data-quality checks** run on every refresh: `non_empty`, `price_not_null`, `price_in_range`, `demand_in_range`, `no_interval_gaps`, `all_regions_present`, `price_demand_aligned`, `weather_present`, `temp_in_range`, `weather_all_regions`, `weather_fresh`, `fresh`. Error-level failures fail the workflow run, which triggers GitHub's failure notification.
- **Least privilege:** the dashboard's database role can read the data tables and insert into two usage tables. I verified it cannot update, delete, drop, create tables, or read the usage tables back.

## Numbers (as of 26 Dec 2026)

| | |
|---|---|
| Regions | 5 (NSW, QLD, SA, TAS, VIC) |
| History loaded | 90 days from 20 Sep 2026 |
| Rows | ~130,500 each in price and demand; ~11,100 hourly weather rows |
| Interval gaps | 0 in every region |
| Quality checks passing | 12/12 |
| Backfill (90 days, local) | ~2 minutes |
| Refresh in Actions (20 files + weather) | ~1.5 minutes |
| Dashboard query time on Neon | 0.04-0.1 s per query |
| Scheduled refreshes, 19-26 Dec | 30 runs; gap between runs 2.9-10.1 h (mean ~5.7 h); 23 succeeded, 7 failed (6 from the demand-range assumption above, fixed 26 Dec; 1 on 21 Dec with an unknown cause) |

## Run it yourself

```bash
git clone https://github.com/djnam01/energy-pipeline && cd energy-pipeline
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev,dashboard]"

energy backfill --days 90      # history from AEMO's archive into data/energy.duckdb
energy refresh                 # latest dispatch files + weather + quality checks
streamlit run dashboard/app.py # dashboard on the local DuckDB file

pytest                         # tests (set TEST_PG_URL to also run the Postgres variants)
```

To use Postgres, set `DATABASE_URL` and pass `--db postgres`. Production setup notes: the read-only role is in `sql/dashboard_role.sql`; secrets go in GitHub Actions secrets and Streamlit's Secrets box (see `.streamlit/secrets.toml.example`).

## Limitations

- **Freshness is hours, not minutes.** The free GitHub scheduler runs every ~3-10 hours (see Learnings 11), so the dashboard can be several hours behind the market; it is not a trading tool. Next step if near-real-time mattered: an external trigger (for example a free cron service calling the GitHub API) or a small always-on worker. There is also no active alerting beyond GitHub's failure email.
- **Weather is one city per region**, so regional weather is approximate. Next step: a demand-weighted blend of several stations.
- **Prices only use the final dispatch price.** AEMO also publishes pre-adjustment prices and forecasts, which would allow a "forecast vs actual" view.
- **Storage growth.** Five-minute data for five regions grows steadily; the free Neon tier will need a retention or rollup policy (for example, keep 5-minute data for 12 months and daily summaries beyond).
- **Usage numbers.** Open mode counts sessions, not people. Turning on Google sign-in would count unique users.
- **Cold starts.** The free Streamlit host sleeps when idle.

## Data sources and licence

- Price, demand and generation data: [AEMO NEMweb](https://www.nemweb.com.au/). This project contains data from the Australian Energy Market Operator, used under AEMO's [copyright permissions](https://www.aemo.com.au/privacy-and-legal-notices/copyright-permissions).
- Weather: [Open-Meteo](https://open-meteo.com/) (CC BY 4.0, free for non-commercial use).
- Code: MIT, see [LICENSE](LICENSE).
