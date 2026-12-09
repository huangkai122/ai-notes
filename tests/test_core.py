import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from ainotes.config import CONFIG_PATH, Settings, load_settings
from ainotes.core import Vault
from ainotes.errors import AiNotesError
from ainotes.models import NoteType, Status
from ainotes.store import Store, atomic_write, read_document


def test_configuration_and_idempotent_init(vault, tmp_path, monkeypatch):
    assert (vault.path / ".git").exists()
    assert vault.index.path.is_file()
    assert {path.name for path in (vault.path / "notes").iterdir()} == {
        "facts", "sessions", "topics", "assets",
    }
    config = vault.path / CONFIG_PATH
    content = config.read_bytes()
    created = vault.save(title="Before init", body="Keep this")
    vault.initialize()
    assert config.read_bytes() == content
    assert "Keep this" in vault.get(created["id"])["body"]
    monkeypatch.delenv("AINOTES_VAULT", raising=False)
    monkeypatch.chdir(vault.path / "notes" / "facts")
    assert load_settings().vault == vault.path
    assert not load_settings().git_auto_commit
    monkeypatch.setenv("AINOTES_VAULT", str(tmp_path))
    assert load_settings().vault == tmp_path
    assert load_settings(vault.path).vault == vault.path


def test_config_can_point_to_vault_from_another_directory(vault, tmp_path, monkeypatch):
    working = tmp_path / "work"
    config = working / CONFIG_PATH
    config.parent.mkdir(parents=True)
    config.write_text('vault = "../notes vault"\ngit_auto_commit = false\n', encoding="utf-8")
    monkeypatch.delenv("AINOTES_VAULT", raising=False)
    monkeypatch.chdir(working)
    assert load_settings().vault == vault.path


@pytest.mark.parametrize(("kind", "folder"), [
    ("fact", "facts"), ("session", "sessions"), ("topic", "topics"), ("asset", "assets"),
])
def test_markdown_schema_and_slug_read(vault, kind, folder):
    result = vault.save(
        type=kind, title="混元故障切换", body="可从编辑器直接读取。",
        tags=["mcp"], project="work", source="test fixture",
    )
    path = Path(result["path"])
    assert path.parent.name == folder
    assert path.name == result["id"] + ".md"
    assert result["id"].split("-")[1] == "note"
    assert result["id"].isascii()
    assert result["action"] == "created"
    separator, frontmatter, heading = path.read_text(encoding="utf-8").split("---", 2)
    assert separator == ""
    assert "# 混元故障切换" in heading
    metadata = yaml.safe_load(frontmatter)
    assert set(metadata) == {
        "id", "type", "title", "created", "modified", "tags", "project", "source",
        "links", "secret_ref", "status",
    }
    assert datetime.fromisoformat(metadata["created"]).tzinfo is not None
    by_slug = vault.get(result["id"].split("-", 1)[1])
    assert by_slug == vault.get(result["id"])
    assert by_slug["frontmatter"]["source"] == "test fixture"


def test_dedup_append_scope_and_explicit_id(vault):
    original = vault.save(title="Tool SDK", body="first", tags=["mcp"], project="work")
    exact = vault.save(title="Tool SDK", body="second", tags=["python"], project="work")
    normalized = vault.save(title="tool  sdk", body="third", tags=["mcp"], project="work")
    assert original["id"] == exact["id"] == normalized["id"]
    assert exact["action"] == normalized["action"] == "updated"
    note = vault.get(original["id"])
    assert "first\n\n---\n\n" in note["body"]
    assert "second" in note["body"] and "third" in note["body"]
    assert note["frontmatter"]["tags"] == ["mcp", "python"]
    assert vault.save(title="TOOLSDK", tags=["unrelated"], project="work")["action"] == "created"
    assert vault.save(title="Other title", tags=["mcp"], project="work")["action"] == "created"
    assert vault.save(title="tool  sdk", tags=["mcp"], project="home")["action"] == "created"
    assert vault.save(type=NoteType.TOPIC, title="tool  sdk", project="work")["action"] == "created"
    renamed = vault.save(id=original["id"], title="Renamed", body="fourth")
    assert renamed["id"] == original["id"]
    assert vault.get(renamed["id"])["body"].startswith("# Renamed\n")
    with pytest.raises(AiNotesError, match="原笔记类型"):
        vault.save(id=renamed["id"], type=NoteType.SESSION, title="Renamed")


