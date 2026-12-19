"""Streamlit audio upload, microphone recording, transcription, and recipe editor UI."""

from __future__ import annotations

import threading

import streamlit as st

from src.aws.s3_service import (
    AudioUploadResult,
    JsonUploadResult,
    S3StorageError,
    S3StorageService,
    build_corrected_transcript_s3_key,
    build_transcript_s3_key,
    format_user_friendly_s3_error,
    infer_content_type,
    validate_audio_file,
)
from src.config import (
    SUPPORTED_AUDIO_EXTENSIONS,
    SUPPORTED_INPUT_LANGUAGES,
    AppConfig,
)
from src.logger import get_logger
from src.providers.gemini_transcribe_provider import GeminiTranscribeProvider
from src.services.transcription_service import (
    CorrectedTranscript,
    FallbackTranscriptionService,
    FasterWhisperTranscriptionService,
    TranscriptionResult,
    build_corrected_transcript,
    build_recording_filename,
)
from src.ui.editor_view import clear_recipe_editor_state, render_recipe_editor_view

_LANGUAGE_LABELS: dict[str, str] = {
    "auto": "Auto-Detect (Hindi / English / Hinglish)",
    "hinglish": "Hinglish (Mixed Hindi + English)",
    "en-IN": "English (India) — en-IN",
    "hi-IN": "Hindi (India) — hi-IN",
}
_PRESIGNED_TTL_SECONDS = 900
_CORRECTED_EDITOR_PREFIX = "corrected_text_"
_SESSION_KEYS = (
    "m1_upload_result",
    "m1_presigned_url",
    "m1_selected_language",
    "m1_audio_bytes",
    "m2_transcript_result",
    "m2_transcript_s3_result",
    "m2_corrected_result",
    "m2_corrected_s3_result",
)


@st.cache_resource(show_spinner=False)
def _get_cached_transcription_service(
    model_size: str,
    device: str,
    compute_type: str,
) -> FasterWhisperTranscriptionService:
    """Keep the loaded Faster-Whisper model warm across Streamlit reruns."""
    return FasterWhisperTranscriptionService(
        model_size=model_size,
        device=device,
        compute_type=compute_type,
    )


def _build_transcription_service(config: AppConfig) -> FallbackTranscriptionService:
    """Create primary Gemini Transcribe 1 (when configured) with local Faster-Whisper fallback."""
    fallback = _get_cached_transcription_service(
        config.whisper_model_size,
        config.whisper_device,
        config.whisper_compute_type,
    )
    primary = GeminiTranscribeProvider.from_config(config) if config.gemini_api_key else None
    return FallbackTranscriptionService(primary=primary, fallback=fallback)


def _clear_corrected_editor_keys() -> None:
    """Remove dynamic per-recipe edited text keys from session state."""
    for key in list(st.session_state.keys()):
        if isinstance(key, str) and key.startswith(_CORRECTED_EDITOR_PREFIX):
            st.session_state.pop(key, None)


def _clear_transcription_state() -> None:
    """Reset Milestone 2 transcription/correction keys and downstream Milestone 3 editor state."""
    for key in (
        "m2_transcript_result",
        "m2_transcript_s3_result",
        "m2_corrected_result",
        "m2_corrected_s3_result",
    ):
        st.session_state.pop(key, None)
    _clear_corrected_editor_keys()
    clear_recipe_editor_state()


def _clear_upload_state() -> None:
    """Reset Milestone 1, Milestone 2, and Milestone 3 session state keys."""
    for key in _SESSION_KEYS:
        st.session_state.pop(key, None)
    _clear_corrected_editor_keys()
    clear_recipe_editor_state()


