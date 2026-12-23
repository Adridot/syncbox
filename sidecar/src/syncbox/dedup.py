"""Duplicate detection and explainable keeper choice
(SPEC-UNIFIED 5.4, SPEC-01 2.2).

Uses the D19 normalization pipeline from matching.py - never a local fork.
"""

from bisect import bisect_right
from dataclasses import dataclass, field
from itertools import combinations

from rapidfuzz import fuzz, process

from syncbox.matching import _isrc, conflicting_versions, normalize, similarity

ISRC_CONFIDENCE = 99
ISRC_DIVERGENT_CONFIDENCE = 60
FUZZY_CONFIDENCE = 80
FUZZY_THRESHOLD = 0.87
FUZZY_THRESHOLD_NO_DURATION = 0.93
DURATION_TOLERANCE_MS = 2000
TITLE_COHERENCE = 82  # same guard constant family as the ISRC collision check


@dataclass
class DuplicateGroup:
    key: str  # sorted content ids joined by '|'
    content_ids: list[str]
    confidence: int
    method: str  # isrc | fuzzy
    warning: bool = False  # incompatible evidence prevents resolution
    reasons: dict = field(default_factory=dict)


def _group_key(content_ids) -> str:
    return "|".join(sorted(str(c) for c in content_ids))


def _signature(track) -> str:
    return f"{normalize(track.get('artist'))} {normalize(track.get('title'))}".strip()


def _coherent(members: list[dict], *, fuzzy: bool) -> bool:
    """A chain of plausible pairs is useful for discovery, never proof.

    Check the full group's duration span and every pair before allowing
    resolution. An unknown duration cannot bridge incompatible recordings.
    """
    lengths = [m.get("duration_ms") or 0 for m in members]
    if min(lengths) <= 0 or max(lengths) - min(lengths) > DURATION_TOLERANCE_MS:
        return False
    codes = {_isrc(m.get("isrc")) for m in members}
    if len(codes - {""}) > 1:
        return False
    if any(not normalize(m.get("title")) for m in members):
        return False
    for left, right in combinations(members, 2):
        if conflicting_versions(left, right):
            return False
        if similarity(left["title"], right["title"]) < TITLE_COHERENCE:
            return False
        if left.get("artist") and right.get("artist") and (
            similarity(left["artist"], right["artist"]) < TITLE_COHERENCE
        ):
            return False
        if fuzzy and (
            fuzz.token_sort_ratio(_signature(left), _signature(right)) < 100 * FUZZY_THRESHOLD
        ):
            return False
    return True


class _UnionFind:
    def __init__(self, n):
        self.parent = list(range(n))

    def find(self, i):
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def find_duplicate_groups(tracks: list[dict], dismissed: set[str] = frozenset()):
    """Return DuplicateGroups. Track dicts carry: content_id, title, artist,
    duration_ms, isrc. Dismissed group keys ('not a duplicate', persisted,
    idempotent) are dropped; groups of fewer than 2 members are dropped."""
    groups: list[DuplicateGroup] = []
    in_isrc_group: set[str] = set()

    # --- ISRC buckets (same canonical form as matching) -----------------------
    buckets: dict[str, list[dict]] = {}
    for track in tracks:
        isrc = _isrc(track.get("isrc"))
        if isrc:
            buckets.setdefault(isrc, []).append(track)
    for members in buckets.values():
        if len(members) < 2:
            continue
        coherent = _coherent(members, fuzzy=False)
        group = DuplicateGroup(
            key=_group_key(m["content_id"] for m in members),
            content_ids=sorted(str(m["content_id"]) for m in members),
            confidence=ISRC_CONFIDENCE if coherent else ISRC_DIVERGENT_CONFIDENCE,
            method="isrc",
            warning=not coherent,
        )
        groups.append(group)
        in_isrc_group.update(group.content_ids)

    # --- fuzzy (signature similarity + duration window) -----------------------
    pool = [t for t in tracks if str(t["content_id"]) not in in_isrc_group]
    # by duration, the unknown ones (0) first. The words are sorted once here:
    # ratio() is then token_sort_ratio(), and extract() runs it out of Python.
    order = sorted(range(len(pool)), key=lambda i: pool[i].get("duration_ms") or 0)
    lengths = [pool[i].get("duration_ms") or 0 for i in order]
    signatures = [" ".join(sorted(_signature(pool[i]).split())) for i in order]
    uf = _UnionFind(len(pool))

    # Known-duration candidates only need comparison inside the 2000 ms
    # window. Unknown-duration candidates use the stricter 0.93 threshold.
    for at, signature in enumerate(signatures):
        if not signature:
            continue
        known = lengths[at] > 0
        end = bisect_right(lengths, lengths[at] + DURATION_TOLERANCE_MS) if known else len(pool)
        for _, _, offset in process.extract(
            signature, signatures[at + 1 : end], scorer=fuzz.ratio, limit=None,
            score_cutoff=100 * (FUZZY_THRESHOLD if known else FUZZY_THRESHOLD_NO_DURATION),
        ):
            uf.union(order[at], order[at + 1 + offset])

    clusters: dict[int, list[dict]] = {}
    for i in range(len(pool)):
        clusters.setdefault(uf.find(i), []).append(pool[i])
    for members in clusters.values():
        if len(members) < 2:
            continue
        groups.append(
            DuplicateGroup(
                key=_group_key(m["content_id"] for m in members),
                content_ids=sorted(str(m["content_id"]) for m in members),
                confidence=FUZZY_CONFIDENCE,
                method="fuzzy",
                warning=not _coherent(members, fuzzy=True),
            )
        )

    return [g for g in groups if g.key not in dismissed]


# --- keeper (D6: ordered, discrete, explainable) ------------------------------


def bitrate_bucket(bit_rate) -> int:
    """Discrete tiers, no lossless preference (D6): a 1411 kbps FLAC and a
    320 CBR MP3 land in the SAME top tier - DJ hardware may not read FLAC."""
    rate = bit_rate or 0
    if rate >= 320:
        return 4
    if rate >= 256:
        return 3
    if rate >= 192:
        return 2
    if rate >= 128:
        return 1
    return 0


def _keeper_sort_key(track) -> tuple:
    return (
        0 if track.get("file_missing") else 1,
        # Cue points belong to one file. A higher bitrate cannot justify
        # deactivating the only entry carrying them.
        track.get("cue_count") or 0,
        bitrate_bucket(track.get("bit_rate")),
        track.get("play_count") or 0,
        -(track.get("date_created_order") or 0),
        str(track["content_id"]),  # full determinism
    )


REASON_LEVELS = [
    ("file_present", lambda t: not t.get("file_missing")),
    ("cues", lambda t: t.get("cue_count") or 0),
    ("quality", lambda t: bitrate_bucket(t.get("bit_rate"))),
    ("plays", lambda t: t.get("play_count") or 0),
    ("date", lambda t: -(t.get("date_created_order") or 0)),
    ("content_id", lambda t: str(t["content_id"])),
]


def choose_keeper(tracks: list[dict]) -> tuple[dict, str]:
    """Return (keeper, reason_key). The reason is the FIRST criterion of the
    ordered D6 scale that separates the keeper from at least one other member
    - shown to the user (explainable keeper, no opaque weighted sum)."""
    if not tracks:
        raise ValueError("empty duplicate group")
    keeper = max(tracks, key=_keeper_sort_key)
    for reason, criterion in REASON_LEVELS:
        keeper_value = criterion(keeper)
        if any(criterion(t) != keeper_value for t in tracks if t is not keeper):
            return keeper, reason
    return keeper, "identical"