def test_same_second_chinese_ids_are_unique(vault, monkeypatch):
    class FrozenTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 7, 19, 30, 1, tzinfo=UTC)

    monkeypatch.setattr("ainotes.store.datetime", FrozenTime)
    first = vault.save(title="第一篇")
    second = vault.save(title="第二篇")
    assert first["id"] == "20261207T193001-note-193001"
    assert second["id"] == "20261207T193001-note-193001-2"
    assert vault.get(first["id"])["frontmatter"]["title"] == "第一篇"
    assert vault.get(second["id"])["frontmatter"]["title"] == "第二篇"


def test_asset_references_and_fingerprints(vault):
    saved = vault.save(
        type="asset", title="Build account", body="token: env:BUILD_KEY",
        secret_ref="kp://work/build", fingerprint="abcd...1234",
    )
    metadata = vault.get(saved["id"])["frontmatter"]
    assert metadata["secret_ref"] == "kp://work/build"
    assert metadata["fingerprint"] == "abcd...1234"


@pytest.mark.parametrize("fields", [
    {"secret_ref": "a raw credential"},
    {"fingerprint": "missing masking"},
    {"body": "密码：synthetic-test-password"},
    {"body": 'token: "synthetic password with spaces"'},
    {"title": "Test ghp_123456789012345678901234567890"},
    {"tags": ["sk-abcdefghijklmnopqrstuvwxyz1234"]},
])
def test_rejected_assets_never_reach_disk_or_index(vault, fields):
    values = {"type": "asset", "title": "Synthetic asset", **fields}
    with pytest.raises(AiNotesError) as error:
        vault.save(**values)
    assert "synthetic-test-password" not in str(error.value)
    assert "123456789012345678901234567890" not in str(error.value)
    assert list((vault.path / "notes" / "assets").iterdir()) == []
    assert vault.stats()["by_type"]["asset"] == 0


def test_concurrent_append_across_core_instances(vault):
    def save(number):
        return Vault(vault.settings).save(title="Same title", body=f"content {number}")

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(save, range(20)))
    ids = {result["id"] for result in results}
    assert len(ids) == 1
    assert sum(result["action"] == "created" for result in results) == 1
    document = vault.get(ids.pop())
    assert set(f"content {number}" for number in range(20)) <= set(document["body"].splitlines())
    assert len(vault.search("content")) == 1


def test_atomic_replace_failure_keeps_old_file(tmp_path, monkeypatch):
    path = tmp_path / "sample.md"
    path.write_text("old", encoding="utf-8")

    def broken_replace(source, target):
        raise PermissionError("synthetic replace failure")

    monkeypatch.setattr("ainotes.store.os.replace", broken_replace)
    with pytest.raises(PermissionError):
        atomic_write(path, "new")
    assert path.read_text(encoding="utf-8") == "old"
    assert list(tmp_path.iterdir()) == [path]


def test_index_failure_keeps_saved_note_and_reindex_recovers(vault, monkeypatch):
    def broken_upsert(document):
        raise sqlite3.OperationalError("synthetic write failure")

    monkeypatch.setattr(vault.index, "upsert", broken_upsert)
    saved = vault.save(title="Durable note", body="Unindexed content")
    assert saved["warnings"]
    assert "Unindexed content" in vault.get(saved["id"])["body"]
    with pytest.raises(AiNotesError, match="reindex"):
        vault.search("Unindexed")
    assert vault.reindex()["indexed"] == 1
    assert vault.search("Unindexed")[0]["id"] == saved["id"]


