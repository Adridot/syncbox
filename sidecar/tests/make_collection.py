"""Write an encrypted Rekordbox collection of made-up tracks in tests/testdata.

It opens to the tests that need a real SQLCipher file, on a machine without a
private copy of a collection (see testdata/README.md). From sidecar/:

    PYTHONPATH=src uv run python tests/make_collection.py
"""

import uuid
from datetime import datetime
from itertools import count
from pathlib import Path

import syncbox  # noqa: F401 - before pyrekordbox, as in conftest.py
import sqlcipher3
from pyrekordbox.masterdb.registry import RekordboxAgentRegistry
from sqlalchemy import create_engine
from test_synthetic_collection import _CollectionSession, _create_schema, tables

from syncbox import rb, rb_write

TESTDATA = Path(__file__).with_name("testdata")
STATUS = rb_write.NEW_ROW_STATUS
NOW = datetime(2026, 1, 1)
ODD_TITLES = {9: "Track 9 [www.site.com]", 10: "Track 10  x "}  # something to fix


def make_collection(directory: Path) -> None:
    path = directory / "master.db"
    if path.exists():
        raise SystemExit(f"{path} exists: left as it is")
    engine = create_engine(
        f"sqlite+pysqlcipher://:{rb.rekordbox_key()}@/{path}?", module=sqlcipher3
    )
    _create_schema(engine)
    with (
        RekordboxAgentRegistry.disabled(),
        _CollectionSession(engine, info={"ids": count(5000)}) as db,
    ):
        def add(table, **values):
            db.add(table.create(UUID=str(uuid.uuid4()), **values, **STATUS))

        db.add(tables.AgentRegistry.create(
            registry_id="localUpdateCount", int_1=1000,
            date_1=NOW, date_2=NOW, created_at=NOW, updated_at=NOW))
        db.add(tables.DjmdProperty.create(DBID="42", DBVersion="6000"))
        add(tables.DjmdDevice, ID="1", MasterDBID="42", Name="synthetic")
        add(tables.DjmdGenre, ID="1", Name="House")
        add(tables.DjmdKey, ID="1", ScaleName="8A")
        artist = rb_write.find_or_create_artist(db, "Synthetic Artist")
        db.flush()
        for i in range(1, 1201):
            add(tables.DjmdContent, ID=str(i), MasterSongID=str(i), rb_file_id=str(i),
                ArtistID=artist.ID, GenreID="1", KeyID="1",
                Title=ODD_TITLES.get(i, f"Track {i}"), ISRC=f"USUS1{i:07d}",
                FolderPath=f"/offline/{i}.wav", FileNameL=f"{i}.wav",
                Length=200, BitRate=320, DJPlayCount=1, StockDate="2026-01-01",
                created_at=NOW, updated_at=NOW, rb_local_usn=i)
        tag = rb_write.find_or_create_mytag(db, "Other", "Situation")
        rb_write.tag_content(db, "2", tag.ID)
        playlist = rb_write.create_plain_playlist(db, "Club", "root", ["2", "3", "4"])
        add(tables.DjmdCue, ID="1", ContentID="2", InMsec=0, Kind=0)
        db.commit()
        node = f"{int(playlist.ID):X}"
    engine.dispose()
    (directory / "masterPlaylists6.xml").write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<MASTER_PLAYLIST Version="3.0.0" AutomaticSync="0">
<PRODUCT Name="rekordbox" Version="7.2.0" Company="AlphaTheta"/>
<PLAYLISTS><NODE Id="{node}" ParentId="0" Attribute="0" Timestamp="1767225600000" Lib_Type="0" CheckType="0"/></PLAYLISTS>
</MASTER_PLAYLIST>
""")


if __name__ == "__main__":
    make_collection(TESTDATA)
