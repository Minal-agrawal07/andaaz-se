# Andaaz Se — Engineering Handoff & Status Log

**Last Updated:** 2026-12-18  
**Project Name:** Andaaz Se (`andaaz-se`)  
**Target Region:** `ap-south-1` (Mumbai)  
**Auth Profile:** Named AWS CLI v2 profile `andaaz-se` (`arn:aws:iam::<ACCOUNT_ID>:user/andaaz-se-dev`, using `botocore[crt]` — no permanent IAM keys or `.env` secrets)

---

## Completed Checks & Decisions

1. **Local Environment (`Python 3.10.11`):**
   - Virtual environment created outside OneDrive at `<VENV_PATH>`.
   - Installed packages verified compatible with Python 3.10.11: `streamlit 1.65.0`, `boto3 1.45.2`, `botocore[crt]` (`awscrt 0.38.0`), `python-dotenv 1.2.4`, `pytest 8.4.2`.
   - Verified `st.audio_input` exists in `streamlit 1.65.0` (`sample_rate=16000` default, returns `UploadedFile | None`).
2. **AWS Connectivity & Permissions:**
   - AWS CLI v2 (`2.44.2`) installed on Windows.
   - `andaaz-se` profile switched from Root to IAM user `andaaz-se-dev`.
   - AWS CLI authentication, IAM user authentication, S3 access, and Bedrock model listing in `ap-south-1` passed.
   - **Temporary Block / Caveat:** Actual Bedrock model invocation is temporarily blocked pending AWS account verification (do **not** run repeated Bedrock invoke calls until verification clears). Also note earlier check flagged `SubscriptionRequiredException` on Amazon Transcribe on the Free plan — re-verify Transcribe eligibility once AWS account verification completes or before Milestone 2.
3. **Architecture Locked Decisions:**
   - Primary storage: **Amazon S3 JSON** (`recipes/<recipe_id>.json`); DynamoDB deferred as optional in Milestone 4.
   - Audio languages: Manual selector for **`en-IN`** and **`hi-IN`** first; auto-detect deferred.
   - Input priority: **File upload first**, followed by browser microphone recording (`st.audio_input`).

---

## Milestone 0 Deliverables & Verification

- Initialized Git repository on `main` with `.gitignore`, `.env.example`, `requirements.txt`, `README.md`, `HANDOFF.md`, and `implementation_plan.md`.
- Created modular package layout (`src/`, `src/aws/`, `src/core/`, `src/ui/`, `tests/`).
- Implemented `src/logger.py` (rerun-safe handler initialization) and `src/config.py` (`load_config` + `create_boto3_session` using named profile `andaaz-se`).
- Added unit tests in `tests/test_config.py` and `tests/test_logger.py`.
- **Verified:**
  - `<VENV_PATH>\Scripts\python.exe -m pytest -v` -> **14 passed in 0.86s**.
  - Live read-only smoke check using `src.config` + `src.logger` -> authenticated as `arn:aws:iam::<ACCOUNT_ID>:user/andaaz-se-dev` in `ap-south-1`, `s3.list_buckets()` succeeded (`buckets=0`). No Bedrock invoke calls were made, and no AWS resources were created.

---

## Milestone 1 Deliverables & Verification

- Implemented [src/aws/s3_service.py](src/aws/s3_service.py):
  - `validate_audio_file`, `sanitize_filename`, `infer_content_type`, `build_audio_s3_key`
  - `S3StorageService` with `verify_bucket_region`, `upload_audio_bytes` (private upload with progress callback), `generate_presigned_audio_url` (SigV4 + regional S3 endpoint `https://s3.ap-south-1.amazonaws.com` + virtual addressing), and `delete_object`
- Implemented [src/ui/upload_view.py](src/ui/upload_view.py) and [app.py](app.py):
  - File upload UI (`st.file_uploader`), manual `en-IN` / `hi-IN` language selector, stage/thread-safe progress bar + status panel, session-state persistence, presigned URL audio playback (`st.audio`), and friendly error handling.
