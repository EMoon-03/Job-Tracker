-- 005_job_boards: companies whose public job boards are watched, and every posting seen on them.

CREATE TABLE watched_boards (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    provider        text NOT NULL CHECK (provider IN ('greenhouse', 'lever', 'ashby')),
    token           text NOT NULL,                 -- the company's name in the board's address
    company         text NOT NULL,
    keywords        text NOT NULL DEFAULT '',      -- comma-separated; a title must contain one. '' = every posting
    added_at        timestamptz NOT NULL DEFAULT now(),
    last_polled_at  timestamptz,
    last_error      text NOT NULL DEFAULT '',
    UNIQUE (provider, token)
);

CREATE TABLE board_postings (
    board_id        bigint NOT NULL REFERENCES watched_boards (id) ON DELETE CASCADE,
    external_id     text NOT NULL,                 -- the board's own id for the posting
    title           text NOT NULL,
    location        text NOT NULL DEFAULT '',
    url             text NOT NULL DEFAULT '',
    first_seen_on   date NOT NULL,
    last_seen_on    date NOT NULL,
    closed_on       date,                          -- set when it disappears from the board
    matched         boolean NOT NULL,              -- did the title pass the board's keywords
    application_id  uuid REFERENCES applications (id) ON DELETE SET NULL,
    PRIMARY KEY (board_id, external_id)
);

-- Shown on the card and in "Needs attention" while the role is still on the wishlist.
ALTER TABLE applications ADD COLUMN posting_closed_on date;
