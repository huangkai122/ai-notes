import json
import sys
import webbrowser
from collections.abc import Callable
from enum import StrEnum
from importlib.resources import files
from io import TextIOWrapper
from pathlib import Path
from typing import Annotated

import typer
import yaml
from rich.console import Console
from rich.table import Table

from ainotes.config import load_settings
from ainotes.core import Vault
from ainotes.errors import AiNotesError
from ainotes.models import NoteType, Status

app = typer.Typer(help="管理本地 Markdown 笔记。", no_args_is_help=True, add_completion=False)
console = Console(markup=False, highlight=False)
VaultOption = Annotated[Path | None, typer.Option("--vault", help="Vault 路径。")]
JsonOption = Annotated[bool, typer.Option("--json", help="输出 JSON。")]
TagsOption = Annotated[str | None, typer.Option("--tags", help="以逗号分隔的标签。")]


class InstructionTarget(StrEnum):
    CODEX = "codex"
    CLAUDE = "claude"


class SetupAgent(StrEnum):
    CODEX = "codex"
    WORKBUDDY = "workbuddy"
    BOTH = "both"


def _tags(tags: str | None) -> list[str] | None:
    return None if tags is None else [tag.strip() for tag in tags.split(",") if tag.strip()]


def _rows(rows: list[dict]) -> None:
    if not rows:
        console.print("没有匹配的笔记。")
        return
    table = Table(*rows[0].keys())
    for row in rows:
        table.add_row(*(str(value) for value in row.values()))
    console.print(table)


def _display(result: dict | list[dict]) -> None:
    if isinstance(result, list):
        _rows(result)
    elif "instructions" in result:
        typer.echo(result["instructions"], nl=False)
    elif "frontmatter" in result:
        metadata = yaml.safe_dump(result["frontmatter"], allow_unicode=True, sort_keys=False)
        typer.echo(f"---\n{metadata}---\n\n{result['body']}", nl=False)
        if result["backlinks"]:
            console.print("\n反向链接")
            _rows(result["backlinks"])
    else:
        typer.echo(yaml.safe_dump(result, allow_unicode=True, sort_keys=False), nl=False)


def _run(operation: Callable[[], dict | list[dict]], json_output: bool) -> None:
    try:
        result = operation()
    except (AiNotesError, OSError) as exc:
        error = str(exc)
        typer.echo(json.dumps({"error": error}) if json_output else error, err=True)
        raise typer.Exit(1) from exc
    if json_output:
        typer.echo(json.dumps(result))
    else:
        _display(result)


def _vault(path: Path | None) -> Vault:
    return Vault(load_settings(path))


@app.callback()
def root() -> None:
    """AiNotes 本地知识库。"""


@app.command()
def init(
    vault: VaultOption = None,
    json_output: JsonOption = False,
) -> None:
    """初始化笔记目录、本地配置、索引及 Git。"""
    _run(lambda: _vault(vault).initialize(), json_output)


@app.command()
def setup(
    agent: Annotated[SetupAgent | None, typer.Option(help="接入 Codex、WorkBuddy 或两者。")] = None,
    vault: VaultOption = None,
    json_output: JsonOption = False,
) -> None:
    """安装 AiNotes、初始化独立 vault 并配置 Agent。"""
    from ainotes.onboarding import setup_installation

    def install() -> dict:
        selected = agent
        if selected is None:
            if json_output:
                raise AiNotesError("JSON 模式请提供 --agent codex、workbuddy 或 both。")
            selected = typer.prompt("接入哪个 Agent（codex / workbuddy / both）", type=SetupAgent)
        return setup_installation(selected.value, vault)

    _run(install, json_output)