- Added [tests/test_s3_service.py](tests/test_s3_service.py).
- **Fixes Applied During Live Verification:**
  1. Switched `S3StorageService.from_config` to explicit regional endpoint `https://s3.ap-south-1.amazonaws.com` with virtual addressing so presigned URLs do not fail with `AuthorizationQueryParametersError` (`HTTP 400`) on the global S3 host.
  2. Guarded the Streamlit `progress_bar` callback in `src/ui/upload_view.py` against Boto3 `s3transfer` background worker threads (`NoSessionContext`).
- **Verified:**
  - Local `.env` created (no secrets/keys) pointing to `AWS_PROFILE=andaaz-se`, `AWS_REGION=ap-south-1`, `S3_BUCKET_NAME=<your-private-s3-bucket>`.
  - Bucket `<your-private-s3-bucket>` verified in `ap-south-1` with all 4 Block Public Access flags `True`.
  - `pytest -v` -> **30 passed in 0.62s**.
  - Live S3 upload (`audio/m1-smoke/smoke_tone.wav`, 16,044 bytes) -> presigned URL returned **HTTP 200** (`Content-Type: audio/wav`, exact bytes match), unsigned URL returned **HTTP 403** (private confirmed).
  - Live Streamlit app (`http://127.0.0.1:8501`) -> uploaded `test_recipe_clip.wav` (`audio/275fec9fb034/test_recipe_clip.wav`), verified success banner, metrics, and `<audio>` player element rendered with `ap-south-1` presigned URL.

---

## Milestone 2 Deliverables & Verification (Local Faster-Whisper)

- **Pivot from Amazon Transcribe:** Replaced Amazon Transcribe (blocked by `SubscriptionRequiredException` on the Free plan) with local **Faster-Whisper** (`faster-whisper 1.2.1`, CPU `int8`, configurable `WHISPER_MODEL_SIZE=base`) so Milestone 2 works with zero cloud transcription charges.
- Installed `faster-whisper==1.2.1` (along with `ctranslate2==4.9.3`, `av==17.1.0`, `onnxruntime==1.23.2`, `huggingface-hub==2.8.0`) in `<VENV_PATH>` and updated [requirements.txt](requirements.txt).
- Updated [src/config.py](src/config.py), [.env.example](.env.example), and `.env` with `WHISPER_MODEL_SIZE`, `WHISPER_DEVICE`, and `WHISPER_COMPUTE_TYPE`.
- Extended [src/aws/s3_service.py](src/aws/s3_service.py) with `build_transcript_s3_key`, `upload_json_object` (UTF-8 JSON saved to `transcripts/<recipe_id>/transcript.json`, leaving `audio/<recipe_id>/...` unchanged), and `download_audio_bytes`.
- Created [src/services/transcription_service.py](src/services/transcription_service.py) (`FasterWhisperTranscriptionService`, `TranscriptionResult`, `map_language_code` for `en-IN` -> `en` and `hi-IN` -> `hi`, cached model loading, temp-file cleanup, and error handling for empty/unsupported audio, missing models, and silent speech).
- Updated [src/ui/upload_view.py](src/ui/upload_view.py) and [app.py](app.py) to add the explicit **Transcribe Audio** action after S3 upload (never auto-transcribed), live progress/status, transcript display, metadata expander, and S3 JSON saving.
- Added [tests/test_transcription_service.py](tests/test_transcription_service.py) and expanded `tests/test_config.py` + `tests/test_s3_service.py`.
- **Verified:**
  - `pytest -v` -> **40 passed in 0.52s** (all mocked offline — no model download or AWS charges).
  - `py_compile` & module imports (`faster_whisper 1.2.1`, `app`, `upload_view`, `transcription_service`) passed.
  - Pre-cached both `base` (`145 MB`) and `small` (`483 MB`) locally and verified `WhisperModel` loading.
  - **Live Hindi Recording Test (`recipe_id=f511b742a1a8`, `56.64s`, `hi-IN`):**
    - `base` output Urdu/Perso-Arabic script mixed with Roman Hinglish; adding an `initial_prompt` degraded `base` quality.
    - Switched local `.env` to `WHISPER_MODEL_SIZE=small` (without `initial_prompt`, with `vad_filter=True`): produced clean **Devanagari Hindi** end-to-end (`102.06s` on CPU `int8`). Kept `base` as the code/example default so users can trade speed vs accuracy in `.env`.

