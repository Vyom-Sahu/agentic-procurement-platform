import shutil
from pathlib import Path

import pytest

from procurement.config import ConfigError, Settings
from procurement.money import format_inr, normalize_currency

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def example(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    copy = tmp_path / ".env"
    shutil.copy(ROOT / ".env.example", copy)
    return Settings(_env_file=copy)


def test_verbatim_env_example_loads_with_keyless_defaults(example: Settings) -> None:
    assert example.llm_provider == "fake"
    assert example.anthropic_api_key is None
    assert example.model_prices_usd_per_mtok == {}
    assert example.usd_inr_rate is None
    assert example.approval_threshold_inr == 500_000
    assert (example.model_reasoning, example.model_fast) == (
        "claude-sonnet-5-6",
        "claude-haiku-5-5",
    )


def test_env_example_matches_the_built_in_defaults(example: Settings) -> None:
    credentials = {
        n for n in Settings.model_fields if n.endswith(("_password", "_token", "secret"))
    }
    defaults = Settings(_env_file=None)
    exclude = credentials | {"api_base_url", "portal_base_url"}
    assert example.model_dump(exclude=exclude) == defaults.model_dump(exclude=exclude)


def test_dsns_are_composed_from_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POSTGRES_PORT", "5543")
    monkeypatch.setenv("POSTGRES_DB", "procurement")
    settings = Settings(_env_file=ROOT / ".env.example")
    assert settings.dsn("app") == "postgresql://app_rw:app-rw-local-pw@localhost:5543/procurement"
    assert settings.dsn("langgraph").endswith("?options=-csearch_path%3Dlanggraph%2Cpublic")
    assert "docs_writer" in settings.dsn("docs")


def test_explicit_dsn_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUDIT_DSN", "postgresql://elsewhere/db")
    assert Settings(_env_file=None).dsn("audit") == "postgresql://elsewhere/db"


def test_missing_credential_names_the_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("APP_RW_PASSWORD", raising=False)
    with pytest.raises(ConfigError, match="APP_RW_PASSWORD"):
        Settings(_env_file=None).dsn("app")


def test_empty_variables_count_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MODEL_PRICES_USD_PER_MTOK", "")
    monkeypatch.setenv("USD_INR_RATE", "")
    settings = Settings(_env_file=None)
    assert settings.model_prices_usd_per_mtok == {}
    assert settings.usd_inr_rate is None


def test_api_base_url_follows_the_port(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_PORT", "8100")
    assert Settings(_env_file=None).api_base_url == "http://localhost:8100"


@pytest.mark.parametrize(
    ("amount", "expected"),
    [
        (1234567.5, "INR 12,34,567.50"),
        (999, "INR 999.00"),
        (1000, "INR 1,000.00"),
        (500000, "INR 5,00,000.00"),
        (123456789.005, "INR 12,34,56,789.01"),
        (0, "INR 0.00"),
        (-1500.25, "INR -1,500.25"),
    ],
)
def test_format_inr(amount: float, expected: str) -> None:
    assert format_inr(amount) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("Rs.", "INR"), ("Rs", "INR"), ("inr", "INR"), (" ₹ ", "INR"), ("eur", "EUR")],
)
def test_normalize_currency(raw: str, expected: str) -> None:
    assert normalize_currency(raw) == expected
