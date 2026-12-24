-- 0013: the gig's real date, typed by the user. A USB/CDJ history import
-- timestamps every play with the import moment (bulk_import = 1), so
-- started_at names the exported playlist after the wrong day. NULL = trust
-- started_at. Never touched by the re-clustering, like name and hidden.
ALTER TABLE performances ADD COLUMN played_on TEXT;