- **Final Milestone 2 Additions (Direct Mic Recording & Editable Transcripts):**
  - Added `build_corrected_transcript_s3_key` (`transcripts/<recipe_id>/corrected_transcript.json`) in [src/aws/s3_service.py](src/aws/s3_service.py).
  - Added `CorrectedTranscript`, `build_corrected_transcript`, `build_recording_filename`, and live segment progress callbacks in [src/services/transcription_service.py](src/services/transcription_service.py).
  - Updated [src/ui/upload_view.py](src/ui/upload_view.py) with dual input tabs (**Upload Audio File** and **Record Microphone Audio** via `st.audio_input` with mic preview & graceful permission/browser error handling), a read-only **Original Raw Transcript** viewer, a session-state-persisted **Editable Transcript** editor, and **Save Corrected Transcript** saving to `transcripts/<recipe_id>/corrected_transcript.json`.
  - Added mocked unit tests in [tests/test_upload_view.py](tests/test_upload_view.py) and expanded `tests/test_s3_service.py` + `tests/test_transcription_service.py`.

---

## Milestone 3 (Step 1) — Provider-Independent Recipe Extraction Foundation

- Implemented [src/models.py](src/models.py):
  - `RecipeValidationError`, `RecipeIngredient` (`name`, `quantity`, `unit`, `notes`), and `Recipe` (`recipe_id`, `recipe_title`, `description`, `language`, `ingredients`, `preparation_steps`, `preparation_time`, `cooking_time`, `servings`, `cuisine`, `category`, `source_transcript`, `contributor_name`) with strict validation, null-normalization, and caller-enforced `recipe_id`/`language`/`source_transcript`.
- Implemented [src/core/prompts.py](src/core/prompts.py):
  - `RECIPE_SYSTEM_PROMPT` and `build_recipe_extraction_prompts` instructing future providers to convert Hindi/English transcripts, preserve family cues & *andaaz* terms, never invent quantities/times, mark unknowns `null`, preserve `source_transcript`, and emit JSON only.
  - `extract_json_object` with markdown code-fence stripping and malformed-JSON error handling.
- Implemented [src/services/recipe_service.py](src/services/recipe_service.py):
  - `RecipeLLMProvider` protocol and `RecipeGenerationService` (`extract_recipe`, `parse_recipe_response`) completely decoupled from Bedrock/Gemini/Ollama.
- Added synthetic offline tests in [tests/test_models.py](tests/test_models.py), [tests/test_prompts.py](tests/test_prompts.py), and [tests/test_recipe_service.py](tests/test_recipe_service.py).
- **Verified:** `pytest -v` -> **60 passed in 1.02s** (zero external API calls).
- **Known Blocker for Step 2 (Bedrock):** `aws bedrock get-foundation-model-availability` still shows `authorizationStatus: NOT_AUTHORIZED` at the AWS account level despite `AmazonBedrockFullAccess`.

---

## Milestone 3 (Step 2) — Google AI Studio Integration & Fallback Architecture

- **Configuration & Secret Hygiene:**
  - Updated [.env.example](.env.example) and [src/config.py](src/config.py) with `GEMINI_API_KEY` (`repr=False` so secrets never leak in logs/repr), `GEMINI_RECIPE_MODEL=gemini-3.5-flash-lite`, and `GEMINI_TRANSCRIBE_MODEL=gemini-transcribe-1`. Preserved existing `.env` and verified `.env` is ignored by `.gitignore`.
