-- 0014: the version the user picked when several collection entries fit one
-- event track. NULL = let the matcher decide; '' = none of them fits, treat
-- the track as missing. The automatic re-match never overrides a choice.
ALTER TABLE event_tracks ADD COLUMN chosen_content_id TEXT;
