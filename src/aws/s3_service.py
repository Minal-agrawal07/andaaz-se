"""Amazon S3 storage service for private audio uploads and presigned playback URLs."""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any, Callable

import streamlit as st
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from src.config import (
    SUPPORTED_AUDIO_EXTENSIONS,
    AppConfig,
    create_boto3_session,
    uses_cloud_credential_chain,
)
from src.logger import get_logger

SUPPORTED_IMAGE_EXTENSIONS: tuple[str, ...] = (".jpg", ".jpeg", ".png", ".webp")
SUPPORTED_IMAGE_MIME_TYPES: frozenset[str] = frozenset({"image/jpeg", "image/png", "image/webp"})
DEFAULT_MAX_PHOTO_SIZE_MB = 10

_CONTENT_TYPE_BY_EXT: dict[str, str] = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".webm": "audio/webm",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}
_SAFE_STEM_RE = re.compile(r"[^A-Za-z0-9_-]+")
MAX_PRESIGNED_EXPIRY_SECONDS = 3600
S3_CLIENT_CACHE_TTL_SECONDS = 900
_VERIFIED_BUCKET_REGIONS: dict[tuple[str, str, int], tuple[float, str]] = {}

_EXPIRED_CREDENTIAL_CODES = frozenset(
    {
        "ExpiredToken",
        "ExpiredTokenException",
        "InvalidToken",
        "InvalidAccessKeyId",
        "SignatureDoesNotMatch",
        "RequestExpired",
        "TokenRefreshRequired",
    }
)
_ACCESS_DENIED_CODES = frozenset({"AccessDenied", "AllAccessDisabled", "AccountProblem"})
_NOT_FOUND_CODES = frozenset({"NoSuchKey", "NoSuchBucket", "404", "NotFound"})
_THROTTLING_OR_TRANSIENT_CODES = frozenset(
    {
        "SlowDown",
        "Throttling",
        "ThrottlingException",
        "RequestTimeout",
        "InternalError",
        "ServiceUnavailable",
        "500",
        "503",
    }
)


class S3StorageError(RuntimeError):
    """Base typed runtime error for Amazon S3 failures with safe user-facing messages."""

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
        user_message: str = "We couldn't complete this storage request right now. Please try again.",
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.user_message = user_message


class S3CredentialsExpiredError(S3StorageError):
    """Raised when AWS CLI login session or temporary credentials expired or are invalid."""


class S3AccessDeniedError(S3StorageError):
    """Raised when IAM/bucket permissions deny the requested S3 operation."""


class S3ObjectNotFoundError(S3StorageError):
    """Raised when an expected S3 object or bucket does not exist."""


class S3TemporaryServiceError(S3StorageError):
    """Raised on S3 throttling (SlowDown/503) or transient server errors."""


class S3NetworkError(S3StorageError):
    """Raised on network timeouts or connectivity failures reaching S3."""


@st.cache_resource(ttl=S3_CLIENT_CACHE_TTL_SECONDS, show_spinner=False)
def _get_cached_boto3_s3_client(
    aws_profile: str,
    aws_region: str,
    use_cloud_chain: bool,
    _session_factory_id: int,
) -> Any:
    """Create and cache a regional SigV4 boto3 S3 client with bounded TTL for credential freshness."""
    session_cfg = AppConfig(
        aws_profile=aws_profile,
        aws_region=aws_region,
        s3_bucket_name="",
        bedrock_model_id="",
        log_level="INFO",
        max_audio_size_mb=25,
        default_language_code="en-IN",
    )
    session = create_boto3_session(session_cfg)
    # Use the regional S3 endpoint + virtual addressing + SigV4 so presigned URLs
    # include `.ap-south-1.` in the host and never fail on the global endpoint.
    return session.client(
        "s3",
        region_name=aws_region,
        endpoint_url=f"https://s3.{aws_region}.amazonaws.com",
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "virtual"},
            retries={"max_attempts": 3, "mode": "standard"},
        ),
    )


