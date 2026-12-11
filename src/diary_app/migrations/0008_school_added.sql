-- School events someone has put on the family calendar, so the School page
-- can say so. Kept apart from school_event, which every sync replaces.
-- copies counts how many times it has been added.
CREATE TABLE school_added (
    uid    TEXT PRIMARY KEY,
    copies INTEGER NOT NULL CHECK (copies > 0)
);
