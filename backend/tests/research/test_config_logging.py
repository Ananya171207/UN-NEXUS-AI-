
import logging

from research.config import Settings
from research.main import RedactingFormatter


def test_placeholders_and_blanks_are_treated_as_missing():
    s = Settings(
        _env_file=None,
        ai_provider="anthropic",
        anthropic_api_key="your-anthropic-api-key-here",
        search_api_key="  ",
    )
    assert s.anthropic_key() is None
    assert s.search_key() is None
    assert s.missing_env_vars() == [
        "ANTHROPIC_API_KEY",
        "SEARCH_API_KEY",
    ]


def test_real_looking_keys_are_accepted():
    s = Settings(
        _env_file=None,
        ai_provider="anthropic",
        anthropic_api_key="sk-ant-abc123",
        search_api_key="tvly-abc123",
    )
    assert s.missing_env_vars() == []
    assert s.config_problems() == []


def test_default_provider_is_groq():
    s = Settings(_env_file=None)
    assert s.ai_provider == "groq"
    assert "GROQ_API_KEY" in s.missing_env_vars()


def test_unsupported_search_provider_is_a_config_problem():
    s = Settings(
        _env_file=None,
        ai_provider="anthropic",
        anthropic_api_key="k1",
        search_api_key="k2",
        search_provider="bing",
    )
    assert any(
        "not supported" in p for p in s.config_problems()
    )


def test_cors_origin_parsing():
    s = Settings(
        _env_file=None,
        cors_origins=" http://a.test , http://b.test ,",
    )
    assert s.cors_origin_list == [
        "http://a.test",
        "http://b.test",
    ]


def test_log_redaction():
    formatter = RedactingFormatter(["super-secret-value"])
    record = logging.LogRecord(
        "x",
        logging.INFO,
        __file__,
        1,
        "key=super-secret-value and sk-ant-api03-ABCDEFGHIJ and tvly-ABCDEFGHIJKL and gsk_0123456789123456",
        None,
        None,
    )
    out = formatter.format(record)
    assert "super-secret-value" not in out
    assert "sk-ant-api03" not in out
    assert "tvly-ABCDEFGHIJKL" not in out
    assert "gsk_0123456789123456" not in out