def clear_s3_client_cache() -> None:
    """Clear cached S3 clients and cached bucket-region checks (e.g., after expired login)."""
    _VERIFIED_BUCKET_REGIONS.clear()
    if hasattr(_get_cached_boto3_s3_client, "clear"):
        _get_cached_boto3_s3_client.clear()


def classify_s3_error(exc: BaseException, *, technical_message: str) -> S3StorageError:
    """Map botocore/AWS S3 exceptions to typed errors without exposing secrets."""
    if isinstance(exc, ClientError):
        err_dict = exc.response.get("Error") if isinstance(exc.response, dict) else {}
        meta_dict = exc.response.get("ResponseMetadata") if isinstance(exc.response, dict) else {}
        code = str((err_dict or {}).get("Code", "") or "").strip() or None
        raw_status = (meta_dict or {}).get("HTTPStatusCode")
        status_code = int(raw_status) if isinstance(raw_status, int) else None
        msg_lower = str((err_dict or {}).get("Message", "") or "").lower()

        if code in _EXPIRED_CREDENTIAL_CODES or "expired" in msg_lower or "security token" in msg_lower:
            clear_s3_client_cache()
            return S3CredentialsExpiredError(
                technical_message,
                code=code,
                status_code=status_code,
                user_message="Your storage session has expired. Please sign in again and try once more.",
            )
        if code in _ACCESS_DENIED_CODES or status_code == 403:
            return S3AccessDeniedError(
                technical_message,
                code=code,
                status_code=status_code,
                user_message="You don't have permission to access this family recipe storage right now.",
            )
        if code in _NOT_FOUND_CODES or status_code == 404:
            return S3ObjectNotFoundError(
                technical_message,
                code=code,
                status_code=status_code,
                user_message="That saved recording, photo, or recipe could not be found.",
            )
        if (
            code in _THROTTLING_OR_TRANSIENT_CODES
            or status_code in (429, 500, 502, 503, 504)
        ):
            return S3TemporaryServiceError(
                technical_message,
                code=code,
                status_code=status_code,
                user_message="Recipe storage is temporarily busy. Please try again in a moment.",
            )
        return S3StorageError(technical_message, code=code, status_code=status_code)

    exc_type_name = type(exc).__name__
    exc_lower = str(exc).lower()
    if (
        exc_type_name
        in {
            "NoCredentialsError",
            "CredentialRetrievalError",
            "TokenRetrievalError",
            "UnauthorizedSSOTokenError",
            "PartialCredentialsError",
            "ProfileNotFound",
        }
        or any(marker in exc_lower for marker in ("token", "sso", "login", "expired", "credential"))
    ):
        clear_s3_client_cache()
        return S3CredentialsExpiredError(
            technical_message,
            code=exc_type_name,
            user_message="Your storage session has expired or is not signed in. Please refresh your login and retry.",
        )

    if exc_type_name in {
        "EndpointConnectionError",
        "ConnectTimeoutError",
        "ReadTimeoutError",
        "ConnectionClosedError",
        "ConnectionError",
        "ProxyConnectionError",
        "SSLError",
    } or any(marker in exc_lower for marker in ("timed out", "timeout", "could not connect", "network")):
        return S3NetworkError(
            technical_message,
            code=exc_type_name,
            user_message="Could not reach recipe storage due to a network issue. Please check your connection and try again.",
        )

    return S3StorageError(technical_message, code=exc_type_name)


def format_user_friendly_s3_error(
    exc: BaseException,
    fallback: str = "We couldn't complete this right now. Please try again.",
) -> str:
    """Return a clean non-technical UI message for S3 and storage errors."""
    if isinstance(exc, S3StorageError):
        return exc.user_message
    if isinstance(exc, FileNotFoundError):
        return "That saved recording, photo, or recipe could not be found."
    if isinstance(exc, ValueError):
        return str(exc)
    return fallback


