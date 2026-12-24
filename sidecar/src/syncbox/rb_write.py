"""Rekordbox write helpers (SPEC-UNIFIED 5.7, SPEC-01 1.1/1.6/1.7,
POC 05 verdict).

Every function here operates on the pyrekordbox handle YIELDED BY
safety.mutate() - there is no other write path (3.1: no escape hatch).
Load-bearing mechanics owned by Syncbox, not pyrekordbox:
- signed32() is CONDITIONAL (x - 2^32 only when x >= 2^31): pyrekordbox
  0.4.4 SmartList.to_xml()/parse() shift unconditionally (#110-family
  quirk, measured in POC 05) and would corrupt NODE Ids < 2^31;
- new rows always use STRING IDs (mixed int+string PKs are a latent
  identity hazard: SQLite TEXT affinity silently coerces, POC 05 caveat 2);
- soft-delete integer tuples come from safety.statuses, byte-identical;
- an existing smart playlist / MyTag is REPAIRED, never duplicated (11.2);
- a soft-deleted artist found by name is self-healed (reactivated, 1.6).
"""

import secrets
import stat
import uuid
from pathlib import Path

from mutagen import File as MutagenFile
from pyrekordbox.masterdb import MasterDatabase
from pyrekordbox.masterdb import models as tables
from pyrekordbox.masterdb.smartlist import LogicalOperator, Operator, SmartList

from syncbox import source_identity
from syncbox.matching import _isrc, find_recording
from syncbox.safety.paths import stored_form
from syncbox.safety.statuses import reactivate_values, soft_delete_values
from syncbox.spotify import SPOTIFY_TRACK_PREFIX

NEW_ROW_STATUS = {
    "rb_data_status": 256,
    "rb_local_data_status": 0,
    "rb_local_deleted": 0,
    "rb_local_synced": 0,
}


def open_rekordbox(db_path, *, playlist_xml=False) -> MasterDatabase:
    """The open_db callable to inject into safety.mutate(). pyrekordbox rewrites
    the playlist file after the commit, where a failure would pass for a write
    that did not happen. Rekordbox rebuilds it from the database (POC 05): only
    a write that adds to it (``playlist_xml``) opens it."""
    db = MasterDatabase(path=db_path, unlock=True)
    if not playlist_xml:
        db.playlist_xml = None
    # pyrekordbox 0.4.4 can leave process-wide USN tracking disabled
    # when a flush fails. Each serialized writer starts a fresh sequence.
    db.registry.clear_buffer()
    db.registry.enable_tracking()
    return db


def signed32(value: int) -> int:
    """SPEC-01 1.7: IDs >= 2^31 are written as signed 32-bit in SmartList
    payloads; smaller IDs STAY POSITIVE (Syncbox owns this - pyrekordbox's
    unconditional shift is the residual #110 quirk)."""
    return value - 2**32 if value >= 2**31 else value


def _new_id(db, table) -> str:
    return str(db.generate_unused_id(table))


def _new_ids(db, table, count: int) -> list[str]:
    """Many at once, in the range pyrekordbox draws from: one by one, each asks
    the database and flushes the row before it."""
    taken = {str(row[0]) for row in db.query(table.ID)}
    found = []
    while len(found) < count:
        one = str(100 + secrets.randbelow(2**28 - 100))
        if one not in taken:
            taken.add(one)
            found.append(one)
    return found


def _apply(row, values: dict) -> None:
    for column, value in values.items():
        setattr(row, column, value)


# --- artists -------------------------------------------------------------------


def find_or_create_artist(db, name: str):
    """Active artist by exact name; self-heals a soft-deleted one (1.6)."""
    rows = db.query(tables.DjmdArtist).filter_by(Name=name).all()
    for row in rows:
        if not int(row.rb_local_deleted or 0):
            return row
    if rows:  # soft-deleted artist with that name: reactivate instead of dup
        row = rows[0]
        _apply(row, reactivate_values())
        return row
    row = tables.DjmdArtist.create(
        ID=_new_id(db, tables.DjmdArtist),
        Name=name,
        SearchStr=None,
        UUID=str(uuid.uuid4()),
        **NEW_ROW_STATUS,
    )
    db.add(row)
    db.flush()
    return row


