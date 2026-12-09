import asyncio
import json
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from typer.testing import CliRunner

from ainotes.cli import app

runner = CliRunner()
COMMANDS = ["init", "add", "search", "get", "link", "recent", "stats", "reindex", "instructions"]


def cli(*args):
    result = runner.invoke(app, list(args))
    assert result.exit_code == 0, (result.output, result.exception)
    return json.loads(result.stdout)


@pytest.mark.parametrize("command", COMMANDS)
def test_command_help(command):
    result = runner.invoke(app, [command, "--help"])
    assert result.exit_code == 0, (result.output, result.exception)
    assert "--json" in result.stdout


def test_cli_commands_and_asset_options(vault, monkeypatch):
    monkeypatch.setenv("AINOTES_VAULT", str(vault.path))
    assert cli("init", "--json") == {"vault": str(vault.path), "initialized": True}
    fact = cli("add", "混元连接", "-b", "Failover route", "--tags", "api,infra", "--json")
    asset = cli(
        "add", "Build account", "-t", "asset", "--secret-ref", "env:BUILD_KEY",
        "--fingerprint", "abcd...1234", "--json",
    )
    assert cli("get", asset["id"], "--json")["frontmatter"]["secret_ref"] == "env:BUILD_KEY"
    assert cli("link", fact["id"], asset["id"], "--json")["linked"]
    assert cli("search", "混元 failover", "--tags", "api,infra", "--json")[0]["id"] == fact["id"]
    assert cli("recent", "-n", "1", "--type", "asset", "--json")[0]["id"] == asset["id"]
    assert cli("stats", "--json")["by_type"] == {"fact": 1, "topic": 0, "session": 0, "asset": 1}
    assert runner.invoke(app, ["stats"]).exit_code == 0
    assert cli("reindex", "--json") == {"indexed": 2}
    for name, filename in (("codex", "AGENTS.md"), ("claude", "CLAUDE.md")):
        instructions = cli("instructions", "--target", name, "--json")
        assert instructions["file"] == filename
        assert "secret_ref" in instructions["instructions"]
        assert "asset" in instructions["instructions"]


def test_mcp_stdio_roundtrip_and_cli_parity(vault, monkeypatch):
    monkeypatch.setenv("AINOTES_VAULT", str(vault.path))
    reference = cli("add", "CLI target", "--type", "topic", "--json")

    async def run():
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "ainotes.mcp_server"],
            env={"AINOTES_VAULT": str(vault.path)}, cwd=str(vault.path.parent),
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                assert {tool.name for tool in tools.tools} == {
                    "note_save", "note_search", "note_get", "note_link", "notes_recent", "notes_stats",
                }

                async def call(name, args=None):
                    result = await session.call_tool(name, args)
                    assert not result.isError, result
                    return result.structuredContent

                draft = {
                    "type": "fact", "title": "混元笔记", "body": "First failover",
                    "tags": ["ops"], "project": "test", "source": "MCP test",
                    "links": [reference["id"]],
                }
                saved = await call("note_save", draft)
                assert saved["action"] == "created"
                assert Path(saved["path"]).is_file()
                updated = await call("note_save", {**draft, "body": "Second failover", "id": saved["id"]})
                assert updated["action"] == "updated"
                assert updated["id"] == saved["id"]
                result = await call("note_search", {"query": "混元 failover", "project": "test"})
                assert result["result"] == cli("search", "混元 failover", "--project", "test", "--json")
                found = await call("note_get", {"slug": saved["id"].split("-", 1)[1]})
                assert found == cli("get", saved["id"], "--json")
                assert "First failover" in found["body"] and "Second failover" in found["body"]
                relation = await call("note_link", {"from_id": reference["id"], "to_id": saved["id"]})
                assert relation == cli("link", reference["id"], saved["id"], "--json")
                assert (await call("note_get", {"id": reference["id"]}))["backlinks"][0]["id"] == saved["id"]
                assert (await call("notes_recent", {"limit": 2}))["result"] == cli("recent", "-n", "2", "--json")
                assert await call("notes_stats") == cli("stats", "--json")
                rejected = await session.call_tool("note_save", {
                    "type": "asset", "title": "Test rejected asset", "body": "password: demo-clear-value",
                })
                assert rejected.isError
                assert "demo-clear-value" not in str(rejected.content)

    asyncio.run(run())
