-- 0021: artwork for the followed tracks and the streamed plays too, under the
-- same rules as 0018. What is already there is filled by api.fill_covers.
ALTER TABLE library_tracks ADD COLUMN cover_url TEXT;
ALTER TABLE plays ADD COLUMN cover_url TEXT;
-- The history looks for the cover of each played file, every 30 s while open.
CREATE INDEX library_tracks_content ON library_tracks (content_id);
CREATE INDEX event_tracks_content ON event_tracks (content_id);
-- A cover is stored on every row of its track.
CREATE INDEX library_tracks_spotify ON library_tracks (spotify_track_id);
CREATE INDEX event_tracks_spotify ON event_tracks (spotify_track_id);
CREATE INDEX plays_spotify ON plays (spotify_track_id);
