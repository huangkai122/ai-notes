from ainotes.errors import AiNotesError
from ainotes.indexer import Index
from ainotes.models import NoteType, Status


def _snippet(title: str, body: str, needles: list[str]) -> str:
    text = " ".join(body.split())
    folded = text.casefold()
    offsets = [offset for term in needles if (offset := folded.find(term)) >= 0]
    if needles and not offsets and any(term in title.casefold() for term in needles):
        text = title
    start = max(0, min(offsets, default=0) - 35)
    end = start + 160
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


def search(
    index: Index,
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
    if limit < 1:
        raise AiNotesError("limit 必须大于 0。")
    if offset < 0:
        raise AiNotesError("offset 不能小于 0。")
    if "\0" in query:
        raise AiNotesError("检索词不能包含空字符。")

    terms = list(dict.fromkeys(query.split()))
    long_terms = [term for term in terms if len(term) >= 3]
    short_terms = [term.casefold() for term in terms if len(term) < 3]
    conditions = ["n.status = ?"]
    parameters: list = [status]
    source = "notes n"
    score = "0.0"

    if long_terms:
        source += " JOIN notes_fts ON notes_fts.rowid = n.rowid"
        score = "-bm25(notes_fts, 3.0, 1.0)"
        conditions.append("notes_fts MATCH ?")
        parameters.append(" AND ".join('"' + term.replace('"', '""') + '"' for term in long_terms))
    for term in short_terms:
        conditions.append("(instr(casefold(n.title), ?) > 0 OR instr(casefold(n.body), ?) > 0)")
        parameters.extend((term, term))

    if note_type is not None:
        conditions.append("n.type = ?")
        parameters.append(note_type)
    elif not all_types:
        conditions.append("n.type IN ('fact', 'asset')")
    if project is not None:
        conditions.append("n.project = ?")
        parameters.append(project)
    for tag in dict.fromkeys(tags or ()):
        conditions.append("EXISTS (SELECT 1 FROM note_tags WHERE note_id = n.id AND tag = ?)")
        parameters.append(tag)

    where = " AND ".join(conditions)
    needles = [term.casefold() for term in terms]
    with index.read() as connection:
        rows = connection.execute(
            f"SELECT n.id, n.title, n.type, n.project, n.modified, n.body, {score} AS score"
            f" FROM {source} WHERE {where}"
            " ORDER BY score DESC, n.modified DESC, n.id DESC LIMIT ? OFFSET ?",
            (*parameters, limit, offset),
        )
        results = []
        for row in rows:
            result = {
                "id": row["id"], "title": row["title"], "type": row["type"],
                "snippet": _snippet(row["title"], row["body"], needles),
                "score": row["score"],
            }
            if include_details:
                result.update(project=row["project"], modified=row["modified"])
            results.append(result)
        return results
