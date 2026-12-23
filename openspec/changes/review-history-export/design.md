## Decisions

- The plan lists every play with what happens to it. The interface sends it back unchanged and the engine compares it with a new one, under its lock. The fingerprint of the collection is taken before that comparison and checked again before the write.
- An export writes no Syncbox link, so it has no recovery journal. Names are never reused in the folder: the name of the next export proves whether an interrupted one was written.
- Repeats are kept. The collection has no uniqueness rule on the tracks of a playlist, and merging duplicates already leaves repeats in place.
- A set whose anchor changes keeps its row, so its name, star, date and hidden flag follow it.
- What can appear by itself is shown under the list, so that the lines being read never move.

## Risks / Trade-offs

An earlier comment said that Rekordbox refuses the same track twice in a playlist. No evidence was found for it. Only a real Rekordbox can confirm how it shows such a playlist.

When two sets that already had their own rows become one, the name of the one that is swallowed is still lost.
