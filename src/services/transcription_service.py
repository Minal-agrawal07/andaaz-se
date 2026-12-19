"""Local speech-to-text transcription service powered by Faster-Whisper."""

from __future__ import annotations

import os
import re
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Protocol

from src.aws.s3_service import validate_audio_file
from src.config import AppConfig
from src.logger import get_logger
from src.services.ai_errors import AIProviderError, FallbackExhaustedError

LANGUAGE_CODE_MAP: dict[str, str | None] = {
    "en-IN": "en",
    "hi-IN": "hi",
    "auto": None,
    "hinglish": None,
}

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_LATIN_WORD_RE = re.compile(r"\b[a-zA-Z]{2,}\b")
_HINGLISH_MARKERS = frozenset(
    {
        "thoda",
        "thodi",
        "swaad",
        "anusaar",
        "anusar",
        "andaaz",
        "andaz",
        "zaroorat",
        "hisaab",
        "hisab",
        "mutthi",
        "namak",
        "mirchi",
        "mirch",
        "haldi",
        "jeera",
        "dhaniya",
        "aloo",
        "pyaaz",
        "pyaz",
        "tamatar",
        "adrak",
        "lehsun",
        "kadhai",
        "tawa",
        "chammach",
        "chamach",
        "ghee",
        "paani",
        "pani",
        "pehle",
        "phir",
        "uske",
        "baad",
        "karna",
        "lena",
        "dena",
        "daal",
        "dalo",
        "daalo",
        "daalna",
        "bhuno",
        "bhun",
        "pakao",
        "pakaao",
        "aur",
        "mein",
        "se",
        "ko",
        "ke",
        "ek",
        "aadha",
        "adha",
    }
)
_ENGLISH_COOKING_WORDS = frozenset(
    {
        "boil",
        "boiled",
        "mash",
        "mashed",
        "potato",
        "potatoes",
        "onion",
        "onions",
        "tomato",
        "tomatoes",
        "salt",
        "chilli",
        "chili",
        "pepper",
        "oil",
        "water",
        "pan",
        "heat",
        "fry",
        "stir",
        "mix",
        "add",
        "cook",
        "simmer",
        "bake",
        "chop",
        "chopped",
        "cup",
        "spoon",
        "teaspoon",
        "tablespoon",
        "minutes",
        "serve",
    }
)


@dataclass(frozen=True)
class TranscriptionResult:
    """Structured speech-to-text output and metadata for a family recipe recording."""

    recipe_id: str
    text: str
    selected_language_code: str
    whisper_language: str
    detected_language: str
    language_probability: float
    duration_seconds: float
    model_size: str
    device: str
    compute_type: str
    audio_s3_key: str
    audio_s3_uri: str
    created_at_utc: str
    segments: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        """Serialize transcription result and metadata into a JSON-friendly dictionary."""
        return asdict(self)


@dataclass(frozen=True)
class CorrectedTranscript:
    """User-corrected transcript text linked back to the original raw S3 transcript."""

    recipe_id: str
    corrected_text: str
    original_transcript_s3_key: str
    language: str
    updated_at_utc: str

    def to_dict(self) -> dict[str, Any]:
        """Serialize corrected transcript payload into a JSON-friendly dictionary."""
        return asdict(self)


def build_corrected_transcript(
    *,
    recipe_id: str,
    corrected_text: str,
    original_transcript_s3_key: str,
    language: str,
) -> CorrectedTranscript:
    """Validate and construct a CorrectedTranscript payload ready for S3 JSON storage."""
    clean_id = recipe_id.strip()
    if not clean_id:
        raise ValueError("recipe_id cannot be empty.")

    clean_text = corrected_text.strip()
    if not clean_text:
        raise ValueError("Corrected transcript text cannot be empty.")

    clean_original_key = original_transcript_s3_key.strip()
    if not clean_original_key:
        raise ValueError("original_transcript_s3_key cannot be empty.")

    clean_language = language.strip()
    if not clean_language:
        raise ValueError("language cannot be empty.")

    return CorrectedTranscript(
        recipe_id=clean_id,
        corrected_text=clean_text,
        original_transcript_s3_key=clean_original_key,
        language=clean_language,
        updated_at_utc=datetime.now(timezone.utc).isoformat(),
    )


