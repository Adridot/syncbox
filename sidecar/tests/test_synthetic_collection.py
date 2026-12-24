"""Exercise the library and event workflows with two offline tracks in plain SQLite.

The private cases retain their own fixture gates. These tests reuse their
assertions without exercising SQLCipher, Rekordbox processes, update sequences
or pyrekordbox's playlist XML writer.
"""

import sqlite3
import uuid
from contextlib import closing
from itertools import count
from pathlib import Path

import pytest
import test_events_service as event_cases
import test_library_service as library_cases
from pyrekordbox.masterdb import models as tables
from pyrekordbox.masterdb.registry import RekordboxAgentRegistry
from sqlalchemy import URL, MetaData, create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from syncbox import (
    appdb,
    event_delete,
    events_service,
    library_service,
    rb,
    rb_write,
    repos,
)
from syncbox.safety import process_guard


class _CollectionSession(Session):
    """Provide the few pyrekordbox methods used by these workflows."""

    playlist_xml = None

    @property
    def session(self):
        return self

    def generate_unused_id(self, table):
        return next(self.info["ids"])

    def get_playlist(self, **filters):
        return self.query(tables.DjmdPlaylist).filter_by(**filters)

    def get_device(self):
        return self.query(tables.DjmdDevice)


def _engine(path):
    return create_engine(URL.create("sqlite", database=str(path)), poolclass=NullPool)


def _create_schema(engine):
    # pyrekordbox maps every column as required, even optional metadata.
    # Relax only the cloned schema, leaving the global ORM mappings untouched.
    schema = MetaData()
    for table in tables.DjmdContent.metadata.tables.values():
        clone = table.to_metadata(schema)
        for column in clone.columns:
            if not column.primary_key:
                column.nullable = True
    schema.create_all(engine)


def _seed_collection(path, ids, *, engine=None):
    if engine is None:
        engine = _engine(path)
    _create_schema(engine)
    with _CollectionSession(engine, info={"ids": ids}) as db:
        artist = rb_write.find_or_create_artist(db, "Synthetic Artist")
        for content_id in ("1", "2"):
            db.add(
                tables.DjmdContent.create(
                    ID=content_id,
                    MasterSongID=content_id,
                    rb_file_id=content_id,
                    ArtistID=artist.ID,
                    Title=f"Track {content_id}",
                    ISRC=f"USUS1110031{content_id}",
                    FolderPath=str(path.parent / "offline" / f"{content_id}.wav"),
                    UUID=str(uuid.uuid4()),
                    Length=90,
                    **rb_write.NEW_ROW_STATUS,
                )
            )
        tag = rb_write.find_or_create_mytag(db, "Other", "Situation")
        rb_write.tag_content(db, "2", tag.ID)
        db.commit()


@pytest.fixture
def synthetic_collection(tmp_path, monkeypatch):
    source = tmp_path / "synthetic"
    source.mkdir()
    fixture = source / "master.db"
    ids = count(100)
    _seed_collection(fixture, ids)
    (source / "masterPlaylists6.xml").write_text("<empty/>", encoding="utf-8")
    copy = tmp_path / "live" / "master.db"

    def check_copy(path):
        if Path(path).resolve() != copy:
            raise AssertionError("Only the disposable SQLite copy may be opened")

    def open_db(path):
        check_copy(path)
        return _CollectionSession(_engine(copy), info={"ids": ids})

    def open_readonly(path):
        check_copy(path)
        return sqlite3.connect(f"{copy.as_uri()}?mode=ro", uri=True)

    for module in (library_cases, event_cases):
        monkeypatch.setattr(module, "FIXTURE", fixture)
        monkeypatch.setattr(module, "TESTDATA", source)
    for module in (rb, library_service, event_delete):
        monkeypatch.setattr(module, "open_readonly", open_readonly)
    for module in (rb_write, library_service, events_service, event_delete):
        monkeypatch.setattr(module, "open_rekordbox", open_db)
    monkeypatch.setattr(process_guard, "assert_mutation_ready", check_copy)
    # The plain SQLAlchemy session has no pyrekordbox commit hooks to drain
    # the process-wide update buffer. Keep synthetic updates out of it.
    with RekordboxAgentRegistry.disabled():
        yield


@pytest.mark.parametrize(
    "scenario",
    [
        library_cases.test_apply_to_rekordbox_tags_and_imports,
        library_cases.test_apply_conflicts_on_missing_mytag_and_writes_nothing,
    ],
    ids=["reapply-imported", "missing-mytag"],
)
def test_synthetic_library_apply(synthetic_collection, tmp_path, monkeypatch, scenario):
    with closing(appdb.open_app_db(tmp_path / "app.db")) as conn:
        source = repos.add_source(
            conn, library_cases.PLAYLIST_ID, name="old", tags=["House"]
        )
        scenario(conn, source, tmp_path, monkeypatch)


def test_synthetic_event_lifecycle(synthetic_collection, tmp_path, monkeypatch):
    event_cases.test_event_lifecycle_on_real_db(tmp_path, monkeypatch)