@dataclass(frozen=True)
class AudioUploadResult:
    """Metadata returned after uploading a family audio recording to private S3."""

    recipe_id: str
    bucket: str
    s3_key: str
    s3_uri: str
    original_filename: str
    content_type: str
    size_bytes: int


@dataclass(frozen=True)
class JsonUploadResult:
    """Metadata returned after uploading a private JSON document to S3."""

    recipe_id: str
    bucket: str
    s3_key: str
    s3_uri: str
    size_bytes: int


@dataclass(frozen=True)
class PhotoUploadResult:
    """Metadata returned after uploading an optional family recipe photo to private S3."""

    recipe_id: str
    bucket: str
    s3_key: str
    s3_uri: str
    original_filename: str
    content_type: str
    size_bytes: int


def sanitize_filename(filename: str) -> str:
    """Strip path parts and unsafe characters while keeping a safe audio extension."""
    base_name = Path(filename.strip()).name
    if not base_name:
        raise ValueError("Audio filename cannot be empty.")

    path_obj = Path(base_name)
    ext = path_obj.suffix.lower()
    stem = _SAFE_STEM_RE.sub("_", path_obj.stem).strip("_") or "recording"
    return f"{stem}{ext}"


def validate_audio_file(filename: str, size_bytes: int, max_size_mb: int = 25) -> str:
    """Validate audio filename extension and byte size, returning normalized extension."""
    clean_name = Path(filename.strip()).name
    if not clean_name:
        raise ValueError("Please choose an audio file with a valid filename.")

    ext = Path(clean_name).suffix.lower()
    if ext not in SUPPORTED_AUDIO_EXTENSIONS:
        allowed = ", ".join(SUPPORTED_AUDIO_EXTENSIONS)
        raise ValueError(f"Unsupported audio format '{ext or 'unknown'}'. Supported formats: {allowed}.")

    if size_bytes <= 0:
        raise ValueError("The uploaded audio file is empty (0 bytes).")

    max_bytes = max_size_mb * 1024 * 1024
    if size_bytes > max_bytes:
        size_mb = size_bytes / (1024 * 1024)
        raise ValueError(f"Audio file is {size_mb:.1f} MB, exceeding the {max_size_mb} MB limit.")

    return ext


def infer_content_type(extension: str) -> str:
    """Map a normalized audio file extension to a MIME content type."""
    return _CONTENT_TYPE_BY_EXT.get(extension.lower(), "application/octet-stream")


def build_audio_s3_key(recipe_id: str, filename: str) -> str:
    """Build a structured private S3 key for an uploaded family audio recording."""
    clean_id = recipe_id.strip()
    if not clean_id:
        raise ValueError("recipe_id cannot be empty.")
    return f"audio/{clean_id}/{sanitize_filename(filename)}"


def build_transcript_s3_key(recipe_id: str) -> str:
    """Build a structured private S3 key for a recipe transcript JSON object."""
    clean_id = recipe_id.strip()
    if not clean_id:
        raise ValueError("recipe_id cannot be empty.")
    return f"transcripts/{clean_id}/transcript.json"


def build_corrected_transcript_s3_key(recipe_id: str) -> str:
    """Build a structured private S3 key for a user-corrected transcript JSON object."""
    clean_id = recipe_id.strip()
    if not clean_id:
        raise ValueError("recipe_id cannot be empty.")
    return f"transcripts/{clean_id}/corrected_transcript.json"


