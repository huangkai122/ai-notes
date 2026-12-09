import tomllib
from pathlib import Path

from pydantic import BaseModel
from pydantic_settings import BaseSettings, SettingsConfigDict

from ainotes.errors import AiNotesError

CONFIG_PATH = Path(".ainotes/config.toml")
NOTE_DIRS = {
    "fact": "facts",
    "session": "sessions",
    "topic": "topics",
    "asset": "assets",
}


class Environment(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AINOTES_")

    vault: Path | None = None


class Settings(BaseModel):
    vault: Path = Path(".")
    git_auto_commit: bool = True


def load_settings(vault: Path | None = None) -> Settings:
    override = vault if vault is not None else Environment().vault
    cwd = Path.cwd()
    root = (
        override.expanduser().resolve()
        if override is not None
        else next(
            (directory for directory in (cwd, *cwd.parents) if (directory / CONFIG_PATH).is_file()),
            cwd,
        )
    )
    path = root / CONFIG_PATH
    try:
        if path.is_file():
            with path.open("rb") as config_file:
                settings = Settings.model_validate(tomllib.load(config_file))
        else:
            settings = Settings()
    except (OSError, ValueError) as exc:
        raise AiNotesError(f"无法读取 vault 配置 {path}，请检查 TOML 和字段类型。") from exc

    settings.vault = (
        root if override is not None else (root / settings.vault.expanduser()).resolve()
    )
    return settings


def initialize_layout(settings: Settings) -> None:
    root = settings.vault
    for directory in NOTE_DIRS.values():
        (root / "notes" / directory).mkdir(parents=True, exist_ok=True)
    config = root / CONFIG_PATH
    config.parent.mkdir(parents=True, exist_ok=True)
    try:
        with config.open("x", encoding="utf-8", newline="\n") as config_file:
            enabled = str(settings.git_auto_commit).lower()
            config_file.write(f'vault = "."\ngit_auto_commit = {enabled}\n')
    except FileExistsError:
        pass