def find_or_create_album(db, name: str, album_artist=None):
    """Album by exact name and album artist; self-heals a deleted match."""
    rows = db.query(tables.DjmdAlbum).filter_by(Name=name).all()
    album_artist_id = album_artist.ID if album_artist else None
    for row in rows:
        if (
            row.AlbumArtistID == album_artist_id
            and not int(row.rb_local_deleted or 0)
        ):
            return row
    for row in rows:
        if row.AlbumArtistID == album_artist_id:
            _apply(row, reactivate_values())
            return row
    row = tables.DjmdAlbum.create(
        ID=_new_id(db, tables.DjmdAlbum),
        Name=name,
        AlbumArtistID=album_artist_id,
        ImagePath=None,
        Compilation=int(bool(album_artist and album_artist.Name == "Various Artists")),
        SearchStr=None,
        UUID=str(uuid.uuid4()),
        **NEW_ROW_STATUS,
    )
    db.add(row)
    db.flush()
    return row


def find_or_create_genre(db, name: str):
    """Active genre by exact name; self-heals a soft-deleted one."""
    rows = db.query(tables.DjmdGenre).filter_by(Name=name).all()
    for row in rows:
        if not int(row.rb_local_deleted or 0):
            return row
    if rows:
        row = rows[0]
        _apply(row, reactivate_values())
        return row
    row = tables.DjmdGenre.create(
        ID=_new_id(db, tables.DjmdGenre),
        Name=name,
        UUID=str(uuid.uuid4()),
        **NEW_ROW_STATUS,
    )
    db.add(row)
    db.flush()
    return row


# --- MyTags ----------------------------------------------------------------------


def _first(query, table):
    """The row to use when Rekordbox left several: one that is not deleted, then
    always the same."""
    return query.order_by(table.rb_local_deleted, table.ID).first()


def find_or_create_mytag_category(db, name: str):
    """Top-level MyTag category (Attribute=1, ParentID='root')."""
    row = _first(
        db.query(tables.DjmdMyTag).filter_by(Name=name, ParentID="root"), tables.DjmdMyTag
    )
    if row is not None:
        if int(row.rb_local_deleted or 0):
            _apply(row, reactivate_values())
        return row
    seq = max(
        (t.Seq or 0 for t in db.query(tables.DjmdMyTag).filter_by(ParentID="root")),
        default=0,
    )
    row = tables.DjmdMyTag.create(
        ID=_new_id(db, tables.DjmdMyTag),
        Seq=seq + 1,
        Name=name,
        Attribute=1,
        ParentID="root",
        UUID=str(uuid.uuid4()),
        **NEW_ROW_STATUS,
    )
    db.add(row)
    db.flush()
    return row


def find_or_create_mytag(db, name: str, category_name: str):
    category = find_or_create_mytag_category(db, category_name)
    existing = _first(
        db.query(tables.DjmdMyTag).filter_by(Name=name, ParentID=category.ID), tables.DjmdMyTag
    )
    if existing is not None:
        if int(existing.rb_local_deleted or 0):
            _apply(existing, reactivate_values())
        return existing
    seq = max(
        (t.Seq or 0 for t in db.query(tables.DjmdMyTag).filter_by(ParentID=category.ID)),
        default=0,
    )
    row = tables.DjmdMyTag.create(
        ID=_new_id(db, tables.DjmdMyTag),
        Seq=seq + 1,
        Name=name,
        Attribute=0,
        ParentID=category.ID,
        UUID=str(uuid.uuid4()),
        **NEW_ROW_STATUS,
    )
    db.add(row)
    db.flush()
    return row


def tag_content(db, content_id: str, tag_id: str) -> None:
    """Idempotent MyTag link; reactivates a soft-deleted link row."""
    link = _first(
        db.query(tables.DjmdSongMyTag).filter_by(ContentID=str(content_id), MyTagID=str(tag_id)),
        tables.DjmdSongMyTag,
    )
    if link is not None:
        if int(link.rb_local_deleted or 0):
            _apply(link, reactivate_values())
        return
    row = tables.DjmdSongMyTag.create(
        ID=_new_id(db, tables.DjmdSongMyTag),
        MyTagID=str(tag_id),
        ContentID=str(content_id),
        TrackNo=1,
        UUID=str(uuid.uuid4()),
        **NEW_ROW_STATUS,
    )
    db.add(row)
    db.flush()


