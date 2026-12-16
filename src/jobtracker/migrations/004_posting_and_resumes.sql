-- 004_posting_and_resumes: keep each posting's text, and the text of each resume version,
-- so a resume can be compared with a posting (see match.py).
-- The embeddings themselves live in a table that match.py creates only when the pgvector
-- extension is available, so the tracker still starts on a PostgreSQL without it.

ALTER TABLE applications ADD COLUMN posting text NOT NULL DEFAULT '';

CREATE TABLE resumes (
    name        text PRIMARY KEY CHECK (btrim(name) <> ''),   -- matches applications.resume
    body        text NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now()
);
