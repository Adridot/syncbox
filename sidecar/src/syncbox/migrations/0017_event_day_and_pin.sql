-- 0017: the day an event takes place, and the events kept on top of the list.
-- NULL = no day known: existing events are never given one, created_at is the
-- day the event was typed in, not the day of the gig.
ALTER TABLE events ADD COLUMN held_on TEXT;
ALTER TABLE events ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0 CHECK (pinned IN (0, 1));