def build_recording_filename(raw_name: str | None = None) -> str:
    """Build a unique, safe WAV filename for direct microphone recordings."""
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    if raw_name and raw_name.strip():
        stem = Path(raw_name.strip()).stem or "mic_recording"
        ext = Path(raw_name.strip()).suffix.lower() or ".wav"
        if ext not in (".wav", ".mp3", ".m4a", ".flac", ".ogg", ".webm"):
            ext = ".wav"
        return f"{stem}_{timestamp}{ext}"
    return f"mic_recording_{timestamp}.wav"


def map_language_code(language_code: str) -> str | None:
    """Map UI language code (`auto`, `hinglish`, `en-IN`, `hi-IN`) to Faster-Whisper code."""
    clean_code = language_code.strip()
    if clean_code not in LANGUAGE_CODE_MAP:
        supported = ", ".join(sorted(LANGUAGE_CODE_MAP))
        raise ValueError(
            f"Unsupported transcription language '{language_code}'. Supported options: {supported}."
        )
    return LANGUAGE_CODE_MAP[clean_code]


def detect_transcript_language(
    text: str,
    *,
    hint_language: str | None = None,
    selected_code: str | None = None,
    raw_probability: float | None = None,
) -> tuple[str, float]:
    """Identify Hindi ('hi'), English ('en'), or code-switched Hinglish ('hinglish')."""
    clean_text = (text or "").strip()
    if not clean_text:
        fallback_lang = (hint_language or "auto").strip() or "auto"
        return fallback_lang, float(raw_probability or 0.0)

    has_devanagari = bool(_DEVANAGARI_RE.search(clean_text))
    latin_words = [word.lower() for word in _LATIN_WORD_RE.findall(clean_text)]
    latin_set = set(latin_words)

    hinglish_hits = len(latin_set & _HINGLISH_MARKERS)
    english_hits = len(latin_set & _ENGLISH_COOKING_WORDS)

    if has_devanagari and latin_words:
        return "hinglish", round(max(float(raw_probability or 0.0), 0.9), 4)
    if hinglish_hits >= 1 and (english_hits >= 1 or len(latin_set - _HINGLISH_MARKERS) >= 2):
        return "hinglish", round(max(float(raw_probability or 0.0), 0.9), 4)
    if has_devanagari:
        return "hi", round(max(float(raw_probability or 0.0), 0.95), 4)
    if hinglish_hits >= 2:
        return "hinglish", round(max(float(raw_probability or 0.0), 0.85), 4)

    if selected_code == "hinglish":
        return "hinglish", round(max(float(raw_probability or 0.0), 0.85), 4)

    if hint_language and hint_language in {"hi", "en", "hinglish"}:
        return hint_language, round(float(raw_probability or 0.9), 4)

    if latin_words:
        return "en", round(max(float(raw_probability or 0.0), 0.9), 4)

    return "auto", round(float(raw_probability or 0.0), 4)


def resolve_recipe_language(selected_language_code: str, detected_language: str | None = None) -> str:
    """Resolve the clearest recipe language tag from user selection and detected language."""
    clean_selected = (selected_language_code or "").strip()
    clean_detected = (detected_language or "").strip().lower()
    if clean_detected == "hinglish" or clean_selected == "hinglish":
        return "hinglish"
    if clean_selected in {"en-IN", "hi-IN"}:
        return clean_selected
    if clean_detected == "hi":
        return "hi-IN"
    if clean_detected == "en":
        return "en-IN"
    return clean_selected or "auto"


def _default_model_loader(model_size: str, device: str, compute_type: str) -> Any:
    """Import and instantiate Faster-Whisper's WhisperModel."""
    # Disable hf_xet by default on Windows because large Xet downloads can stall at 0 bytes,
    # and silence non-admin symlink warnings in huggingface_hub.
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise RuntimeError(
            "faster-whisper is not installed in this Python environment. "
            "Install it with `pip install faster-whisper`."
        ) from exc

    try:
        return WhisperModel(
            model_size,
            device=device,
            compute_type=compute_type,
            local_files_only=True,
        )
    except Exception:  # noqa: BLE001
        return WhisperModel(model_size, device=device, compute_type=compute_type)