def validate_image_file(
    filename: str,
    size_bytes: int,
    *,
    content_type: str | None = None,
    max_size_mb: int = DEFAULT_MAX_PHOTO_SIZE_MB,
) -> tuple[str, str]:
    """Validate image filename extension, optional MIME type, and byte size."""
    clean_name = Path(filename.strip()).name
    if not clean_name:
        raise ValueError("Please choose an image file with a valid filename.")

    ext = Path(clean_name).suffix.lower()
    if ext not in SUPPORTED_IMAGE_EXTENSIONS:
        allowed = ", ".join(SUPPORTED_IMAGE_EXTENSIONS)
        raise ValueError(f"Unsupported image format '{ext or 'unknown'}'. Supported formats: {allowed}.")

    expected_mime = infer_content_type(ext)
    if content_type is not None and content_type.strip():
        normalized_mime = content_type.strip().lower().split(";", 1)[0]
        if normalized_mime == "image/jpg":
            normalized_mime = "image/jpeg"
        if normalized_mime not in SUPPORTED_IMAGE_MIME_TYPES:
            raise ValueError(
                f"Unsupported image MIME type '{normalized_mime}'. Allowed: JPEG, PNG, or WebP."
            )
        if normalized_mime != expected_mime:
            raise ValueError(
                f"Image MIME type '{normalized_mime}' does not match file extension '{ext}'."
            )

    if size_bytes <= 0:
        raise ValueError("The selected image file is empty (0 bytes).")

    max_bytes = max_size_mb * 1024 * 1024
    if size_bytes > max_bytes:
        size_mb = size_bytes / (1024 * 1024)
        raise ValueError(
            f"Image '{clean_name}' is {size_mb:.1f} MB, exceeding the {max_size_mb} MB limit."
        )

    return ext, expected_mime


def build_photo_s3_key(
    recipe_id: str,
    filename: str,
    *,
    unique_suffix: str | None = None,
) -> str:
    """Build a collision-free private S3 key `photos/<recipe_id>/<stem>_<suffix><ext>`."""
    clean_id = recipe_id.strip()
    if not clean_id:
        raise ValueError("recipe_id cannot be empty.")

    safe_name = sanitize_filename(filename)
    path_obj = Path(safe_name)
    suffix = (unique_suffix or uuid.uuid4().hex[:8]).strip()
    if not suffix:
        raise ValueError("unique_suffix cannot be empty.")
    return f"photos/{clean_id}/{path_obj.stem}_{suffix}{path_obj.suffix.lower()}"


def build_recipe_s3_key(recipe_id: str) -> str:
    """Build a structured private S3 key for a finalized recipe JSON object."""
    clean_id = recipe_id.strip()
    if not clean_id:
        raise ValueError("recipe_id cannot be empty.")
    return f"recipes/{clean_id}/recipe.json"


def _normalize_bucket_location(location_constraint: str | None) -> str:
    """Convert S3 GetBucketLocation output into a standard AWS region code."""
    if not location_constraint:
        return "us-east-1"
    if location_constraint == "EU":
        return "eu-west-1"
    return location_constraint


