import json
import os
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from ainotes import onboarding
from ainotes.cli import app
from ainotes.config import CONFIG_PATH

runner = CliRunner()


@pytest.fixture
def home(tmp_path, monkeypatch):
    user_folder = tmp_path / "User Folder"
    user_folder.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: user_folder))
    monkeypatch.setattr(onboarding, "os", SimpleNamespace(environ={}, name=os.name))
    monkeypatch.setattr(onboarding, "_git_requirement", lambda: None)
    return user_folder


def test_setup_interactive_configures_both_with_independent_default_vault(home, monkeypatch):
    other_vault = home / "Other Vault"
    monkeypatch.setenv("AINOTES_VAULT", str(other_vault))
    result = runner.invoke(app, ["setup"], input="both\n")
    assert result.exit_code == 0, (result.output, result.exception)

    vault = home / "AiNotesVault"
    assert (vault / "notes" / "facts").is_dir()
    assert (vault / ".ainotes" / "index.db").is_file()
    assert tomllib.loads((vault / CONFIG_PATH).read_text("utf-8"))["git_auto_commit"] is False
    assert not other_vault.exists()

    codex = tomllib.loads((home / ".codex/config.toml").read_text("utf-8"))["mcp_servers"]["ainotes"]
    workbuddy = json.loads((home / ".workbuddy/mcp.json").read_text("utf-8"))["mcpServers"]["ainotes"]
    assert Path(codex["command"]).is_file()
    assert codex["args"] == ["-m", "ainotes.mcp_server"]
    assert codex["env"]["AINOTES_VAULT"] == str(vault)
    assert workbuddy == {"type": "stdio", **codex}


def test_codex_setup_merges_inline_config_preserves_comments_and_is_idempotent(home):
    path = home / ".codex/config.toml"
    path.parent.mkdir()
    path.write_text(
        '# User preferences\nmodel = "model-selected-by-user"\n'
        '[mcp_servers]\n'
        'keep = { command = "unrelated-command" }\n'
        'ainotes = { command = "old-ainotes", enabled = false, env = { EXTRA = "keep" } }\n',
        encoding="utf-8",
    )
    workbuddy = home / ".workbuddy/mcp.json"
    workbuddy.parent.mkdir()
    workbuddy.write_text("broken not selected", encoding="utf-8")
    result = runner.invoke(app, ["setup", "--agent", "codex", "--json"])
    assert result.exit_code == 0, (result.output, result.exception)
    payload = json.loads(result.stdout)
    updated = path.read_text("utf-8")
    decoded = tomllib.loads(updated)
    assert "# User preferences" in updated
    assert decoded["model"] == "model-selected-by-user"
    assert decoded["mcp_servers"]["keep"]["command"] == "unrelated-command"
    server = decoded["mcp_servers"]["ainotes"]
    assert server["enabled"] is True
    assert server["env"] == {"EXTRA": "keep", "AINOTES_VAULT": payload["vault"]}
    assert payload["agents"] == {"codex": str(path)}
    assert workbuddy.read_text("utf-8") == "broken not selected"

    result = runner.invoke(app, ["setup", "--agent", "codex", "--json"])
    assert result.exit_code == 0, (result.output, result.exception)
    assert path.read_text("utf-8") == updated


def test_workbuddy_setup_merges_config_and_preserves_existing_vault(home, vault):
    original_note = vault.save(title="Existing note", body="Keep it")
    config = vault.path / CONFIG_PATH
    config.write_text('vault = "."\ngit_auto_commit = true\n', encoding="utf-8")
    path = home / ".workbuddy/mcp.json"
    path.parent.mkdir()
    path.write_text(json.dumps({
        "mcpServers": {"keep": {"command": "other"}, "ainotes": {"disabled": True, "env": {"EXTRA": "keep"}}},
        "metadata": {"version": 1},
    }), encoding="utf-8")
    result = runner.invoke(app, ["setup", "--agent", "workbuddy", "--vault", str(vault.path), "--json"])
    assert result.exit_code == 0, (result.output, result.exception)

    saved = json.loads(path.read_text("utf-8"))
    assert saved["metadata"] == {"version": 1}
    assert saved["mcpServers"]["keep"] == {"command": "other"}
    server = saved["mcpServers"]["ainotes"]
    assert server["disabled"] is False and server["type"] == "stdio"
    assert server["env"] == {"EXTRA": "keep", "AINOTES_VAULT": str(vault.path)}
    assert tomllib.loads(config.read_text("utf-8"))["git_auto_commit"] is True
    assert "Keep it" in vault.get(original_note["id"])["body"]
    assert not (home / ".codex").exists()


def test_setup_rejects_conflicting_remote_without_partial_config(home):
    path = home / ".workbuddy/mcp.json"
    path.parent.mkdir()
    profile = '{"mcpServers":{"ainotes":{"type":"streamableHttp","url":"https://example.invalid"}}}'
    path.write_text(profile, encoding="utf-8")
    result = runner.invoke(app, ["setup", "--agent", "both", "--json"])
    assert result.exit_code == 1
    assert "同名远程 MCP" in json.loads(result.stderr)["error"]
    assert path.read_text("utf-8") == profile
    assert not (home / ".codex").exists()
    assert not (home / "AiNotesVault").exists()
