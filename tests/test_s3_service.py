"""Offline unit tests for S3 validation and S3StorageService."""

from __future__ import annotations

from io import BytesIO
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

from src.aws.s3_service import (
    MAX_PRESIGNED_EXPIRY_SECONDS,
    S3AccessDeniedError,
    S3CredentialsExpiredError,
    S3NetworkError,
    S3ObjectNotFoundError,
    S3StorageError,
    S3StorageService,
    S3TemporaryServiceError,
    build_audio_s3_key,
    build_corrected_transcript_s3_key,
    build_recipe_s3_key,
    build_transcript_s3_key,
    clear_s3_client_cache,
    format_user_friendly_s3_error,
    infer_content_type,
    sanitize_filename,
    validate_audio_file,
)


def _client_error(code: str, message: str = "Simulated AWS error") -> ClientError:
    """Build a realistic botocore ClientError for testing."""
    return ClientError({"Error": {"Code": code, "Message": message}}, "S3Operation")


def test_sanitize_filename_strips_paths_and_unsafe_chars() -> None:
    """Path traversal and spaces/symbols are stripped cleanly."""
    assert sanitize_filename("../../Dadi's Masala Chai!!.MP3") == "Dadi_s_Masala_Chai.mp3"
    assert sanitize_filename("   ... .wav") == "recording.wav"


@pytest.mark.parametrize(
    ("filename", "size_bytes", "expected_ext"),
    [
        ("recipe.wav", 1024, ".wav"),
        ("grandma_dal.MP3", 2048, ".mp3"),
        ("voice_note.m4a", 500, ".m4a"),
        ("clip.webm", 4096, ".webm"),
    ],
)
def test_validate_audio_file_accepts_supported_inputs(
    filename: str,
    size_bytes: int,
    expected_ext: str,
) -> None:
    """Supported audio formats within the size cap pass validation."""
    assert validate_audio_file(filename, size_bytes, max_size_mb=25) == expected_ext


@pytest.mark.parametrize(
    ("filename", "size_bytes", "error_fragment"),
    [
        ("", 100, "valid filename"),
        ("notes.txt", 100, "Unsupported audio format"),
        ("recipe.wav", 0, r"empty \(0 bytes\)"),
        ("big.mp3", 26 * 1024 * 1024, "exceeding the 25 MB limit"),
    ],
)
def test_validate_audio_file_rejects_invalid_inputs(
    filename: str,
    size_bytes: int,
    error_fragment: str,
) -> None:
    """Unsupported formats, empty files, and oversized files fail with clear messages."""
    with pytest.raises(ValueError, match=error_fragment):
        validate_audio_file(filename, size_bytes, max_size_mb=25)


def test_build_audio_s3_key_and_content_type() -> None:
    """S3 keys place files under audio/<recipe_id>/ with safe names."""
    assert build_audio_s3_key("abc123", "Nani Recipe.m4a") == "audio/abc123/Nani_Recipe.m4a"
    assert infer_content_type(".mp3") == "audio/mpeg"
    assert infer_content_type(".wav") == "audio/wav"


def test_verify_bucket_region_matches_expected_region() -> None:
    """Bucket in expected region returns the region name."""
    mock_s3 = MagicMock()
    mock_s3.get_bucket_location.return_value = {"LocationConstraint": "ap-south-1"}

    service = S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1")
    assert service.verify_bucket_region() == "ap-south-1"


def test_verify_bucket_region_rejects_wrong_region() -> None:
    """Bucket in another region (e.g., eu-north-1) raises a helpful ValueError."""
    mock_s3 = MagicMock()
    mock_s3.get_bucket_location.return_value = {"LocationConstraint": "eu-north-1"}

    service = S3StorageService(mock_s3, "wrong-region-bucket", expected_region="ap-south-1")
    with pytest.raises(ValueError, match="eu-north-1"):
        service.verify_bucket_region()