- **Task A — `GeminiRecipeProvider`:**
  - Added [src/services/ai_errors.py](src/services/ai_errors.py) (`MissingAPIKeyError`, `AuthenticationError`, `RateLimitError`, `QuotaExhaustedError`, `TemporaryServiceError`, `FallbackExhaustedError`).
  - Implemented [src/providers/gemini_recipe_provider.py](src/providers/gemini_recipe_provider.py) using `gemini-3.5-flash-lite` via `generateContent` with `responseMimeType="application/json"`, `RECIPE_RESPONSE_SCHEMA`, `x-goog-api-key` header, zero retries on `401`/`403`/`API_KEY_INVALID`, distinct handling for `429` RPM vs daily RPD quota exhaustion, and bounded exponential backoff on transient `5xx`/timeouts.
- **Task B — `gemini-transcribe-1` Official API Compatibility Check (Not Implemented Yet):**
  - Verified from Google AI docs (`ai.google.dev`) that `gemini-transcribe-1` supports **prerecorded batch audio** (distinct from `gemini-transcribe-live-1` on Live API), and uses `POST https://generativelanguage.googleapis.com/v1beta/interactions` (Interactions API) with either Files API URIs or inline base64 audio (`< 20 MB`). Adapter proposed; awaiting confirmation before implementation.
- **Task C — Automatic Fallback:**
  - Updated [src/services/transcription_service.py](src/services/transcription_service.py) with `TranscriptionProvider` protocol and `FallbackTranscriptionService` (primary -> `FasterWhisperTranscriptionService` fallback, raising `FallbackExhaustedError` referencing preserved S3 audio if both fail).
  - Updated [src/services/recipe_service.py](src/services/recipe_service.py) with optional `fallback_provider` support; raises `FallbackExhaustedError` preserving transcript when quota is exhausted and no fallback is configured (never silently activating paid providers or Groq).
- **Task D — Offline Mocked Tests:**
  - Added [tests/test_gemini_recipe_provider.py](tests/test_gemini_recipe_provider.py) and expanded `tests/test_config.py`, `tests/test_recipe_service.py`, and `tests/test_transcription_service.py`.
  - **Verified:** `pytest -v` -> **74 passed** (zero live API calls).

---

## Milestone 3 (Step 3) — Gemini Transcribe 1 Adapter, Recipe Editor UI & S3 Storage

- **Shared HTTP Helper (`src/providers/_gemini_http.py`):**
  - Extracted `classify_http_error`, `extract_error_details`, and `post_with_retry` so both Gemini providers share identical handling for missing/invalid API keys (`401`/`403` never retried), rate limits (`429` RPM vs RPD quota), and transient `5xx`/timeouts with bounded exponential backoff.
- **Task 1 — `GeminiTranscribeProvider` (`src/providers/gemini_transcribe_provider.py`):**
  - Implemented `GeminiTranscribeProvider` using `POST https://generativelanguage.googleapis.com/v1beta/interactions` (`gemini-transcribe-1` via `GEMINI_API_KEY`).
  - Uses inline base64 audio input for clips `<= 14 MB` (`DEFAULT_INLINE_MAX_BYTES`) and resumable Gemini Files API upload (`POST /upload/v1beta/files`) for larger clips up to `max_audio_size_mb`.
  - Integrated into [src/ui/upload_view.py](src/ui/upload_view.py) (`_build_transcription_service`) via `FallbackTranscriptionService(primary=GeminiTranscribeProvider, fallback=FasterWhisperTranscriptionService)`.
- **Task 2 & 3 — Recipe Editor UI (`src/ui/editor_view.py`) & S3 Saving (`src/aws/s3_service.py`):**
  - Added `build_recipe_s3_key` (`recipes/<recipe_id>/recipe.json`) and `build_recipe_s3_payload` (includes `metadata` with `provider`, `model`, `created_at_utc`, `audio_s3_key`, `raw_transcript_s3_key`, `corrected_transcript_s3_key`).
  - Created [src/ui/editor_view.py](src/ui/editor_view.py) (`render_recipe_editor_view`) reading the corrected transcript (with raw fallback if not edited yet), offering **Generate Recipe** (`GeminiRecipeProvider` + `RecipeGenerationService`), editable metadata/ingredients/steps persisted in per-`recipe_id` `st.session_state` keys, and **Save Recipe to Private S3** (`recipes/<recipe_id>/recipe.json`) without overwriting audio or transcripts.
  - Updated [app.py](app.py) sidebar to display non-secret Gemini and Faster-Whisper configuration.