def _submit_audio_to_s3(
    *,
    config: AppConfig,
    audio_bytes: bytes,
    filename: str,
    selected_language: str,
) -> None:
    """Validate and upload audio bytes privately to S3 and store playback state."""
    logger = get_logger(__name__)
    progress_bar = st.progress(0, text="Preparing your recording...")
    caller_thread = threading.current_thread()

    try:
        with st.status("Saving your recording...", expanded=False) as status:
            service = S3StorageService.from_config(config)
            progress_bar.progress(20, text="Checking storage...")
            service.ensure_bucket_region_verified()

            progress_bar.progress(40, text="Saving your audio recording...")

            def _update_progress(uploaded: int, total: int) -> None:
                # Boto3 s3transfer invokes callbacks on worker threads that lack Streamlit's ScriptRunContext.
                if threading.current_thread() is not caller_thread:
                    return
                pct = 35 + int((uploaded / total) * 50) if total else 85
                progress_bar.progress(
                    min(85, pct),
                    text=f"Uploaded {uploaded / 1024:.1f} KB of {total / 1024:.1f} KB",
                )

            result = service.upload_audio_bytes(
                data=audio_bytes,
                filename=filename,
                max_size_mb=config.max_audio_size_mb,
                progress_callback=_update_progress,
            )

            progress_bar.progress(85, text="Preparing playback...")
            presigned_url = service.generate_presigned_audio_url(
                result.s3_key,
                expires_in_seconds=_PRESIGNED_TTL_SECONDS,
            )

            progress_bar.progress(100, text="Your recording is saved!")
            _clear_transcription_state()
            st.session_state["m1_upload_result"] = result
            st.session_state["m1_presigned_url"] = presigned_url
            st.session_state["m1_selected_language"] = selected_language
            st.session_state["m1_audio_bytes"] = audio_bytes
            status.update(label="Your recording is saved!", state="complete", expanded=False)
    except S3StorageError as exc:
        progress_bar.empty()
        logger.warning("S3 upload error (%s, code=%s): %s", type(exc).__name__, exc.code, exc)
        st.error(format_user_friendly_s3_error(exc, "We couldn't save this recording right now. Please try again."))
    except (ValueError, RuntimeError) as exc:
        progress_bar.empty()
        logger.warning("Upload validation/runtime error: %s", exc)
        st.error(str(exc) if isinstance(exc, ValueError) else "We couldn't save this recording right now. Please try again.")
    except Exception as exc:  # noqa: BLE001
        progress_bar.empty()
        logger.exception("Unexpected error during S3 upload")
        st.error("We couldn't save this recording right now. Please try again.")


def _save_corrected_transcript(
    *,
    config: AppConfig,
    transcript: TranscriptionResult,
    raw_json_result: JsonUploadResult | None,
    edited_text: str,
) -> None:
    """Validate and save the user-corrected transcript JSON alongside the raw transcript."""
    logger = get_logger(__name__)
    original_key = (
        raw_json_result.s3_key
        if raw_json_result is not None
        else build_transcript_s3_key(transcript.recipe_id)
    )
    corrected_key = build_corrected_transcript_s3_key(transcript.recipe_id)

    try:
        corrected = build_corrected_transcript(
            recipe_id=transcript.recipe_id,
            corrected_text=edited_text,
            original_transcript_s3_key=original_key,
            language=transcript.selected_language_code,
        )
        s3_service = S3StorageService.from_config(config)
        saved_json = s3_service.upload_json_object(
            recipe_id=transcript.recipe_id,
            s3_key=corrected_key,
            payload=corrected.to_dict(),
        )
        st.session_state["m2_corrected_result"] = corrected
        st.session_state["m2_corrected_s3_result"] = saved_json
    except S3StorageError as exc:
        logger.warning("S3 error saving corrected transcript (%s, code=%s): %s", type(exc).__name__, exc.code, exc)
        st.error(format_user_friendly_s3_error(exc, "We couldn't save your corrected notes right now. Please try again."))
    except (ValueError, RuntimeError) as exc:
        logger.warning("Could not save corrected transcript: %s", exc)
        st.error(str(exc) if isinstance(exc, ValueError) else "We couldn't save your corrected notes right now. Please try again.")
    except Exception as exc:  # noqa: BLE001
        logger.exception("Unexpected error saving corrected transcript")
        st.error("We couldn't save your corrected notes right now. Please try again.")