def untag_content(db, content_id: str, tag_id: str) -> None:
    """Delta remove (D16): soft-deletes the link row - reversible (D21). All of
    them, if Rekordbox holds it twice: one left would keep the tag."""
    for link in db.query(tables.DjmdSongMyTag).filter_by(
        ContentID=str(content_id), MyTagID=str(tag_id)
    ):
        if not int(link.rb_local_deleted or 0):
            _apply(link, soft_delete_values())


def apply_tag_delta(db, content_id: str, add_tag_ids=(), remove_tag_ids=()) -> None:
    """D16: bulk tag edits are ADD/REMOVE deltas, never a union overwrite."""
    for tag_id in add_tag_ids:
        tag_content(db, content_id, tag_id)
    for tag_id in remove_tag_ids:
        untag_content(db, content_id, tag_id)


# --- smart playlists --------------------------------------------------------------


def smartlist_payload(playlist_id: str, tag_id: str) -> str:
    """SmartList XML: operator 8 (contains) on the MyTag, with the
    spec-conformant CONDITIONAL signed-32 NODE Id and ValueLeft (POC 05:
    byte-shape-identical to rows Rekordbox 7 itself writes)."""
    sl = SmartList(logical_operator=LogicalOperator.ALL, auto_update=0)
    sl.playlist_id = str(playlist_id)
    sl.add_condition("myTag", Operator.CONTAINS, str(signed32(int(tag_id))))
    payload = sl.to_xml()
    # pyrekordbox to_xml() shifts the NODE Id unconditionally; rewrite it
    # with the conditional conversion (Syncbox owns this - #110 quirk).
    import re as _re

    return _re.sub(
        r'(<NODE [^>]*Id=")-?\d+(")',
        rf"\g<1>{signed32(int(playlist_id))}\g<2>",
        payload,
        count=1,
    )


def _revive_playlist(db, row) -> None:
    """A playlist deleted in Rekordbox comes back as a new one would: at the end
    of its parent, since the others were renumbered without it, and with a node
    in the XML, where Rekordbox removed it."""
    from datetime import datetime

    now = datetime.now()
    _apply(row, reactivate_values())
    row.Seq = db.get_playlist(ParentID=row.ParentID).count()  # it is one of them
    row.updated_at = now
    if db.playlist_xml is not None and db.playlist_xml.get(row.ID) is None:
        db.playlist_xml.add(row.ID, row.ParentID, row.Attribute, now)
    db.flush()


def ensure_playlist_folder(db, name: str, parent_id: str = "root"):
    """Playlist FOLDER (Attribute=1), e.g. 'Event Imports' (5.7). One deleted
    in Rekordbox comes back: what is written inside would not show."""
    row = _first(
        db.query(tables.DjmdPlaylist).filter_by(Name=name, ParentID=parent_id, Attribute=1),
        tables.DjmdPlaylist,
    )
    if row is not None:
        if int(row.rb_local_deleted or 0):
            _revive_playlist(db, row)
        return row
    from datetime import datetime

    now = datetime.now()
    row = tables.DjmdPlaylist.create(
        ID=_new_id(db, tables.DjmdPlaylist),
        Seq=db.get_playlist(ParentID=parent_id).count() + 1,
        Name=name,
        Attribute=1,
        ParentID=parent_id,
        SmartList=None,
        UUID=str(uuid.uuid4()),
        created_at=now,
        updated_at=now,
        **NEW_ROW_STATUS,
    )
    db.add(row)
    if db.playlist_xml is not None:
        db.playlist_xml.add(row.ID, parent_id, 1, now)
    db.flush()
    return row


def names_in_folder(ro, name: str) -> set[str]:
    """The playlists of the folder ensure_playlist_folder would pick, on a read
    only connection: the two choose alike, the one that is not deleted first."""
    return {
        row[0]
        for row in ro.execute(
            "SELECT Name FROM djmdPlaylist WHERE COALESCE(rb_local_deleted, 0) = 0"
            " AND ParentID = (SELECT ID FROM djmdPlaylist WHERE Name = ?"
            " AND ParentID = 'root' AND Attribute = 1 ORDER BY rb_local_deleted, ID LIMIT 1)",
            (name,),
        )
    }


