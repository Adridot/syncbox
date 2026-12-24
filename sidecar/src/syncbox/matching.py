"""Spotify -> Rekordbox matching: ISRC first, then fuzzy
(SPEC-UNIFIED 5.3, SPEC-01 2.1 - constants are load-bearing).

D19: normalize() below is THE one normalization pipeline, shared by
matching, dedup and the B2 purchase-link builder. Never fork a variant.
"""

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from rapidfuzz import fuzz

from syncbox.spotify import SPOTIFY_TRACK_PREFIX

# SPEC-01 2.1 constants - the exact values are the contract. They are not
# settings: a wrong or unsure match is settled track by track, in the UI.
WEIGHT_TITLE = 0.52
WEIGHT_ARTIST = 0.36
WEIGHT_DURATION = 0.12
MIN_CONFIDENCE = 82
AMBIGUITY_MARGIN = 6
ISRC_DURATION_GUARD_MS = 15000
ISRC_TITLE_GUARD = 82

_PARENS = re.compile(r"[(\[][^)\]]*[)\]]")
_NON_ALNUM = re.compile(r"[\W_]+")
_VERSION = re.compile(
    r"\b(radio edit|radio mix|extended(?: mix| edit)?|original mix|"
    r"instrumental|acoustic|live|remix|dub mix)\b"
)


# a title and an artist per track, and the files beside: a whole collection fits,
# or each pass would work every name out again
@lru_cache(maxsize=131072)
def normalize(text: str | None) -> str:
    """Fold Latin accents without dropping non-Latin titles or artists."""
    text = unicodedata.normalize("NFKD", text or "").casefold()
    folded = []
    latin = False
    for char in text:
        if not unicodedata.combining(char):
            latin = "LATIN" in unicodedata.name(char, "")
        elif latin:
            continue
        folded.append(char)
    text = unicodedata.normalize("NFC", "".join(folded))
    text = _PARENS.sub(" ", text)
    text = text.replace("&", " and ")
    text = _NON_ALNUM.sub(" ", text)
    return " ".join(text.split())


def similarity(a: str | None, b: str | None) -> float:
    """token_sort_ratio over normalized inputs, 0-100."""
    left, right = normalize(a), normalize(b)
    return fuzz.token_sort_ratio(left, right) if left and right else 0


@lru_cache(maxsize=65536)
def _version(title: str) -> str:
    for label in re.split(r"[\[\]()]+|\s[-–—]\s", title.casefold())[1:]:
        marker = _VERSION.search(label)
        if marker:
            return normalize(label) if marker[0] == "remix" else marker[0].split()[0]
    return ""


def conflicting_versions(left: dict, right: dict) -> bool:
    """Compare explicit edition labels before normalization strips them."""
    first = _version(left.get("title") or "")
    return bool(
        first and (second := _version(right.get("title") or "")) and first != second
    )


def local_candidate(row: dict) -> bool:
    return not (
        row.get("spotify_track_id")
        or row.get("file_missing")
        or str(row.get("file_path") or "").startswith(SPOTIFY_TRACK_PREFIX)
    )


def duration_score(delta_ms: int) -> int:
    """SPEC-01 2.1 buckets: <=1500 -> 100, <=5000 -> 80, <=12000 -> 55, else 0."""
    delta_ms = abs(delta_ms)
    if delta_ms <= 1500:
        return 100
    if delta_ms <= 5000:
        return 80
    if delta_ms <= 12000:
        return 55
    return 0


@dataclass(frozen=True)
class MatchResult:
    status: str  # matched | ambiguous | missing
    content_id: str | None
    method: str | None  # isrc | fuzzy | None
    confidence: int


def _isrc(value: str | None) -> str:
    return (value or "").strip().upper().replace("-", "")