class S3StorageService:
    """Handles private S3 audio uploads and temporary presigned playback URLs."""

    def __init__(
        self,
        s3_client: Any,
        bucket_name: str,
        *,
        expected_region: str = "ap-south-1",
    ) -> None:
        clean_bucket = bucket_name.strip()
        if not clean_bucket:
            raise ValueError("S3 bucket name cannot be empty.")
        self._s3 = s3_client
        self.bucket_name = clean_bucket
        self.expected_region = expected_region.strip()
        self._logger = get_logger(__name__)

    @classmethod
    def from_config(cls, config: AppConfig) -> S3StorageService:
        """Create an S3StorageService reusing a bounded-TTL cached regional SigV4 S3 client."""
        if not config.s3_bucket_name:
            raise ValueError("S3_BUCKET_NAME is required. Set it in your local .env file.")
        s3_client = _get_cached_boto3_s3_client(
            config.aws_profile,
            config.aws_region,
            uses_cloud_credential_chain(),
            id(create_boto3_session),
        )
        return cls(
            s3_client=s3_client,
            bucket_name=config.s3_bucket_name,
            expected_region=config.aws_region,
        )

    def verify_bucket_region(self) -> str:
        """Verify the bucket exists, is reachable, and resides in the expected region."""
        try:
            response = self._s3.get_bucket_location(Bucket=self.bucket_name)
        except (ClientError, BotoCoreError) as exc:
            self._logger.error("Failed to check S3 bucket location for '%s': %s", self.bucket_name, type(exc).__name__)
            raise classify_s3_error(
                exc,
                technical_message=(
                    f"Cannot access S3 bucket '{self.bucket_name}'. Verify it exists and your AWS login is active."
                ),
            ) from exc

        actual_region = _normalize_bucket_location(response.get("LocationConstraint"))
        if actual_region != self.expected_region:
            self._logger.error(
                "S3 bucket '%s' is in region '%s', expected '%s'.",
                self.bucket_name,
                actual_region,
                self.expected_region,
            )
            raise ValueError(
                f"S3 bucket '{self.bucket_name}' is in '{actual_region}', but the app is configured "
                f"for '{self.expected_region}'. Your storage bucket must reside in '{self.expected_region}'."
            )

        self._logger.info("Verified S3 bucket '%s' in region '%s'.", self.bucket_name, actual_region)
        return actual_region

    def ensure_bucket_region_verified(
        self,
        *,
        ttl_seconds: int = S3_CLIENT_CACHE_TTL_SECONDS,
        force_refresh: bool = False,
    ) -> str:
        """Verify bucket region once per TTL window per client to avoid repeated network checks."""
        cache_key = (self.bucket_name, self.expected_region, id(self._s3))
        now = time.monotonic()
        if not force_refresh and cache_key in _VERIFIED_BUCKET_REGIONS:
            cached_at, cached_region = _VERIFIED_BUCKET_REGIONS[cache_key]
            if (now - cached_at) < ttl_seconds:
                return cached_region

        verified_region = self.verify_bucket_region()
        _VERIFIED_BUCKET_REGIONS[cache_key] = (now, verified_region)
        return verified_region

    def upload_audio_bytes(
        self,
        *,
        data: bytes,
        filename: str,
        max_size_mb: int = 25,
        recipe_id: str | None = None,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> AudioUploadResult:
        """Upload raw audio bytes privately to S3 and return upload metadata."""
        total_bytes = len(data)
        ext = validate_audio_file(filename, total_bytes, max_size_mb=max_size_mb)
        resolved_recipe_id = (recipe_id or uuid.uuid4().hex[:12]).strip()
        s3_key = build_audio_s3_key(resolved_recipe_id, filename)
        content_type = infer_content_type(ext)

        uploaded_so_far = 0

        def _on_chunk(bytes_amount: int) -> None:
            nonlocal uploaded_so_far
            uploaded_so_far = min(total_bytes, uploaded_so_far + bytes_amount)
            if progress_callback is not None:
                progress_callback(uploaded_so_far, total_bytes)

        self._logger.info(
            "Uploading private audio (%d bytes, %s) to s3://%s/%s",
            total_bytes,
            content_type,
            self.bucket_name,
            s3_key,
        )

        try:
            self._s3.upload_fileobj(
                BytesIO(data),
                self.bucket_name,
                s3_key,
                ExtraArgs={"ContentType": content_type},
                Callback=_on_chunk if progress_callback is not None else None,
            )
        except (ClientError, BotoCoreError) as exc:
            self._logger.error("S3 upload failed for key '%s': %s", s3_key, type(exc).__name__)
            raise classify_s3_error(
                exc,
                technical_message="Could not upload the audio file to Amazon S3. Check your AWS session and bucket permissions.",
            ) from exc

        if progress_callback is not None and uploaded_so_far < total_bytes:
            progress_callback(total_bytes, total_bytes)

        return AudioUploadResult(
            recipe_id=resolved_recipe_id,
            bucket=self.bucket_name,
            s3_key=s3_key,
            s3_uri=f"s3://{self.bucket_name}/{s3_key}",
            original_filename=Path(filename.strip()).name,
            content_type=content_type,
            size_bytes=total_bytes,
        )

    def _generate_presigned_get_url(
        self,
        *,
        s3_key: str,
        expires_in_seconds: int,
        asset_label: str,
    ) -> str:
        """Generate a short-lived presigned GET URL for a private S3 object."""
        clean_key = s3_key.strip()
        if not clean_key:
            raise ValueError("s3_key cannot be empty.")
        if not (1 <= expires_in_seconds <= MAX_PRESIGNED_EXPIRY_SECONDS):
            raise ValueError(
                f"expires_in_seconds must be between 1 and {MAX_PRESIGNED_EXPIRY_SECONDS}."
            )

        try:
            url = self._s3.generate_presigned_url(
                ClientMethod="get_object",
                Params={"Bucket": self.bucket_name, "Key": clean_key},
                ExpiresIn=expires_in_seconds,
            )
        except (ClientError, BotoCoreError) as exc:
            self._logger.error("Failed to generate presigned URL for '%s': %s", clean_key, type(exc).__name__)
            raise classify_s3_error(
                exc,
                technical_message=f"Could not generate a secure link for the {asset_label}.",
            ) from exc

        self._logger.info("Generated presigned %s URL for key '%s' (ttl=%ss).", asset_label, clean_key, expires_in_seconds)
        return str(url)

    def generate_presigned_audio_url(self, s3_key: str, expires_in_seconds: int = 900) -> str:
        """Generate a short-lived presigned GET URL to play private S3 audio securely."""
        return self._generate_presigned_get_url(
            s3_key=s3_key,
            expires_in_seconds=expires_in_seconds,
            asset_label="audio file",
        )

    def generate_presigned_image_url(self, s3_key: str, expires_in_seconds: int = 900) -> str:
        """Generate a short-lived presigned GET URL to view a private S3 photo securely."""
        return self._generate_presigned_get_url(
            s3_key=s3_key,
            expires_in_seconds=expires_in_seconds,
            asset_label="recipe photo",
        )

    def upload_photo_bytes(
        self,
        *,
        data: bytes,
        filename: str,
        recipe_id: str,
        content_type: str | None = None,
        max_size_mb: int = DEFAULT_MAX_PHOTO_SIZE_MB,
        unique_suffix: str | None = None,
    ) -> PhotoUploadResult:
        """Upload an optional recipe photo privately to S3 under `photos/<recipe_id>/`."""
        _, resolved_content_type = validate_image_file(
            filename,
            len(data),
            content_type=content_type,
            max_size_mb=max_size_mb,
        )
        s3_key = build_photo_s3_key(recipe_id, filename, unique_suffix=unique_suffix)
        clean_id = recipe_id.strip()

        self._logger.info(
            "Uploading private recipe photo (%d bytes, %s) to s3://%s/%s",
            len(data),
            resolved_content_type,
            self.bucket_name,
            s3_key,
        )
        try:
            self._s3.upload_fileobj(
                BytesIO(data),
                self.bucket_name,
                s3_key,
                ExtraArgs={"ContentType": resolved_content_type},
            )
        except (ClientError, BotoCoreError) as exc:
            self._logger.error("S3 photo upload failed for key '%s': %s", s3_key, type(exc).__name__)
            raise classify_s3_error(
                exc,
                technical_message=f"Could not upload photo '{Path(filename.strip()).name}' to Amazon S3.",
            ) from exc

        return PhotoUploadResult(
            recipe_id=clean_id,
            bucket=self.bucket_name,
            s3_key=s3_key,
            s3_uri=f"s3://{self.bucket_name}/{s3_key}",
            original_filename=Path(filename.strip()).name,
            content_type=resolved_content_type,
            size_bytes=len(data),
        )

    def object_exists(self, s3_key: str) -> bool:
        """Check via head_object whether a private S3 object exists without downloading bytes."""
        clean_key = s3_key.strip()
        if not clean_key:
            return False
        try:
            self._s3.head_object(Bucket=self.bucket_name, Key=clean_key)
            return True
        except ClientError as exc:
            error_code = str(exc.response.get("Error", {}).get("Code", ""))
            if error_code in {"404", "NoSuchKey", "NotFound"}:
                return False
            self._logger.warning("Could not verify S3 object '%s': %s", clean_key, type(exc).__name__)
            raise classify_s3_error(
                exc,
                technical_message=f"Could not access S3 object '{clean_key}'.",
            ) from exc
        except BotoCoreError as exc:
            self._logger.warning("Could not verify S3 object '%s': %s", clean_key, type(exc).__name__)
            raise classify_s3_error(
                exc,
                technical_message=f"Could not access S3 object '{clean_key}'.",
            ) from exc

    def upload_json_object(
        self,
        *,
        recipe_id: str,
        s3_key: str,
        payload: dict[str, Any],
    ) -> JsonUploadResult:
        """Upload a UTF-8 JSON document privately to S3 without altering other objects."""
        clean_id = recipe_id.strip()
        clean_key = s3_key.strip()
        if not clean_id:
            raise ValueError("recipe_id cannot be empty.")
        if not clean_key:
            raise ValueError("s3_key cannot be empty.")

        encoded = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self._logger.info(
            "Uploading private JSON (%d bytes) to s3://%s/%s",
            len(encoded),
            self.bucket_name,
            clean_key,
        )
        try:
            self._s3.put_object(
                Bucket=self.bucket_name,
                Key=clean_key,
                Body=encoded,
                ContentType="application/json; charset=utf-8",
            )
        except (ClientError, BotoCoreError) as exc:
            self._logger.error("S3 JSON upload failed for key '%s': %s", clean_key, type(exc).__name__)
            raise classify_s3_error(
                exc,
                technical_message="Could not save JSON metadata to Amazon S3. Check your AWS session and bucket permissions.",
            ) from exc

        return JsonUploadResult(
            recipe_id=clean_id,
            bucket=self.bucket_name,
            s3_key=clean_key,
            s3_uri=f"s3://{self.bucket_name}/{clean_key}",
            size_bytes=len(encoded),
        )

    def _download_object_bytes(
        self,
        s3_key: str,
        *,
        asset_label: str,
        raise_not_found: bool = False,
    ) -> bytes:
        """Download private binary bytes from S3 with unified error classification."""
        clean_key = s3_key.strip()
        if not clean_key:
            raise ValueError("s3_key cannot be empty.")
        try:
            response = self._s3.get_object(Bucket=self.bucket_name, Key=clean_key)
            body = response["Body"].read()
        except ClientError as exc:
            error_code = str(exc.response.get("Error", {}).get("Code", ""))
            if raise_not_found and error_code in {"NoSuchKey", "404", "NotFound"}:
                raise FileNotFoundError(f"S3 {asset_label} '{clean_key}' does not exist.") from exc
            self._logger.error("Failed to download S3 object '%s': %s", clean_key, type(exc).__name__)
            raise classify_s3_error(
                exc,
                technical_message=f"Could not download {asset_label} '{clean_key}' from Amazon S3.",
            ) from exc
        except (BotoCoreError, KeyError) as exc:
            self._logger.error("Failed to download S3 object '%s': %s", clean_key, type(exc).__name__)
            raise classify_s3_error(
                exc,
                technical_message=f"Could not download {asset_label} '{clean_key}' from Amazon S3.",
            ) from exc

        if not body:
            raise ValueError(f"{asset_label.capitalize()} object '{clean_key}' in S3 is empty (0 bytes).")
        return bytes(body)

    def download_audio_bytes(self, s3_key: str) -> bytes:
        """Download private audio bytes from S3 for local processing."""
        return self._download_object_bytes(s3_key, asset_label="audio", raise_not_found=False)

    def download_photo_bytes(self, s3_key: str) -> bytes:
        """Download private recipe photo bytes from S3 for PDF embedding."""
        return self._download_object_bytes(s3_key, asset_label="photo", raise_not_found=True)

    def list_object_keys(self, prefix: str = "") -> list[str]:
        """List private S3 object keys under `prefix` using S3 continuation-token pagination."""
        clean_prefix = prefix.strip()
        keys: list[str] = []
        continuation_token: str | None = None

        while True:
            params: dict[str, Any] = {"Bucket": self.bucket_name}
            if clean_prefix:
                params["Prefix"] = clean_prefix
            if continuation_token:
                params["ContinuationToken"] = continuation_token

            try:
                response = self._s3.list_objects_v2(**params)
            except (ClientError, BotoCoreError) as exc:
                self._logger.error("Failed to list S3 keys for prefix '%s': %s", clean_prefix, type(exc).__name__)
                raise classify_s3_error(
                    exc,
                    technical_message="Could not list objects from Amazon S3. Check your AWS session and bucket permissions.",
                ) from exc

            for obj in response.get("Contents") or []:
                key = str(obj.get("Key", "") or "").strip()
                if key:
                    keys.append(key)

            if not response.get("IsTruncated"):
                break
            next_token = response.get("NextContinuationToken")
            if not next_token:
                break
            continuation_token = str(next_token)

        self._logger.info("Listed %d S3 key(s) under prefix '%s'.", len(keys), clean_prefix or "<root>")
        return keys

    def download_json_object(self, s3_key: str) -> dict[str, Any]:
        """Download and parse a UTF-8 JSON object from private S3."""
        clean_key = s3_key.strip()
        if not clean_key:
            raise ValueError("s3_key cannot be empty.")

        try:
            response = self._s3.get_object(Bucket=self.bucket_name, Key=clean_key)
            raw_bytes = response["Body"].read()
        except ClientError as exc:
            error_code = str(exc.response.get("Error", {}).get("Code", ""))
            if error_code in {"NoSuchKey", "404", "NotFound"}:
                raise FileNotFoundError(f"S3 JSON object '{clean_key}' does not exist.") from exc
            self._logger.error("Failed to download JSON S3 object '%s': %s", clean_key, type(exc).__name__)
            raise classify_s3_error(
                exc,
                technical_message=f"Could not read JSON object '{clean_key}' from Amazon S3.",
            ) from exc
        except (BotoCoreError, KeyError) as exc:
            self._logger.error("Failed to read JSON S3 object '%s': %s", clean_key, type(exc).__name__)
            raise classify_s3_error(
                exc,
                technical_message=f"Could not read JSON object '{clean_key}' from Amazon S3.",
            ) from exc

        if not raw_bytes:
            raise ValueError(f"JSON object '{clean_key}' is empty (0 bytes).")

        try:
            decoded = raw_bytes.decode("utf-8")
            parsed = json.loads(decoded)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"S3 object '{clean_key}' contains malformed JSON: {exc}") from exc

        if not isinstance(parsed, dict):
            raise ValueError(f"S3 JSON object '{clean_key}' must be a JSON object.")

        return parsed

    def delete_object(self, s3_key: str) -> None:
        """Delete an object from S3 (used for cleanup and testing)."""
        clean_key = s3_key.strip()
        if not clean_key:
            raise ValueError("s3_key cannot be empty.")
        try:
            self._s3.delete_object(Bucket=self.bucket_name, Key=clean_key)
            self._logger.info("Deleted S3 object '%s'.", clean_key)
        except (ClientError, BotoCoreError) as exc:
            self._logger.error("Failed to delete S3 object '%s': %s", clean_key, type(exc).__name__)
            raise classify_s3_error(
                exc,
                technical_message=f"Could not delete S3 object '{clean_key}'.",
            ) from exc
