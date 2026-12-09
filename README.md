# AiNotes

AiNotes 把可复用的结论、会话摘要、主题和资产元数据保存在本地 Markdown 中。CLI 与 MCP 共用同一个 vault。Markdown 文件是笔记原件，SQLite 索引可随时重建。

## 从 GitHub 一键安装

准备 Git 和 uv，然后运行以下命令。

~~~powershell
uvx --python 3.12 --from "git+https://github.com/huangkai122/ai-notes.git@v0.1.0" ainotes setup
~~~

安装器会提示选择 `codex`、`workbuddy` 或 `both`，并将同一版本装到 uv 的持久工具目录。默认在用户目录下创建 `AiNotesVault`，为所选客户端添加 `ainotes` MCP 服务。已有 vault 的配置和笔记会被复用。新 vault 默认关闭自动 Git 提交，可在 vault 的 `.ainotes/config.toml` 中启用。

脚本可以在命令末尾加 `--agent codex`、`--agent workbuddy` 或 `--agent both` 跳过交互，用 `--vault` 指定笔记库位置，用 `--json` 输出配置路径。已经安装的用户可直接运行 `ainotes setup`。

重开所选客户端的会话后，可以说「用 AiNotes 保存一条标题为接入验证的事实卡，并返回笔记 ID」。启动 `ainotes browser --vault "笔记库路径"` 可在网页里查看。uv 的工具命令目录可用 `uv tool dir --bin` 查询。

## 开发环境与手动初始化

在项目目录使用 Python 3.12+、uv 和 Git。以下示例使用 Windows PowerShell。

~~~powershell
uv sync --locked --python 3.12
$aiNotesVault = Join-Path $env:USERPROFILE "AiNotesVault"
uv run --locked ainotes init --vault $aiNotesVault
$env:AINOTES_VAULT = $aiNotesVault
~~~

`init` 创建 `notes/facts`、`notes/sessions`、`notes/topics`、`notes/assets`、本地 Git 仓库和 `.ainotes`。重复初始化会沿用原笔记和配置。vault 路径优先采用命令上的 `--vault`，然后是 `AINOTES_VAULT`，最后读取当前目录及其上级目录中的 `.ainotes/config.toml`。在 vault 外运行时，建议给 CLI 和 Agent 显式指定同一个路径。

本地自动提交默认开启，提交包含当次写入的笔记。提交失败时会在保存结果中提示，Markdown 仍可使用。可在 vault 的 `.ainotes/config.toml` 中设置 `git_auto_commit = false`。

## 命令

~~~powershell
uv run ainotes add "混元故障切换" -t fact --project "agent" --tags "ai,infra" -b "混元 failover 走备用路由。"
uv run ainotes search "混元 failover" --project "agent" --json
uv run ainotes get "笔记ID或slug"
uv run ainotes link "来源ID" "目标ID"
uv run ainotes recent -n 5
uv run ainotes stats
uv run ainotes reindex
uv run ainotes instructions --target codex
~~~

- `add` 默认创建 `fact`，也支持 `session`、`topic`、`asset`。同类型、同项目的活跃笔记按完整标题查重，或在标题忽略大小写和空白后相同且有共同标签时查重。命中会按时间戳追加正文并合并标签和链接。用 `--id` 可以明确指定现有笔记。归档时传入原标题、类型和 ID，再加 `--status archived`。
- `search` 支持短中文词和多个关键词。结果须包含所有关键词。默认范围是活跃的 `fact` 与 `asset`，可用 `--all-types` 扩展、`--type` 指定类型、`--status archived` 查归档。多个 `--tags` 值以逗号分隔，要求全部匹配。空查询可用于仅按条件过滤。
- `get` 返回 YAML 元数据、Markdown 正文和反链。`link` 只把链接写入来源笔记。正文中的 `[[笔记ID]]`、`[[slug]]` 和 `[[标题|显示名称]]` 也会参与反链计算。重名时可用 ID 精确指定。
- 笔记操作支持 `--json`。在 Obsidian 或其他编辑器中打开 vault 即可编辑原始笔记。手工改动后运行 `reindex` 刷新搜索。若某篇笔记格式错误，重建会报告文件名并保留已有索引。