- **Task 4 — Offline Mocked Verification:**
  - Added [tests/test_gemini_transcribe_provider.py](tests/test_gemini_transcribe_provider.py) and [tests/test_editor_view.py](tests/test_editor_view.py), and expanded [tests/test_s3_service.py](tests/test_s3_service.py).
  - All unit tests & Streamlit `AppTest` smoke check run offline with zero live Gemini calls and `.env` untouched.

---

## Milestone 4 — Recipe Library, Retrieval & Preserved Memories

- **S3 Retrieval Extensions ([src/aws/s3_service.py](src/aws/s3_service.py)):**
  - Added `list_object_keys(prefix)` with `ContinuationToken` pagination and `download_json_object(s3_key)` classifying `NoSuchKey`/`404` separately from malformed UTF-8/JSON without making the bucket public or fetching audio bytes.
- **Library Service ([src/services/library_service.py](src/services/library_service.py)):**
  - Implemented `RecipeLibraryService` (`list_recipe_keys`, `load_recipe_entry`, `list_recipes`, `get_recipe`, `load_memory_assets`) plus pure `filter_recipes` and `collect_filter_options` helpers.
  - Isolates malformed or schema-invalid S3 JSON objects into `RecipeLibraryLoadError` so valid recipes load reliably.
  - Resolves preserved original audio (via short-lived 15-minute presigned S3 GET URL) and separate raw vs corrected transcripts cleanly even if optional objects are absent.
- **Library & Detail UI ([src/ui/library_view.py](src/ui/library_view.py) & [app.py](app.py)):**
  - Added **My Family Recipes** view with card grid (`title`, `contributor`, `cuisine`, `category`), title/contributor search, cuisine/category filters, empty/loading/error states, **Refresh** button, and **Recipe Detail** page showing numbered preparation steps, ingredients with *andaaz* notes, timings/servings when present, family story, presigned private audio player, and separately displayed original vs corrected transcripts.
  - Added top-level navigation in [app.py](app.py) switching cleanly between **Add / Record Recipe** and **My Family Recipes**.
- **Verified Saved Recipe Baseline:** Verified retrieval against existing private S3 recipe `26eae2cc58a0` (`recipes/26eae2cc58a0/recipe.json`) cleanly read-only without modifying objects, permissions, or `.env`.

---

## Milestone 5 (Step 1) — Hinglish Support & Traditional Measurements

- **Hinglish & Language Auto-Detection:**
  - Extended [src/config.py](src/config.py) with `SUPPORTED_INPUT_LANGUAGES = ("auto", "hinglish", "hi-IN", "en-IN")` while preserving `SUPPORTED_LANGUAGES` compatibility.
  - Updated [src/services/transcription_service.py](src/services/transcription_service.py) (`map_language_code`, `detect_transcript_language`, `resolve_recipe_language`) and [src/providers/gemini_transcribe_provider.py](src/providers/gemini_transcribe_provider.py) so users can speak mixed Hindi + English naturally with `auto` or `hinglish` without forced manual language choice.
  - Updated [src/ui/upload_view.py](src/ui/upload_view.py) to default to `auto` (`Auto-Detect (Hindi / English / Hinglish)`) while keeping raw and corrected transcripts stored separately.
