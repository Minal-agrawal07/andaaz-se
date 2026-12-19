"""Google AI Studio (`gemini-transcribe-1`) adapter using the v1beta Interactions API."""

from __future__ import annotations

import base64
import time
from datetime import datetime, timezone
from typing import Any, Callable

import requests

from src.aws.s3_service import infer_content_type, validate_audio_file
from src.config import AppConfig
from src.logger import get_logger
from src.providers._gemini_http import post_with_retry
from src.services.ai_errors import AIProviderError, MissingAPIKeyError
from src.services.transcription_service import (
    TranscriptionResult,
    detect_transcript_language,
    map_language_code,
)

DEFAULT_GEMINI_TRANSCRIBE_MODEL = "gemini-transcribe-1"
_INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
_FILES_UPLOAD_URL = "https://generativelanguage.googleapis.com/upload/v1beta/files"
# Inline base64 payloads stay safely below Gemini's 20 MB request cap.
DEFAULT_INLINE_MAX_BYTES = 14 * 1024 * 1024


def _extract_interaction_text(payload: Any) -> str:
    """Extract recognized transcript text from a Gemini Interactions API JSON response."""
    if not isinstance(payload, dict):
        raise AIProviderError("Gemini Transcribe API returned a non-object JSON payload.")

    if isinstance(payload.get("output_text"), str) and payload["output_text"].strip():
        return payload["output_text"].strip()

    chunks: list[str] = []

    steps = payload.get("steps")
    if isinstance(steps, list):
        for step in steps:
            if not isinstance(step, dict):
                continue
            content = step.get("content")
            if isinstance(content, list):
                for item in content:
                    if isinstance(item, dict) and isinstance(item.get("text"), str):
                        text = item["text"].strip()
                        if text:
                            chunks.append(text)

    if not chunks:
        outputs = payload.get("outputs")
        if isinstance(outputs, list):
            for out in outputs:
                if isinstance(out, dict) and isinstance(out.get("text"), str):
                    text = out["text"].strip()
                    if text:
                        chunks.append(text)

    combined = " ".join(chunks).strip()
    if not combined:
        raise AIProviderError("Gemini Transcribe API returned no recognized transcript text.")
    return combined


