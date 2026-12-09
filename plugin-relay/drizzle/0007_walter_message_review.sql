ALTER TABLE walter_write_jobs ADD COLUMN review_required INTEGER NOT NULL DEFAULT 0;
--> statement-breakpoint
ALTER TABLE walter_write_jobs ADD COLUMN approved INTEGER;
--> statement-breakpoint
ALTER TABLE walter_write_jobs ADD COLUMN draft_slot TEXT;
--> statement-breakpoint
CREATE INDEX walter_review_slot ON walter_write_jobs(owner,generation,draft_slot,review_required,approved);