- **Traditional *Andaaz-Se* Measurements:**
  - Added `TRADITIONAL_APPROXIMATE_EXPRESSIONS`, `classify_quantity_kind`, and `RecipeIngredient.quantity_kind` / optional `measurement_type` (`exact`, `approximate`, `unspecified`) in [src/models.py](src/models.py).
  - Updated [src/core/prompts.py](src/core/prompts.py), [src/providers/gemini_recipe_provider.py](src/providers/gemini_recipe_provider.py), and [src/services/recipe_service.py](src/services/recipe_service.py) (`build_recipe_s3_payload`) to preserve expressions like `thoda sa`, `ek mutthi`, `swaad anusaar`, `zaroorat ke hisaab se`, `andaaz se`, `as required`, `a little`, and `to taste` without translating everything into English or inventing numbers, and to write `measurement_type` into `recipes/<recipe_id>/recipe.json`.
  - Updated [src/ui/editor_view.py](src/ui/editor_view.py) (`Measurement Type` indicator column) and [src/ui/library_view.py](src/ui/library_view.py) (`Approx. (Andaaz)` badge) to distinguish exact numeric vs approximate expressions clearly.
- **Tests:** Added [tests/test_hinglish_and_measurements.py](tests/test_hinglish_and_measurements.py).

---

## Milestone 6 (Step 1) — Recipe Intent Validation

- **Intent Classification Service ([src/services/intent_service.py](src/services/intent_service.py) & [src/core/prompts.py](src/core/prompts.py)):**
  - Added `RecipeIntentResult`, `IntentClassifierProvider` protocol, and `RecipeIntentValidationService` classifying transcripts into `RECIPE`, `NOT_RECIPE`, or `UNCERTAIN` with confidence (`0.0–1.0`) and a friendly explanation.
  - Empty or very short transcripts (`< 12` chars or `< 3` words) immediately classify as `UNCERTAIN` locally without spending an API call.
  - Prompt rules preserve Hinglish, Hindi, English, spoken pauses, and traditional expressions (`thoda sa`, `andaaz se`, etc.).
- **Gemini Adapter ([src/providers/gemini_recipe_provider.py](src/providers/gemini_recipe_provider.py)):**
  - Added `classify_intent_json` and `INTENT_RESPONSE_SCHEMA` reusing the shared `post_with_retry` / `GEMINI_API_KEY` path with no paid fallback.
- **Editor Gate ([src/ui/editor_view.py](src/ui/editor_view.py)):**
  - Wired `validate_and_extract_recipe` into **Generate Recipe** (`_run_recipe_generation`): `NOT_RECIPE` and `UNCERTAIN` skip `extract_recipe` and S3 saving, preserve original audio & raw/corrected transcripts untouched, and display clear confidence + explanation messages (letting `UNCERTAIN` users edit the transcript and retry).
- **Tests:** Added offline mocked tests in [tests/test_intent_service.py](tests/test_intent_service.py).

---

## Milestone 6 (Step 2) — Optional Multiple-Photo Uploads

- **Private S3 Photo Storage ([src/aws/s3_service.py](src/aws/s3_service.py)):**
  - Added `SUPPORTED_IMAGE_EXTENSIONS` (`.jpg`, `.jpeg`, `.png`, `.webp`), `SUPPORTED_IMAGE_MIME_TYPES`, `DEFAULT_MAX_PHOTO_SIZE_MB = 10`, `PhotoUploadResult`, `validate_image_file`, `build_photo_s3_key`, `upload_photo_bytes`, `generate_presigned_image_url`, and `object_exists` (`head_object`).
  - Photos save privately under `photos/<recipe_id>/<stem>_<8hex><ext>` with exact image `ContentType`, avoiding filename collisions and never changing bucket privacy.
- **Metadata & Library Support ([src/services/recipe_service.py](src/services/recipe_service.py) & [src/services/library_service.py](src/services/library_service.py)):**
  - Extended `build_recipe_s3_payload` and `RecipeProvenance` with `photo_s3_keys` (defaulting safely to empty for legacy recipes without photos).
  - Extended `RecipeMemoryAssets` and `RecipeLibraryService.load_memory_assets` to resolve short-lived 15-minute presigned image URLs and handle missing/inaccessible photo objects gracefully.