def create_or_repair_smart_playlist(db, name: str, parent_id: str, tag_id: str):
    """Create the event smart playlist, or REPAIR the existing one in place
    (payload rewritten, never duplicated - 5.7/11.2). One that the user moved
    to another folder is still the one of this event, and stays there."""
    existing = _first(
        db.query(tables.DjmdPlaylist).filter_by(Name=name, ParentID=parent_id), tables.DjmdPlaylist
    )
    if existing is None or int(existing.rb_local_deleted or 0):
        for moved in db.query(tables.DjmdPlaylist).filter_by(Name=name, Attribute=4, rb_local_deleted=0):
            if moved.SmartList == smartlist_payload(moved.ID, tag_id):
                return moved
    if existing is not None:
        existing.Attribute = 4
        if int(existing.rb_local_deleted or 0):
            _revive_playlist(db, existing)
        existing.SmartList = smartlist_payload(existing.ID, tag_id)
        db.flush()
        return existing
    from datetime import datetime

    now = datetime.now()
    playlist_id = _new_id(db, tables.DjmdPlaylist)
    row = tables.DjmdPlaylist.create(
        ID=playlist_id,
        Seq=db.get_playlist(ParentID=parent_id).count() + 1,
        Name=name,
        Attribute=4,
        ParentID=parent_id,
        SmartList=smartlist_payload(playlist_id, tag_id),
        UUID=str(uuid.uuid4()),
        created_at=now,
        updated_at=now,
        **NEW_ROW_STATUS,
    )
    db.add(row)
    if db.playlist_xml is not None:
        db.playlist_xml.add(playlist_id, parent_id, 4, now)
    db.flush()
    return row


def free_name(name: str, taken) -> str:
    """The name a new playlist gets among those of its folder."""
    final_name, suffix = name, 2
    while final_name in taken:
        final_name = f"{name} ({suffix})"
        suffix += 1
    return final_name


def create_plain_playlist(db, name: str, parent_id: str, content_ids):
    """Ordered PLAIN playlist (Attribute=0) - the performance export
    (owner-approved 17/07/2026). Unlike the event smart playlist, it is never
    repaired in place: two exports are two snapshots of two gigs, and the plan
    that was reviewed holds a free_name."""
    from datetime import datetime

    now = datetime.now()
    playlist_id = _new_id(db, tables.DjmdPlaylist)
    row = tables.DjmdPlaylist.create(
        ID=playlist_id,
        Seq=db.get_playlist(ParentID=parent_id).count() + 1,
        Name=name,
        Attribute=0,
        ParentID=parent_id,
        SmartList=None,
        UUID=str(uuid.uuid4()),
        created_at=now,
        updated_at=now,
        **NEW_ROW_STATUS,
    )
    db.add(row)
    if db.playlist_xml is not None:
        db.playlist_xml.add(playlist_id, parent_id, 0, now)
    ids = _new_ids(db, tables.DjmdSongPlaylist, len(content_ids))
    for track_no, (row_id, content_id) in enumerate(zip(ids, content_ids), start=1):
        db.add(
            tables.DjmdSongPlaylist.create(
                ID=row_id,
                PlaylistID=playlist_id,
                ContentID=str(content_id),
                TrackNo=track_no,
                UUID=str(uuid.uuid4()),
                **NEW_ROW_STATUS,
            )
        )
    db.flush()
    return row


def add_streaming_content(db, spotify_track_id: str, length_seconds=None):
    """Spotify streaming content row (owner request 17/07/2026: recover a
    locally-deleted play as a streaming reference, never audio). Modeled
    byte-for-byte on the MINIMAL rows Rekordbox 7 itself writes for a
    queued-but-never-analyzed Spotify track (observed on the real DB:
    URI in FolderPath/FileNameL, FileType 25, DeliveryControl/HotCueAutoLoad
    on, empty StreamingInfo, rb_data_status 262, NULL Title - Rekordbox
    fills metadata from the service). An existing row for the same URI is
    reused/reactivated, never duplicated."""
    from datetime import datetime

    uri = SPOTIFY_TRACK_PREFIX + spotify_track_id
    existing = _first(db.query(tables.DjmdContent).filter_by(FolderPath=uri), tables.DjmdContent)
    if existing is not None:
        if int(existing.rb_local_deleted or 0):
            _apply(existing, reactivate_values())
            db.flush()
        return existing
    prop = db.query(tables.DjmdProperty).first()
    now = datetime.now()
    content_id = _new_id(db, tables.DjmdContent)
    row = tables.DjmdContent.create(
        ID=content_id,
        FolderPath=uri,
        FileNameL=uri,
        Length=int(length_seconds) if length_seconds else None,
        FileType=25,
        StockDate=now.strftime("%Y-%m-%d"),
        MasterDBID=prop.DBID if prop else None,
        MasterSongID=content_id,
        HotCueAutoLoad="on",
        DeliveryControl="on",
        ExtInfo='{"StreamingInfo": {}}',
        DeviceID=prop.DeviceID if prop else None,
        UUID=str(uuid.uuid4()),
        created_at=now,
        updated_at=now,
        rb_data_status=262,  # observed on every RB-written streaming row
        rb_local_data_status=0,
        rb_local_deleted=0,
        rb_local_synced=0,
    )
    db.add(row)
    db.flush()
    return row


