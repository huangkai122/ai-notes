import os
import re
import tempfile
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock

import yaml
from pydantic import ValidationError

from ainotes.assets import validate_content
from ainotes.config import NOTE_DIRS
from ainotes.errors import AiNotesError
from ainotes.models import Document, Note, SaveNote, Status

FRONTMATTER = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.DOTALL)
SafeLoader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
_registry_lock = Lock()


@dataclass
class _Locks:
    write: Lock = field(default_factory=Lock)
    commit: Lock = field(default_factory=Lock)


_vault_locks: dict[Path, _Locks] = {}


def describe_validation(error: ValidationError) -> str:
    first = error.errors(include_url=False, include_input=False, include_context=False)[0]
    field = ".".join(str(part) for part in first["loc"]) or "frontmatter"
    return f"{field} 校验失败。{first['msg']}"


def read_document(path: Path) -> Document:
    try:
        raw = path.read_text(encoding="utf-8-sig")
        match = FRONTMATTER.match(raw)
        if match is None:
            raise AiNotesError("缺少合法的 YAML frontmatter。")
        metadata = yaml.load(match[1], Loader=SafeLoader)
        note = Note.model_validate(metadata)
        document = Document(note, raw[match.end():].removeprefix("\n"), path)
        validate_content(document)
        return document
    except ValidationError as exc:
        raise AiNotesError(f"{path.name}：{describe_validation(exc)}") from exc
    except (UnicodeError, yaml.YAMLError) as exc:
        raise AiNotesError(f"{path.name} 包含无效的 UTF-8 或 YAML。") from exc
    except AiNotesError as exc:
        raise AiNotesError(f"{path.name}：{exc}") from exc


def atomic_write(path: Path, content: str) -> None:
    staging = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="\n", dir=path.parent,
        prefix=f".{path.name}.", suffix=".tmp", delete=False,
    )
    temporary_path = Path(staging.name)
    try:
        with staging:
            staging.write(content)
            staging.flush()
            os.fsync(staging.fileno())
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


def new_id(title: str, now: datetime, taken: set[str]) -> str:
    timestamp = now.strftime("%Y%m%dT%H%M%S")
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_title.lower()).strip("-")[:60].rstrip("-")
    base = f"{timestamp}-{slug or f'note-{timestamp[-6:]}'}"
    candidate = base
    counter = 2
    while candidate in taken:
        candidate = f"{base}-{counter}"
        counter += 1
    return candidate


def _normalized(title: str) -> str:
    return "".join(title.split()).casefold()


def _find_duplicate(documents: list[Document], draft: SaveNote) -> Document | None:
    candidates = [
        document for document in documents
        if document.note.type == draft.type
        and document.note.project == (draft.project or "")
        and document.note.status == Status.ACTIVE
    ]
    exact = [document for document in candidates if document.note.title == draft.title]
    tag_set = set(draft.tags or ())
    normalized_title = _normalized(draft.title)
    matches = exact or [
        document for document in candidates
        if _normalized(document.note.title) == normalized_title
        and not tag_set.isdisjoint(document.note.tags)
    ]
    if len(matches) > 1:
        ids = ", ".join(document.note.id for document in matches)
        raise AiNotesError(f"多篇笔记符合查重规则，请用 id 指定目标。{ids}")
    return matches[0] if matches else None


class Store:
    def __init__(self, vault: Path) -> None:
        self.root = vault.resolve() / "notes"
        with _registry_lock:
            if self.root not in _vault_locks:
                _vault_locks[self.root] = _Locks()
            self.write_lock = _vault_locks[self.root].write
            self.commit_lock = _vault_locks[self.root].commit

    def documents(self) -> list[Document]:
        documents = []
        seen_ids: set[str] = set()
        for path in sorted(self.root.rglob("*.md")):
            if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(self.root):
                continue
            document = read_document(path)
            if document.note.id in seen_ids:
                raise AiNotesError(f"发现重复笔记 ID {document.note.id}，请检查 {path.name}。")
            seen_ids.add(document.note.id)
            documents.append(document)
        return documents

    def prepare_save(self, draft: SaveNote, documents: list[Document]) -> tuple[Document, str]:
        now = datetime.now(UTC)
        if draft.id is not None:
            existing = next((item for item in documents if item.note.id == draft.id), None)
            if existing is None:
                raise AiNotesError(f"找不到笔记 ID {draft.id}。")
            if existing.note.type != draft.type:
                raise AiNotesError("更新现有笔记时须使用原笔记类型。")
        else:
            existing = _find_duplicate(documents, draft)

        changes = draft.model_dump(exclude_none=True, exclude={"body", "id"})
        for field in ("tags", "links"):
            if field in changes:
                changes[field] = list(dict.fromkeys(item.strip() for item in changes[field] if item.strip()))
        if existing is None:
            taken = {document.note.id for document in documents} | {
                document.path.stem for document in documents
            }
            note_id = new_id(draft.title, now, taken)
            path = self.root / NOTE_DIRS[draft.type] / f"{note_id}.md"
            note = Note(id=note_id, created=now, modified=now, **changes)
            body = f"# {note.title}\n\n{draft.body}".rstrip() + "\n"
            return Document(note, body, path), "created"

        metadata = existing.note.model_dump()
        metadata.update(changes)
        metadata["modified"] = max(now, existing.note.modified)
        if draft.links is not None:
            metadata["links"] = list(dict.fromkeys(existing.note.links + changes["links"]))
        if draft.tags is not None:
            metadata["tags"] = list(dict.fromkeys(existing.note.tags + changes["tags"]))
        note = Note.model_validate(metadata)
        previous_heading = f"# {existing.note.title}\n"
        body = existing.body
        if body.startswith(previous_heading):
            body = f"# {note.title}\n" + body[len(previous_heading):]
        if draft.body.strip():
            body = f"{body.rstrip()}\n\n---\n\n{now.isoformat()}\n\n{draft.body.rstrip()}\n"
        return Document(note, body, existing.path), "updated"

    def write(self, document: Document) -> None:
        if not document.path.resolve().is_relative_to(self.root):
            raise AiNotesError("笔记路径必须位于 vault 的 notes 目录内。")
        validate_content(document)
        metadata = yaml.safe_dump(
            document.note.frontmatter(), allow_unicode=True, sort_keys=False
        ).rstrip()
        atomic_write(document.path, f"---\n{metadata}\n---\n\n{document.body}")
