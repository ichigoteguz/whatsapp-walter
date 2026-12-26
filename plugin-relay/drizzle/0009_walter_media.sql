CREATE TABLE IF NOT EXISTS walter_media_scope (generation TEXT PRIMARY KEY, seen INTEGER NOT NULL, mode TEXT NOT NULL, hashes TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS walter_media_jobs (id TEXT PRIMARY KEY, owner TEXT NOT NULL, generation TEXT NOT NULL, chat_hash TEXT NOT NULL, chat_sealed TEXT, kind TEXT NOT NULL, state TEXT NOT NULL, created INTEGER NOT NULL, expires INTEGER NOT NULL, claim TEXT, mime TEXT, size INTEGER, error TEXT, opened INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS walter_media_expiry ON walter_media_jobs(expires);
CREATE INDEX IF NOT EXISTS walter_media_queue ON walter_media_jobs(generation,state,created);
CREATE TABLE IF NOT EXISTS walter_media_chunks(id TEXT NOT NULL REFERENCES walter_media_jobs(id) ON DELETE CASCADE, n INTEGER NOT NULL, sealed TEXT NOT NULL, PRIMARY KEY(id,n));
