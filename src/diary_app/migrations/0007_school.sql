-- The diary's copy of the school's calendar. Which school is a setting, so
-- nothing about it is in the code. Times are local, as ISO-8601 text without
-- a zone; an all-day event runs midnight to midnight (the end is exclusive).
CREATE TABLE school_event (
    uid       TEXT PRIMARY KEY,
    title     TEXT NOT NULL,
    starts_at TEXT NOT NULL,
    ends_at   TEXT NOT NULL,
    all_day   INTEGER NOT NULL CHECK (all_day IN (0, 1)),
    url       TEXT NOT NULL DEFAULT ''
);
CREATE INDEX school_event_starts_at ON school_event (starts_at);

-- The newest news posts. position is the order on the school's page.
-- content is the article as JSON (paragraphs and links), or NULL if it has
-- not been read successfully yet.
CREATE TABLE school_post (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    url       TEXT NOT NULL UNIQUE,
    title     TEXT NOT NULL,
    posted_on TEXT NOT NULL,
    summary   TEXT NOT NULL DEFAULT '',
    position  INTEGER NOT NULL,
    content   TEXT
);