# --- content -----------------------------------------------------------------------

FILE_TYPE_BY_EXT = {
    ".mp3": int(tables.FileType.MP3),
    ".m4a": int(tables.FileType.M4A),
    ".flac": int(tables.FileType.FLAC),
    ".wav": int(tables.FileType.WAV),
    ".aiff": int(tables.FileType.AIFF),
    ".aif": int(tables.FileType.AIFF),
}


def audio_metadata(path: Path) -> dict:
    """Read standard audio tags and stream properties without ever blocking import.

    Public because staged-file adoption reads the tags of a dropped file
    through THIS reader (event-staged-file-adoption): one tag reader, never
    a second one.
    """
    try:
        audio = MutagenFile(str(path), easy=True)
    except Exception:  # noqa: BLE001 - unreadable tags from any supported decoder
        return {}
    if audio is None:
        return {}
    tags = getattr(audio, "tags", None) or {}

    def first(key: str):
        values = tags.get(key) or ()
        value = str(values[0]).strip() if values else ""
        return value or None

    def number(key: str):
        value = first(key)
        head = value.split("/", 1)[0].strip() if value else ""
        return int(head) if head.isdigit() else None

    date = first("date")
    year = int(date[:4]) if date and date[:4].isdigit() else None
    info = getattr(audio, "info", None)
    bitrate = getattr(info, "bitrate", None)
    length = getattr(info, "length", None)
    return {
        "title": first("title"),
        "artist": first("artist"),
        "album": first("album"),
        "album_artist": first("albumartist"),
        "genre": first("genre"),
        "composer": first("composer"),
        "comment": first("comment"),
        "isrc": first("isrc"),
        "track_number": number("tracknumber"),
        "disc_number": number("discnumber"),
        "release_date": date,
        "release_year": year,
        "duration_ms": round(float(length) * 1000) if length else None,
        "bit_rate": round(float(bitrate) / 1000) if bitrate else None,
        "bit_depth": getattr(info, "bits_per_sample", None),
        "sample_rate": getattr(info, "sample_rate", None),
    }


def _content_metadata(db, path: Path, metadata: dict) -> dict:
    audio = audio_metadata(path)

    def value(key: str):
        supplied = metadata.get(key)
        return supplied if supplied not in (None, "") else audio.get(key)

    artist = find_or_create_artist(db, value("artist") or "Unknown Artist")
    album_artist_name = audio.get("album_artist")
    album_artist = (
        find_or_create_artist(db, album_artist_name) if album_artist_name else None
    )
    album_name = audio.get("album")
    album = find_or_create_album(db, album_name, album_artist) if album_name else None
    genre_name = audio.get("genre")
    genre = find_or_create_genre(db, genre_name) if genre_name else None
    composer_name = audio.get("composer")
    composer = find_or_create_artist(db, composer_name) if composer_name else None
    duration_ms = value("duration_ms") or 0
    return {
        "Title": value("title"),
        "ArtistID": artist.ID,
        "AlbumID": album.ID if album else None,
        "GenreID": genre.ID if genre else None,
        "Length": duration_ms // 1000 if duration_ms else None,
        "TrackNo": audio.get("track_number"),
        "BitRate": audio.get("bit_rate"),
        "BitDepth": audio.get("bit_depth"),
        "Commnt": audio.get("comment"),
        "ReleaseYear": audio.get("release_year"),
        "ISRC": value("isrc"),
        "DiscNo": audio.get("disc_number"),
        "ComposerID": composer.ID if composer else None,
        "SampleRate": audio.get("sample_rate"),
        "ReleaseDate": audio.get("release_date"),
    }


