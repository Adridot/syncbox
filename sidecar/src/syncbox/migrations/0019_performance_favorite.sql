-- 0019: the sets kept on top of the history. Typed by the user, so never
-- touched by the re-clustering, like name, hidden and played_on.
ALTER TABLE performances ADD COLUMN favorite INTEGER NOT NULL DEFAULT 0 CHECK (favorite IN (0, 1));
