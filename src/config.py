"""Environment-driven configuration loader for Andaaz Se.

Reads non-secret settings from environment variables / `.env` and builds a
Boto3 Session using the configured AWS CLI login profile (never hardcoded keys).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import boto3
from dotenv import load_dotenv

from src.logger import parse_log_level

SUPPORTED_LANGUAGES: tuple[str, ...] = ("en-IN", "hi-IN")
SUPPORTED_INPUT_LANGUAGES: tuple[str, ...] = ("auto", "hinglish", "hi-IN", "en-IN")
SUPPORTED_AUDIO_EXTENSIONS: tuple[str, ...] = (
    ".wav",
    ".mp3",
    ".m4a",
    ".flac",
    ".ogg",
    ".webm",
)


@dataclass(frozen=True)
class AppConfig:
    """Validated runtime configuration for Andaaz Se."""

    aws_profile: str
    aws_region: str
    s3_bucket_name: str
    bedrock_model_id: str
    log_level: str
    max_audio_size_mb: int
    default_language_code: str
    whisper_model_size: str = "base"
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"
    gemini_api_key: str = field(default="", repr=False)
    gemini_recipe_model: str = "gemini-3.5-flash-lite"
    gemini_transcribe_model: str = "gemini-transcribe-1"


_CLOUD_ROLE_ENV_VARS = (
    "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI",
    "AWS_CONTAINER_CREDENTIALS_FULL_URI",
    "AWS_WEB_IDENTITY_TOKEN_FILE",
    "AWS_EXECUTION_ENV",
)
_ROLE_PROFILE_ALIASES = frozenset({"iam-role", "task-role", "ecs"})


def uses_cloud_credential_chain() -> bool:
    """Return True when running inside ECS Fargate or another AWS IAM role environment."""
    return any(bool(os.getenv(var, "").strip()) for var in _CLOUD_ROLE_ENV_VARS)


def _parse_positive_int(raw_value: str, field_name: str) -> int:
    """Parse a strictly positive integer environment setting."""
    try:
        parsed = int(raw_value.strip())
    except ValueError as exc:
        raise ValueError(f"{field_name} must be a positive integer, got '{raw_value}'.") from exc
    if parsed <= 0:
        raise ValueError(f"{field_name} must be greater than 0, got {parsed}.")
    return parsed


def load_config(
    env_file: str | Path | None = None,
    *,
    require_bucket: bool = False,
    require_bedrock_model: bool = False,
    require_gemini_key: bool = False,
) -> AppConfig:
    """Load and validate configuration from environment variables and optional `.env` file."""
    if env_file is not None:
        load_dotenv(dotenv_path=Path(env_file), override=False)
    else:
        default_env = Path(".env")
        if default_env.is_file():
            load_dotenv(dotenv_path=default_env, override=False)

    in_cloud_role_env = uses_cloud_credential_chain()
    raw_aws_profile = os.getenv("AWS_PROFILE")
    if raw_aws_profile is None:
        aws_profile = "" if in_cloud_role_env else "andaaz-se"
    else:
        aws_profile = raw_aws_profile.strip()
        if aws_profile.lower() in _ROLE_PROFILE_ALIASES:
            aws_profile = ""
        elif not aws_profile and not in_cloud_role_env:
            raise ValueError(
                "AWS_PROFILE cannot be empty. Set it to your named AWS profile (e.g., andaaz-se)."
            )

    aws_region = os.getenv("AWS_REGION", "ap-south-1").strip()
    if not aws_region:
        raise ValueError("AWS_REGION cannot be empty. Set it to your AWS region (e.g., ap-south-1).")

    s3_bucket_name = os.getenv("S3_BUCKET_NAME", "").strip()
    if require_bucket and not s3_bucket_name:
        raise ValueError("S3_BUCKET_NAME is required. Set it in your local .env file.")

    bedrock_model_id = os.getenv("BEDROCK_MODEL_ID", "").strip()
    if require_bedrock_model and not bedrock_model_id:
        raise ValueError("BEDROCK_MODEL_ID is required. Set it in your local .env file.")

    log_level = os.getenv("LOG_LEVEL", "INFO").strip().upper()
    parse_log_level(log_level)

    max_audio_size_mb = _parse_positive_int(
        os.getenv("MAX_AUDIO_SIZE_MB", "25"),
        "MAX_AUDIO_SIZE_MB",
    )

    default_language_code = os.getenv("DEFAULT_LANGUAGE_CODE", "en-IN").strip()
    if default_language_code not in SUPPORTED_INPUT_LANGUAGES:
        supported_str = ", ".join(SUPPORTED_INPUT_LANGUAGES)
        raise ValueError(
            f"Unsupported DEFAULT_LANGUAGE_CODE '{default_language_code}'. "
            f"Expected one of: {supported_str}."
        )

    whisper_model_size = os.getenv("WHISPER_MODEL_SIZE", "base").strip()
    if not whisper_model_size:
        raise ValueError("WHISPER_MODEL_SIZE cannot be empty (e.g., tiny, base, small).")

    whisper_device = os.getenv("WHISPER_DEVICE", "cpu").strip()
    if not whisper_device:
        raise ValueError("WHISPER_DEVICE cannot be empty (e.g., cpu).")

    whisper_compute_type = os.getenv("WHISPER_COMPUTE_TYPE", "int8").strip()
    if not whisper_compute_type:
        raise ValueError("WHISPER_COMPUTE_TYPE cannot be empty (e.g., int8).")

    gemini_api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if require_gemini_key and not gemini_api_key:
        raise ValueError("GEMINI_API_KEY is required. Set it in your local .env or host Secrets manager.")

    gemini_recipe_model = os.getenv("GEMINI_RECIPE_MODEL", "gemini-3.5-flash-lite").strip()
    if not gemini_recipe_model:
        raise ValueError("GEMINI_RECIPE_MODEL cannot be empty (e.g., gemini-3.5-flash-lite).")

    gemini_transcribe_model = os.getenv("GEMINI_TRANSCRIBE_MODEL", "gemini-transcribe-1").strip()
    if not gemini_transcribe_model:
        raise ValueError("GEMINI_TRANSCRIBE_MODEL cannot be empty (e.g., gemini-transcribe-1).")

    return AppConfig(
        aws_profile=aws_profile,
        aws_region=aws_region,
        s3_bucket_name=s3_bucket_name,
        bedrock_model_id=bedrock_model_id,
        log_level=log_level,
        max_audio_size_mb=max_audio_size_mb,
        default_language_code=default_language_code,
        whisper_model_size=whisper_model_size,
        whisper_device=whisper_device,
        whisper_compute_type=whisper_compute_type,
        gemini_api_key=gemini_api_key,
        gemini_recipe_model=gemini_recipe_model,
        gemini_transcribe_model=gemini_transcribe_model,
    )


def create_boto3_session(config: AppConfig) -> boto3.Session:
    """Create a Boto3 Session using ECS/IAM Task Role credential chain or local AWS CLI profile."""
    if uses_cloud_credential_chain() or not config.aws_profile:
        return boto3.Session(region_name=config.aws_region)
    return boto3.Session(
        profile_name=config.aws_profile,
        region_name=config.aws_region,
    )
