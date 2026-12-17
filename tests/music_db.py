"""A small synthetic music database for sandbox tests; every name in it is invented."""

import sqlite3
from pathlib import Path

TRACKS = 3503


def build_music_db(path: Path) -> Path:
    connection = sqlite3.connect(path)
    try:
        connection.executescript(
            """
            CREATE TABLE Artist (ArtistId INTEGER PRIMARY KEY, Name TEXT NOT NULL);
            CREATE TABLE Album (
                AlbumId INTEGER PRIMARY KEY,
                Title TEXT NOT NULL,
                ArtistId INTEGER NOT NULL REFERENCES Artist (ArtistId)
            );
            CREATE TABLE Track (
                TrackId INTEGER PRIMARY KEY,
                Name TEXT NOT NULL,
                AlbumId INTEGER REFERENCES Album (AlbumId),
                Composer TEXT,
                Milliseconds INTEGER NOT NULL,
                UnitPrice REAL NOT NULL,
                Sample BLOB
            );
            CREATE INDEX IFK_TrackAlbumId ON Track (AlbumId);
            """
        )
        connection.executemany(
            "INSERT INTO Artist VALUES (?, ?)", [(i, f"Artist {i}") for i in range(1, 51)]
        )
        connection.executemany(
            "INSERT INTO Album VALUES (?, ?, ?)",
            [(i, f"Album {i}", (i % 50) + 1) for i in range(1, 201)],
        )
        connection.executemany(
            "INSERT INTO Track VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    i,
                    f"Track {i}",
                    (i % 200) + 1,
                    None if i % 3 == 0 else f"Composer {i % 17}",
                    180_000 + i * 7,
                    0.99 if i % 5 else 1.99,
                    bytes([i % 256, 0]) if i % 10 == 0 else None,
                )
                for i in range(1, TRACKS + 1)
            ],
        )
        connection.commit()
    finally:
        connection.close()
    return path
