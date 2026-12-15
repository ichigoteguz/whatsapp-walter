CREATE TABLE IF NOT EXISTS walter_write_policy (
  generation TEXT PRIMARY KEY NOT NULL, seen INTEGER NOT NULL,
  payload TEXT NOT NULL, tag TEXT NOT NULL
);
ALTER TABLE walter_write_jobs ADD COLUMN policy_tag TEXT;