def test_upload_audio_bytes_keeps_object_private_and_reports_progress() -> None:
    """Upload passes ContentType, sets no public ACL, and emits progress updates."""
    mock_s3 = MagicMock()

    def fake_upload_fileobj(fileobj: BytesIO, bucket: str, key: str, ExtraArgs=None, Callback=None) -> None:
        assert bucket == "my-private-bucket"
        assert key == "audio/rec001/grandma_clip.wav"
        assert ExtraArgs == {"ContentType": "audio/wav"}
        assert "ACL" not in ExtraArgs
        payload = fileobj.read()
        if Callback is not None:
            Callback(len(payload))

    mock_s3.upload_fileobj.side_effect = fake_upload_fileobj

    progress_events: list[tuple[int, int]] = []
    service = S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1")
    result = service.upload_audio_bytes(
        data=b"RIFFdemoaudio",
        filename="grandma clip.wav",
        recipe_id="rec001",
        progress_callback=lambda up, total: progress_events.append((up, total)),
    )

    assert result.recipe_id == "rec001"
    assert result.s3_key == "audio/rec001/grandma_clip.wav"
    assert result.s3_uri == "s3://my-private-bucket/audio/rec001/grandma_clip.wav"
    assert result.content_type == "audio/wav"
    assert result.size_bytes == 13
    assert progress_events == [(13, 13)]


def test_upload_audio_bytes_wraps_client_error() -> None:
    """AWS ClientError during upload raises a friendly RuntimeError."""
    mock_s3 = MagicMock()
    mock_s3.upload_fileobj.side_effect = _client_error("AccessDenied", "Access Denied")

    service = S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1")
    with pytest.raises(RuntimeError, match="Could not upload the audio file to Amazon S3"):
        service.upload_audio_bytes(data=b"1234", filename="clip.mp3")


def test_generate_presigned_audio_url_validates_ttl_and_returns_url() -> None:
    """Presigned URL generator enforces TTL bounds and invokes get_object."""
    mock_s3 = MagicMock()
    mock_s3.generate_presigned_url.return_value = "https://example.s3.ap-south-1.amazonaws.com/signed"

    service = S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1")
    url = service.generate_presigned_audio_url("audio/rec001/clip.wav", expires_in_seconds=900)

    assert url.startswith("https://")
    mock_s3.generate_presigned_url.assert_called_once_with(
        ClientMethod="get_object",
        Params={"Bucket": "my-private-bucket", "Key": "audio/rec001/clip.wav"},
        ExpiresIn=900,
    )

    with pytest.raises(ValueError, match="expires_in_seconds"):
        service.generate_presigned_audio_url("audio/rec001/clip.wav", expires_in_seconds=MAX_PRESIGNED_EXPIRY_SECONDS + 1)


def test_from_config_uses_regional_s3_endpoint_and_s3v4(monkeypatch: pytest.MonkeyPatch) -> None:
    """from_config configures the regional S3 endpoint so presigned URLs avoid global host 400 errors."""
    from src.config import AppConfig

    fake_session = MagicMock()
    fake_client = MagicMock()
    fake_session.client.return_value = fake_client
    monkeypatch.setattr("src.aws.s3_service.create_boto3_session", lambda cfg: fake_session)

    cfg = AppConfig(
        aws_profile="andaaz-se",
        aws_region="ap-south-1",
        s3_bucket_name="my-private-bucket",
        bedrock_model_id="",
        log_level="INFO",
        max_audio_size_mb=25,
        default_language_code="en-IN",
    )

    service = S3StorageService.from_config(cfg)
    assert service.bucket_name == "my-private-bucket"
    _, kwargs = fake_session.client.call_args
    assert kwargs["region_name"] == "ap-south-1"
    assert kwargs["endpoint_url"] == "https://s3.ap-south-1.amazonaws.com"
    assert kwargs["config"].signature_version == "s3v4"
    assert kwargs["config"].s3 == {"addressing_style": "virtual"}


def test_upload_json_object_saves_utf8_transcript_and_preserves_recipe_id() -> None:
    """Transcript JSON is saved under transcripts/<recipe_id>/transcript.json with UTF-8 Hindi text."""
    mock_s3 = MagicMock()
    service = S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1")

    key = build_transcript_s3_key("rec123")
    assert key == "transcripts/rec123/transcript.json"

    res = service.upload_json_object(
        recipe_id="rec123",
        s3_key=key,
        payload={"recipe_id": "rec123", "text": "हल्दी डालें"},
    )

    assert res.recipe_id == "rec123"
    assert res.s3_key == "transcripts/rec123/transcript.json"
    assert res.s3_uri == "s3://my-private-bucket/transcripts/rec123/transcript.json"
    _, kwargs = mock_s3.put_object.call_args
    assert kwargs["Bucket"] == "my-private-bucket"
    assert kwargs["Key"] == "transcripts/rec123/transcript.json"
    assert kwargs["ContentType"] == "application/json; charset=utf-8"
    assert "हल्दी डालें" in kwargs["Body"].decode("utf-8")


