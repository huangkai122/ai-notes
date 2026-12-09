import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Annotated

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, model_validator

NOTE_ID = r"^[0-9]{8}T[0-9]{6}-[a-z0-9]+(?:-[a-z0-9]+)*$"
SECRET_REF = re.compile(r"(?:env:[A-Za-z_]\w*|(?:kp|age)://[\w.-]+(?:/[\w .-]+)*)")
FINGERPRINT = re.compile(r"(?:[A-Za-z0-9_-]{4}|sk-)(?:\.{3}|…)[A-Za-z0-9_-]{4}")


class NoteType(StrEnum):
    FACT = "fact"
    SESSION = "session"
    TOPIC = "topic"
    ASSET = "asset"


class Status(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


def validate_title(title: str) -> str:
    if not title.strip() or any(char in title for char in ("\n", "\r", "\0")):
        raise ValueError("标题必须是非空的单行文字。")
    return title


Title = Annotated[str, AfterValidator(validate_title)]
NoteId = Annotated[str, Field(pattern=NOTE_ID)]


class Note(BaseModel):
    model_config = ConfigDict(extra="allow", hide_input_in_errors=True)

    id: NoteId
    type: NoteType
    title: Title
    created: AwareDatetime
    modified: AwareDatetime
    tags: list[str] = Field(default_factory=list)
    project: str = ""
    source: str = ""
    links: list[str] = Field(default_factory=list)
    secret_ref: str = ""
    status: Status = Status.ACTIVE
    fingerprint: str = ""

    @model_validator(mode="after")
    def validate_metadata(self) -> "Note":
        if self.modified < self.created:
            raise ValueError("modified 不能早于 created。")
        if self.type != NoteType.ASSET and (self.secret_ref or self.fingerprint):
            raise ValueError("只有 asset 可以填写凭证引用或指纹。")
        if self.secret_ref and not SECRET_REF.fullmatch(self.secret_ref):
            raise ValueError("secret_ref 必须是 env:NAME、kp://名称/条目或 age://名称/条目。")
        if self.fingerprint and not FINGERPRINT.fullmatch(self.fingerprint):
            raise ValueError("指纹应使用前缀...后四位的遮盖格式。")
        return self

    @property
    def slug(self) -> str:
        return self.id.split("-", 1)[1]

    def frontmatter(self) -> dict:
        excluded = set() if self.fingerprint else {"fingerprint"}
        return self.model_dump(mode="json", exclude=excluded)


class SaveNote(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    type: NoteType = NoteType.FACT
    title: Title
    body: str = ""
    tags: list[str] | None = None
    project: str | None = None
    source: str | None = None
    links: list[str] | None = None
    id: NoteId | None = None
    secret_ref: str | None = None
    fingerprint: str | None = None
    status: Status | None = None


@dataclass(frozen=True)
class Document:
    note: Note
    body: str
    path: Path
