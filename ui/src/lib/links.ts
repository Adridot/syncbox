/* What was pasted, cut into links. The engine is the one that says which are
   good; this only makes sure that none is lost on the way. */

/** An address, whole or cut short, as opposed to "AC/DC" or 22/12/2026. */
export const isLink = (text: string) =>
  /^(?:https?:\/|spotify:|www\.|[\w-]+(?:\.[\w-]+)+\/)/i.test(text) ||
  (text.includes('/') && /deezer|spotify|youtu|soundcloud|track|album|playlist/i.test(text))

/** An address at Spotify, or the bare identifier of one of its tracks. */
export const fromSpotify = (source: string) =>
  /spotify/i.test(source) || /^[A-Za-z0-9]{22}$/.test(source)

/** The links of a text, in order, each once. Links glued together are cut, the
    words around them are dropped, and a link that lost its beginning is kept.
    With no link at all, the whole text comes back, to be corrected. */
export function linksIn(text: string): string[] {
  const links = text
    .split(/[\s,;<>"'()«»]+|(?=https?:\/|spotify:)/i)
    .filter(isLink)
    // copied without its scheme, or with the old one
    .map((part) => part.replace(/^(?:http:\/\/)?(?=[\w-]+(?:\.[\w-]+)+\/)/i, 'https://'))
  return links.length ? [...new Set(links)] : [text.trim()].filter(Boolean)
}
