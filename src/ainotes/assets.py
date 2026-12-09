import json
import re

from ainotes.errors import AiNotesError
from ainotes.models import FINGERPRINT, SECRET_REF, Document, NoteType

KNOWN_SECRET = re.compile(
    r"(?:\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|"
    r"github_pat_[A-Za-z0-9_]{20,}|AKIA[A-Z0-9]{16}|xox[baprs]-[A-Za-z0-9-]{16,})"
    r"|-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----)"
)
ASSIGNED_SECRET = re.compile(
    r"""(?ix)
    (?<![\w-]) (?:api[ _-]?key|access[ _-]?token|token|password|passwd|secret|密码|密钥)
    ["']? \s* [:：=] \s*
    (?:"([^"\r\n]+)"|'([^'\r\n]+)'|([^\s,;]+))
    """
)
PLACEHOLDER = re.compile(r"\*+|\.{3}|…|<[^>]+>|\$\{[^}]+\}|\$env:\w+|REDACTED", re.I)


def validate_content(document: Document) -> None:
    metadata = json.dumps(document.note.frontmatter(), ensure_ascii=False)
    text = f"{metadata}\n{document.body}"
    if KNOWN_SECRET.search(text):
        raise AiNotesError("检测到疑似明文凭证，请使用保险库引用或遮盖指纹。")
    if document.note.type != NoteType.ASSET:
        return

    for match in ASSIGNED_SECRET.finditer(text):
        value = next(group for group in match.groups() if group is not None).strip()
        if not any(pattern.fullmatch(value) for pattern in (SECRET_REF, FINGERPRINT, PLACEHOLDER)):
            raise AiNotesError("资产卡含疑似明文凭证，请使用保险库引用或遮盖指纹。")
