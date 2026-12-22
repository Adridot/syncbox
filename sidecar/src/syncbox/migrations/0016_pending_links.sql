-- A single collection writer can leave one local publication outstanding.
CREATE TABLE pending_links (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    payload TEXT NOT NULL
) STRICT;
