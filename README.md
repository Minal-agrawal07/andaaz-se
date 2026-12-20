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

1. **Record or Upload:** The user records a family recipe or uploads an existing audio file.
2. **Private Storage:** The original recording is validated and stored in Amazon S3.
3. **Transcription:** Google Gemini processes the audio, with Faster-Whisper providing a local transcription fallback.
4. **Transcript Review:** Users can review and correct the transcript while retaining the original version.
5. **Recipe Validation:** AWS Strands Agents orchestrates recipe intent validation before extraction.
6. **Structured Extraction:** The application extracts ingredients, measurements, cooking instructions and family secrets.
7. **Recipe Management:** Users can edit the recipe, attach photographs and save it.
8. **Preservation & Reuse:** Saved recipes can be explored in the Family Recipe Library, followed in Cook Mode and exported as PDF cards.

---

## 🛠️ Technology Stack

| Technology | Purpose |
|---|---|
| Python 3.10.11 | Core application and backend logic |
| Streamlit | Interactive web interface |
| Amazon S3 | Private storage for audio, transcripts, photos and recipe JSON |
| AWS IAM Identity Center | Secure AWS authentication |
| Boto3 | AWS SDK and S3 integration |
| AWS Strands Agents | Agent orchestration for recipe validation and extraction |
| Google Gemini | Primary speech transcription and structured recipe extraction |
| Faster-Whisper | Local CPU-based transcription fallback |
| ReportLab | A4 PDF recipe card generation |
| Pillow | Image processing |
| Pytest | Automated testing |
| Docker | Application containerization |

### Honest AWS Integration Scope

Andaaz Se uses AWS where it provides meaningful value to the application.

**Amazon S3**
- Stores original audio recordings.
- Stores raw and corrected transcripts.
- Stores recipe photographs and structured recipe JSON.
- Uses private bucket access and time-limited presigned URLs.

**AWS IAM Identity Center**
- Provides secure named-profile authentication.
- Avoids storing permanent AWS access keys in source code or `.env` files.

**AWS Strands Agents**
- Provides the open-source agent framework used to orchestrate recipe intent checks, structured extraction, traditional measurement verification and family-secret validation.

**Google Gemini**
- Provides the primary speech transcription and recipe extraction capabilities through Google AI Studio.

**Faster-Whisper**
- Provides local CPU-based transcription as a fallback when Gemini transcription is unavailable or rate-limited.

**Services not currently integrated:** Amazon Bedrock, Amazon Transcribe, Amazon DynamoDB, AWS Lambda and Amazon CloudWatch are not part of the current implementation. DynamoDB remains a possible future enhancement.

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
│
├── .devcontainer/
├── .streamlit/
│   └── config.toml
│
├── app.py
├── requirements.txt
├── .env.example
├── .gitignore
├── README.md
├── HANDOFF.md
├── implementation_plan.md
│
├── src/
│   ├── config.py
│   ├── logger.py
│   ├── models.py
│   │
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
│   │   ├── ai_errors.py
│   │   ├── intent_service.py
│   │   ├── library_service.py
│   │   ├── recipe_card_service.py
│   │   ├── recipe_service.py
│   │   ├── strands_recipe_orchestrator.py
│   │   └── transcription_service.py
│   │
│   └── ui/
│       ├── assets/
│       ├── cook_view.py
│       ├── editor_view.py
│       ├── home_view.py
│       ├── library_view.py
│       ├── theme.py
│       └── upload_view.py
│
└── tests/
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

```text
http://localhost:8501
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