def _render_transcript_result(config: AppConfig) -> None:
    """Display raw transcript, editable correction box, Save button, and S3 JSON metadata."""
    transcript: TranscriptionResult | None = st.session_state.get("m2_transcript_result")
    json_upload: JsonUploadResult | None = st.session_state.get("m2_transcript_s3_result")
    if transcript is None:
        return

    st.divider()
    st.subheader("Transcript Ready")
    if json_upload is not None:
        st.success("Your original transcript is saved.")

    col1, col2, col3 = st.columns(3)
    col1.metric("Language Option", _LANGUAGE_LABELS.get(transcript.selected_language_code, transcript.selected_language_code))
    col2.metric("Detected Speech", transcript.detected_language)
    col3.metric("Recording Length", f"{transcript.duration_seconds:.1f}s")

    st.text_area(
        "Original Transcript (Read-Only)",
        value=transcript.text,
        height=160,
        disabled=True,
        help="This keeps the exact words captured from the family recording.",
    )

    editor_key = f"{_CORRECTED_EDITOR_PREFIX}{transcript.recipe_id}"
    if editor_key not in st.session_state:
        st.session_state[editor_key] = transcript.text

    st.subheader("3. Review & Edit Notes")
    st.caption(
        "Fix any spelling, ingredients, quantities, or steps below. "
        "Your original transcript is always kept separately as a backup."
    )
    edited_text = st.text_area(
        "Editable Transcript",
        key=editor_key,
        height=190,
        help="Your edits stay right here while you review the recipe.",
    )

    if st.button("Save Corrected Transcript", type="primary", use_container_width=True):
        _save_corrected_transcript(
            config=config,
            transcript=transcript,
            raw_json_result=json_upload,
            edited_text=edited_text,
        )

    corrected: CorrectedTranscript | None = st.session_state.get("m2_corrected_result")
    corrected_upload: JsonUploadResult | None = st.session_state.get("m2_corrected_s3_result")
    if corrected is not None and corrected_upload is not None:
        st.success("Your corrected transcript is saved! The original recording and notes remain unchanged.")


def _run_transcription_flow(
    *,
    config: AppConfig,
    upload_result: AudioUploadResult,
    language_code: str,
) -> None:
    """Run Gemini Transcribe 1 (or local Faster-Whisper fallback) and save raw JSON to private S3."""
    logger = get_logger(__name__)
    progress_bar = st.progress(0, text="Preparing to listen to your recording...")
    caller_thread = threading.current_thread()

    try:
        with st.status("Writing out the spoken recipe...", expanded=False) as status:
            progress_bar.progress(15, text="Loading your recording...")
            audio_bytes: bytes | None = st.session_state.get("m1_audio_bytes")
            s3_service = S3StorageService.from_config(config)

            if not audio_bytes:
                audio_bytes = s3_service.download_audio_bytes(upload_result.s3_key)
                st.session_state["m1_audio_bytes"] = audio_bytes

            progress_bar.progress(35, text="Listening to the audio...")
            transcription_service = _build_transcription_service(config)

            last_stage_written = ""

            def _on_stage(message: str) -> None:
                nonlocal last_stage_written
                if threading.current_thread() is not caller_thread:
                    return
                if message.startswith("Transcribing audio ("):
                    progress_bar.progress(65, text=message)
                elif message != last_stage_written:
                    status.write(message)
                    last_stage_written = message
                    if "Transcribing audio" in message:
                        progress_bar.progress(50, text=message)

            transcript = transcription_service.transcribe_audio_bytes(
                audio_bytes=audio_bytes,
                filename=upload_result.original_filename,
                language_code=language_code,
                recipe_id=upload_result.recipe_id,
                audio_s3_key=upload_result.s3_key,
                audio_s3_uri=upload_result.s3_uri,
                max_size_mb=config.max_audio_size_mb,
                progress_callback=_on_stage,
            )

            progress_bar.progress(85, text="Saving your transcript...")
            transcript_key = build_transcript_s3_key(upload_result.recipe_id)
            json_result = s3_service.upload_json_object(
                recipe_id=upload_result.recipe_id,
                s3_key=transcript_key,
                payload=transcript.to_dict(),
            )

            progress_bar.progress(100, text="Your transcript is ready!")
            _clear_transcription_state()
            st.session_state["m1_selected_language"] = language_code
            st.session_state["m2_transcript_result"] = transcript
            st.session_state["m2_transcript_s3_result"] = json_result
            st.session_state[f"{_CORRECTED_EDITOR_PREFIX}{transcript.recipe_id}"] = transcript.text
            status.update(label="Your transcript is ready!", state="complete", expanded=False)
    except S3StorageError as exc:
        progress_bar.empty()
        logger.warning("Storage error during transcription (%s, code=%s): %s", type(exc).__name__, exc.code, exc)
        st.error(format_user_friendly_s3_error(exc, "We couldn't transcribe this recording right now. Please try again."))
    except (ValueError, RuntimeError) as exc:
        progress_bar.empty()
        logger.warning("Transcription failed: %s", exc)
        st.error("We couldn't transcribe this recording right now. Please try again.")
    except Exception as exc:  # noqa: BLE001
        progress_bar.empty()
        logger.exception("Unexpected error during transcription")
        st.error("We couldn't process this recording. Please try again.")


