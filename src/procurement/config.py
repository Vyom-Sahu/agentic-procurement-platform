"""Environment-driven settings. Process environment beats .env, which beats the defaults here."""

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from pydantic import BaseModel, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DsnRole = Literal["admin", "app", "langgraph", "erp_readonly", "audit", "docs"]


class ConfigError(RuntimeError):
    """A setting required by the running component is missing."""


class ScoringWeights(BaseModel):
    price: float = 0.5
    delivery: float = 0.25
    performance: float = 0.25


class ModelPrice(BaseModel):
    """US dollars per million tokens."""

    input: float
    output: float


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", env_ignore_empty=True, extra="ignore"
    )

    # Models
    llm_provider: Literal["fake", "anthropic"] = "fake"
    anthropic_api_key: SecretStr | None = None
    model_reasoning: str = "claude-sonnet-5-6"
    model_fast: str = "claude-haiku-5-5"
    model_prices_usd_per_mtok: dict[str, ModelPrice] = Field(default_factory=dict)
    usd_inr_rate: float | None = Field(default=None, gt=0)
    fake_scenario: str = "demo"

    # Embeddings
    embeddings_provider: Literal["fastembed", "voyage"] = "fastembed"
    embedding_dim: int = 384
    fastembed_cache: Path = Path("~/.cache/fastembed")
    voyage_api_key: SecretStr | None = None
    store_semantic: bool = True

    # Business rules
    base_currency: Literal["INR"] = "INR"
    approval_threshold_inr: float = 500_000
    restricted_categories: list[str] = Field(default_factory=list)
    scoring_weights: ScoringWeights = Field(default_factory=ScoringWeights)

    # Orchestration
    max_plan_iterations: int = 12
    max_concurrent_runs: int = Field(default=8, ge=1)
    resume_lock_wait_s: float = 30
    tool_retry_attempts: int = Field(default=3, ge=1)
    tool_retry_backoff_s: float = 0.2

    # Quotation uploads
    quotation_store_dir: Path = Path("./data/uploads")
    upload_max_bytes: int = 10_485_760
    upload_max_pages: int = 20
    upload_max_files: int = 10
    upload_body_slack_bytes: int = 65_536

    # Authentication
    jwt_secret: SecretStr | None = None
    jwt_issuer: str = "agentic-procurement"
    jwt_audience: str = "procurement-api"
    jwt_ttl_minutes: int = 30
    login_rate_limit_per_min: int = 10
    demo_password: SecretStr = Field(
        default_factory=lambda: SecretStr(os.environ.get("DEMO_PASSWORD", "demo-password-1"))
    )

    # Service endpoints
    mcp_erp_url: str = "http://localhost:8101/mcp"
    mcp_erp_token: SecretStr | None = None
    mcp_docs_url: str = "http://localhost:8102/mcp"
    mcp_docs_token: SecretStr | None = None
    mcp_supplier_url: str = "http://localhost:8103/mcp"
    mcp_supplier_token: SecretStr | None = None
    mcp_port: int = 8100
    portal_port: int = 8010
    portal_base_url: str = ""
    app_port: int = 8000
    api_base_url: str = ""
    compose_project_name: str = "apx"

    # Database: DSNs are composed from these parts unless an explicit *_DSN is set
    postgres_host: str = "localhost"
    postgres_port: int = 5433
    postgres_db: str = "procurement"
    procurement_admin_user: str = "procurement_admin"
    procurement_admin_password: SecretStr | None = None
    app_rw_user: str = "app_rw"
    app_rw_password: SecretStr | None = None
    erp_readonly_user: str = "erp_readonly"
    erp_readonly_password: SecretStr | None = None
    audit_writer_user: str = "audit_writer"
    audit_writer_password: SecretStr | None = None
    docs_writer_user: str = "docs_writer"
    docs_writer_password: SecretStr | None = None
    admin_dsn: SecretStr | None = None
    app_dsn: SecretStr | None = None
    langgraph_dsn: SecretStr | None = None
    erp_readonly_dsn: SecretStr | None = None
    audit_dsn: SecretStr | None = None
    docs_dsn: SecretStr | None = None

    @field_validator("fastembed_cache", "quotation_store_dir")
    @classmethod
    def _expand_home(cls, value: Path) -> Path:
        return value.expanduser()

    def model_post_init(self, context: object, /) -> None:
        self.api_base_url = self.api_base_url or f"http://localhost:{self.app_port}"
        self.portal_base_url = self.portal_base_url or f"http://localhost:{self.portal_port}"

    def dsn(self, role: DsnRole) -> str:
        """Return the libpq-style DSN of a database role (postgresql://...)."""
        explicit: SecretStr | None = getattr(self, f"{role}_dsn")
        if explicit is not None:
            return explicit.get_secret_value()
        prefix = {
            "admin": "procurement_admin",
            "app": "app_rw",
            "langgraph": "app_rw",
            "erp_readonly": "erp_readonly",
            "audit": "audit_writer",
            "docs": "docs_writer",
        }[role]
        user: str = getattr(self, f"{prefix}_user")
        secret = self.require(f"{prefix}_password")
        dsn = (
            f"postgresql://{quote(user, safe='')}:{quote(secret, safe='')}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )
        return with_langgraph_search_path(dsn) if role == "langgraph" else dsn

    def require(self, name: str) -> str:
        """Return a secret setting, or fail with the environment variable to set."""
        value: SecretStr | None = getattr(self, name)
        if value is None:
            raise ConfigError(f"{name.upper()} is not set (copy .env.example to .env)")
        return value.get_secret_value()


def with_langgraph_search_path(dsn: str) -> str:
    separator = "&" if "?" in dsn else "?"
    return f"{dsn}{separator}options={quote('-csearch_path=langgraph,public', safe='')}"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