def test_download_audio_bytes_reads_s3_object_and_wraps_errors() -> None:
    """download_audio_bytes returns object bytes or wraps AWS ClientError cleanly."""
    mock_s3 = MagicMock()
    mock_body = MagicMock()
    mock_body.read.return_value = b"RIFFaudio"
    mock_s3.get_object.return_value = {"Body": mock_body}

    service = S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1")
    assert service.download_audio_bytes("audio/rec123/clip.wav") == b"RIFFaudio"

    mock_s3.get_object.side_effect = _client_error("NoSuchKey", "Missing key")
    with pytest.raises(RuntimeError, match="Could not download audio"):
        service.download_audio_bytes("audio/rec123/missing.wav")


def test_corrected_transcript_key_and_unique_recording_uploads() -> None:
    """Corrected transcript uses a separate S3 key and successive recordings get unique IDs."""
    assert build_corrected_transcript_s3_key("rec123") == "transcripts/rec123/corrected_transcript.json"
    with pytest.raises(ValueError, match="recipe_id cannot be empty"):
        build_corrected_transcript_s3_key("   ")

    mock_s3 = MagicMock()
    service = S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1")

    first = service.upload_audio_bytes(data=b"RIFFone", filename="mic_recording_1.wav")
    second = service.upload_audio_bytes(data=b"RIFFtwo", filename="mic_recording_2.wav")

    assert first.recipe_id != second.recipe_id
    assert first.s3_key != second.s3_key

    saved = service.upload_json_object(
        recipe_id=first.recipe_id,
        s3_key=build_corrected_transcript_s3_key(first.recipe_id),
        payload={
            "recipe_id": first.recipe_id,
            "corrected_text": "2 boiled potatoes, 1 chopped onion",
            "original_transcript_s3_key": build_transcript_s3_key(first.recipe_id),
            "language": "en-IN",
            "updated_at_utc": "2026-12-17T19:00:00+00:00",
        },
    )
    assert saved.s3_key == f"transcripts/{first.recipe_id}/corrected_transcript.json"


def test_build_recipe_s3_key() -> None:
    """Finalized structured recipes use a separate recipes/<id>/recipe.json key."""
    assert build_recipe_s3_key("rec123") == "recipes/rec123/recipe.json"
    with pytest.raises(ValueError, match="recipe_id cannot be empty"):
        build_recipe_s3_key("   ")


def test_list_object_keys_pagination_and_download_json_errors() -> None:
    """S3 key listing paginates continuation tokens cleanly and download_json_object classifies errors."""
    mock_s3 = MagicMock()
    mock_s3.list_objects_v2.side_effect = [
        {"IsTruncated": True, "NextContinuationToken": "tok-1", "Contents": [{"Key": "recipes/a/recipe.json"}]},
        {"IsTruncated": False, "Contents": [{"Key": "recipes/b/recipe.json"}]},
    ]
    service = S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1")

    keys = service.list_object_keys(prefix="recipes/")
    assert keys == ["recipes/a/recipe.json", "recipes/b/recipe.json"]
    assert mock_s3.list_objects_v2.call_args_list[1].kwargs["ContinuationToken"] == "tok-1"

    mock_s3.get_object.return_value = {"Body": BytesIO(b"{broken-json")}
    with pytest.raises(ValueError, match="malformed JSON"):
        service.download_json_object("recipes/a/recipe.json")

    mock_s3.get_object.side_effect = _client_error("NoSuchKey", "Missing")
    with pytest.raises(FileNotFoundError, match="does not exist"):
        service.download_json_object("recipes/missing/recipe.json")


def test_s3_client_cache_reuses_client_and_clears_on_expiration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """from_config reuses cached boto3 client across calls and clears cache on expired credentials."""
    from botocore.exceptions import BotoCoreError
    from src.config import AppConfig

    clear_s3_client_cache()
    calls = {"sessions": 0}

    def fake_session_factory(cfg: AppConfig) -> MagicMock:
        calls["sessions"] += 1
        session = MagicMock()
        client = MagicMock()
        client.list_objects_v2.return_value = {"IsTruncated": False, "Contents": []}
        session.client.return_value = client
        return session

    monkeypatch.setattr("src.aws.s3_service.create_boto3_session", fake_session_factory)
    cfg = AppConfig(
        aws_profile="andaaz-se",
        aws_region="ap-south-1",
        s3_bucket_name="my-private-bucket",
        bedrock_model_id="",
        log_level="INFO",
        max_audio_size_mb=25,
        default_language_code="en-IN",
    )

    svc1 = S3StorageService.from_config(cfg)
    svc2 = S3StorageService.from_config(cfg)
    assert svc1._s3 is svc2._s3
    assert calls["sessions"] == 1
    assert svc1._s3 is not None
    # Verify retry mode is configured alongside regional SigV4 endpoint
    # Clear and simulate credential expiration resetting the cached client cleanly
    clear_s3_client_cache()
    svc3 = S3StorageService.from_config(cfg)
    assert calls["sessions"] == 2

    svc3._s3.list_objects_v2.side_effect = BotoCoreError()
    svc3._s3.list_objects_v2.side_effect = _client_error("ExpiredToken", "The provided token has expired.")
    with pytest.raises(S3CredentialsExpiredError) as exc_info:
        svc3.list_object_keys(prefix="recipes/")
    assert "expired" in format_user_friendly_s3_error(exc_info.value).lower()

    # Cache was invalidated automatically so next from_config builds a fresh client
    S3StorageService.from_config(cfg)
    assert calls["sessions"] == 3
    clear_s3_client_cache()


