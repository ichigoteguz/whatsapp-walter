-- Optional owner-configured lifecycle hooks. No chat data enters this queue.
ALTER TABLE walter_live_note_jobs ADD COLUMN command_plan TEXT;
--> statement-breakpoint
ALTER TABLE walter_live_note_jobs ADD COLUMN claim_deadline INTEGER;
--> statement-breakpoint
CREATE TABLE walter_command_presence (
 generation TEXT PRIMARY KEY,
 seen INTEGER NOT NULL
);
--> statement-breakpoint
CREATE TABLE walter_command_runs (
 job_id TEXT NOT NULL,
 phase TEXT NOT NULL CHECK(phase IN ('before','alongside','after')),
 command_id TEXT NOT NULL,
 generation TEXT NOT NULL,
 worker_generation TEXT NOT NULL,
 created INTEGER NOT NULL,
 expires INTEGER NOT NULL,
 parent_stage TEXT NOT NULL,
 parent_started INTEGER NOT NULL DEFAULT 0,
 state TEXT NOT NULL CHECK(state IN ('queued','running','succeeded','failed','skipped')),
 claim TEXT,
 lease_until INTEGER,
 PRIMARY KEY(job_id,phase)
);
--> statement-breakpoint
CREATE INDEX walter_command_ready ON walter_command_runs(generation,state,expires);
--> statement-breakpoint
CREATE INDEX walter_command_expiry ON walter_command_runs(expires);
--> statement-breakpoint
CREATE TRIGGER walter_command_create AFTER INSERT ON walter_live_note_jobs
WHEN NEW.command_plan IS NOT NULL
BEGIN
 INSERT INTO walter_command_runs(job_id,phase,command_id,generation,worker_generation,created,expires,parent_stage,state)
 SELECT NEW.id, key, value, json_extract(NEW.command_plan,'$.generation'), NEW.worker_generation,
 NEW.created, NEW.expires+180, NEW.stage,'queued'
 FROM json_each(NEW.command_plan) WHERE key IN ('before','alongside','after') AND typeof(value)='text';
END;
--> statement-breakpoint
CREATE TRIGGER walter_command_stage AFTER UPDATE OF stage ON walter_live_note_jobs WHEN OLD.stage<>NEW.stage
BEGIN
 UPDATE walter_command_runs SET parent_stage=NEW.stage,parent_started=CASE WHEN NEW.stage='running' THEN 1 ELSE parent_started END WHERE job_id=NEW.id;
END;
--> statement-breakpoint
CREATE TRIGGER walter_command_expired AFTER DELETE ON walter_live_note_jobs
BEGIN
 UPDATE walter_command_runs SET parent_stage='expired' WHERE job_id=OLD.id;
END;