## 本地网页

初始化 vault 后，在项目目录启动笔记库。可用 `--vault` 指向 CLI 或 MCP 已经在用的目录。

~~~powershell
uv run --locked ainotes browser --vault (Join-Path $env:USERPROFILE "AiNotesVault")
~~~

默认打开 [127.0.0.1:6421](http://127.0.0.1:6421)。终端按 `Ctrl+C` 可停止服务。端口占用时加 `--port 0` 让系统选择空闲端口，加 `--no-open` 可在终端里手动打开显示的地址。

网页按类型、项目、标签和状态浏览笔记卡片。按 `/` 可聚焦搜索。阅读页显示 Markdown、关联和反链，支持追加正文及归档。新建、追加和关联写入同一份 Markdown。外部编辑文件后，可在网页右上角重建索引。网页服务只监听本机，网页与 CLI、MCP 作为独立进程运行时应错开对同一 vault 的写操作。

## 连接 MCP

先初始化 vault 并完成依赖安装。将下面的项目和 vault 路径换成自己的绝对路径。这里直接运行 uv 创建的 Python 环境。

### Codex

将服务加入 Codex 配置文件（通常是 `~/.codex/config.toml`）。重启会话后可在 `/mcp` 查看 AiNotes。

~~~toml
[mcp_servers.ainotes]
command = 'C:\Projects\ai-notes\.venv\Scripts\python.exe'
args = ["-m", "ainotes.mcp_server"]

[mcp_servers.ainotes.env]
AINOTES_VAULT = 'C:\Users\Alice\AiNotesVault'
~~~

### Claude Code

在 Claude Code 项目根目录的 `.mcp.json` 加入以下配置，或通过相应客户端的 stdio MCP 设置添加同样的命令、参数和环境变量。

~~~json
{
  "mcpServers": {
    "ainotes": {
      "type": "stdio",
      "command": "C:\\Projects\\ai-notes\\.venv\\Scripts\\python.exe",
      "args": ["-m", "ainotes.mcp_server"],
      "env": {"AINOTES_VAULT": "C:\\Users\\Alice\\AiNotesVault"}
    }
  }
}
~~~

MCP 服务提供 `note_save`、`note_search`、`note_get`、`note_link`、`notes_recent` 和 `notes_stats`。`ainotes instructions --target codex` 或 `--target claude` 输出可粘贴到 `AGENTS.md` 或 `CLAUDE.md` 的规则。MCP 返回的笔记内容可被 Agent 宿主读取，宿主如何使用这些内容由它的配置决定。

## 资产台账

资产卡记录服务、用途、到期时间、引用和遮盖后的指纹。实际凭证由用户存入 vault 目录之外的保险库。

~~~powershell
uv run ainotes add "构建服务账号" -t asset --secret-ref "kp://work/build" --fingerprint "abcd...1234" -b "用途：构建流水线"
~~~

引用支持 `env:NAME`、`kp://分组/条目` 和 `age://分组/条目`。AiNotes 保存引用字符串。写入和重建索引都会检查常见明文凭证格式。资产卡还检查带有 password、token、api key 等标签的赋值。手工整理笔记时也应只写元数据和引用。

## 验证

~~~powershell
uv run --locked pytest
~~~

写锁覆盖一个进程里的查重、Markdown 替换、SQLite 更新与索引重建。CLI 和 MCP 作为独立进程运行时，应错开对同一 vault 的写操作。如果 Markdown 已保存但索引更新失败，写入结果会提示运行 `ainotes reindex`。

## 许可证

AiNotes 使用 [MIT 许可证](LICENSE)。界面所用 Phosphor 图标保留其 [原始许可声明](src/ainotes/web_assets/PHOSPHOR-LICENSE.txt)。