class FasterWhisperTranscriptionService:
    """Runs local CPU speech-to-text using Faster-Whisper without cloud transcription APIs."""

    def __init__(
        self,
        *,
        model_size: str = "base",
        device: str = "cpu",
        compute_type: str = "int8",
        model_loader: Callable[[str, str, str], Any] | None = None,
    ) -> None:
        if not model_size.strip():
            raise ValueError("Whisper model size cannot be empty.")
        if not device.strip():
            raise ValueError("Whisper device cannot be empty.")
        if not compute_type.strip():
            raise ValueError("Whisper compute type cannot be empty.")

        self.model_size = model_size.strip()
        self.device = device.strip()
        self.compute_type = compute_type.strip()
        self._model_loader = model_loader or _default_model_loader
        self._model: Any = None
        self._logger = get_logger(__name__)

    @classmethod
    def from_config(cls, config: AppConfig) -> FasterWhisperTranscriptionService:
        """Build a transcription service configured from AppConfig."""
        return cls(
            model_size=config.whisper_model_size,
            device=config.whisper_device,
            compute_type=config.whisper_compute_type,
        )

    def _get_or_load_model(self) -> Any:
        """Load the configured Whisper model once and cache it on this service instance."""
        if self._model is not None:
            return self._model

        self._logger.info(
            "Loading Faster-Whisper model '%s' (device=%s, compute_type=%s)...",
            self.model_size,
            self.device,
            self.compute_type,
        )
        try:
            self._model = self._model_loader(self.model_size, self.device, self.compute_type)
        except RuntimeError:
            raise
        except Exception as exc:  # noqa: BLE001
            self._logger.exception("Failed to load Faster-Whisper model '%s'", self.model_size)
            raise RuntimeError(
                f"Could not load local Faster-Whisper model '{self.model_size}'. "
                "If this is the first run, check your internet connection so the model can download, "
                "or verify WHISPER_MODEL_SIZE in your .env file."
            ) from exc

        return self._model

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
        """Transcribe uploaded audio bytes locally and return structured text + metadata."""
        clean_recipe_id = recipe_id.strip()
        if not clean_recipe_id:
            raise ValueError("recipe_id cannot be empty.")

        ext = validate_audio_file(filename, len(audio_bytes), max_size_mb=max_size_mb)
        whisper_lang = map_language_code(language_code)

        if progress_callback is not None:
            progress_callback(
                f"Loading local Faster-Whisper '{self.model_size}' model ({self.device}, {self.compute_type})..."
            )
        model = self._get_or_load_model()

        temp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp_file:
                tmp_file.write(audio_bytes)
                temp_path = tmp_file.name

            if progress_callback is not None:
                lang_label = whisper_lang or "auto-detect"
                progress_callback(f"Transcribing audio in {language_code} ({lang_label})...")

            self._logger.info(
                "Starting local transcription for recipe_id=%s file=%s lang=%s",
                clean_recipe_id,
                Path(filename).name,
                whisper_lang or "auto",
            )

            segments_iter, info = model.transcribe(
                temp_path,
                language=whisper_lang,
                beam_size=5,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 500},
            )

            total_duration = float(getattr(info, "duration", 0.0) or 0.0)
            collected_segments: list[dict[str, Any]] = []
            text_parts: list[str] = []
            for seg in segments_iter:
                seg_text = (getattr(seg, "text", "") or "").strip()
                seg_end = round(float(getattr(seg, "end", 0.0)), 2)
                if seg_text:
                    text_parts.append(seg_text)
                    collected_segments.append(
                        {
                            "start": round(float(getattr(seg, "start", 0.0)), 2),
                            "end": seg_end,
                            "text": seg_text,
                        }
                    )
                if progress_callback is not None and total_duration > 0:
                    progress_callback(
                        f"Transcribing audio ({min(seg_end, total_duration):.1f}s / {total_duration:.1f}s)..."
                    )
        except (ValueError, RuntimeError):
            raise
        except Exception as exc:  # noqa: BLE001
            self._logger.exception("Faster-Whisper transcription failed for recipe_id=%s", clean_recipe_id)
            raise RuntimeError(
                f"Audio transcription failed ({type(exc).__name__}): {exc}"
            ) from exc
        finally:
            if temp_path and os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except OSError as cleanup_exc:
                    self._logger.warning("Could not remove temp audio file '%s': %s", temp_path, cleanup_exc)

        full_text = " ".join(text_parts).strip()
        if not full_text:
            raise RuntimeError(
                "No speech could be recognized in the audio recording. "
                "Try a clearer recording or confirm the selected language matches the speaker."
            )

        raw_detected = str(getattr(info, "language", whisper_lang or "auto") or whisper_lang or "auto")
        raw_prob = float(getattr(info, "language_probability", 0.0) or 0.0)
        detected_lang, lang_prob = detect_transcript_language(
            full_text,
            hint_language=raw_detected,
            selected_code=language_code.strip(),
            raw_probability=raw_prob,
        )
        duration = round(float(getattr(info, "duration", 0.0) or 0.0), 2)
        resolved_whisper_lang = whisper_lang or ("hinglish" if language_code.strip() == "hinglish" else "auto")

        self._logger.info(
            "Transcription complete for recipe_id=%s (chars=%d, detected=%s, prob=%.2f, duration=%.2fs)",
            clean_recipe_id,
            len(full_text),
            detected_lang,
            lang_prob,
            duration,
        )

        return TranscriptionResult(
            recipe_id=clean_recipe_id,
            text=full_text,
            selected_language_code=language_code.strip(),
            whisper_language=resolved_whisper_lang,
            detected_language=detected_lang,
            language_probability=lang_prob,
            duration_seconds=duration,
            model_size=self.model_size,
            device=self.device,
            compute_type=self.compute_type,
            audio_s3_key=audio_s3_key,
            audio_s3_uri=audio_s3_uri,
            created_at_utc=datetime.now(timezone.utc).isoformat(),
            segments=collected_segments,
        )