class GeminiTranscribeProvider:
    """Transcribes prerecorded audio via `gemini-transcribe-1` (`v1beta/interactions`)."""

    def __init__(
        self,
        *,
        api_key: str,
        model_name: str = DEFAULT_GEMINI_TRANSCRIBE_MODEL,
        inline_max_bytes: int = DEFAULT_INLINE_MAX_BYTES,
        timeout_seconds: float = 60.0,
        max_retries: int = 2,
        initial_backoff_seconds: float = 1.0,
        http_post: Callable[..., Any] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        clean_key = api_key.strip()
        if not clean_key:
            raise MissingAPIKeyError(
                "GEMINI_API_KEY is missing. Set it in your local .env file or host Secrets manager."
            )
        clean_model = model_name.strip()
        if not clean_model:
            raise ValueError("Gemini transcribe model name cannot be empty.")
        if inline_max_bytes <= 0:
            raise ValueError("inline_max_bytes must be greater than 0.")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be greater than 0.")
        if max_retries < 0:
            raise ValueError("max_retries cannot be negative.")

        self._api_key = clean_key
        self.model_name = clean_model
        self.inline_max_bytes = inline_max_bytes
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.initial_backoff_seconds = initial_backoff_seconds
        self._http_post = http_post or requests.post
        self._sleep = sleep_fn or time.sleep
        self._logger = get_logger(__name__)

    @classmethod
    def from_config(cls, config: AppConfig) -> GeminiTranscribeProvider:
        """Build a GeminiTranscribeProvider using AppConfig (never hardcoding keys)."""
        return cls(
            api_key=config.gemini_api_key,
            model_name=config.gemini_transcribe_model,
        )

    def _upload_via_files_api(
        self,
        *,
        audio_bytes: bytes,
        filename: str,
        mime_type: str,
    ) -> str:
        """Upload large audio via Gemini Files API resumable upload and return `file.uri`."""
        start_resp = post_with_retry(
            http_post=self._http_post,
            url=_FILES_UPLOAD_URL,
            headers={
                "x-goog-api-key": self._api_key,
                "X-Goog-Upload-Protocol": "resumable",
                "X-Goog-Upload-Command": "start",
                "X-Goog-Upload-Header-Content-Length": str(len(audio_bytes)),
                "X-Goog-Upload-Header-Content-Type": mime_type,
                "Content-Type": "application/json",
            },
            json_payload={"file": {"display_name": filename}},
            timeout_seconds=self.timeout_seconds,
            max_retries=self.max_retries,
            initial_backoff_seconds=self.initial_backoff_seconds,
            sleep_fn=self._sleep,
            logger=self._logger,
            model_name=self.model_name,
        )

        resp_headers = getattr(start_resp, "headers", {}) or {}
        upload_url = next(
            (v for k, v in resp_headers.items() if str(k).lower() == "x-goog-upload-url"),
            "",
        )
        if not upload_url:
            raise AIProviderError("Gemini Files API did not return an x-goog-upload-url header.")

        finalize_resp = post_with_retry(
            http_post=self._http_post,
            url=upload_url,
            headers={
                "Content-Length": str(len(audio_bytes)),
                "X-Goog-Upload-Offset": "0",
                "X-Goog-Upload-Command": "upload, finalize",
            },
            data_payload=audio_bytes,
            timeout_seconds=self.timeout_seconds,
            max_retries=self.max_retries,
            initial_backoff_seconds=self.initial_backoff_seconds,
            sleep_fn=self._sleep,
            logger=self._logger,
            model_name=self.model_name,
        )

        try:
            file_info = finalize_resp.json()
        except ValueError as exc:
            raise AIProviderError("Gemini Files API returned invalid JSON after upload.") from exc

        file_uri = ""
        if isinstance(file_info, dict) and isinstance(file_info.get("file"), dict):
            file_uri = str(file_info["file"].get("uri", "") or "").strip()
        if not file_uri:
            raise AIProviderError("Gemini Files API upload response did not include file.uri.")
        return file_uri

    def transcribe_audio_bytes(
        self,
        *,
        audio_bytes: bytes,
        filename: str,
        language_code: str,
        recipe_id: str,
        audio_s3_key: str,
        audio_s3_uri: str,
        max_size_mb: int = 25,
        progress_callback: Callable[[str], None] | None = None,
    ) -> TranscriptionResult:
        """Transcribe prerecorded audio via `gemini-transcribe-1` Interactions API."""
        clean_recipe_id = recipe_id.strip()
        if not clean_recipe_id:
            raise ValueError("recipe_id cannot be empty.")

        ext = validate_audio_file(filename, len(audio_bytes), max_size_mb=max_size_mb)
        short_lang = map_language_code(language_code)
        mime_type = infer_content_type(ext)

        if len(audio_bytes) <= self.inline_max_bytes:
            if progress_callback is not None:
                progress_callback(f"Transcribing audio with {self.model_name} (inline)...")
            encoded_audio = base64.b64encode(audio_bytes).decode("ascii")
            audio_input: dict[str, Any] = {
                "type": "audio",
                "data": encoded_audio,
                "mime_type": mime_type,
            }
        else:
            if progress_callback is not None:
                progress_callback(f"Uploading audio to Gemini Files API for {self.model_name}...")
            file_uri = self._upload_via_files_api(
                audio_bytes=audio_bytes,
                filename=filename,
                mime_type=mime_type,
            )
            if progress_callback is not None:
                progress_callback(f"Transcribing uploaded audio with {self.model_name}...")
            audio_input = {
                "type": "audio",
                "uri": file_uri,
                "mime_type": mime_type,
            }

        self._logger.info(
            "Calling Gemini Transcribe Interactions API model=%s recipe_id=%s bytes=%d lang=%s",
            self.model_name,
            clean_recipe_id,
            len(audio_bytes),
            language_code,
        )

        interaction_resp = post_with_retry(
            http_post=self._http_post,
            url=_INTERACTIONS_URL,
            headers={
                "x-goog-api-key": self._api_key,
                "Content-Type": "application/json",
            },
            json_payload={
                "model": self.model_name,
                "input": [audio_input],
            },
            timeout_seconds=self.timeout_seconds,
            max_retries=self.max_retries,
            initial_backoff_seconds=self.initial_backoff_seconds,
            sleep_fn=self._sleep,
            logger=self._logger,
            model_name=self.model_name,
        )

        try:
            body = interaction_resp.json()
        except ValueError as exc:
            raise AIProviderError("Gemini Transcribe API returned invalid JSON body.") from exc

        transcript_text = _extract_interaction_text(body)
        clean_selected = language_code.strip()
        detected_lang, lang_prob = detect_transcript_language(
            transcript_text,
            hint_language=short_lang,
            selected_code=clean_selected,
            raw_probability=1.0,
        )
        resolved_whisper_lang = short_lang or ("hinglish" if clean_selected == "hinglish" else "auto")

        return TranscriptionResult(
            recipe_id=clean_recipe_id,
            text=transcript_text,
            selected_language_code=clean_selected,
            whisper_language=resolved_whisper_lang,
            detected_language=detected_lang,
            language_probability=lang_prob,
            duration_seconds=0.0,
            model_size=self.model_name,
            device="cloud",
            compute_type="api",
            audio_s3_key=audio_s3_key,
            audio_s3_uri=audio_s3_uri,
            created_at_utc=datetime.now(timezone.utc).isoformat(),
            segments=[],
        )