def _render_uploaded_result(config: AppConfig) -> None:
    """Render saved upload metadata, presigned playback, and Milestone 2 Transcribe action."""
    result: AudioUploadResult | None = st.session_state.get("m1_upload_result")
    presigned_url: str | None = st.session_state.get("m1_presigned_url")
    selected_lang: str = st.session_state.get("m1_selected_language", config.default_language_code)

    if result is None or not presigned_url:
        return

    st.divider()
    st.subheader("Your Saved Recording")
    st.success(f"Saved **{result.original_filename}** cleanly.")

    col1, col2, col3 = st.columns(3)
    col1.metric("Recording", result.original_filename)
    col2.metric("Size", f"{result.size_bytes / 1024:.1f} KB")
    col3.metric("Language", _LANGUAGE_LABELS.get(selected_lang, selected_lang))

    st.caption("Listen back to your family recording below.")
    st.audio(presigned_url, format=result.content_type)

    action_col1, action_col2 = st.columns(2)
    with action_col1:
        if st.button("Reload Audio Player", use_container_width=True):
            try:
                service = S3StorageService.from_config(config)
                st.session_state["m1_presigned_url"] = service.generate_presigned_audio_url(
                    result.s3_key,
                    expires_in_seconds=_PRESIGNED_TTL_SECONDS,
                )
                st.rerun()
            except S3StorageError as exc:
                get_logger(__name__).warning("Error refreshing presigned URL (%s, code=%s)", type(exc).__name__, exc.code)
                st.error(format_user_friendly_s3_error(exc, "We couldn't refresh the audio player right now. Please try again."))
            except Exception as exc:  # noqa: BLE001
                get_logger(__name__).exception("Error refreshing presigned URL")
                st.error("We couldn't refresh the audio player right now. Please try again.")

    with action_col2:
        if st.button("Upload Another Recording", use_container_width=True):
            _clear_upload_state()
            st.rerun()

    st.divider()
    st.subheader("2. Transcribe Audio")
    st.caption("Turn this spoken recording into editable text so you can review ingredients and steps.")

    if st.button("Transcribe Audio", type="primary", use_container_width=True):
        _run_transcription_flow(
            config=config,
            upload_result=result,
            language_code=selected_lang,
        )

    _render_transcript_result(config)
    render_recipe_editor_view(config)


def _render_file_upload_tab(config: AppConfig, selected_language: str) -> None:
    """Render the existing file upload option and trigger private S3 upload."""
    accepted_types = [ext.lstrip(".") for ext in SUPPORTED_AUDIO_EXTENSIONS]
    uploaded_file = st.file_uploader(
        f"Choose an audio file (up to {config.max_audio_size_mb} MB)",
        type=accepted_types,
        help="Common voice note and audio formats are supported.",
    )

    if uploaded_file is None:
        return

    audio_bytes = uploaded_file.getvalue()
    try:
        validate_audio_file(
            uploaded_file.name,
            len(audio_bytes),
            max_size_mb=config.max_audio_size_mb,
        )
    except ValueError as exc:
        st.error(str(exc))
        return

    st.caption(f"Ready to save: **{uploaded_file.name}** ({len(audio_bytes) / 1024:.1f} KB)")

    if st.button("Save Recording", type="primary", use_container_width=True):
        _submit_audio_to_s3(
            config=config,
            audio_bytes=audio_bytes,
            filename=uploaded_file.name,
            selected_language=selected_language,
        )