def add_content(db, staging_path, metadata: dict, *, storage_root):
    """New content row for a staged event file (SPEC-01 1.6, the POC 05
    phase-4 pattern verified on a real RB 7.x master.db).

    Load-bearing: STRING primary key with ID = MasterSongID = rb_file_id;
    FolderPath written in stored form (safety.paths.stored_form - staging
    paths are outside <storage_root>/rekordbox/ so they stay absolute);
    the artist goes through find-or-create including the soft-deleted
    self-heal. ``metadata``: {title, artist, duration_ms?, isrc?}.
    """
    from datetime import datetime

    path = Path(staging_path)
    try:
        file_stat = path.stat()
    except OSError as exc:
        raise FileNotFoundError(f"staged audio file is unavailable: {path}") from exc
    if not stat.S_ISREG(file_stat.st_mode):
        raise ValueError(f"staged audio path is not a regular file: {path}")
    content_id = _new_id(db, tables.DjmdContent)
    device = db.get_device().first()
    now = datetime.now()
    content_metadata = _content_metadata(db, path, metadata)
    row = tables.DjmdContent.create(
        ID=content_id,
        MasterSongID=content_id,
        rb_file_id=content_id,  # SPEC-01 1.6: ID = MasterSongID = rb_file_id
        UUID=str(uuid.uuid4()),
        FolderPath=stored_form(path, storage_root),
        FileNameL=path.name,
        # Unrecognized extensions land as FileType 0 (unknown); Rekordbox
        # re-derives the real type at import/analysis. Extend the
        # map only when a real event stages another container.
        FileType=FILE_TYPE_BY_EXT.get(path.suffix.lower(), 0),
        FileSize=file_stat.st_size,
        DeviceID=device.ID if device else None,
        MasterDBID=device.MasterDBID if device else None,
        StockDate=now.strftime("%Y-%m-%d"),
        DateCreated=now.strftime("%Y-%m-%d"),
        HotCueAutoLoad="on",
        **content_metadata,
        **NEW_ROW_STATUS,
    )
    db.add(row)
    db.flush()
    return row


def find_active_content_by_path(db, stored_path: str):
    """Active content row whose FolderPath equals the stored (3.2) form, or
    None. The event-apply retry guard: after a crash in the window between
    the durable master.db commit and the app-DB update, the event row is
    still 'ready' and re-running add_content would create a DUPLICATE
    content row for the same staged file - the retry must reuse this one."""
    rows = db.query(tables.DjmdContent).filter_by(FolderPath=str(stored_path)).all()
    for row in rows:
        if not int(row.rb_local_deleted or 0):
            return row
    return None


def import_recording(db, track: dict, collection: list[dict], storage_root) -> str:
    """Content id of a downloaded track, creating an entry only when needed.

    The same recording often arrives twice: it is in several followed
    playlists, or in two events. One recording is one Rekordbox entry with
    all the tags, whatever the number of files. ``collection``: the snapshot
    rows, completed here so that the next track of the batch sees this one.
    A track whose version was settled by hand keeps its own file.
    """
    stored = stored_form(track["staging_file_path"], storage_root)
    existing = find_active_content_by_path(db, stored)
    if existing is not None:
        return str(existing.ID)
    by_hand = (
        track.get("chosen_content_id") is not None  # event track
        or track.get("match_method") == "manual"  # library track
        or track.get("selected_local_path")
        or source_identity.exact_source(track)
    )
    wanted = _isrc(track.get("isrc"))
    if wanted and not by_hand:
        content_id = find_recording(track, [
            row for row in collection
            if _isrc(row.get("isrc")) == wanted
            and source_identity.available_path(row, storage_root)
        ])
        if content_id is not None:
            return str(content_id)
    metadata = {
        key: track[key] for key in ("title", "artist", "duration_ms", "isrc")
    }
    content = add_content(
        db, track["staging_file_path"], metadata, storage_root=storage_root
    )
    collection.append({
        **metadata, "content_id": str(content.ID),
        "resolved_path": track["staging_file_path"],
    })
    return str(content.ID)


def soft_delete_content(db, content_id: str) -> None:
    row = db.query(tables.DjmdContent).filter_by(ID=str(content_id)).one()
    _apply(row, soft_delete_values())
    db.flush()


def reactivate_content(db, content_id: str) -> None:
    row = db.query(tables.DjmdContent).filter_by(ID=str(content_id)).one()
    _apply(row, reactivate_values())
    db.flush()


