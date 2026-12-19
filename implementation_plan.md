# Andaaz Se (`andaaz-se`) — Architecture & 4-Day Implementation Plan

## 1. Workspace & Environment Inspection
Inspected the current project workspace directory:
- **Current state:** Empty directory (`0` files, no Git repository initialized yet, no existing code, `README.md`, or `HANDOFF.md`).
- **Naming note:** The project name is standardized as **Andaaz Se**, and the project directory and Git repository name are standardized as **`andaaz-se`** (double `a`). The currently opened folder is spelled `andaz-se` (single `a`), so we will rename/move it to `andaaz-se` (or initialize inside `andaaz-se`) before or at the start of Milestone 0.
- **Local tools found:**
  - `Python 3.10.11` (all planned dependencies will target Python 3.10.11 compatibility; no Python upgrade required)
  - `git 2.51.0` (ready for version control)
  - `aws` CLI is **not installed** (optional — Python's `boto3` works directly with `.env` credentials, though installing AWS CLI v2 later is helpful for quick checks).
- **Virtual environment location:** Because the workspace is inside `OneDrive\Desktop\...`, creating a Python virtual environment inside OneDrive can cause slow syncing and file-lock errors. Per your decision, we will create the virtual environment outside OneDrive at:
  `%USERPROFILE%\venvs\andaz-se`

---

## 2. Locked-In Architectural Decisions

1. **AWS Region (`ap-south-1` — Mumbai):**
   - All AWS services (S3, Transcribe, Bedrock, and optional DynamoDB) will start in `ap-south-1`.
   - **Bedrock verification rule:** We will **not** assume any specific Bedrock model ID is available or enabled in `ap-south-1`. Before choosing `BEDROCK_MODEL_ID`, we will verify available foundation models / inference profiles in `ap-south-1` via the AWS Console and a live Boto3 check.
2. **Recipe Storage (S3 JSON First):**
   - Structured recipes will be saved initially as JSON files in S3 (`recipes/<recipe_id>.json`), keeping the MVP simple and reliable within 4 days.
   - **Amazon DynamoDB** remains strictly optional and will only be added in Milestone 4 after the end-to-end audio-to-recipe workflow is tested and working.
3. **Audio Languages (`en-IN` and `hi-IN` Manual Selector):**
   - Milestone 2 will provide a manual language selector in the UI supporting **English (`en-IN`)** and **Hindi (`hi-IN`)**.
   - Automatic language detection is deferred as a later enhancement if time permits.
4. **Python 3.10.11 Compatibility & Minimal Dependencies:**
   - Only essential packages (`streamlit`, `boto3`, `python-dotenv`, `pytest`) compatible with Python 3.10.11 will be installed. No unnecessary frameworks or extra AWS services.

---

## 3. High-Level Architecture (Beginner-Friendly Overview)

Think of **Andaaz Se** as a 4-stage pipeline where each stage has one clear job:

```text
[1. Browser / Streamlit UI]
    Record voice or upload audio (.wav, .mp3, .m4a) + select language (en-IN / hi-IN)
            │
            ▼
[2. Amazon S3]  (Storage — ap-south-1)
    Saves original grandparent audio privately + serves temporary playback links
            │
            ▼
[3. Amazon Transcribe]  (Speech-to-Text — ap-south-1)
    Reads audio from S3 using chosen language (en-IN or hi-IN) and produces raw text
            │
            ▼
[4. Amazon Bedrock]  (AI Recipe Structuring — ap-south-1)
    Converts messy spoken transcript into clean, structured recipe JSON
    (Title, Story, Ingredients with "andaaz" + approx measurements, Steps, Tips)
            │
            ▼
[5. Editable Recipe View + S3 JSON Save]
    User reviews/edits any mistakes and saves recipes/<recipe_id>.json to S3
```

### Key Design Details
- **Streamlit `st.session_state` caching:** Streamlit re-runs your Python script every time a user clicks a button or edits a text box. Storing the current `recipe_id`, `transcript`, and `recipe_data` in `st.session_state` prevents accidental duplicate uploads or paid AI calls on every click.
- **Bedrock `converse()` API:** Instead of writing custom JSON formats for a specific AI model, we use Boto3's unified `converse()` API. That lets us switch models by changing `BEDROCK_MODEL_ID` in `.env` once we verify which models are active in `ap-south-1`.
- **Storage First in S3, DynamoDB Optional:** Saving each recipe as a `.json` file in S3 gets a complete, working end-to-end app faster with zero database setup. Once the core audio-to-recipe flow works, we can optionally add DynamoDB for fast filtering and search.

---

## 4. Proposed Folder Structure

```text
andaaz-se/
├── app.py                        # Main Streamlit app (navigation, layout, session state)
├── implementation_plan.md        # Copy of this approved architecture & milestone plan
├── requirements.txt              # Minimal Python 3.10.11-compatible dependencies
├── .env.example                  # Safe template showing required env vars (committed to Git)
├── .gitignore                    # Blocks .env, __pycache__, temp files, .venv
├── README.md                     # Setup, architecture overview, and how to run/test
├── HANDOFF.md                    # Living engineering log (milestones, decisions, current status)
├── src/
│   ├── __init__.py
│   ├── config.py                 # Loads & validates .env configuration on startup
│   ├── logger.py                 # Centralized logging to console/file for easy debugging
│   ├── models.py                 # Python dataclasses defining a clean Recipe structure
│   ├── aws/
│   │   ├── __init__.py
│   │   ├── s3_service.py         # Upload audio, generate presigned playback URLs, save/load recipe JSON
│   │   ├── transcribe_service.py # Start Transcribe jobs (en-IN / hi-IN), poll safely, fetch transcript
│   │   ├── bedrock_service.py    # Verify/call Bedrock Converse API to turn transcript into Recipe JSON
│   │   └── dynamo_service.py     # (Optional Milestone 4 only) Store & query recipe catalog in DynamoDB
│   ├── core/
│   │   ├── __init__.py
│   │   ├── prompts.py            # Prompt instructions & resilient JSON parsing/validation
│   │   └── pipeline.py           # Orchestrates Upload -> Transcribe -> Bedrock -> Save
│   └── ui/
│       ├── __init__.py
│       ├── upload_view.py        # Mic recording / file upload + en-IN/hi-IN selector + progress status
│       ├── editor_view.py        # Editable recipe form + side-by-side original audio player
│       └── library_view.py       # Browse & open saved family recipes from S3 JSON
└── tests/
    ├── __init__.py
    ├── test_config.py            # Tests environment config validation
    ├── test_prompts.py           # Offline unit tests for Bedrock JSON parsing/cleanup
    └── test_aws_smoke.py         # Explicit live AWS connectivity & integration checks (ap-south-1)
```

### Dependencies (`requirements.txt` — Python 3.10.11 compatible, minimal per Rule 9)
- `streamlit>=1.40.0,<2.0.0` — Web UI, built-in browser microphone recorder (`st.audio_input`), file uploader, and audio player
- `boto3>=1.35.0,<2.0.0` — Official AWS SDK for Python (supports S3, Transcribe, and Bedrock `converse()`)
- `python-dotenv>=1.0.0,<2.0.0` — Reads local `.env` variables safely
- `pytest>=8.0.0,<9.0.0` — Automated testing

*(Exact working versions installed in `%USERPROFILE%\venvs\andaz-se` will be verified on Python 3.10.11 during Milestone 0.)*

---

## 5. AWS Dependencies & How Each Service Is Used (`ap-south-1`)

| AWS Service | Purpose in Andaaz Se | Why Needed |
| :--- | :--- | :--- |
| **Amazon S3** | Stores raw audio files (`audio/<id>/...`) and structured recipe JSON (`recipes/<id>.json`) | Amazon Transcribe reads audio directly from S3; S3 also stores original voice recordings and saved recipe JSONs without needing a database. |
| **Amazon Transcribe** | Converts grandparent speech into raw text | Handles real-world audio formats (`.mp3`, `.wav`, `.m4a`, `.webm`) with `en-IN` and `hi-IN` language support. |
| **Amazon Bedrock** | Structures messy, conversational transcripts into clean recipe fields | Understands cultural cooking context (e.g., *"andaaz se"*, *"ek mutthi"*, *"swaad anusaar"*, family stories) and maps them into editable JSON. Model ID chosen only after verifying availability in `ap-south-1`. |
| **Amazon DynamoDB** *(Optional — Milestone 4 only)* | Indexes recipe metadata (`recipe_id`, `title`, `storyteller`, `created_at`, `s3_audio_key`) | Not needed for MVP; only considered after the S3 JSON pipeline is tested end-to-end. |

---

## 6. Security & Reliability Plan

1. **Zero Hardcoded Secrets:** Credentials never appear in code. Local development reads `.env` via `python-dotenv`, and `.gitignore` ensures `.env` is never committed to Git.
2. **Least-Privilege IAM User:** Create a dedicated IAM user for this project (never use your AWS Root account) with permissions scoped only to:
   - Your project S3 bucket (`s3:PutObject`, `s3:GetObject`, `s3:ListBucket`, `s3:DeleteObject`)
   - Transcribe (`transcribe:StartTranscriptionJob`, `transcribe:GetTranscriptionJob`)
   - Bedrock (`bedrock:InvokeModel`, plus `bedrock:ListFoundationModels` / `bedrock:ListInferenceProfiles` for verifying available models in `ap-south-1`)
   - DynamoDB table *(only if Milestone 4 optional step is added)*
3. **Private S3 Bucket:** Keep **Block all public access** enabled. When Streamlit plays back a grandparent's audio, `s3_service.py` generates a short-lived **presigned URL** (e.g., expires in 15 minutes).
4. **Input Validation & Responsiveness:**
   - Check file type and enforce a reasonable file size limit (e.g., 25 MB) before uploading.
   - Poll Amazon Transcribe with bounded retries and a clear timeout (e.g., 3 minutes) plus live Streamlit progress messages so the UI never freezes silently.
   - Wrap all `boto3` calls with `ClientError` handling, structured logging, and friendly error messages in the UI.

---

## 7. 4-Day Milestone Sequence

### Milestone 0 — Project Foundation, Virtual Env & `ap-south-1` Smoke Check (Day 1 Morning)
- Standardize workspace directory/repo as `andaaz-se` and initialize Git.
- Create virtual environment at `%USERPROFILE%\venvs\andaz-se` with Python 3.10.11 and install `requirements.txt`.
- Create `.gitignore`, `.env.example`, `README.md`, `HANDOFF.md`, `src/config.py`, `src/logger.py`, and `tests/test_config.py`.
- **Verification:**
  - Verify AWS credentials (`sts:GetCallerIdentity`), confirm S3 bucket read/write in `ap-south-1`, and query Bedrock in `ap-south-1` (`list_foundation_models` / `list_inference_profiles`) to see which models are available and accessible before choosing `BEDROCK_MODEL_ID`.

### Milestone 1 — Audio Upload/Recording & S3 Storage (Day 1 Afternoon)
- Build `src/aws/s3_service.py` (upload audio bytes, generate presigned playback URL, basic S3 JSON read/write helpers).
- Build minimal `app.py` and `src/ui/upload_view.py` supporting file upload, in-browser microphone recording (`st.audio_input`), and the `en-IN` / `hi-IN` language selector.
- **Verification:** Upload/record a real test audio file, confirm it appears in your `ap-south-1` S3 bucket, and play it back inside Streamlit using the presigned URL.

### Milestone 2 — Speech-to-Text with Amazon Transcribe (Day 2 Morning)
- Build `src/aws/transcribe_service.py` (start job with selected `en-IN` or `hi-IN` language code, poll status cleanly with timeout, fetch transcript text).
- Wire into the UI with live status feedback (`Uploading` -> `Transcribing` -> `Transcript Ready`).
- **Verification:** Run real spoken English (`en-IN`) and Hindi (`hi-IN`) recipe clips through S3 -> Transcribe in `ap-south-1` and inspect the returned text.

### Milestone 3 — AI Recipe Structuring & Editable UI (Day 2 Afternoon – Day 3 Morning)
- Create `src/models.py` (Recipe schema with `grandma_measure`, `approx_standard_measure`, `origin_story`, `steps`, `tips`).
- Create `src/core/prompts.py` + `tests/test_prompts.py` (offline tests for JSON extraction and malformed-response handling).
- Build `src/aws/bedrock_service.py` (using the `ap-south-1` model verified in Milestone 0) and `src/core/pipeline.py`.
- Build `src/ui/editor_view.py` so users can review, edit, and save the structured recipe as `recipes/<recipe_id>.json` in S3.
- **Verification:** Test end-to-end with multiple real audio samples (including conversational Indian cooking terms).

### Milestone 4 — Family Recipe Library, Demo Polish & Optional Enhancements (Day 3 Afternoon – Day 4)
- Build `src/ui/library_view.py` to browse/search saved recipes from S3 JSON and play the grandparent's original recording alongside the recipe.
- *(Optional, only if core MVP is rock-solid)* Add automatic language detection toggle and/or `src/aws/dynamo_service.py`.
- Run full test suite (`pytest`) and live end-to-end `ap-south-1` smoke checks.
- Polish UI copy, verify `README.md` & `HANDOFF.md`, and pre-load 2–3 sample family recipes for a smooth live demo.

---

## 8. Risks & Alternatives

| Risk | Impact | Mitigation / Alternative |
| :--- | :--- | :--- |
| **Bedrock model availability or access in `ap-south-1`** | Some models (like certain Anthropic or cross-region models) may not be available or enabled in `ap-south-1` | Verify available models in `ap-south-1` during Milestone 0 *before* writing model-specific logic; keep `BEDROCK_MODEL_ID` configurable in `.env`. If needed, check whether Mumbai inference profiles or an alternate available model in `ap-south-1` works best. |
| **Hinglish / mixed Hindi-English audio** | Pure `en-IN` or pure `hi-IN` may misspell a few words from the other language | Let user pick dominant language (`en-IN` or `hi-IN`), guide Bedrock to interpret Indian culinary phonetics thoughtfully (*tadka*, *hing*, *andaaz se*), and keep every recipe field editable in the UI. |
| **Transcribe takes 20–60+ seconds during live demo** | Judges wait awkwardly | Keep demo clips short (~30s), show step-by-step progress indicators, and keep 2–3 pre-processed family recipes in S3 so the Library works instantly. |
| **OneDrive syncing locks virtual env files** | Slow installs or `PermissionError` | Virtual environment is kept outside OneDrive at `%USERPROFILE%\venvs\andaz-se`. |
| **Browser mic format compatibility with Transcribe** | Streamlit `st.audio_input` outputs WAV (`.wav`), which Transcribe supports natively | Validate extensions (`.wav`, `.mp3`, `.m4a`, `.flac`, `.ogg`, `.webm`) before upload. |

---

## 9. Manual AWS & Local Setup Needed From You

Before we test any AWS service in Milestone 0, here are the manual steps to complete in the AWS Console (no coding required for these):

1. **Confirm Region is `ap-south-1` (Asia Pacific — Mumbai):**
   - In the top-right corner of the AWS Console, select **Asia Pacific (Mumbai) `ap-south-1`**. Do this before creating any resource below.
2. **Create a Private S3 Bucket (`ap-south-1`):**
   - Open **S3 -> Create bucket**.
   - Region: `ap-south-1`.
   - Bucket name (must be globally unique), e.g., `andaaz-se-recipes-<yourname>-2026`.
   - Keep **Block all public access** checked (**ON**).
   - Leave defaults for the rest and click **Create bucket**.
3. **Check Amazon Bedrock Model Availability in `ap-south-1`:**
   - Open **Amazon Bedrock** (verify top-right still says **Mumbai / `ap-south-1`**).
   - Go to **Model catalog** / **Model access** (or **Playgrounds -> Chat/Text**).
   - Check which text models are available and active in `ap-south-1` (for example, Amazon Nova models or Anthropic Claude models if enabled in your account). Test sending a quick `"Hello"` prompt in the Playground to confirm your account has access.
   - Note the exact **Model ID** (or Inference Profile ID) that works — we will also double-check it with a Python test in Milestone 0.
4. **Create a Dedicated IAM User & Access Keys:**
   - Open **IAM -> Users -> Create user** (name it `andaaz-se-dev`). Do **not** use your AWS Root user keys.
   - Attach permissions for S3 (scoped to your bucket if comfortable, or `AmazonS3FullAccess` temporarily for hackathon speed — bucket-scoped is safer), `AmazonTranscribeFullAccess`, and `AmazonBedrockFullAccess` (or a custom policy with `bedrock:InvokeModel`, `bedrock:ListFoundationModels`, `bedrock:ListInferenceProfiles`).
   - Open the user -> **Security credentials -> Create access key -> Local code**.
   - Copy the **Access Key ID** and **Secret Access Key** somewhere safe temporarily (you will paste them into `.env` later — never share them in chat or commit them to Git).
5. **Create the Virtual Environment Directory (or we can run the command in Milestone 0):**
   - We will create `%USERPROFILE%\venvs\andaz-se` using your installed `Python 3.10.11`.
6. **Optional Folder Rename (`andaz-se` -> `andaaz-se`):**
   - Since your currently open workspace folder is named `andaz-se`, please let me know if you want to rename that folder on disk to `andaaz-se` before we start Milestone 0 (you may need to close/reopen the workspace in your IDE after renaming).
