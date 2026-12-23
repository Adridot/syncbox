-- 0020: 0.10.0 could leave a track in a status that no screen shows any more,
-- and nothing took it out. Back to missing, where a file can be chosen for it.
UPDATE event_tracks SET status = 'missing'
WHERE status IN ('relinked', 'manual_relink_needed', 'purchase_linked');
UPDATE event_tracks SET prior_status = 'missing'
WHERE prior_status IN ('relinked', 'manual_relink_needed', 'purchase_linked');
UPDATE library_tracks SET status = 'missing'
WHERE status IN ('relinked', 'manual_relink_needed', 'purchase_linked');
UPDATE library_tracks SET prior_status = 'missing'
WHERE prior_status IN ('relinked', 'manual_relink_needed', 'purchase_linked');
