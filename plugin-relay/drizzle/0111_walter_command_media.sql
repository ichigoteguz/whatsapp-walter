-- Preserve existing command rows while separating voice/text and media parents.
DROP TRIGGER walter_command_create;
--> statement-breakpoint
DROP TRIGGER walter_command_stage;
--> statement-breakpoint
DROP TRIGGER walter_command_expired;
--> statement-breakpoint
DROP INDEX walter_command_ready;
--> statement-breakpoint
DROP INDEX walter_command_expiry;
--> statement-breakpoint
ALTER TABLE walter_command_runs RENAME TO walter_command_runs_legacy;
--> statement-breakpoint
CREATE TABLE walter_command_runs (
 parent_kind TEXT NOT NULL CHECK(parent_kind IN ('note','media')),
 operation TEXT NOT NULL CHECK(operation IN ('voice_note','video_audio','text','media')),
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
 PRIMARY KEY(parent_kind,job_id,phase)
);
--> statement-breakpoint
INSERT INTO walter_command_runs(parent_kind,operation,job_id,phase,command_id,generation,worker_generation,created,expires,parent_stage,parent_started,state,claim,lease_until)
 SELECT 'note','voice_note',job_id,phase,command_id,generation,worker_generation,created,expires,parent_stage,parent_started,state,claim,lease_until FROM walter_command_runs_legacy;
--> statement-breakpoint
DROP TABLE walter_command_runs_legacy;
--> statement-breakpoint
CREATE INDEX walter_command_ready ON walter_command_runs(generation,state,expires);
--> statement-breakpoint
CREATE INDEX walter_command_expiry ON walter_command_runs(expires);
--> statement-breakpoint
CREATE UNIQUE INDEX walter_command_claim_unique ON walter_command_runs(claim) WHERE claim IS NOT NULL;
--> statement-breakpoint
CREATE TRIGGER walter_command_create AFTER INSERT ON walter_live_note_jobs
WHEN NEW.command_plan IS NOT NULL
BEGIN
 INSERT INTO walter_command_runs(parent_kind,operation,job_id,phase,command_id,generation,worker_generation,created,expires,parent_stage,state)
 SELECT 'note',coalesce(json_extract(NEW.command_plan,'$.operation'),'voice_note'),NEW.id,key,value,json_extract(NEW.command_plan,'$.generation'),NEW.worker_generation,
 NEW.created,NEW.expires+180,NEW.stage,'queued' FROM json_each(NEW.command_plan)
 WHERE key IN ('before','alongside','after') AND typeof(value)='text';
END;
--> statement-breakpoint
CREATE TRIGGER walter_command_stage AFTER UPDATE OF stage ON walter_live_note_jobs WHEN OLD.stage<>NEW.stage
BEGIN
 UPDATE walter_command_runs SET parent_stage=NEW.stage,parent_started=CASE WHEN NEW.stage='running' THEN 1 ELSE parent_started END
 WHERE parent_kind='note' AND job_id=NEW.id;
END;
--> statement-breakpoint
CREATE TRIGGER walter_command_expired AFTER DELETE ON walter_live_note_jobs
BEGIN
 UPDATE walter_command_runs SET parent_stage='expired' WHERE parent_kind='note' AND job_id=OLD.id;
END;
--> statement-breakpoint
ALTER TABLE walter_media_jobs ADD COLUMN command_plan TEXT;
--> statement-breakpoint
ALTER TABLE walter_media_jobs ADD COLUMN claim_deadline INTEGER;
--> statement-breakpoint
ALTER TABLE walter_media_jobs ADD COLUMN command_dedupe TEXT;
--> statement-breakpoint
CREATE UNIQUE INDEX walter_media_active_command ON walter_media_jobs(owner,generation,command_dedupe)
 WHERE command_dedupe IS NOT NULL AND state IN ('queued','running');
--> statement-breakpoint
CREATE TRIGGER walter_media_command_create AFTER INSERT ON walter_media_jobs WHEN NEW.command_plan IS NOT NULL
BEGIN
 INSERT INTO walter_command_runs(parent_kind,operation,job_id,phase,command_id,generation,worker_generation,created,expires,parent_stage,state)
 SELECT 'media',json_extract(NEW.command_plan,'$.operation'),NEW.id,key,value,json_extract(NEW.command_plan,'$.generation'),NEW.generation,
 NEW.created,NEW.expires+180,NEW.state,'queued' FROM json_each(NEW.command_plan)
 WHERE key IN ('before','alongside','after') AND typeof(value)='text';
END;
--> statement-breakpoint
CREATE TRIGGER walter_media_command_stage AFTER UPDATE OF state,expires ON walter_media_jobs
BEGIN
 UPDATE walter_command_runs SET parent_stage=NEW.state,parent_started=CASE WHEN NEW.state='running' THEN 1 ELSE parent_started END,
 expires=max(expires,NEW.expires+180) WHERE parent_kind='media' AND job_id=NEW.id;
END;
--> statement-breakpoint
CREATE TRIGGER walter_media_command_expired AFTER DELETE ON walter_media_jobs
BEGIN
 UPDATE walter_command_runs SET parent_stage='expired' WHERE parent_kind='media' AND job_id=OLD.id;
END;
