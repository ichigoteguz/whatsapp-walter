ALTER TABLE walter_live_note_jobs ADD COLUMN worker_generation TEXT;
--> statement-breakpoint
CREATE TABLE walter_live_presence (
 generation TEXT PRIMARY KEY,
 state TEXT NOT NULL CHECK(state IN ('online','offline','link_required')),
 seen INTEGER NOT NULL
);