- **Editor & Detail UI ([src/ui/editor_view.py](src/ui/editor_view.py) & [src/ui/library_view.py](src/ui/library_view.py)):**
  - Added `"Add Family Recipe Photos (Optional)"` multi-file uploader, pre-save previews, individual **Remove** / **Restore** actions, SHA-256 deduplication cache to avoid duplicate S3 uploads, and optional photo-free saving.
  - Added **Family Recipe Photos** gallery using presigned URLs in Recipe Detail View while keeping legacy recipes displaying normally.
- **Tests:** Added mocked offline tests in [tests/test_photo_uploads.py](tests/test_photo_uploads.py).

---

## Milestone 6 (Step 3) — Export Recipe as PDF

- **ReportLab Dependency:** Added `reportlab>=4.0.0,<5.0.0` (`reportlab 4.5.1` installed in `<VENV_PATH>`) to [requirements.txt](requirements.txt).
- **Private S3 Photo Download ([src/aws/s3_service.py](src/aws/s3_service.py)):**
  - Added shared `_download_object_bytes` and `download_photo_bytes` (raising `FileNotFoundError` cleanly on `404`/`NoSuchKey`) so attached private S3 photos can be embedded without making them public.
- **In-Memory A4 PDF Generator ([src/services/recipe_card_service.py](src/services/recipe_card_service.py)):**
  - Created `build_pdf_filename`, `fetch_private_photo_bytes`, `build_recipe_card_pdf`, and `export_recipe_card_pdf`.
  - Produces printable multi-page A4 recipe cards in memory (`application/pdf`) featuring Andaaz Se branding, recipe title, contributor, cuisine/category/language, prep/cook times/servings (`"Not specified"` if missing), family story, optional private S3 photos, non-splitting ingredient rows preserving Hinglish and traditional *andaaz* expressions, numbered preparation steps, and the footer `"Some recipes are measured. Some are remembered."`.
  - Skips missing or unreadable photos gracefully without inventing or fetching stock images; never uploads generated PDFs to S3.
- **UI & Tests ([src/ui/library_view.py](src/ui/library_view.py) & [tests/test_recipe_card_service.py](tests/test_recipe_card_service.py)):**
  - Added **Export Recipe as PDF** + `st.download_button` (`homemade_aloo_paratha.pdf`-style filenames) in Recipe Detail View.
  - Added offline tests covering valid PDF bytes/content, Hindi Unicode rendering, private S3 photo embedding & missing-photo skipping, photo-free & multi-page recipes, invalid recipe data, and Streamlit UI export behavior.
- **PDF & Photo Handling Refinements:**
  - Added optional photo category labels (`PHOTO_CATEGORIES`: `Final Dish`, `Ingredients`, `Spices`, `Other` in `src/models.py`, unified under `RecipePhotoAsset.category` and `metadata["photo_categories"]` with backward-compatible reading of `photo_labels`, displayed below each photo in Detail View and PDF and defaulting to `"Not specified"` without assuming photo content).
  - Added explicit two-step confirmed photo removal in both [src/ui/editor_view.py](src/ui/editor_view.py) (`remove_editor_photo`) and [src/ui/library_view.py](src/ui/library_view.py) / [src/services/library_service.py](src/services/library_service.py) (`remove_recipe_photo`), strictly scoped to `photos/<recipe_id>/` keys listed on that recipe without altering audio, transcripts, or unrelated S3 objects.
  - Improved Page-1 A4 PDF balance in [src/services/recipe_card_service.py](src/services/recipe_card_service.py) (compact photo heights & per-row flow so Ingredients begin cleanly on Page 1 alongside `NOSPLIT` rows and non-splitting steps) and removed placeholder `"Family Kitchen"` contributor text when `contributor_name` is missing (`"Contributor: Not specified"`).
  - Expanded offline tests in `tests/test_photo_uploads.py` and `tests/test_recipe_card_service.py`.

---

