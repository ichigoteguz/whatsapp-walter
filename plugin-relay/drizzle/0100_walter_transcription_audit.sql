CREATE TABLE walter_transcription_audit (
 seq INTEGER PRIMARY KEY AUTOINCREMENT,
 at_utc_s INTEGER NOT NULL,
 job_id TEXT NOT NULL CHECK(length(job_id) = 36),
 phase TEXT NOT NULL CHECK(phase IN ('received','accepted','claimed','completed','failed','claim_timeout','expired','result_served'))
);
--> statement-breakpoint
CREATE INDEX walter_transcription_audit_time ON walter_transcription_audit(at_utc_s);
--> statement-breakpoint
CREATE INDEX walter_transcription_audit_job ON walter_transcription_audit(job_id,phase);
--> statement-breakpoint
CREATE TRIGGER walter_transcription_audit_retention AFTER INSERT ON walter_transcription_audit BEGIN
 DELETE FROM walter_transcription_audit WHERE at_utc_s < unixepoch() - 2592000;
 DELETE FROM walter_transcription_audit WHERE seq <= NEW.seq - 10000;
END;
--> statement-breakpoint
CREATE TRIGGER walter_transcription_audit_accept AFTER INSERT ON walter_live_note_jobs
WHEN EXISTS (SELECT 1 FROM walter_transcription_audit WHERE job_id=NEW.id AND phase='received')
BEGIN
 INSERT INTO walter_transcription_audit(at_utc_s,job_id,phase) VALUES (unixepoch(),NEW.id,'accepted');
END;
--> statement-breakpoint
CREATE TRIGGER walter_transcription_audit_transition AFTER UPDATE OF stage ON walter_live_note_jobs
WHEN OLD.stage <> NEW.stage AND NEW.stage IN ('running','ready','failed','delivered')
 AND EXISTS (SELECT 1 FROM walter_transcription_audit WHERE job_id=NEW.id AND phase='accepted')
BEGIN
 INSERT INTO walter_transcription_audit(at_utc_s,job_id,phase)
 VALUES (unixepoch(),NEW.id,CASE NEW.stage WHEN 'running' THEN 'claimed' WHEN 'ready' THEN 'completed'
 WHEN 'failed' THEN CASE OLD.stage WHEN 'queued' THEN 'claim_timeout' ELSE 'failed' END
 ELSE 'result_served' END);
END;
--> statement-breakpoint
CREATE TRIGGER walter_transcription_audit_expire AFTER DELETE ON walter_live_note_jobs
WHEN OLD.stage IN ('queued','running')
 AND EXISTS (SELECT 1 FROM walter_transcription_audit WHERE job_id=OLD.id AND phase='accepted')
BEGIN
 INSERT INTO walter_transcription_audit(at_utc_s,job_id,phase) VALUES (unixepoch(),OLD.id,'expired');
END;