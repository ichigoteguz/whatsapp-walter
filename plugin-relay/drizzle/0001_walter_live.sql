CREATE TABLE walter_live_note_jobs (
 id TEXT PRIMARY KEY,
 owner TEXT NOT NULL,
 created INTEGER NOT NULL,
 expires INTEGER NOT NULL,
 stage TEXT NOT NULL CHECK(stage IN ('queued','running','ready','failed','delivered')),
 claim TEXT,
 sealed TEXT
);
--> statement-breakpoint
CREATE UNIQUE INDEX walter_one_active_live_note ON walter_live_note_jobs(owner) WHERE stage IN ('queued','running','ready');
