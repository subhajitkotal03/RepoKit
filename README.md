# RepoKit

RepoKit is a lightweight, beginner-friendly web application that analyzes any public Git repository from its URL **directly in memory** (without cloning or storing the repository on your PC) and lets you ask questions about the codebase.

It works **100% free and offline out-of-the-box** using local TF-IDF code search, and supports **automatic multi-provider AI failover** across **Groq**, **OpenRouter**, **Google Gemini**, and **NVIDIA NIM**—so if one API is busy or rate-limited, RepoKit automatically shifts to the next available provider.

## Features

- **Zero Disk Storage (In-Memory Fetching)**: Downloads the repository ZIP archive directly into RAM from free public archive URLs (GitHub, GitLab, Bitbucket, Codeberg, or direct `.zip` links)—nothing is saved on your hard drive.
- **Automatic AI Failover (`Groq -> OpenRouter -> Gemini -> NVIDIA -> Offline`)**: Tries configured free-tier providers in priority order; if one is busy (`429`), down (`5xx`), or times out, it shifts immediately to the next one, and falls back to offline code search if all APIs are unavailable.
- **Repository Overview**: View file count, line count, detected languages, entry points, dependencies, directory tree, and README preview.
- **Staged Study Questions**: Ask `"give me questions"` (or `"basic questions"`, `"advanced questions"`, `"hard questions"`) in the chat box to get tailored Basic, Advanced, and Hard questions for the repository.
- **Minimal Light UI & Source Viewer**: Clean HTML, CSS, and vanilla JavaScript frontend with formatted answers, a **Copy** button, and clickable source citations that highlight exact code lines in a built-in preview.

## Requirements

- Python 3.10 or newer

## Setup & Run (Using `.venv`)

### Windows (PowerShell)

```powershell
# 1. Create the virtual environment
python -m venv .venv

# 2. Install dependencies inside .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 3. Start the web application
.\.venv\Scripts\python.exe app.py
```

*(If PowerShell allows script execution, you can also run `.\.venv\Scripts\Activate.ps1` and then `python app.py`.)*

### macOS / Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Then open **http://127.0.0.1:5000** in your browser.

## Optional: Configure Free AI APIs (`.env`)

RepoKit works out-of-the-box in offline mode without any API keys. To enable automatic multi-provider AI answers:

1. Create a `.env` file in the project root (ignored by `.gitignore`).
2. Add your own free-tier keys in `.env` (add one, two, or more):
   - `GROQ_API_KEY=...` (default: `openai/gpt-oss-20b`)
   - `OPENROUTER_API_KEY=...` (default: `nvidia/nemotron-3-ultra-550b-a55b:free`, with automatic `openrouter/free` backup)
   - `GEMINI_API_KEY=...` (default: `gemini-3.5-flash-lite`)
   - Optional `NVIDIA_API_KEY=...` (direct NVIDIA NIM endpoint for `nvidia/nemotron-3-ultra-550b-a55b`)
   - Optionally customize the order with `AI_PROVIDER_ORDER=groq,openrouter,gemini,nvidia`
3. Restart `app.py` so it loads your `.env` keys.

## Project Structure

```text
RepoKit/
├── app.py                # Flask web server and JSON API routes
├── repo_analyzer.py      # URL validation, in-memory ZIP fetch, file & symbol indexing
├── qa_engine.py          # TF-IDF search + Groq/OpenRouter/Gemini/NVIDIA failover + offline Q&A
├── requirements.txt      # Python dependencies
├── Procfile              # Start command for cloud hosting
├── render.yaml           # Render cloud deployment blueprint
├── .gitignore            # Files/folders ignored by Git (.venv, .env, caches)
├── explain.txt           # Deep, simple-English explanation of the entire project
├── README.md             # Project guide
├── templates/
│   └── index.html        # Minimal light-themed web page
├── static/
│   ├── style.css         # Light color styles
│   ├── app.js            # Frontend fetch logic and safe answer rendering
│   ├── manifest.json     # PWA manifest (served at /manifest.json)
│   ├── sw.js             # PWA service worker (served at /sw.js)
│   ├── icon-192.png      # App icon (192x192)
│   └── icon-512.png      # App icon (512x512)
└── tests/
    └── test_app.py       # Automated unit and failover tests
```

## Deploy on Render & Export Android APK (Without Publishing `.env`)

1. Push this repository to GitHub (`.env` is excluded by `.gitignore` and never published—you can even keep the GitHub repo private).
2. Sign in to [Render](https://render.com), click **New +** → **Blueprint** (or **Web Service**), and connect your GitHub repository.
   - Render automatically detects `render.yaml` (`pip install -r requirements.txt` and `gunicorn app:app --bind 0.0.0.0:$PORT --timeout 120`).
3. In Render's private **Environment** settings, paste your API keys (`GROQ_API_KEY`, `OPENROUTER_API_KEY`, `GEMINI_API_KEY`, `NVIDIA_API_KEY`)—or leave them blank for Offline Mode.
4. Once live (`https://your-app.onrender.com`):
   - **Direct mobile install**: Open the URL in Chrome on Android and tap **Install App** / **Add to Home Screen**.
   - **Export `.apk` file**: Paste your live Render URL into [PWABuilder](https://www.pwabuilder.com) and download the Android `.apk` package. Your `.env` keys stay hidden on Render and are never bundled into the `.apk`.

## Running Tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
