import sqlite3
from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, datetime

from pydantic import ValidationError

from ainotes import versioning
from ainotes.config import CONFIG_PATH, Settings, initialize_layout
from ainotes.errors import AiNotesError
from ainotes.graph import Graph
from ainotes.indexer import Index
from ainotes.models import Document, NoteType, SaveNote, Status
from ainotes.search import search
from ainotes.store import Store, describe_validation


class Vault:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.path = settings.vault.resolve()
        self.store = Store(self.path)
        self.index = Index(self.path)

    def initialize(self) -> dict:
        with self.store.write_lock:
            initialize_layout(self.settings)
            if not self.index.path.exists():
                self.index.rebuild(self.store.documents())
            versioning.initialize_git(self.path)
        return {"vault": str(self.path), "initialized": True}

    def require_initialized(self) -> None:
        if not (self.path / CONFIG_PATH).is_file():
            raise AiNotesError(f"请先初始化 vault（{self.path}）。")

    def _commit_guard(self):
        # A second mutation can't replace a note while Git records this version.
        return self.store.commit_lock if self.settings.git_auto_commit else nullcontext()

    def _persist(self, document: Document) -> list[str]:
        previously_stale = self.index.stale.exists()
        self.index.stale.touch(exist_ok=True)
        try:
            self.store.write(document)
        except (AiNotesError, OSError):
            if not previously_stale:
                self.index.stale.unlink(missing_ok=True)
            raise

        try:
            self.index.upsert(document)
            if not previously_stale:
                self.index.stale.unlink()
        except (sqlite3.Error, OSError):
            return ["笔记已保存，索引待重建。请运行 ainotes reindex。"]
        if previously_stale:
            return ["笔记已保存，索引待重建。请运行 ainotes reindex。"]
        return []

    def _commit(self, document: Document, action: str, warnings: list[str]) -> None:
        if self.settings.git_auto_commit:
            warning = versioning.commit(self.path, document, action)
            if warning:
                warnings.append(warning)

    def save(self, **fields) -> dict:
        self.require_initialized()
        try:
            draft = SaveNote.model_validate(fields)
            with self._commit_guard():
                with self.store.write_lock:
                    document, action = self.store.prepare_save(draft, self.store.documents())
                    warnings = self._persist(document)
                self._commit(document, action, warnings)
        except ValidationError as exc:
            raise AiNotesError(describe_validation(exc)) from exc
        result = {"id": document.note.id, "path": str(document.path), "action": action}
        if warnings:
            result["warnings"] = warnings
        return result

    def link(self, from_id: str, to_id: str) -> dict:
        self.require_initialized()
        with self._commit_guard():
            with self.store.write_lock:
                graph = Graph(self.store.documents())
                source, target = graph.resolve(from_id), graph.resolve(to_id)
                result = {"from": source.note.id, "to": target.note.id, "linked": True}
                if target.note.id in source.note.links:
                    return result
                note = source.note.model_copy(update={
                    "links": [*source.note.links, target.note.id],
                    "modified": max(datetime.now(UTC), source.note.modified),
                })
                document = replace(source, note=note)
                warnings = self._persist(document)
            self._commit(document, "updated", warnings)
        if warnings:
            result["warnings"] = warnings
        return result

    def get(self, reference: str, *, include_outgoing: bool = False) -> dict:
        self.require_initialized()
        with self.store.write_lock:
            graph = Graph(self.store.documents())
            document = graph.resolve(reference)
            result = {
                "frontmatter": document.note.frontmatter(),
                "body": document.body,
                "backlinks": graph.backlinks(document),
            }
            if include_outgoing:
                result["outgoing"] = graph.outgoing(document)
            return result

    def search(
        self,
        query: str,
        *,
        note_type: NoteType | None = None,
        tags: list[str] | None = None,
        project: str | None = None,
        status: Status = Status.ACTIVE,
        limit: int = 10,
        all_types: bool = False,
        offset: int = 0,
        include_details: bool = False,
    ) -> list[dict]:
        self.require_initialized()
        with self.store.write_lock:
            return search(
                self.index, query, note_type=note_type, tags=tags, project=project,
                status=status, limit=limit, all_types=all_types, offset=offset,
                include_details=include_details,
            )

    def recent(self, limit: int = 10, note_type: NoteType | None = None) -> list[dict]:
        self.require_initialized()
        with self.store.write_lock:
            return self.index.recent(limit, note_type)

    def stats(self, *, include_projects: bool = False) -> dict:
        self.require_initialized()
        with self.store.write_lock:
            return self.index.stats(include_projects=include_projects)

    def reindex(self) -> dict:
        self.require_initialized()
        with self.store.write_lock:
            count = self.index.rebuild(self.store.documents())
        return {"indexed": count}
