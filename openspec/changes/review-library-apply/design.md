## Decisions

- A tag is doubted when it is not the name of its playlist, at least three tracks wait for it, fewer tracks carry it, and more than half of those that wait share another tag. The interface works it out: it only decides what is offered, and the engine still writes the reviewed plan alone.
- The user answers once for the playlist: use the shared tag, or keep the one that is set. The question and the second answer are kept on the Mac under the number, the creation date and the tag of the playlist, without any address of Spotify. They go with the playlist, or when Spotify is disconnected.
- A question that was asked stays until it is answered, even when fewer than three tracks are left: setting one aside must not release the others.
- "No doubt" and "nobody could look" differ. While most linked tracks of a playlist cannot be read (three at least), its downloaded files wait as unverified, unless their tag bears its name or was kept.
- After a lost answer, tags that cannot be read leave the outcome unknown. The state the engine gives its own tracks when it writes is a proof as well.
- The plan holds the status, the link, the file and the tags of each track. The engine compares them under its lock and refuses any difference.
- A file or a link that is gone is not a difference: that track can only leave the write. It is reported, as `staged-file-integrity` already asks. An unplugged drive refuses the whole plan.
- Rows are arranged when the user opens a playlist or a filter, or asks for a reading. A write, a download or the daily reading never moves them, and a filter that empties gives the list back in the order it had.
- A review only follows its own tracks. Another one that becomes ready elsewhere does not undo it.

## Risks / Trade-offs

The doubt is a rule on names and counts. A playlist whose tags overlap on purpose is asked about once. A wrong tag shared by fewer than three tracks is not seen.

The playlists that could not be read are remembered until Syncbox closes, not after.