@app.command()
def add(
    title: Annotated[str, typer.Argument(help="单行笔记标题。")],
    note_type: Annotated[NoteType, typer.Option("--type", "-t")] = NoteType.FACT,
    body: Annotated[str, typer.Option("--body", "-b", help="Markdown 正文。")] = "",
    tags: TagsOption = None,
    project: Annotated[str | None, typer.Option()] = None,
    source: Annotated[str | None, typer.Option()] = None,
    links: Annotated[list[str] | None, typer.Option("--link", help="可重复指定笔记引用。")] = None,
    note_id: Annotated[str | None, typer.Option("--id", help="指定要更新的笔记 ID。")] = None,
    secret_ref: Annotated[str | None, typer.Option(help="资产卡的保险库引用。")] = None,
    fingerprint: Annotated[str | None, typer.Option(help="资产卡的遮盖指纹。")] = None,
    status: Annotated[Status | None, typer.Option()] = None,
    vault: VaultOption = None,
    json_output: JsonOption = False,
) -> None:
    """创建笔记，或向匹配的笔记追加正文。"""
    _run(
        lambda: _vault(vault).save(
            type=note_type, title=title, body=body, tags=_tags(tags), project=project,
            source=source, links=links, id=note_id, secret_ref=secret_ref,
            fingerprint=fingerprint, status=status,
        ),
        json_output,
    )


@app.command()
def search(
    query: Annotated[str, typer.Argument(help="关键词。空字符串可仅按条件过滤。")],
    note_type: Annotated[NoteType | None, typer.Option("--type", "-t")] = None,
    tags: TagsOption = None,
    project: Annotated[str | None, typer.Option()] = None,
    status: Annotated[Status, typer.Option()] = Status.ACTIVE,
    limit: Annotated[int, typer.Option("--limit", "-n", min=1)] = 10,
    all_types: Annotated[bool, typer.Option(help="搜索全部笔记类型。")] = False,
    vault: VaultOption = None,
    json_output: JsonOption = False,
) -> None:
    """按关键词和元数据检索笔记。"""
    _run(
        lambda: _vault(vault).search(
            query, note_type=note_type, tags=_tags(tags), project=project, status=status,
            limit=limit, all_types=all_types,
        ),
        json_output,
    )


@app.command()
def get(reference: str, vault: VaultOption = None, json_output: JsonOption = False) -> None:
    """按 ID 或 slug 读取全文及反链。"""
    _run(lambda: _vault(vault).get(reference), json_output)


@app.command()
def link(
    from_id: str,
    to_id: str,
    vault: VaultOption = None,
    json_output: JsonOption = False,
) -> None:
    """建立从一篇笔记指向另一篇笔记的链接。"""
    _run(lambda: _vault(vault).link(from_id, to_id), json_output)


@app.command()
def recent(
    limit: Annotated[int, typer.Option("--limit", "-n", min=1)] = 10,
    note_type: Annotated[NoteType | None, typer.Option("--type", "-t")] = None,
    vault: VaultOption = None,
    json_output: JsonOption = False,
) -> None:
    """查看最近修改的活跃笔记。"""
    _run(lambda: _vault(vault).recent(limit, note_type), json_output)


@app.command()
def stats(vault: VaultOption = None, json_output: JsonOption = False) -> None:
    """统计笔记类型、标签和最近更新时间。"""
    _run(lambda: _vault(vault).stats(), json_output)


@app.command()
def reindex(vault: VaultOption = None, json_output: JsonOption = False) -> None:
    """从 Markdown 文件全量重建索引。"""
    _run(lambda: _vault(vault).reindex(), json_output)


@app.command()
def instructions(
    target: Annotated[InstructionTarget, typer.Option(help="Agent 类型。")] = InstructionTarget.CODEX,
    json_output: JsonOption = False,
) -> None:
    """输出可粘贴的 Agent 笔记规则。"""
    filename = "AGENTS.md" if target == InstructionTarget.CODEX else "CLAUDE.md"
    _run(
        lambda: {
            "target": target,
            "file": filename,
            "instructions": files("ainotes").joinpath("prompts/instructions.md").read_text("utf-8"),
        },
        json_output,
    )


@app.command()
def browser(
    vault: VaultOption = None,
    port: Annotated[int, typer.Option("--port", "-p", min=0, max=65535)] = 6421,
    no_open: Annotated[bool, typer.Option("--no-open", help="只启动服务。")] = False,
) -> None:
    """在浏览器中打开本地笔记库。"""
    from ainotes.web import WebServer

    try:
        with WebServer(_vault(vault), port=port) as server:
            typer.echo(f"AiNotes 已启动 {server.url}")
            if not no_open:
                webbrowser.open(server.url)
            server.serve_forever()
    except KeyboardInterrupt:
        return
    except AiNotesError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, TextIOWrapper) and not stream.isatty():
            stream.reconfigure(encoding="utf-8")
    app()