def _isrc_collision(spotify_track, candidate) -> bool:
    """An explicit edition conflict takes precedence over the ISRC guard."""
    if conflicting_versions(spotify_track, candidate):
        return True
    sp_ms = spotify_track.get("duration_ms") or 0
    rb_ms = candidate.get("duration_ms") or 0
    return bool(sp_ms and rb_ms and abs(sp_ms - rb_ms) > ISRC_DURATION_GUARD_MS) and (
        similarity(spotify_track.get("title"), candidate.get("title"))
        < ISRC_TITLE_GUARD
    )


def fuzzy_confidence(spotify_track, candidate) -> int:
    sp_ms = spotify_track.get("duration_ms") or 0
    rb_ms = candidate.get("duration_ms") or 0
    if sp_ms and rb_ms and abs(sp_ms - rb_ms) > ISRC_DURATION_GUARD_MS:
        return 0
    if conflicting_versions(spotify_track, candidate):
        return 0
    title = similarity(spotify_track.get("title"), candidate.get("title"))
    artist = similarity(spotify_track.get("artist"), candidate.get("artist"))
    duration = duration_score(sp_ms - rb_ms) if sp_ms and rb_ms else 0
    return round(
        title * WEIGHT_TITLE + artist * WEIGHT_ARTIST + duration * WEIGHT_DURATION
    )


def match(spotify_track: dict, candidates: list[dict]) -> MatchResult:
    """Match one Spotify track against Rekordbox snapshot candidates.

    Candidate dicts carry: content_id, title, artist, duration_ms, isrc.
    """
    # --- ISRC exact first (uppercase compare) --------------------------------
    wanted = _isrc(spotify_track.get("isrc"))
    if wanted:
        for candidate in candidates:
            if (
                local_candidate(candidate)
                and _isrc(candidate.get("isrc")) == wanted
                and not _isrc_collision(spotify_track, candidate)
            ):
                return MatchResult("matched", candidate["content_id"], "isrc", 100)

    # --- fuzzy ---------------------------------------------------------------
    scored = sorted(
        (
            (fuzzy_confidence(spotify_track, c), c)
            for c in candidates
            if local_candidate(c)
        ),
        key=lambda pair: pair[0],
        reverse=True,
    )
    if not scored or scored[0][0] < MIN_CONFIDENCE:
        return MatchResult("missing", None, None, 0)
    best_score, best = scored[0]
    if len(scored) > 1 and (best_score - scored[1][0]) < AMBIGUITY_MARGIN:
        # Ambiguous still returns the best content_id (SPEC-01 2.1).
        return MatchResult("ambiguous", best["content_id"], "fuzzy", best_score)
    return MatchResult("matched", best["content_id"], "fuzzy", best_score)


def find_recording(track: dict, rows: list[dict]) -> str | None:
    """The collection entry that IS this recording: equal ISRC under the
    matcher's guard, with its audio file present. A lookalike by title is
    never enough here: the caller is about to do without a file."""
    wanted = _isrc(track.get("isrc"))
    return next(
        (
            row["content_id"]
            for row in rows
            if wanted
            and _isrc(row.get("isrc")) == wanted
            and local_candidate(row)
            and not _isrc_collision(track, row)
        ),
        None,
    )


def score_candidates(
    spotify_track: dict, candidates: list[dict]
) -> list[tuple[int, dict]]:
    """The matcher's scored view of the snapshot for ONE track (G2).

    Every candidate is fuzzy-scored; an exact-ISRC non-colliding candidate is
    pinned to 100 (the matcher would take it first). Sorted best-first; the
    caller truncates. This is the list the user chooses a version from."""
    wanted = _isrc(spotify_track.get("isrc"))
    scored = []
    for candidate in candidates:
        if not local_candidate(candidate):
            continue
        confidence = fuzzy_confidence(spotify_track, candidate)
        pinned = (
            wanted
            and _isrc(candidate.get("isrc")) == wanted
            and not _isrc_collision(spotify_track, candidate)
        )
        if pinned:
            confidence = 100
        scored.append((confidence, bool(pinned), candidate))
    # ISRC-pinned wins ties at equal confidence, like the matcher's order.
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [(confidence, candidate) for confidence, _pinned, candidate in scored]
