import json
import os
import shutil
import subprocess
import sys
from collections.abc import MutableMapping
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from urllib.parse import quote

import tomlkit
from tomlkit.exceptions import TOMLKitError
from tomlkit.items import InlineTable

from ainotes.config import CONFIG_PATH, load_settings
from ainotes.core import Vault
from ainotes.errors import AiNotesError
from ainotes.store import atomic_write


@dataclass(frozen=True)
class Runtime:
    cli: tuple[str, ...]
    mcp: tuple[str, ...]


def _git_requirement() -> str | None:
    try:
        origin = distribution("ainotes").read_text("direct_url.json")
    except PackageNotFoundError:
        return None
    if not origin:
        return None

    data = json.loads(origin)
    vcs = data.get("vcs_info", {})
    if vcs.get("vcs") != "git":
        return None
    subdirectory = data.get("subdirectory")
    suffix = f"#subdirectory={quote(subdirectory)}" if subdirectory else ""
    return f"git+{data['url']}@{vcs['commit_id']}{suffix}"


def _run_uv(uv: str, *args: str) -> str:
    try:
        completed = subprocess.run(
            [uv, *args], check=True, capture_output=True, encoding="utf-8",
            errors="replace", timeout=150,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        action = " ".join(args[:2])
        raise AiNotesError(f"uv {action} 执行失败，请检查 uv、Git 和安装来源后重试。") from exc
    return completed.stdout.strip()


def _runtime() -> Runtime:
    executable = str(Path(sys.executable).absolute())
    source = _git_requirement()
    uv = shutil.which("uv")
    if not source or not uv:
        return Runtime((executable, "-m", "ainotes"), (executable, "-m", "ainotes.mcp_server"))

    # A Git-backed uvx invocation runs in a cache. Register the durable tool installation.
    tool_dir = Path(_run_uv(uv, "tool", "dir"))
    if Path(sys.prefix).resolve() != (tool_dir / "ainotes").resolve():
        python = f"{sys.version_info.major}.{sys.version_info.minor}"
        _run_uv(uv, "tool", "install", "--python", python, source)

    bin_dir = Path(_run_uv(uv, "tool", "dir", "--bin"))
    suffix = ".exe" if os.name == "nt" else ""
    cli = bin_dir / f"ainotes{suffix}"
    mcp = bin_dir / f"ainotes-mcp{suffix}"
    if not cli.is_file() or not mcp.is_file():
        raise AiNotesError("找不到已安装的 AiNotes 命令。请检查 uv tool dir --bin 后重试。")
    return Runtime((str(cli),), (str(mcp),))


def _agent_paths(agent: str) -> dict[str, Path]:
    home = Path.home()
    paths = {}
    if agent in {"codex", "both"}:
        codex_home = Path(os.environ.get("CODEX_HOME") or home / ".codex")
        paths["codex"] = (codex_home.expanduser() / "config.toml").resolve()
    if agent in {"workbuddy", "both"}:
        paths["workbuddy"] = (home / ".workbuddy" / "mcp.json").resolve()
    return paths


def _read_config(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8-sig") if path.exists() else None
    except (OSError, UnicodeError) as exc:
        raise AiNotesError(f"无法读取 Agent 配置 {path}，请检查访问权限和 UTF-8 编码。") from exc


def _subtable(parent: MutableMapping, key: str, path: Path) -> MutableMapping:
    if key not in parent:
        parent[key] = tomlkit.inline_table() if isinstance(parent, InlineTable) else {}
    child = parent[key]
    if not isinstance(child, MutableMapping):
        raise AiNotesError(f"{path} 中的 {key} 应为配置对象。")
    return child


def _render_config(
    agent: str, path: Path, original: str | None, launch: tuple[str, ...], vault: Path,
) -> str:
    text = original or ""
    is_codex = agent == "codex"
    try:
        document = tomlkit.parse(text) if is_codex else json.loads(text if text.strip() else "{}")
    except (TOMLKitError, ValueError) as exc:
        raise AiNotesError(f"{path} 格式无效。请修复配置后重新运行 setup。") from exc
    if not isinstance(document, MutableMapping):
        raise AiNotesError(f"{path} 的顶层应为配置对象。")

    root_key = "mcp_servers" if is_codex else "mcpServers"
    server = _subtable(_subtable(document, root_key, path), "ainotes", path)
    if server.get("url") or (not is_codex and server.get("type", "stdio") != "stdio"):
        raise AiNotesError(f"{path} 中已配置同名远程 MCP。请先为现有服务改名，再运行 setup。")

    command, *args = launch
    desired = {"command": command, "args": args}
    if is_codex and server.get("enabled") is False:
        desired["enabled"] = True
    if not is_codex:
        desired["type"] = "stdio"
        if server.get("disabled") is True:
            desired["disabled"] = False

    env = _subtable(server, "env", path)
    desired_vault = str(vault)
    changed = env.get("AINOTES_VAULT") != desired_vault
    if changed:
        env["AINOTES_VAULT"] = desired_vault
    for key, value in desired.items():
        if server.get(key) != value:
            server[key] = value
            changed = True
    if not changed:
        return text
    return tomlkit.dumps(document) if is_codex else json.dumps(document, ensure_ascii=False, indent=2) + "\n"


def setup_installation(agent: str, vault: Path | None = None) -> dict:
    target = (vault if vault is not None else Path.home() / "AiNotesVault").expanduser().resolve()
    profiles = _agent_paths(agent)
    if not profiles:
        raise AiNotesError("请选择 codex、workbuddy 或 both。")

    settings = load_settings(target)
    runtime = _runtime()
    updates = {}
    for name, path in profiles.items():
        original = _read_config(path)
        revised = _render_config(name, path, original, runtime.mcp, target)
        updates[path] = original, revised

    if not (target / CONFIG_PATH).exists():
        settings.git_auto_commit = False
    Vault(settings).initialize()

    for path, (original, revised) in updates.items():
        if original != revised:
            if _read_config(path) != original:
                raise AiNotesError(f"{path} 在运行期间已更新。请重新运行 setup 合并最新配置。")
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(path, revised)

    return {
        "vault": str(target),
        "agents": {name: str(path) for name, path in profiles.items()},
        "mcp_command": list(runtime.mcp),
        "cli_command": list(runtime.cli),
    }
