-- Works on Supabase / Render Postgres and on SQLite.
CREATE TABLE IF NOT EXISTS events (chain TEXT NOT NULL, id BIGINT NOT NULL, ts DOUBLE PRECISION, incident_id TEXT,
  type TEXT, actor TEXT, payload_json TEXT, prev_hash TEXT, hash TEXT, PRIMARY KEY (chain, id));
CREATE TABLE IF NOT EXISTS incidents (id TEXT PRIMARY KEY, updated DOUBLE PRECISION, data TEXT);
CREATE TABLE IF NOT EXISTS approvals (id TEXT PRIMARY KEY, created DOUBLE PRECISION, status TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS commands (id TEXT PRIMARY KEY, created DOUBLE PRECISION, kind TEXT, data TEXT,
  issued_by TEXT, done DOUBLE PRECISION, ok INTEGER, error TEXT);
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS evals (id TEXT PRIMARY KEY, ts DOUBLE PRECISION, kind TEXT, data TEXT);