def soft_delete_playlist(db, playlist_id: str) -> None:
    """Reversible playlist removal (event delete cleanup, SPEC-01 1.8)."""
    row = db.query(tables.DjmdPlaylist).filter_by(ID=str(playlist_id)).one()
    _apply(row, soft_delete_values())
    db.flush()


def soft_delete_mytag(db, tag_id: str) -> None:
    """Reversible MyTag removal (event delete cleanup, SPEC-01 1.8)."""
    row = db.query(tables.DjmdMyTag).filter_by(ID=str(tag_id)).one()
    _apply(row, soft_delete_values())
    db.flush()


def reassign_memberships(db, from_content_id: str, to_content_id: str) -> None:
    """Dedup keeper relink (SPEC-UNIFIED 5.4): move the loser's ACTIVE
    playlist and MyTag memberships onto the keeper, BEFORE the loser row is
    soft-deleted.

    MyTags are a set. A playlist is a sequence and may contain several
    occurrences of either copy. Replace each active occurrence at its own
    position, including when the keeper already appears elsewhere.
    Repeating the operation finds no active loser links and does nothing.
    Cues stay with their audio file. The caller refuses losers with cues.
    """
    from_id, to_id = str(from_content_id), str(to_content_id)
    for tag_link in db.query(tables.DjmdSongMyTag).filter_by(ContentID=from_id).all():
        if int(tag_link.rb_local_deleted or 0):
            continue
        tag_content(db, to_id, tag_link.MyTagID)
        _apply(tag_link, soft_delete_values())
    for song in db.query(tables.DjmdSongPlaylist).filter_by(ContentID=from_id).all():
        if int(song.rb_local_deleted or 0):
            continue
        db.add(
            tables.DjmdSongPlaylist.create(
                ID=_new_id(db, tables.DjmdSongPlaylist),
                PlaylistID=song.PlaylistID,
                ContentID=to_id,
                TrackNo=song.TrackNo,
                UUID=str(uuid.uuid4()),
                **NEW_ROW_STATUS,
            )
        )
        _apply(song, soft_delete_values())
    db.flush()


def relink_content_path(db, content_id: str, stored_path: str) -> None:
    """Manual relink writer (5.5): ONLY FolderPath changes. Cues, MyTag
    links and playlist memberships live in separate rows keyed by ContentID
    and are preserved by construction. ``stored_path`` must already be in
    the 3.2 stored form (safety.paths.stored_form) - this layer never
    re-derives it."""
    row = db.query(tables.DjmdContent).filter_by(ID=str(content_id)).one()
    row.FolderPath = stored_path
    db.flush()


def migrate_content_path(
    db,
    content_id: str,
    stored_path: str,
    *,
    update_anlz: bool,
    anlz_paths=(),
) -> None:
    """Update one content path without letting pyrekordbox own the commit.

    When analysis files exist, pyrekordbox updates their PPTH tags together
    with FolderPath, OrgFolderPath, and FileNameL. The surrounding Syncbox
    mutation remains the sole database transaction owner.
    """
    row = db.query(tables.DjmdContent).filter_by(ID=str(content_id)).one()
    if update_anlz:
        expected = {Path(path).resolve(strict=False) for path in anlz_paths}
        current = {
            Path(path).resolve(strict=False)
            for path in db.get_anlz_paths(row).values()
            if path is not None
        }
        if current != expected:
            raise ValueError(
                f"analysis files changed after preview for content {content_id}"
            )
        db.update_content_path(
            row,
            stored_path,
            save=True,
            check_path=False,
            commit=False,
        )
        return
    old_path = row.FolderPath
    row.FolderPath = stored_path
    if row.OrgFolderPath == old_path:
        row.OrgFolderPath = stored_path
    row.FileNameL = Path(stored_path).name
    db.flush()


def set_content_fields(db, content_id: str, changes: dict) -> None:
    """Write title or artist-reference Smart Fixes on one content row.

    Artist and remixer rows are shared, so references are reassigned through
    find-or-create instead of renaming an existing artist row in place.
    """
    row = db.query(tables.DjmdContent).filter_by(ID=str(content_id)).one()
    for field, value in changes.items():
        if field == "title":
            row.Title = value
        elif field == "artist":
            row.ArtistID = find_or_create_artist(db, value).ID
        elif field == "remixer":
            row.RemixerID = find_or_create_artist(db, value).ID
        else:
            raise ValueError(f"unsupported smart-fix field: {field}")
    db.flush()
