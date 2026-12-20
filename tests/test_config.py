"""Unit tests for environment configuration loading and validation."""

from __future__ import annotations

import pytest

from src.config import (
    SUPPORTED_AUDIO_EXTENSIONS,
    SUPPORTED_LANGUAGES,
    create_boto3_session,
    load_config,
)

ENV_KEYS = (
    "AWS_PROFILE",
    "AWS_REGION",
    "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI",
    "AWS_CONTAINER_CREDENTIALS_FULL_URI",
    "AWS_WEB_IDENTITY_TOKEN_FILE",
    "AWS_EXECUTION_ENV",
    "S3_BUCKET_NAME",
    "BEDROCK_MODEL_ID",
    "LOG_LEVEL",
    "MAX_AUDIO_SIZE_MB",
    "DEFAULT_LANGUAGE_CODE",
    "WHISPER_MODEL_SIZE",
    "WHISPER_DEVICE",
    "WHISPER_COMPUTE_TYPE",
    "GEMINI_API_KEY",
    "GEMINI_RECIPE_MODEL",
    "GEMINI_TRANSCRIBE_MODEL",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear app config environment variables before each test."""
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def test_load_config_defaults(tmp_path) -> None:
    """Default configuration targets profile andaaz-se in ap-south-1 with safe limits."""
    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")

    cfg = load_config(env_file=empty_env)

    assert cfg.aws_profile == "andaaz-se"
    assert cfg.aws_region == "ap-south-1"
    assert cfg.s3_bucket_name == ""
    assert cfg.bedrock_model_id == ""
    assert cfg.log_level == "INFO"
    assert cfg.max_audio_size_mb == 25
    assert cfg.default_language_code == "en-IN"
    assert cfg.whisper_model_size == "base"
    assert cfg.whisper_device == "cpu"
    assert cfg.whisper_compute_type == "int8"
    assert SUPPORTED_LANGUAGES == ("en-IN", "hi-IN")
    assert ".wav" in SUPPORTED_AUDIO_EXTENSIONS


def test_load_config_reads_dotenv_file(tmp_path) -> None:
    """Values in an explicit .env file populate AppConfig fields."""
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "AWS_PROFILE=andaaz-se",
                "AWS_REGION=ap-south-1",
                "S3_BUCKET_NAME=andaaz-se-demo-bucket",
                "BEDROCK_MODEL_ID=apac.amazon.nova-lite-v1:0",
                "LOG_LEVEL=debug",
                "MAX_AUDIO_SIZE_MB=15",
                "DEFAULT_LANGUAGE_CODE=hi-IN",
            ]
        ),
        encoding="utf-8",
    )

    cfg = load_config(env_file=env_file, require_bucket=True, require_bedrock_model=True)

    assert cfg.s3_bucket_name == "andaaz-se-demo-bucket"
    assert cfg.bedrock_model_id == "apac.amazon.nova-lite-v1:0"
    assert cfg.log_level == "DEBUG"
    assert cfg.max_audio_size_mb == 15
    assert cfg.default_language_code == "hi-IN"


def test_load_config_require_bucket_raises_when_missing(tmp_path) -> None:
    """Missing S3_BUCKET_NAME raises a clear ValueError when required."""
    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")

    with pytest.raises(ValueError, match="S3_BUCKET_NAME is required"):
        load_config(env_file=empty_env, require_bucket=True)


def test_load_config_require_bedrock_model_raises_when_missing(tmp_path) -> None:
    """Missing BEDROCK_MODEL_ID raises a clear ValueError when required."""
    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")

    with pytest.raises(ValueError, match="BEDROCK_MODEL_ID is required"):
        load_config(env_file=empty_env, require_bedrock_model=True)


@pytest.mark.parametrize(
    ("env_var", "bad_value", "error_fragment"),
    [
        ("AWS_PROFILE", "   ", "AWS_PROFILE cannot be empty"),
        ("AWS_REGION", "", "AWS_REGION cannot be empty"),
        ("LOG_LEVEL", "TRACE", "Invalid LOG_LEVEL"),
        ("MAX_AUDIO_SIZE_MB", "0", "MAX_AUDIO_SIZE_MB must be greater than 0"),
        ("MAX_AUDIO_SIZE_MB", "abc", "MAX_AUDIO_SIZE_MB must be a positive integer"),
        ("DEFAULT_LANGUAGE_CODE", "fr-FR", "Unsupported DEFAULT_LANGUAGE_CODE"),
        ("WHISPER_MODEL_SIZE", "  ", "WHISPER_MODEL_SIZE cannot be empty"),
        ("WHISPER_DEVICE", "", "WHISPER_DEVICE cannot be empty"),
        ("WHISPER_COMPUTE_TYPE", "", "WHISPER_COMPUTE_TYPE cannot be empty"),
    ],
)
def test_load_config_invalid_values(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
    env_var: str,
    bad_value: str,
    error_fragment: str,
) -> None:
    """Invalid settings fail fast with beginner-friendly error messages."""
    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")
    monkeypatch.setenv(env_var, bad_value)

    with pytest.raises(ValueError, match=error_fragment):
        load_config(env_file=empty_env)


def test_create_boto3_session_uses_named_profile_and_region(tmp_path) -> None:
    """Boto3 session binds to the configured profile and region without hardcoded keys."""
    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")
    cfg = load_config(env_file=empty_env)

    session = create_boto3_session(cfg)

    assert session.profile_name == "andaaz-se"
    assert session.region_name == "ap-south-1"


def test_load_config_gemini_settings_and_secret_repr_protection(tmp_path) -> None:
    """Gemini defaults, required-key check, and repr redaction behave safely."""
    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")

    cfg = load_config(env_file=empty_env)
    assert cfg.gemini_api_key == ""
    assert cfg.gemini_recipe_model == "gemini-3.5-flash-lite"
    assert cfg.gemini_transcribe_model == "gemini-transcribe-1"

    with pytest.raises(ValueError, match="GEMINI_API_KEY is required"):
        load_config(env_file=empty_env, require_gemini_key=True)

    secret_env = tmp_path / ".env"
    secret_env.write_text("GEMINI_API_KEY=super-secret-do-not-print\n", encoding="utf-8")
    loaded = load_config(env_file=secret_env, require_gemini_key=True)
    assert loaded.gemini_api_key == "super-secret-do-not-print"
    assert "super-secret-do-not-print" not in repr(loaded)


def test_ecs_task_role_credential_chain_without_profile(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In ECS Fargate, create_boto3_session omits profile_name to use the IAM Task Role."""
    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")
    monkeypatch.setenv("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", "/v2/credentials/mock-task-role")

    cfg = load_config(env_file=empty_env)
    assert cfg.aws_profile == ""
    assert cfg.aws_region == "ap-south-1"

    captured: dict[str, object] = {}

    def fake_session(**kwargs):
        captured.update(kwargs)
        return "ecs-session"

    monkeypatch.setattr("src.config.boto3.Session", fake_session)
    assert create_boto3_session(cfg) == "ecs-session"
    assert captured == {"region_name": "ap-south-1"}


def test_iam_role_profile_alias_uses_default_credential_chain(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Setting AWS_PROFILE=iam-role opts cleanly into the standard Boto3 credential chain."""
    empty_env = tmp_path / ".env"
    empty_env.write_text("AWS_PROFILE=iam-role\n", encoding="utf-8")

    cfg = load_config(env_file=empty_env)
    assert cfg.aws_profile == ""

    captured: dict[str, object] = {}

    def fake_session(**kwargs):
        captured.update(kwargs)
        return "role-session"

    monkeypatch.setattr("src.config.boto3.Session", fake_session)
    assert create_boto3_session(cfg) == "role-session"
    assert captured == {"region_name": "ap-south-1"}
