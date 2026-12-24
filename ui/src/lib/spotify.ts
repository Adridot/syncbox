/* Spotify ids and addresses. A pasted playlist comes as a link, as an app URI
   or as the bare id. */

const ID = '([0-9A-Za-z]{22})'

function extract(kind: 'playlist' | 'track', input: string): string | null {
  const patterns = [
    `open\\.spotify\\.com/(?:[a-z-]+/)?${kind}/${ID}`,
    `spotify:${kind}:${ID}`,
    `^${ID}$`,
  ]
  for (const pattern of patterns) {
    const match = input.trim().match(pattern)
    if (match) return match[1]
  }
  return null
}

export const extractPlaylistId = (input: string) => extract('playlist', input)

export function spotifyUrl(kind: 'playlist' | 'track', id: string): string {
  const valid = extract(kind, id)
  if (!valid) throw new Error(`invalid Spotify ${kind} id`)
  return `https://open.spotify.com/${kind}/${valid}`
}

/** The same page in the installed Spotify app. */
export function spotifyAppUri(kind: 'playlist' | 'track', id: string): string {
  const valid = extract(kind, id)
  if (!valid) throw new Error(`invalid Spotify ${kind} id`)
  return `spotify:${kind}:${valid}`
}
