import os
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from datetime import UTC
from pathlib import Path
from typing import Iterator

from ainotes.errors import AiNotesError
from ainotes.models import Document, NoteType, Status

SCHEMA = """
CREATE TABLE notes (
    rowid INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    type TEXT NOT NULL,
    project TEXT NOT NULL,
    status TEXT NOT NULL,
    modified TEXT NOT NULL
);
CREATE TABLE note_tags (
    note_id TEXT NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    tag TEXT NOT NULL,
    PRIMARY KEY (note_id, tag)
);
CREATE VIRTUAL TABLE notes_fts USING fts5(title, body, tokenize='trigram');
"""
UPSERT = """
INSERT INTO notes (id, title, body, type, project, status, modified)
VALUES (?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(id) DO UPDATE SET
    title = excluded.title, body = excluded.body, type = excluded.type,
    project = excluded.project, status = excluded.status, modified = excluded.modified
"""


def _fields(document: Document) -> tuple:
    note = document.note
    modified = note.modified.astimezone(UTC).isoformat(timespec="microseconds")
    return note.id, note.title, document.body, note.type, note.project, note.status, modified


def _tags(document: Document) -> list[tuple[str, str]]:
    return [(document.note.id, tag) for tag in dict.fromkeys(document.note.tags)]


@contextmanager
def _connect(path: Path) -> Iterator[sqlite3.Connection]:
    with closing(sqlite3.connect(path)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.create_function("casefold", 1, str.casefold, deterministic=True)
        yield connection


class Index:
    def __init__(self, vault: Path) -> None:
        self.path = vault / ".ainotes" / "index.db"
        self.stale = self.path.with_suffix(".db.stale")

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        if not self.path.is_file() or self.stale.exists():
            raise AiNotesError("索引需要重建，请运行 ainotes reindex。")
        try:
            with _connect(self.path) as connection:
                yield connection
        except sqlite3.Error as exc:
            raise AiNotesError("无法读取索引，请运行 ainotes reindex。") from exc

    def upsert(self, document: Document) -> None:
        with _connect(self.path) as connection, connection:
            connection.execute(UPSERT, _fields(document))
            rowid = connection.execute(
                "SELECT rowid FROM notes WHERE id = ?", (document.note.id,)
            ).fetchone()["rowid"]
            connection.execute("DELETE FROM notes_fts WHERE rowid = ?", (rowid,))
            connection.execute(
                "INSERT INTO notes_fts (rowid, title, body) VALUES (?, ?, ?)",
                (rowid, document.note.title, document.body),
            )
            connection.execute("DELETE FROM note_tags WHERE note_id = ?", (document.note.id,))
            connection.executemany("INSERT INTO note_tags VALUES (?, ?)", _tags(document))

    def rebuild(self, documents: list[Document]) -> int:
        descriptor, filename = tempfile.mkstemp(
            dir=self.path.parent, prefix=".index-", suffix=".tmp"
        )
        os.close(descriptor)
        staging = Path(filename)
        try:
            with _connect(staging) as connection, connection:
                connection.executescript(SCHEMA)
                connection.executemany(UPSERT, (_fields(document) for document in documents))
                connection.execute(
                    "INSERT INTO notes_fts (rowid, title, body) SELECT rowid, title, body FROM notes"
                )
                connection.executemany(
                    "INSERT INTO note_tags VALUES (?, ?)",
                    (tag for document in documents for tag in _tags(document)),
                )
            os.replace(staging, self.path)
            self.stale.unlink(missing_ok=True)
        except sqlite3.Error as exc:
            if "fts5" in str(exc) or "trigram" in str(exc):
                raise AiNotesError("当前 Python 的 SQLite 缺少 FTS5 trigram 支持。") from exc
            raise AiNotesError("索引重建失败，请检查 vault 和磁盘状态。") from exc
        finally:
            staging.unlink(missing_ok=True)
        return len(documents)

    def recent(self, limit: int, note_type: NoteType | None = None) -> list[dict]:
        if limit < 1:
            raise AiNotesError("limit 必须大于 0。")
        params = (Status.ACTIVE, note_type, limit) if note_type else (Status.ACTIVE, limit)
        type_filter = " AND type = ?" if note_type else ""
        with self.read() as connection:
            rows = connection.execute(
                "SELECT id, title, modified FROM notes WHERE status = ?"
                f"{type_filter} ORDER BY modified DESC, id DESC LIMIT ?",
                params,
            )
            return [dict(row) for row in rows]

    def stats(self, *, include_projects: bool = False) -> dict:
        with self.read() as connection:
            by_type = dict.fromkeys((kind.value for kind in NoteType), 0)
            by_type.update(connection.execute("SELECT type, count(*) FROM notes GROUP BY type"))
            by_tag = dict(connection.execute("SELECT tag, count(*) FROM note_tags GROUP BY tag"))
            last_updated = connection.execute("SELECT max(modified) FROM notes").fetchone()[0]
            result = {"by_type": by_type, "by_tag": by_tag, "last_updated": last_updated}
            if include_projects:
                rows = connection.execute(
                    "SELECT DISTINCT project FROM notes WHERE project <> '' ORDER BY project"
                )
                result["projects"] = [row["project"] for row in rows]
            return result
