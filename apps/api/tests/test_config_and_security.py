from __future__ import annotations

import logging

import pytest
from pydantic import ValidationError

from brainos.api.app import check_settings
from brainos.config import Settings
from brainos.logs import REDACTED, RedactingFilter, redact
from brainos.security import hash_password, verify_password


def make_settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[call-arg, arg-type]


def test_app_name_is_configurable() -> None:
    assert make_settings().app_name == "BrainOS"
    assert make_settings(app_name="Cortex").app_name == "Cortex"


def test_model_names_have_no_defaults() -> None:
    s = make_settings()
    assert s.agent_model is None
    assert s.fast_model is None


def test_rejects_non_psycopg_database_url() -> None:
    with pytest.raises(ValidationError):
        make_settings(database_url="postgresql+asyncpg://u:p@localhost/db")


def test_rejects_unknown_timezone() -> None:
    with pytest.raises(ValidationError):
        make_settings(timezone="Mars/Olympus")


def test_empty_env_values_are_treated_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_ALLOWED_CHAT_ID", "")
    assert make_settings().telegram_allowed_chat_id is None


def test_embedding_dimension_mismatch_fails_fast() -> None:
    with pytest.raises(RuntimeError, match="re-embed"):
        check_settings(make_settings(embedding_dimensions=3072))


def test_production_refuses_to_start_without_secrets() -> None:
    long = "x" * 32
    with pytest.raises(RuntimeError, match="SESSION_SECRET, SERVICE_TOKEN"):
        check_settings(
            make_settings(environment="production", anthropic_api_key="k", web_password_hash="h")
        )
    with pytest.raises(RuntimeError, match="SERVICE_TOKEN is too short"):
        check_settings(
            make_settings(
                environment="production",
                anthropic_api_key="k",
                web_password_hash="h",
                session_secret=long,
                service_token="short",
            )
        )
    check_settings(
        make_settings(
            environment="production",
            anthropic_api_key="k",
            web_password_hash="h",
            session_secret=long,
            service_token=long,
        )
    )
    check_settings(make_settings())  # development needs none of them


def test_secret_values_include_db_password_and_keys() -> None:
    s = make_settings(
        anthropic_api_key="sk-ant-test-1234567890",
        database_url="postgresql+psycopg://brainos:supersecretpw@localhost:5433/brainos",
    )
    assert "sk-ant-test-1234567890" in s.secret_values()
    assert "supersecretpw" in s.secret_values()


def test_redact_configured_secrets_and_token_shapes() -> None:
    text = (
        "key=mysecretvalue anthropic=sk-ant-api03-abcdefghijklmnop "
        "openai=sk-proj-abcdefghijklmnopqrstuvwx tg=123456789:AAbbCCddEEffGGhhIIjjKKllMMnnOOppQQ"
    )
    out = redact(text, ["mysecretvalue"])
    assert "mysecretvalue" not in out
    assert "sk-ant-api03" not in out
    assert "sk-proj-" not in out
    assert "AAbbCC" not in out
    assert out.count(REDACTED) == 4


def test_logging_filter_redacts_formatted_args() -> None:
    record = logging.LogRecord(
        "t", logging.INFO, __file__, 1, "calling with %s", ("hunter2-secret",), None
    )
    RedactingFilter(["hunter2-secret"]).filter(record)
    assert record.getMessage() == f"calling with {REDACTED}"


def test_password_hash_round_trip() -> None:
    encoded = hash_password("correct horse")
    assert encoded.startswith("scrypt$")
    assert verify_password("correct horse", encoded)
    assert not verify_password("wrong", encoded)
    assert not verify_password("correct horse", "garbage")


def test_password_hashes_are_salted() -> None:
    assert hash_password("same") != hash_password("same")
