-- Preserve an explicit file choice across synchronization and restarts.
ALTER TABLE library_tracks ADD COLUMN selected_local_path TEXT;
ALTER TABLE library_tracks ADD COLUMN selected_local_sha256 TEXT;