def _render_microphone_tab(config: AppConfig, selected_language: str) -> None:
    """Render direct microphone recording with preview playback and recording upload."""
    logger = get_logger(__name__)

    if not hasattr(st, "audio_input"):
        st.warning(
            "Direct microphone recording is not available in this browser view. "
            "Please use the **Upload Audio File** tab instead."
        )
        return

    st.info(
        "Tap the microphone button below to record directly. "
        "If microphone access is blocked in your browser, allow permission or switch to **Upload Audio File**."
    )

    try:
        recorded_audio = st.audio_input(
            "Record family recipe audio",
            sample_rate=16000,
            key="mic_audio_input",
            help="Allow microphone access when your browser asks.",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Microphone widget error: %s", exc)
        st.error(
            "Microphone recording could not start in this browser. "
            "Check microphone permissions or use the **Upload Audio File** tab."
        )
        return

    if recorded_audio is None:
        return

    recorded_bytes = recorded_audio.getvalue()
    raw_name = getattr(recorded_audio, "name", None)
    recording_filename = build_recording_filename(raw_name)

    try:
        ext = validate_audio_file(
            recording_filename,
            len(recorded_bytes),
            max_size_mb=config.max_audio_size_mb,
        )
    except ValueError as exc:
        st.error(
            f"Recorded audio could not be used: {exc} "
            "Please try recording again or use **Upload Audio File**."
        )
        return

    st.caption(f"Preview your recording ({len(recorded_bytes) / 1024:.1f} KB):")
    st.audio(recorded_bytes, format=infer_content_type(ext))

    if st.button("Save Mic Recording", type="primary", use_container_width=True):
        _submit_audio_to_s3(
            config=config,
            audio_bytes=recorded_bytes,
            filename=recording_filename,
            selected_language=selected_language,
        )


def render_upload_view(config: AppConfig) -> None:
    """Render audio upload, direct mic recording, and editable transcription."""
    logger = get_logger(__name__)
    logger.debug("Rendering upload and transcription view")

    st.subheader("1. Add Family Recipe Recording")
    st.write("Record your family member sharing a recipe, or upload an existing recording.")

    if not config.s3_bucket_name:
        st.warning(
            "Recipe storage is not set up yet. Please finish configuring your storage settings before saving recordings."
        )
        return

    st.caption(
        "Speak naturally in Hindi, English, or mixed Hinglish (switching languages mid-sentence is fine). "
        "Leave on Auto-Detect unless you want to force a specific language."
    )
    default_lang = config.default_language_code if config.default_language_code in ("auto", "hinglish") else "auto"
    default_index = SUPPORTED_INPUT_LANGUAGES.index(default_lang) if default_lang in SUPPORTED_INPUT_LANGUAGES else 0
    selected_language = st.selectbox(
        "Spoken audio language",
        options=list(SUPPORTED_INPUT_LANGUAGES),
        index=default_index,
        format_func=lambda code: _LANGUAGE_LABELS.get(code, code),
        help="Auto-Detect handles Hindi, English, and Hinglish without forcing a manual choice.",
    )

    # Keep stored language aligned with selector before transcription runs.
    if st.session_state.get("m1_upload_result") is not None:
        st.session_state["m1_selected_language"] = selected_language

    upload_tab, record_tab = st.tabs(["Upload Audio File", "Record Microphone Audio"])
    with upload_tab:
        _render_file_upload_tab(config, selected_language)
    with record_tab:
        _render_microphone_tab(config, selected_language)

    _render_uploaded_result(config)
