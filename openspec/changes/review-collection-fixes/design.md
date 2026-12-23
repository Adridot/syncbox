## Decisions

- The three reviewed writes share one panel, built on the review of the library. Each check only says what it would write.
- A plan is tied to the state of the Rekordbox database. Any change to that database refuses it, even one that concerns other tracks: the panel then names what is different, if anything is, and asks for a new agreement.
- After a lost answer, what was written has left the list: the engine writes all or nothing. A merge also has its own journal, which settles first.
- A file is on an unplugged drive when its volume under `/Volumes` is not mounted, or when the music folder itself is not there. The empty folder macOS can leave behind does not count as a drive.
- Such a file can still be replaced by hand, for a drive that is gone for good. It can be neither removed nor downloaded.
- Removing one entry keeps its own question: it is not part of a review.
- A check that is left keeps its choices until Syncbox closes.

## Risks / Trade-offs

A drive that was renamed looks unplugged. Its files have to be found again by hand.

A merge does not carry over the play count of the copies it replaces. The review says so.
