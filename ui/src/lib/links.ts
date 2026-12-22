/* What was pasted, cut into links. The engine is the one that says which are
   good; this only makes sure that none is lost on the way. */

/** The links of a text, in order, each once. Links glued together are cut, the
    words around them are dropped, and a link that lost its beginning is kept.
    With no link at all, the whole text comes back, to be corrected. */
export function linksIn(text: string): string[] {
  const links = text
    .split(/[\s,;<>"'()«»]+|(?=https?:\/|spotify:)/i)
    .filter((part) => /\w\/|\/\w|^spotify:|^www\./i.test(part))
    // copied without its scheme, or with the old one
    .map((part) => part.replace(/^(?:http:\/\/)?(?=[\w-]+(?:\.[\w-]+)+\/)/i, 'https://'))
  return links.length ? [...new Set(links)] : [text.trim()].filter(Boolean)
}