## Grandma's Secret (Family Secrets & Special Tips) & First-Time Cook Mode

- **Family Secrets & Special Tips (`src/models.py`, `src/core/prompts.py`, `src/providers/gemini_recipe_provider.py`, `src/ui/editor_view.py`, `src/ui/library_view.py`, `src/services/recipe_card_service.py`):**
  - Added backward-compatible optional `family_secrets: list[str]` field on `Recipe` (`default_factory=list`, serialized into `recipes/<recipe_id>/recipe.json`) so legacy recipes without `family_secrets` continue loading cleanly.
  - Added optional **Family Secrets & Special Tips** add/edit/remove UI in `src/ui/editor_view.py` preserving contributor wording without merging tips into ingredients or cooking steps.
  - Conditionally rendered **Family Secrets & Special Tips** in Recipe Detail (`src/ui/library_view.py`) and PDF exports (`src/services/recipe_card_service.py`) only when tips exist.
- **First-Time Cook Mode (`src/ui/cook_view.py`, `src/ui/library_view.py`, `app.py`):**
  - Added **Start Cooking** button on Recipe Detail opening a distraction-free one-step-at-a-time view (`Step X of N`, progress bar, `Previous` disabled on Step 1, `Next` / completion card, `"Cook Again"`, and graceful empty-steps fallback).
  - Highlighted traditional expressions (`TRADITIONAL_APPROXIMATE_EXPRESSIONS` via HTML-escaped `<mark>` spans) while preserving original casing and wording.
  - Reused existing presigned S3 audio URLs under **Listen to Original Voice** without duplicate uploads or false step-sync claims (hidden when audio is unavailable) and displayed **Family Secrets & Special Tips** separately when present.
- **Tests:** Added mocked offline tests in `tests/test_family_secrets.py` (6 tests) and `tests/test_cook_view.py` (4 tests); full suite verified at `171 passed`.

---

## Minimal AWS Strands Agents Integration

- **Dependency (`requirements.txt`):** Installed `strands-agents==1.70.0` (`strands-agents>=1.70.0,<2.0.0`, Python 3.10.11 compatible; zero unrelated package upgrades).
- **Orchestrator & Custom Model Adapter (`src/services/strands_recipe_orchestrator.py`):**
  - Added `GeminiProviderStrandsModel` (`strands.models.Model` subclass) delegating inference directly to the existing `GeminiRecipeProvider` and `GEMINI_API_KEY` (zero duplicate Gemini REST logic, keys never logged or stored in `get_config()`).
  - Wrapped existing functions as `@tool(context=True)` tools: `validate_recipe_intent` (`RecipeIntentValidationService.validate_transcript`), `extract_structured_recipe` (`RecipeGenerationService.extract_recipe`), `check_traditional_measurements` (`classify_quantity_kind` / `TRADITIONAL_APPROXIMATE_EXPRESSIONS`), and `validate_family_secrets` (`_clean_optional_string_list` / `Recipe.from_dict`).
  - Added `RecipeWorkflowGuardHook` (`HookProvider`) enforcing bounded synchronous execution (`DEFAULT_MAX_MODEL_CALLS = 4`, `DEFAULT_MAX_TOOL_CALLS = 6`) and authoritative Python blocking so `NOT_RECIPE`/`UNCERTAIN` never trigger extraction and typed Gemini errors re-raise unchanged.
- **UI Wiring (`src/ui/editor_view.py`):** Connected `StrandsRecipeOrchestrator` inside `validate_and_extract_recipe` with zero UI/copy/workflow changes and safe fallback on unexpected SDK errors.
- **Tests:** Added 11 offline mocked tests in `tests/test_strands_recipe_orchestrator.py`; full pytest suite passed (**`182 passed in 14.83s`**).

---

## Next Actions

1. Open `http://127.0.0.1:8501` and run a live demo walkthrough across upload/recording, Strands-orchestrated recipe extraction, Family Secrets, and Cook Mode.
2. Await user approval before any deployment or additional changes.
