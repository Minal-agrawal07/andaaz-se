# Andaaz Se

> *Some recipes are measured. Some are remembered.*

**Andaaz Se** is an AI-powered family recipe preservation platform built for AWS Winter Hacks. It transforms spoken audio stories from grandparents and family elders—often told naturally in Hindi, English, or mixed Hinglish with traditional measurements like *"thoda sa"*, *"ek mutthi"*, and *"swaad anusaar"*—into structured, editable, printable digital recipes while keeping the original voice recording and family memories intact.

---

## Problem & Solution

### The Problem
Traditional family recipes rarely exist as neat tablespoon-and-gram checklists. Grandparents share recipes verbally while cooking—switching mid-sentence between Hindi and English, describing cues (*"jab tak masala khushboo na chhod de"*), and measuring **by intuition (*andaaz se*)**. Those spoken stories and small kitchen secrets are easy to lose over time.

### The Solution
**Andaaz Se** preserves both the structured recipe and the authentic human memory behind it:
- Keeps the original voice recording safely stored in private cloud storage.
- Preserves raw spoken words separately from corrected notes and extracted recipes.
- Never overwrites traditional approximate expressions with fabricated numbers.
- Gives first-time cooks a step-by-step guided view alongside family tips and original voice playback.

---

## How the Application Works

1. **Record or Upload Audio:** Upload an existing voice clip (`.wav`, `.mp3`, `.m4a`, `.flac`, `.ogg`, `.webm`) or record directly in the browser using your microphone (`st.audio_input`), choosing `Auto-Detect` or a specific spoken language.
2. **Private Audio Storage:** Audio is validated locally and stored privately in **Amazon S3**, with playback served through short-lived (15-minute) presigned URLs.
3. **Speech-to-Text & Review:** Audio is transcribed into text (via Google Gemini with automatic fallback to local **Faster-Whisper**). The original raw transcript is saved separately, and users can edit and save a corrected transcript without overwriting the original.
4. **Intent Validation & Recipe Extraction (Strands Agents):** Clicking **Generate Recipe** runs an **AWS Strands Agents** workflow that validates recipe intent first (`RECIPE` / `NOT_RECIPE` / `UNCERTAIN`), extracts structured JSON without inventing missing quantities or timings, checks traditional measurements, and validates optional **Family Secrets & Special Tips**.
5. **Photos & Recipe Saving:** Users can review/edit any field, add optional family tips, attach optional categorized photos (`Final Dish`, `Ingredients`, `Spices`, `Other`), and save the final recipe JSON privately in Amazon S3 (with automatic rollback cleanup if JSON saving fails after uploading new photos).
6. **Library, Cook Mode & PDF Export:** Browse and search **My Family Recipes**, listen to the original voice recording, follow **First-Time Cook Mode** one step at a time with highlighted *andaaz* phrases, or export an A4 printable PDF recipe card.

---

## Main Features

