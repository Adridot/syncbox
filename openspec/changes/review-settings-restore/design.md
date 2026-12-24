## Decisions

- The list stays quick: it never reads a backup in full. The full check runs when a backup is chosen, outside the engine lock.
- The counts are read on temporary copies. SQLite could leave a file beside a database opened in place, and the backup would not match its own manifest any more.
- The verdict of a check is kept in memory until the engine stops, never written down: a copy can be damaged later. A fresh look that finds damage wins over a past check.
- A copy without a manifest, or without the Syncbox database, stays in the list and in its folder. The interface does not offer it, and the engine refused it already.
- The restore repeats every check. The review is information, not a permission.
- A lost answer is settled by the bytes of the Rekordbox database: both databases are replaced together, or neither is. If Rekordbox was already in that state, or if it is in neither of the two, nothing can be concluded, and the interface says so.
- The folders chosen on this computer survive a restore and an import: another path would aim at another collection.
- The files that macOS leaves in a folder are no part of a backup, even one whose manifest lists them.
- A disk that stops answering gives no verdict, and none is kept.
- A restore cut halfway is finished at the next start. What Rekordbox wrote in between is backed up first.

## Risks / Trade-offs

Checking a large backup takes a few seconds, and its copy needs as much free space for that time.

The number of tracks that differ is given, not which ones.