def test_search_short_terms_ranking_filters_and_archival(vault):
    match = vault.save(title="混元 API", body="Failover route", tags=["api", "backup"], project="ai")
    other = vault.save(title="Generic failover", body="Routing tips", tags=["api"])
    session = vault.save(type="session", title="混元 session", body="Failover notes", project="ai")
    archived = vault.save(title="混元 history", body="Failover", status="archived")
    assert [row["id"] for row in vault.search("混元 failover")] == [match["id"]]
    assert [row["id"] for row in vault.search("混元")] == [match["id"]]
    assert [row["id"] for row in vault.search("混元", note_type=NoteType.SESSION)] == [session["id"]]
    assert {row["id"] for row in vault.search("混元", all_types=True)} == {match["id"], session["id"]}
    assert [row["id"] for row in vault.search("混元", status=Status.ARCHIVED)] == [archived["id"]]
    assert vault.search("", tags=["api", "backup"], project="ai")[0]["id"] == match["id"]
    assert vault.search("混元 OR failover") == []
    rows = vault.search("failover")
    assert {row["id"] for row in rows} == {match["id"], other["id"]}
    assert [row["score"] for row in rows] == sorted((row["score"] for row in rows), reverse=True)
    assert vault.search("failover", limit=1) == rows[:1]


def test_reindex_recovers_db_and_tracks_manual_edit_move_and_delete(vault):
    saved = vault.save(title="Manual edit", body="Beforeword")
    removed = vault.save(title="Will disappear", body="Removedword")
    target = vault.path / "notes" / "facts" / "moved.md"
    Path(saved["path"]).rename(target)
    original = target.read_text(encoding="utf-8")
    target.write_text(original.replace("Beforeword", "Afterword"), encoding="utf-8")
    Path(removed["path"]).unlink()
    assert vault.search("Beforeword")[0]["id"] == saved["id"]
    vault.index.path.write_bytes(b"synthetic corruption")
    with pytest.raises(AiNotesError, match="reindex"):
        vault.search("Beforeword")
    assert vault.reindex()["indexed"] == 1
    assert vault.search("Afterword")[0]["id"] == saved["id"]
    assert vault.search("Beforeword") == vault.search("Removedword") == []

    target.write_text("invalid frontmatter", encoding="utf-8")
    with pytest.raises(AiNotesError, match="moved.md"):
        vault.reindex()
    assert vault.search("Afterword")[0]["id"] == saved["id"]


def test_link_wikilink_backlinks_and_missing_target(vault):
    target = vault.save(title="Reference target")
    wiki = vault.save(title="Wiki source", body="See [[Reference target#why|the source]].")
    source = vault.save(title="Explicit source")
    relation = vault.link(source["id"], target["id"].split("-", 1)[1])
    assert relation == {"from": source["id"], "to": target["id"], "linked": True}
    assert vault.link(source["id"], target["id"]) == relation
    assert vault.get(source["id"])["frontmatter"]["links"] == [target["id"]]
    note = vault.get(target["id"])
    assert note["frontmatter"]["links"] == []
    assert {item["id"] for item in note["backlinks"]} == {source["id"], wiki["id"]}
    with pytest.raises(AiNotesError, match="找不到目标"):
        vault.link(source["id"], "missing")


def test_git_commit_captures_only_the_note(vault):
    def git(*args):
        return subprocess.run(
            ["git", "-C", str(vault.path), *args], check=True, capture_output=True, text=True
        ).stdout.strip()

    git("config", "--local", "user.name", "AiNotes test")
    git("config", "--local", "user.email", "ainotes-test@example.invalid")
    git("config", "--local", "commit.gpgsign", "false")
    (vault.path / "unrelated.md").write_text("staged content", encoding="utf-8")
    git("add", "--", "unrelated.md")
    enabled = Vault(Settings(vault=vault.path, git_auto_commit=True))
    first = enabled.save(title="Git sample", body="version one")
    assert "warnings" not in first
    assert git("log", "-1", "--format=%s") == "notes: created Git sample"
    relative = Path(first["path"]).relative_to(vault.path).as_posix()
    assert git("diff-tree", "--root", "--no-commit-id", "--name-only", "-r", "HEAD") == relative
    assert git("diff", "--cached", "--name-only") == "unrelated.md"
    updated = enabled.save(title="Git sample", body="version two")
    assert "warnings" not in updated
    assert git("log", "-1", "--format=%s") == "notes: updated Git sample"
    assert git("rev-list", "--count", "HEAD") == "2"
    assert git("check-ignore", ".env", ".ainotes/index.db", "vault.kdbx").splitlines() == [
        ".env", ".ainotes/index.db", "vault.kdbx",
    ]
    assert "version one" in read_document(Path(first["path"])).body
