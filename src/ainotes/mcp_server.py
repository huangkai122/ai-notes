from collections.abc import Callable
from typing import Any, Literal, TypeVar

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations

from ainotes.config import Settings, load_settings
from ainotes.core import Vault
from ainotes.errors import AiNotesError
from ainotes.models import NoteType, Status

T = TypeVar("T")
READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)


def _call(operation: Callable[[], T]) -> T:
    try:
        return operation()
    except AiNotesError as exc:
        raise ToolError(str(exc)) from exc
    except OSError as exc:
        raise ToolError("无法操作 vault 文件，请检查路径、权限和磁盘状态。") from exc


def create_server(settings: Settings | None = None) -> FastMCP:
    vault = Vault(settings or load_settings())
    server = FastMCP("AiNotes", log_level="WARNING")

    @server.tool(annotations=ToolAnnotations(destructiveHint=False, openWorldHint=False))
    def note_save(
        type: NoteType,
        title: str,
        body: str,
        tags: list[str] | None = None,
        project: str | None = None,
        source: str | None = None,
        links: list[str] | None = None,
        id: str | None = None,
        secret_ref: str | None = None,
        fingerprint: str | None = None,
        status: Status | None = None,
    ) -> dict[str, Any]:
        """保存 Markdown 笔记。匹配现有笔记时追加正文。资产卡使用凭证引用。"""
        return _call(lambda: vault.save(
            type=type, title=title, body=body, tags=tags, project=project, source=source,
            links=links, id=id, secret_ref=secret_ref, fingerprint=fingerprint, status=status,
        ))

    @server.tool(annotations=READ_ONLY)
    def note_search(
        query: str,
        type: NoteType | None = None,
        tags: list[str] | None = None,
        project: str | None = None,
        limit: int = 10,
        all_types: bool = False,
        status: Status = Status.ACTIVE,
    ) -> list[dict[str, Any]]:
        """按关键词与元数据检索笔记。默认返回活跃的 fact 与 asset。"""
        return _call(lambda: vault.search(
            query, note_type=type, tags=tags, project=project, status=status,
            limit=limit, all_types=all_types,
        ))

    @server.tool(annotations=READ_ONLY)
    def note_get(id: str | None = None, slug: str | None = None) -> dict[str, Any]:
        """按 ID 或 slug 读取笔记的元数据、Markdown 正文和反链。"""
        if (id is None) == (slug is None):
            raise ToolError("请提供 id 或 slug 中的一项。")
        return _call(lambda: vault.get(id if id is not None else slug or ""))

    @server.tool(annotations=ToolAnnotations(
        destructiveHint=False, idempotentHint=True, openWorldHint=False,
    ))
    def note_link(
        from_id: str, to_id: str, relation: Literal["related"] | None = None,
    ) -> dict[str, Any]:
        """建立从来源到目标的 related 链接。反链从来源笔记计算。"""
        return _call(lambda: vault.link(from_id, to_id))

    @server.tool(annotations=READ_ONLY)
    def notes_recent(limit: int = 10, type: NoteType | None = None) -> list[dict[str, Any]]:
        """列出最近修改的活跃笔记。"""
        return _call(lambda: vault.recent(limit, type))

    @server.tool(annotations=READ_ONLY)
    def notes_stats() -> dict[str, Any]:
        """返回笔记类型、标签数量和最后修改时间。"""
        return _call(vault.stats)

    return server


def main() -> None:
    create_server().run(transport="stdio")


if __name__ == "__main__":
    main()
