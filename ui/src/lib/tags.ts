import type { MyTag } from '../api/types'

/** The tag named like the playlist: most playlists are named after theirs. */
export const namesake = (playlist: string, catalog: MyTag[]): string | undefined =>
  catalog.find((tag) => tag.name.toLowerCase() === playlist.trim().toLowerCase())?.name
