## Decisions

- The plan lists every play with what happens to it. The interface sends it back unchanged and the engine compares it with a new one, under its lock. The fingerprint of the collection is taken before that comparison and checked again before the write.
- An export writes no Syncbox link, so it has no recovery journal. The name in a reviewed plan is free in the folder, so a playlist of that name proves that an interrupted export was written. The next name does not: it also follows the name and the date of the set. The interface keeps the unsettled plan, not the engine: closing the app forgets it.
- Repeats are kept. The collection has no uniqueness rule on the tracks of a playlist, and merging duplicates already leaves repeats in place.
- A set whose anchor changes keeps its row, so its name, star, date and hidden flag follow it.
- What can appear by itself is shown under the list, so that the lines being read never move.

## Risks / Trade-offs

An earlier comment said that Rekordbox refuses the same track twice in a playlist. No evidence was found for it. Only a real Rekordbox can confirm how it shows such a playlist.

When two sets that already had their own rows become one, the name of the one that is swallowed is still lost.
