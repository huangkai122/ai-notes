import re
from collections import defaultdict

from ainotes.errors import AiNotesError
from ainotes.models import Document

WIKILINK = re.compile(r"\[\[([^\[\]\r\n]+)\]\]")


def _target(reference: str) -> str:
    return reference.split("|", 1)[0].split("#", 1)[0].strip()


def references(document: Document) -> list[str]:
    targets = [_target(ref) for ref in WIKILINK.findall(document.body)]
    return list(dict.fromkeys(ref for ref in (*document.note.links, *targets) if ref))


class Graph:
    def __init__(self, documents: list[Document]) -> None:
        self.documents = documents
        self.by_id = {document.note.id: document for document in documents}
        self.by_reference: dict[str, dict[str, Document]] = defaultdict(dict)
        for document in documents:
            for key in (document.note.slug, document.note.title, document.path.stem):
                self.by_reference[key.casefold()][document.note.id] = document

    def candidates(self, reference: str) -> list[Document]:
        if reference in self.by_id:
            return [self.by_id[reference]]
        named = self.by_reference.get(reference.casefold())
        if named:
            return list(named.values())
        basename = reference.replace("\\", "/").rsplit("/", 1)[-1].removesuffix(".md")
        if basename in self.by_id:
            return [self.by_id[basename]]
        return list(self.by_reference.get(basename.casefold(), {}).values())

    def resolve(self, reference: str) -> Document:
        matches = self.candidates(reference)
        if not matches:
            raise AiNotesError("找不到目标笔记，请检查 ID、slug 或标题。")
        if len(matches) > 1:
            ids = ", ".join(document.note.id for document in matches)
            raise AiNotesError(f"有多个同名目标，请用 ID 指定。{ids}")
        return matches[0]

    def backlinks(self, target: Document) -> list[dict]:
        result = []
        for document in self.documents:
            if document.note.id == target.note.id:
                continue
            for reference in references(document):
                matches = self.candidates(reference)
                if len(matches) == 1 and matches[0].note.id == target.note.id:
                    result.append({
                        "id": document.note.id,
                        "title": document.note.title,
                        "type": document.note.type,
                    })
                    break
        return sorted(result, key=lambda row: row["id"])

    def outgoing(self, source: Document) -> list[dict]:
        result = {}
        for reference in references(source):
            matches = self.candidates(reference)
            if len(matches) == 1:
                note = matches[0].note
                result[note.id] = {"id": note.id, "title": note.title}
        return list(result.values())