class TranscriptionProvider(Protocol):
    """Protocol for speech-to-text providers (e.g., Gemini Transcribe 1 or Faster-Whisper)."""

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
        """Transcribe uploaded or recorded audio bytes into a TranscriptionResult."""


class FallbackTranscriptionService:
    """Runs a primary transcription provider and falls back to local Faster-Whisper on failure."""

    def __init__(
        self,
        *,
        primary: TranscriptionProvider | None = None,
        fallback: TranscriptionProvider | None = None,
    ) -> None:
        if primary is None and fallback is None:
            raise ValueError("At least one transcription provider (primary or fallback) is required.")
        self._primary = primary
        self._fallback = fallback
        self._logger = get_logger(__name__)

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
        """Transcribe audio with primary provider and automatically fall back if quota/errors hit."""
        kwargs: dict[str, Any] = {
            "audio_bytes": audio_bytes,
            "filename": filename,
            "language_code": language_code,
            "recipe_id": recipe_id,
            "audio_s3_key": audio_s3_key,
            "audio_s3_uri": audio_s3_uri,
            "max_size_mb": max_size_mb,
            "progress_callback": progress_callback,
        }

        if self._primary is None:
            assert self._fallback is not None
            return self._fallback.transcribe_audio_bytes(**kwargs)

        try:
            return self._primary.transcribe_audio_bytes(**kwargs)
        except ValueError:
            raise
        except (AIProviderError, RuntimeError) as primary_exc:
            if self._fallback is None:
                raise FallbackExhaustedError(
                    f"Transcription failed ({primary_exc}) and no fallback is configured. "
                    f"Your original audio remains safely stored at '{audio_s3_key}'."
                ) from primary_exc

            self._logger.warning(
                "Primary transcription failed for recipe_id=%s (%s); switching to fallback.",
                recipe_id,
                type(primary_exc).__name__,
            )
            if progress_callback is not None:
                progress_callback("Primary transcription unavailable; falling back to local Faster-Whisper...")

            try:
                return self._fallback.transcribe_audio_bytes(**kwargs)
            except Exception as fallback_exc:  # noqa: BLE001
                self._logger.error(
                    "Both primary and fallback transcription failed for recipe_id=%s: %s",
                    recipe_id,
                    fallback_exc,
                )
                raise FallbackExhaustedError(
                    f"Primary transcription failed ({primary_exc}) and fallback Faster-Whisper also failed "
                    f"({fallback_exc}). Your original audio remains safely stored at '{audio_s3_key}'."
                ) from fallback_exc
