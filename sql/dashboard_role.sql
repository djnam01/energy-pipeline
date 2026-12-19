-- Least-privilege role for the public dashboard (run once as the database owner).
-- No password here: set it in the Neon console (Roles -> dashboard_app -> Reset password).
-- Re-run the GRANTs whenever a table is added.

DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'dashboard_app') THEN
    CREATE ROLE dashboard_app LOGIN;
  END IF;
END $$;

GRANT USAGE ON SCHEMA public TO dashboard_app;

-- Read the pipeline's data and health tables.
GRANT SELECT ON price_5min, demand_5min, weather_hourly, dq_results, load_log TO dashboard_app;

-- Usage tracking: insert-only. The dashboard can never read emails (none are stored),
-- edit, or delete these rows.
GRANT INSERT ON app_visits, app_feedback TO dashboard_app;