- **Audio Upload & Direct Microphone Recording:** Unified processing for uploaded files and browser microphone recordings (`st.audio_input`).
- **Hindi, English & Hinglish Support:** Understands natural Hindi (`hi-IN`), Indian English (`en-IN`), and mixed code-switched Hinglish without forcing translation.
- **Speech-to-Text & Non-Destructive Corrections:** Stores raw transcripts (`transcript.json`) and user edits (`corrected_transcript.json`) separately.
- **AI-Powered Structured Recipe Extraction:** Uses schema-constrained JSON extraction with recipe intent gating (`RECIPE`, `NOT_RECIPE`, `UNCERTAIN`) to prevent unrelated audio or random chats from creating recipes.
- **Traditional *Andaaz-Se* Measurement Preservation:** Distinguishes exact measurements from cultural expressions (`thoda sa`, `ek mutthi`, `swaad anusaar`, `zaroorat ke hisaab se`, `andaaz se`, `a little`, `to taste`) without inventing quantities.
- **Grandma's Secret — Family Secrets & Special Tips:** Optional standalone list of family cooking cues kept separate from ingredients and steps, shown in Recipe Detail, Cook Mode, and exported PDFs when present.
- **Family Recipe Library:** Card-based catalog with search by title/contributor, cuisine and category filters, and original vs. corrected memory preservation.
- **Optional Recipe Photos:** Multi-image upload (JPEG, PNG, WebP), SHA-256 deduplication, optional categories without assuming image content, private presigned rendering, and two-step confirmed removal.
- **Printable PDF Recipe Card Export:** In-memory A4 PDF generation via ReportLab with embedded private recipe photos (when available), Hindi/Hinglish text support, non-splitting rows, and the footer *"Some recipes are measured. Some are remembered."*
- **First-Time Cook Mode:** Distraction-free single-step cooking screen with progress tracking, `Previous`/`Next` controls, highlighted traditional expressions, full-narration original voice playback, and separate Family Secrets display.
- **Safe Single-Recipe Deletion:** Two-step confirmed **Delete Recipe** flow in Recipe Detail that validates strict per-recipe key ownership before removing only that recipe's JSON, audio, transcripts, and photos from S3 (keeping `recipe.json` intact and reporting removed vs. remaining items if a partial failure occurs).
- **Strands Agents Orchestration:** Coordinates intent validation, recipe extraction, traditional quantity verification, and family-secret validation under strict Python guardrails and bounded loop limits.

---

## Technology Stack & Honest Integration Scope

| Component | Role in Andaaz Se |
|---|---|
| **Amazon S3** | Private storage (`ap-south-1`, Block Public Access enabled) for audio, raw/corrected transcripts, optional photos, and recipe JSON, accessed via bounded-TTL clients and 15-minute SigV4 presigned GET URLs. |
| **AWS IAM & AWS CLI v2** | Named-profile authentication (`aws login --profile andaaz-se` via `boto3[crt]`), keeping permanent keys and secrets out of `.env` and source code. |
| **AWS Strands Agents** | AWS open-source agent framework (`strands-agents`) orchestrating recipe intent checks, extraction, traditional measurement verification, and family-secret validation synchronously via `GeminiProviderStrandsModel` and Python hook guardrails. |
| **Google Gemini (`GEMINI_API_KEY`)** | Google AI Studio REST integration for primary speech transcription (`gemini-transcribe-1`), recipe intent classification, and structured recipe JSON extraction (`gemini-3.5-flash-lite`). |
| **Faster-Whisper** | Local CPU (`int8`) speech-to-text fallback using `faster-whisper` when Gemini transcription is unavailable or rate-limited. |
| **Streamlit, ReportLab & Docker** | Web UI (`streamlit`), winter editorial theme, browser audio capture (`st.audio_input`), in-memory A4 PDF export (`reportlab`, `Pillow`), and local container packaging (`Dockerfile`, `.dockerignore`) with ECS IAM Task Role auth readiness (`uses_cloud_credential_chain()`). |

> **Note on AWS Services Not Currently Integrated:** **Amazon Bedrock**, **Amazon Transcribe**, **Amazon DynamoDB**, **AWS Lambda**, and **Amazon CloudWatch** are **not** integrated in this codebase, and **AWS IAM Identity Center** is **not** enabled (local authentication uses IAM user `aws login --profile andaaz-se`). Earlier planning notes explored Bedrock and Transcribe, which were blocked on the project's Free account plan (`NOT_AUTHORIZED` / `SubscriptionRequiredException`), and DynamoDB remains deferred. `Dockerfile` / `.dockerignore` are prepared locally for container deployment, though live ECS/ECR infrastructure is not deployed yet.

---

## Architecture & Data Flow

