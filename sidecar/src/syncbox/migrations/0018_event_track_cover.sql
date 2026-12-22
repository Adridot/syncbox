-- 0018: address of the artwork Spotify or Deezer gave with a track. Only the
-- address is kept, on a host provider_http.artwork_url knows. NULL = none
-- given: existing rows get theirs when their playlist is read again.
ALTER TABLE event_tracks ADD COLUMN cover_url TEXT;
