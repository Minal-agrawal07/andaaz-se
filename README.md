# Andaaz Se 🍲

### Some recipes are measured. Some are remembered.

**An AI-powered family recipe preservation platform that transforms spoken family cooking traditions into structured, editable and printable digital recipes—without losing the original voice, cultural expressions or memories behind them.**

Built for **AWS Winter Hacks**.

[GitHub Repository](https://github.com/Minal-agrawal07/andaaz-se) · Demo Video: Coming Soon

---

## 🌿 The Problem

Some of the most meaningful family recipes are never written down.

Grandparents and family elders often share cooking instructions verbally, switching naturally between Hindi, English and Hinglish. They describe ingredients using expressions like *thoda sa*, *ek mutthi*, and *swaad anusaar*, and explain cooking through sensory cues such as *"jab tak masala khushboo na chhod de."*

These recipes carry more than ingredients and instructions. They preserve family traditions, personal techniques, memories and stories.

However, traditional recipe formats often fail to capture this context. Audio memories can get lost, informal measurements can be misunderstood, and personal cooking tips rarely make it into written recipes.

## 💡 Our Solution

**Andaaz Se** brings family cooking traditions into a digital experience while preserving the authenticity behind them.

It transforms spoken family recipes into structured digital recipes while keeping the original voice recordings, transcripts, traditional measurements and family secrets intact.

Our approach focuses on three principles:

- **Preserve the voice:** Keep original family recordings as part of the recipe.
- **Respect the tradition:** Retain natural cooking expressions instead of inventing precise measurements.
- **Make memories usable:** Convert spoken instructions into editable recipes that can be revisited, followed and shared.

---

## ✨ Key Features

### 1. Voice Recording & Audio Upload
- Upload existing audio recordings in WAV, MP3, M4A, FLAC, OGG and WEBM formats.
- Record recipes directly through the browser microphone.
- Select automatic language detection or a preferred spoken language.

### 2. Multilingual Understanding
- Supports Hindi (`hi-IN`), Indian English (`en-IN`) and natural Hinglish.
- Handles code-switching without forcing translation into a single language.
- Preserves the original spoken expressions.

### 3. AI-Powered Recipe Extraction
- Converts spoken instructions into structured recipe data.
- Validates recipe intent before extraction.
- Uses three intent categories: `RECIPE`, `NOT_RECIPE` and `UNCERTAIN`.
- Avoids inventing missing ingredients, quantities or cooking timings.

### 4. Non-Destructive Transcript Editing
- Preserves the original raw transcript.
- Allows users to review and correct transcription errors.
- Stores corrected transcripts separately without overwriting the original.

### 5. Traditional Measurement Preservation
Recognizes and preserves expressions such as:
- Thoda sa
- Ek mutthi
- Swaad anusaar
- Zaroorat ke hisaab se
- Andaaz se
- A little
- To taste

The application does not replace these expressions with fabricated numerical quantities.

### 6. Grandma's Secret – Family Secrets & Special Tips
- Capture unique family cooking techniques and personal tips.
- Keep family secrets separate from ingredients and cooking steps.
- Display them in recipe details, Cook Mode and exported PDFs.

### 7. Family Recipe Library
- Browse saved family recipes through a card-based interface.
- Search by recipe title and contributor.
- Filter by cuisine and category.
- Revisit original recordings and corrected memories.

### 8. Recipe Photos
- Attach multiple photographs to a recipe.
- Categorize images as Final Dish, Ingredients, Spices or Other.
- Use SHA-256-based deduplication.
- Manage and remove uploaded photographs through a confirmation workflow.

### 9. First-Time Cook Mode
- Follow cooking instructions one step at a time.
- Track progress using Previous and Next controls.
- Highlight traditional cooking expressions.
- Access original voice playback and family cooking tips.

### 10. Printable Recipe Cards
- Generate A4 PDF recipe cards.
- Include ingredients, cooking instructions, family secrets and available photographs.
- Support Hindi and Hinglish text.
- Download printable recipes for offline use.

---

## 🔄 How Andaaz Se Works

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

## 🛠️ Technology Stack

| Technology | Purpose |
|---|---|
| **Amazon S3** | Private storage (`ap-south-1`, Block Public Access enabled) for audio, raw/corrected transcripts, optional photos, and recipe JSON, accessed via bounded-TTL clients and 15-minute SigV4 presigned GET URLs. |
| **AWS IAM & AWS CLI v2** | Named-profile authentication (`aws login --profile andaaz-se` via `boto3[crt]`), keeping permanent keys and secrets out of `.env` and source code. |
| **AWS Strands Agents** | AWS open-source agent framework (`strands-agents`) orchestrating recipe intent checks, extraction, traditional measurement verification, and family-secret validation synchronously via `GeminiProviderStrandsModel` and Python hook guardrails. |
| **Google Gemini (`GEMINI_API_KEY`)** | Google AI Studio REST integration for primary speech transcription (`gemini-transcribe-1`), recipe intent classification, and structured recipe JSON extraction (`gemini-3.5-flash-lite`). |
| **Faster-Whisper** | Local CPU (`int8`) speech-to-text fallback using `faster-whisper` when Gemini transcription is unavailable or rate-limited. |
| **Streamlit, ReportLab & Docker** | Web UI (`streamlit`), winter editorial theme, browser audio capture (`st.audio_input`), in-memory A4 PDF export (`reportlab`, `Pillow`), and local container packaging (`Dockerfile`, `.dockerignore`) with ECS IAM Task Role auth readiness (`uses_cloud_credential_chain()`). |

> **Note on AWS Services Not Currently Integrated:** **Amazon Bedrock**, **Amazon Transcribe**, **Amazon DynamoDB**, **AWS Lambda**, and **Amazon CloudWatch** are **not** integrated in this codebase, and **AWS IAM Identity Center** is **not** enabled (local authentication uses IAM user `aws login --profile andaaz-se`). Earlier planning notes explored Bedrock and Transcribe, which were blocked on the project's Free account plan (`NOT_AUTHORIZED` / `SubscriptionRequiredException`), and DynamoDB remains deferred. `Dockerfile` / `.dockerignore` are prepared locally for container deployment, though live ECS/ECR infrastructure is not deployed yet.

---

## 🏗️ Architecture & Data Flow

```mermaid
flowchart TD
    A["User"] --> B["Streamlit Application"]

    B --> C["Audio Upload / Microphone"]
    C --> D["Amazon S3 Private Storage"]
    C --> E["Google Gemini Transcription"]

    E --> F["Transcript Review & Correction"]
    E -.-> G["Faster-Whisper Local Fallback"]
    G --> F

    F --> H["AWS Strands Agents"]

    H --> I["Recipe Intent Validation"]
    I --> J["Structured Recipe Extraction"]
    J --> K["Traditional Measurement Verification"]
    K --> L["Family Secrets Validation"]

    L --> M["Recipe Editor"]
    M --> N["Amazon S3 Recipe Storage"]

    N --> O["Family Recipe Library"]
    O --> P["First-Time Cook Mode"]
    O --> Q["Printable A4 PDF Cards"]
```

### Private S3 Object Structure

```text
s3://<your-private-s3-bucket>/
│
├── audio/
│   └── <recipe_id>/
│       └── <sanitized_filename>
│
├── transcripts/
│   └── <recipe_id>/
│       ├── transcript.json
│       └── corrected_transcript.json
│
├── photos/
│   └── <recipe_id>/
│       └── <photo_filename>
│
└── recipes/
    └── <recipe_id>/
        └── recipe.json
```

---

## 📁 Project Structure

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
│   │   └── s3_service.py
│   │
│   ├── core/
│   │   └── prompts.py
│   │
│   ├── providers/
│   │   ├── _gemini_http.py
│   │   ├── gemini_recipe_provider.py
│   │   └── gemini_transcribe_provider.py
│   │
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

## 🚀 Getting Started

### Prerequisites

- Python 3.10 or later (Python 3.10.11 used during development).
- AWS CLI v2.
- A private Amazon S3 bucket in `ap-south-1`.
- AWS IAM Identity Center access with the required S3 permissions.
- A Google AI Studio API key.

### 1. Clone the Repository

```bash
git clone https://github.com/Minal-agrawal07/andaaz-se.git

cd andaaz-se
```

### 2. Create a Virtual Environment

**Windows PowerShell**

```powershell
python -m venv .venv

.\.venv\Scripts\Activate.ps1
```

### 3. Install Dependencies

```bash
python -m pip install -r requirements.txt
```

### 4. Configure Environment Variables

Create a local `.env` file:

```powershell
Copy-Item .env.example .env
```

Configure the required values:

```env
AWS_PROFILE=andaaz-se
AWS_REGION=ap-south-1
S3_BUCKET_NAME=your-private-s3-bucket

GEMINI_API_KEY=your-google-ai-studio-api-key
GEMINI_RECIPE_MODEL=gemini-3.5-flash-lite
GEMINI_TRANSCRIBE_MODEL=gemini-transcribe-1

LOG_LEVEL=INFO
MAX_AUDIO_SIZE_MB=25
DEFAULT_LANGUAGE_CODE=en-IN

WHISPER_MODEL_SIZE=base
WHISPER_DEVICE=cpu
WHISPER_COMPUTE_TYPE=int8
```

Use the actual model identifiers and variable names supported by your current configuration. Never commit your real `.env` file.

### 5. Configure AWS Authentication

Configure your AWS IAM Identity Center SSO profile using AWS CLI v2.

```bash
aws configure sso --profile andaaz-se
```

Authenticate:

```bash
aws sso login --profile andaaz-se
```

Verify the authenticated identity:

```bash
aws sts get-caller-identity --profile andaaz-se
```

Ensure that the profile has only the permissions required by the application.

### 6. Run the Application

```bash
streamlit run app.py
```

Open the application in your browser:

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

## 🐳 Running with Docker

Andaaz Se has been containerized and tested locally using Docker.

Once the project's Dockerfile is included in the GitHub repository:

### Build the Docker Image

```bash
docker build -t andaaz-se:local .
```

### Run the Application

```bash
docker run -p 8501:8501 andaaz-se:local
```

Open:

```text
http://localhost:8501
```

**Note:** The container also needs secure access to the configured AWS SSO profile and its cached session credentials, as well as the required environment variables. Configure these securely for your local Docker environment. Do not bake AWS credentials into the image.

---

## 🧪 Testing

The project includes automated tests for core application functionality, services, AWS integration and Streamlit interface behavior.

Run the test suite:

```bash
pytest -v
```

Tests use mocked services so that application behavior can be verified without making live AWS requests, consuming Gemini API quotas or downloading speech models.

---

## 🔐 Security & Privacy

- Amazon S3 bucket access is private, with Block Public Access enabled.
- Original audio recordings and family recipes are stored in private cloud storage.
- Audio playback and private photo access use time-limited presigned URLs.
- AWS credentials are not hardcoded into application source code.
- Local environment files are excluded from Git through `.gitignore`.
- Uploaded files are validated before processing.
- Recipe photo removal uses a confirmation workflow.
- Recipe-saving operations include cleanup for uploaded photos if subsequent JSON saving fails.

The current application is designed primarily for local, single-user use. Public multi-user deployment requires additional authentication, authorization and per-user data isolation.

---

## ⚠️ Current Limitations

- **External AI dependency:** Primary transcription and recipe extraction depend on Google AI Studio availability and API quotas.
- **Local transcription fallback:** Faster-Whisper provides a CPU-based fallback for speech transcription, but there is no second LLM fallback for recipe extraction.
- **AWS service scope:** Amazon S3 and IAM authentication are currently integrated; Bedrock and Transcribe are not enabled in this implementation.
- **Recipe library scalability:** Recipe listing retrieves JSON objects from S3 sequentially. A database-backed indexing solution could improve performance for larger collections.
- **Cook Mode audio:** Currently plays the complete original recording rather than synchronized audio for each individual step.
- **Multi-user support:** The application currently follows a local single-user workflow and requires additional access controls before public multi-user use.

---

## 🔮 Future Enhancements

- Secure multi-user accounts and family-specific recipe libraries.
- Family sharing with controlled access and permissions.
- Improved multilingual speech recognition.
- More advanced recipe organization and recommendations.
- Scalable recipe indexing and search.
- Per-step synchronized voice playback.
- Additional accessibility features.
- Public cloud deployment with secure user isolation.

---

## ❤️ Our Vision

Andaaz Se is not just about digitizing recipes.

It is about preserving the voices, traditions, little kitchen secrets and memories that make family cooking special.

Because when a recipe is passed down verbally, preserving its exact words, its अंदाज़ and the person behind it matters just as much as preserving the ingredients.

**Some recipes are measured. Some are remembered.**

---

## 👩‍💻 Project

**Project:** Andaaz Se  
**Hackathon:** AWS Winter Hacks  
**Repository:** https://github.com/Minal-agrawal07/andaaz-se

**Built with ❤️ to preserve the flavours and memories of home.**