```mermaid
flowchart LR
    UI["Streamlit UI (Home / Upload / Editor / Library / Cook Mode)"]
    S3["Amazon S3 Private Bucket (ap-south-1)"]
    GT["Google AI Studio: gemini-transcribe-1"]
    FW["Local CPU Fallback: Faster-Whisper"]
    STRANDS["AWS Strands Agents Orchestrator (4 Tools + Python Guardrails)"]
    GR["Google AI Studio: gemini-3.5-flash-lite"]
    PDF["ReportLab A4 PDF (In-Memory Browser Download)"]

    UI -->|"Audio, Transcripts, Photos & Recipe JSON"| S3
    UI -->|"Primary Transcription"| GT
    UI -.->|"Automatic Fallback"| FW
    UI -->|"Recipe Validation & Extraction"| STRANDS
    STRANDS -->|"Intent & Structured JSON via Gemini Provider"| GR
    S3 -->|"15-min Presigned URLs & Private Photo Bytes"| UI
    UI --> PDF
```

### Private S3 Object Layout

```text
s3://<your-private-s3-bucket>/
├── audio/<recipe_id>/<sanitized_filename>
├── transcripts/<recipe_id>/transcript.json
├── transcripts/<recipe_id>/corrected_transcript.json
├── photos/<recipe_id>/<stem>_<8hex>.<ext>
└── recipes/<recipe_id>/recipe.json
```

---

## Project Folder Structure

```text
andaaz-se/
├── .dockerignore                         # Docker build exclusions (.env, caches, tests, docs)
├── .env.example                          # Placeholder environment config (safe for Git)
├── .gitignore                            # Excludes .env, caches, logs, media & PDFs
├── .streamlit/
│   └── config.toml                       # Light editorial Streamlit theme settings
├── app.py                                # Streamlit application entry point
├── Dockerfile                            # Python 3.11 container image with Hindi PDF fonts
├── implementation_plan.md                # Initial 4-day architecture plan
├── HANDOFF.md                            # Engineering milestone log
├── README.md                             # Project documentation
├── requirements.txt                      # Python 3.10.11 / 3.11-compatible dependencies
├── src/
│   ├── config.py                         # Environment loader & Boto3 profile / IAM role session helper
│   ├── logger.py                         # Rerun-safe centralized logging
│   ├── models.py                         # Recipe, RecipeIngredient & traditional measurement checks
│   ├── aws/
│   │   └── s3_service.py                 # Private S3 storage, caching, retries & typed errors
│   ├── core/
│   │   └── prompts.py                    # Recipe extraction & intent validation prompts
│   ├── providers/
│   │   ├── _gemini_http.py               # Shared REST error classifier & bounded backoff retry
│   │   ├── gemini_recipe_provider.py     # Structured Gemini recipe & intent provider
│   │   └── gemini_transcribe_provider.py # Gemini prerecorded audio transcription adapter
│   ├── services/
│   │   ├── ai_errors.py                  # Typed AI auth, rate-limit, quota & fallback errors
│   │   ├── intent_service.py             # RECIPE / NOT_RECIPE / UNCERTAIN classifier service
│   │   ├── library_service.py            # S3 recipe retrieval, filtering, memory loader & safe deletion
│   │   ├── recipe_card_service.py        # In-memory ReportLab A4 PDF recipe card generator
│   │   ├── recipe_service.py             # Provider-independent recipe extraction & payload builder
│   │   ├── strands_recipe_orchestrator.py # Strands Agents @tool workflow + custom Model adapter
│   │   └── transcription_service.py      # Faster-Whisper & FallbackTranscriptionService
│   └── ui/
│       ├── assets/winter_kitchen_hero.jpg # Bundled homepage hero illustration
│       ├── cook_view.py                  # First-Time Cook Mode UI & phrase highlighting
│       ├── editor_view.py                # Recipe editor, family secrets, photo manager & rollback
│       ├── home_view.py                  # Editorial homepage hero view
│       ├── library_view.py               # Recipe library grid, detail view, PDF export & safe delete
│       ├── theme.py                      # Editorial winter palette, typography & CSS snowfall
│       └── upload_view.py                # File upload, mic recording & transcript editor
└── tests/                                # 22 test modules (203 offline mocked unit & AppTest tests)
```

---

## Local Installation & Setup

