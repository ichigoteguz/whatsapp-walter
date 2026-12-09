CREATE TABLE walter_write_jobs (
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL,
  generation TEXT NOT NULL,
  digest TEXT NOT NULL,
  sealed TEXT,
  op TEXT NOT NULL CHECK(op IN ('send','reply')),
  created INTEGER NOT NULL,
  expires INTEGER NOT NULL,
  state TEXT NOT NULL CHECK(state IN ('queued','claiming','claim_timeout','pending','dispatching','sent','cancelled','denied','unknown')),
  claim TEXT,
  claimed INTEGER,
  bridge_id TEXT,
  checked INTEGER,
  refresh INTEGER NOT NULL DEFAULT 0,
  UNIQUE(owner,generation,digest)
);
--> statement-breakpoint
CREATE INDEX walter_write_job_claim ON walter_write_jobs(generation,state,expires,refresh);
