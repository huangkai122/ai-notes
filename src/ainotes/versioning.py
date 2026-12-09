import os
import subprocess
from pathlib import Path

from ainotes.errors import AiNotesError
from ainotes.models import Document
from ainotes.store import atomic_write

VAULT_IGNORE = (
    "/.ainotes/index.db*",
    "/.ainotes/.index-*.tmp*",
    "/notes/**/*.tmp",
    ".env",
    ".env.*",
    "*.kdbx",
    "*.age",
)


def _git(vault: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(vault), *args],
        check=True,
        capture_output=True,
        timeout=15,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )


def initialize_git(vault: Path) -> None:
    try:
        if not (vault / ".git").exists():
            _git(vault, "init", "--quiet")
    except (OSError, subprocess.SubprocessError) as exc:
        raise AiNotesError("无法初始化 vault Git 仓库，请检查 Git 安装和目录权限。") from exc
    ignore = vault / ".gitignore"
    original = ignore.read_text(encoding="utf-8-sig") if ignore.exists() else ""
    missing = [rule for rule in VAULT_IGNORE if rule not in original.splitlines()]
    if missing:
        separator = "\n" if original and not original.endswith("\n") else ""
        atomic_write(ignore, original + separator + "\n".join(missing) + "\n")


def commit(vault: Path, document: Document, action: str) -> str | None:
    path = document.path.relative_to(vault).as_posix()
    try:
        _git(vault, "--literal-pathspecs", "add", "--", path)
        _git(
            vault, "--literal-pathspecs", "commit", "--only", "--quiet", "-m",
            f"notes: {action} {document.note.title}", "--", path,
        )
    except (OSError, subprocess.SubprocessError):
        return "笔记已保存，Git 提交未完成。请检查 vault 的 Git 状态和用户身份配置。"
    return None