### Prerequisites
- **Python 3.10.11** (or Python `>=3.10`)
- **AWS CLI v2** configured for your account
- A **private Amazon S3 bucket** in `ap-south-1` with **Block all public access** enabled
- A **Google AI Studio API key** (`GEMINI_API_KEY`)

### 1. Create a Virtual Environment & Install Dependencies
*(If your repo sits inside OneDrive on Windows, placing the virtual environment outside OneDrive avoids file-sync locks.)*

```powershell
# Example using a local virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

python -m pip install -r requirements.txt
```

### 2. Configure Environment Variables
Copy `.env.example` to `.env` locally (never commit `.env` to Git):

```powershell
Copy-Item .env.example .env
```

Fill in your local `.env` using placeholders like:

```env
AWS_PROFILE=andaaz-se
AWS_REGION=ap-south-1
S3_BUCKET_NAME=<your-private-s3-bucket>
BEDROCK_MODEL_ID=

LOG_LEVEL=INFO
MAX_AUDIO_SIZE_MB=25
DEFAULT_LANGUAGE_CODE=en-IN

WHISPER_MODEL_SIZE=base
WHISPER_DEVICE=cpu
WHISPER_COMPUTE_TYPE=int8

GEMINI_API_KEY=<your-google-ai-studio-api-key>
GEMINI_RECIPE_MODEL=gemini-3.5-flash-lite
GEMINI_TRANSCRIBE_MODEL=gemini-transcribe-1
```

### 3. Authenticate with AWS CLI (No Static Keys in `.env`)
Sign in with your dedicated IAM user profile (never use Root credentials):

```powershell
aws login --profile andaaz-se
aws sts get-caller-identity --profile andaaz-se
```

Verify the returned identity shows your IAM user (`arn:aws:iam::<ACCOUNT_ID>:user/<your-iam-user>`), not `:root`.

---

## Running the Application

```powershell
streamlit run app.py
```

Open `http://127.0.0.1:8501` (or `http://localhost:8501`) in your browser.

---

## Running with Docker (Local Build Prep)

A production-ready [`Dockerfile`](Dockerfile) (Python `3.11-slim`, non-root user, Linux Devanagari/Unicode fonts for PDF export, and port `8501`) and [`.dockerignore`](.dockerignore) are included for container testing and future Amazon ECS Fargate deployment:

```powershell
docker build -t andaaz-se:local .
docker run -p 8501:8501 --env-file .env andaaz-se:local
```

> **Note:** On Amazon ECS Fargate, [`create_boto3_session()`](src/config.py) automatically uses the attached ECS IAM Task Role without static keys. When testing locally inside Docker, your Windows `aws login` session is not inside the container unless explicitly configured—use the Python virtual environment setup above for full local S3 testing.

---

## Running Tests

All **203 automated tests** (across **22 test modules**) run **offline using mocks** (no AWS charges, no live Gemini API calls, and no model downloads):

```powershell
pytest -v
```

---

## Current Limitations

- **External AI Dependency:** Live transcription (primary) and structured recipe extraction depend on Google AI Studio Free Tier (`15 RPM / 500 RPD` for `gemini-3.5-flash-lite`), though Faster-Whisper handles speech-to-text locally if Gemini is unavailable.
- **No Second LLM Fallback for Extraction:** If `GEMINI_API_KEY` quota is exhausted during recipe extraction, the app safely preserves your recording and transcript rather than silently falling back to a paid provider.
- **AWS Service Scope:** Only Amazon S3 and AWS CLI/IAM profile authentication are connected to AWS cloud infrastructure; Amazon Bedrock and Amazon Transcribe are not enabled on the current Free account plan.
- **Single-Region S3 JSON Listing:** Recipe Library listing reads recipe JSON objects sequentially from `recipes/` without a DynamoDB secondary index, which is fast for family-scale collections but would benefit from DynamoDB indexing at large scale.
- **First-Time Cook Audio Playback:** Plays the full original voice recording rather than per-step synchronized audio clips.
- **Local Single-User Session:** Designed to run locally in Streamlit (`aws login` session credentials must be refreshed periodically when they expire).