def test_s3_error_classification_and_friendly_user_messages() -> None:
    """S3 errors map cleanly to typed exceptions and never leak AWS/technical details to users."""
    from botocore.exceptions import ConnectTimeoutError, NoCredentialsError

    mock_s3 = MagicMock()
    service = S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1")

    # AccessDenied
    mock_s3.upload_fileobj.side_effect = _client_error("AccessDenied", "IAM Access Denied")
    with pytest.raises(S3AccessDeniedError) as denied_exc:
        service.upload_audio_bytes(data=b"RIFF", filename="clip.wav")
    assert "permission" in format_user_friendly_s3_error(denied_exc.value).lower()
    assert "amazon" not in format_user_friendly_s3_error(denied_exc.value).lower()

    # Missing object (audio -> S3ObjectNotFoundError, photo -> FileNotFoundError)
    mock_s3.get_object.side_effect = _client_error("NoSuchKey", "Missing key")
    with pytest.raises(S3ObjectNotFoundError) as missing_exc:
        service.download_audio_bytes("audio/x/missing.wav")
    assert "could not be found" in format_user_friendly_s3_error(missing_exc.value).lower()
    with pytest.raises(FileNotFoundError):
        service.download_photo_bytes("photos/x/missing.jpg")

    # Throttling / Temporary S3 failure
    mock_s3.put_object.side_effect = _client_error("SlowDown", "Reduce your request rate")
    with pytest.raises(S3TemporaryServiceError) as temp_exc:
        service.upload_json_object(recipe_id="r1", s3_key="recipes/r1/recipe.json", payload={"a": 1})
    assert "temporarily busy" in format_user_friendly_s3_error(temp_exc.value).lower()

    # Network timeout
    mock_s3.list_objects_v2.side_effect = ConnectTimeoutError(endpoint_url="https://s3.ap-south-1.amazonaws.com")
    with pytest.raises(S3NetworkError) as net_exc:
        service.list_object_keys(prefix="recipes/")
    assert "network" in format_user_friendly_s3_error(net_exc.value).lower()

    # Expired / missing local credentials via BotoCoreError
    mock_s3.generate_presigned_url.side_effect = NoCredentialsError()
    with pytest.raises(S3CredentialsExpiredError) as cred_exc:
        service.generate_presigned_audio_url("audio/x/a.wav")
    assert "login" in format_user_friendly_s3_error(cred_exc.value).lower()
    assert isinstance(cred_exc.value, S3StorageError)


def test_region_verification_caching_and_updated_mismatch_message() -> None:
    """ensure_bucket_region_verified caches successful checks and avoids stale Transcribe wording."""
    clear_s3_client_cache()
    mock_s3 = MagicMock()
    mock_s3.get_bucket_location.return_value = {"LocationConstraint": "ap-south-1"}

    service = S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1")
    assert service.ensure_bucket_region_verified() == "ap-south-1"
    assert service.ensure_bucket_region_verified() == "ap-south-1"
    assert mock_s3.get_bucket_location.call_count == 1

    # Wrong region message does not reference Amazon Transcribe
    bad_s3 = MagicMock()
    bad_s3.get_bucket_location.return_value = {"LocationConstraint": "eu-north-1"}
    bad_service = S3StorageService(bad_s3, "wrong-bucket", expected_region="ap-south-1")
    with pytest.raises(ValueError) as bad_exc:
        bad_service.verify_bucket_region()
    assert "Amazon Transcribe" not in str(bad_exc.value)
    assert "eu-north-1" in str(bad_exc.value)
