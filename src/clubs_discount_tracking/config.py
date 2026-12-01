from __future__ import annotations

from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CDT_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    data_dir: Path = Field(default_factory=lambda: Path.home() / ".local" / "share" / "clubs-discount-tracking")
    config_dir: Path = Field(default_factory=lambda: Path.home() / ".config" / "clubs-discount-tracking")
    rules_dir: Path = Field(default_factory=lambda: Path(__file__).resolve().parents[2] / "rules")

    # Database & Embeddings
    db_path: Path | None = None
    embedding_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    embedding_dim: int = 384
    onnx_threads: int = 2  # Friendly to OpenClaw on shared ARM Oracle VM
    embedder_idle_unload_seconds: int = 120
    enable_semantic_search: bool = True

    # Server
    host: str = "127.0.0.1"
    port: int = 8765
    api_token: str | None = None
    idle_exit_seconds: int = 0  # >0 enables auto-exit for systemd socket activation

    # Logging & Observability
    log_level: str = "INFO"
    log_json: bool = False

    # Vault
    vault_key: str | None = None

    # Sync / Scraping
    http_timeout_seconds: float = 20.0
    max_pages_per_club: int = 60
    regression_drop_threshold: float = 0.40
    regression_min_baseline: int = 10
    stale_after_hours: int = 48

    @property
    def resolved_db_path(self) -> Path:
        if self.db_path is not None:
            return self.db_path
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return self.data_dir / "clubs_discount.db"

    @property
    def vault_path(self) -> Path:
        self.config_dir.mkdir(parents=True, exist_ok=True)
        return self.config_dir / "vault.enc"

    @property
    def log_dir(self) -> Path:
        p = self.data_dir / "logs"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def vault_key_path(self) -> Path:
        self.config_dir.mkdir(parents=True, exist_ok=True)
        return self.config_dir / "vault.key"


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings
