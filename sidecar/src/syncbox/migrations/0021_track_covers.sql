-- 0021: artwork for the followed tracks and the streamed plays too, under the
-- same rules as 0018. What is already there is filled at startup (api.fill_covers).
ALTER TABLE library_tracks ADD COLUMN cover_url TEXT;
ALTER TABLE plays ADD COLUMN cover_url TEXT;
