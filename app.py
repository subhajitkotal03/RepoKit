import os

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request

from qa_engine import answer_question, get_ai_mode, get_configured_providers
from repo_analyzer import (
    fetch_and_analyze_repository,
    validate_repo_url,
)

load_dotenv()

app = Flask(__name__)

# In-memory store mapping repo_id -> analyzed repository dictionary.
REPOS = {}


@app.before_request
def handle_api_preflight():
    """Handle CORS preflight OPTIONS requests on /api/* routes."""
    if request.method == "OPTIONS" and request.path.startswith("/api/"):
        return ("", 204)


@app.after_request
def add_cors_headers(response):
    """Allow external/mobile frontends to call /api/* endpoints."""
    if request.path.startswith("/api/"):
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response


@app.route("/")
def index():
    """Serve the main single-page web interface."""
    return render_template("index.html")


@app.route("/manifest.json")
def manifest():
    """Serve the PWA web manifest at root scope."""
    return app.send_static_file("manifest.json")


@app.route("/sw.js")
def service_worker():
    """Serve the PWA service worker at root scope."""
    return app.send_static_file("sw.js")


@app.route("/api/health", methods=["GET"])
def health():
    """Return server status and active Q&A mode / configured AI providers."""
    return jsonify(
        {
            "status": "ok",
            "mode": get_ai_mode(),
            "providers": get_configured_providers(),
            "storage_mode": "memory-only",
        }
    )


@app.route("/api/analyze", methods=["POST"])
def analyze():
    """Fetch a public repository ZIP into memory, index its files, and return a summary."""
    payload = request.get_json(silent=True) or {}
    repo_url = payload.get("repo_url", "")

    try:
        clean_url = validate_repo_url(repo_url)
        repo_id, analysis = fetch_and_analyze_repository(clean_url)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except RuntimeError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": f"Unexpected error while analyzing repository: {exc}"}), 500

    REPOS[repo_id] = analysis

    return jsonify(
        {
            "repo_id": repo_id,
            "repo_name": analysis["repo_name"],
            "repo_url": analysis["repo_url"],
            "storage_mode": analysis["storage_mode"],
            "total_files": analysis["total_files"],
            "skipped_files": analysis["skipped_files"],
            "total_lines": analysis["total_lines"],
            "languages": analysis["languages"],
            "entry_points": analysis["entry_points"],
            "dependencies": analysis["dependencies"][:20],
            "tree": analysis["tree"],
            "readme_preview": analysis["readme"][:1500],
            "mode": get_ai_mode(),
            "providers": get_configured_providers(),
        }
    )


@app.route("/api/file", methods=["GET"])
def get_file():
    """Return lines of an indexed file from memory for the source preview viewer."""
    repo_id = (request.args.get("repo_id") or "").strip()
    rel_path = (request.args.get("path") or "").strip()

    if not repo_id or repo_id not in REPOS:
        return jsonify({"error": "Repository not found. Please analyze a repository first."}), 404

    file_contents = REPOS[repo_id].get("file_contents", {})
    if not rel_path or rel_path not in file_contents:
        return jsonify({"error": "File not found in analyzed repository."}), 404

    return jsonify({"file_path": rel_path, "lines": file_contents[rel_path].splitlines()})


@app.route("/api/ask", methods=["POST"])
def ask():
    """Answer a user question about a previously analyzed repository."""
    payload = request.get_json(silent=True) or {}
    repo_id = (payload.get("repo_id") or "").strip()
    question = payload.get("question", "")

    if not repo_id or repo_id not in REPOS:
        return jsonify({"error": "Repository not found. Please analyze a repository first."}), 404

    try:
        result = answer_question(question, REPOS[repo_id])
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": f"Could not generate answer: {exc}"}), 500

    return jsonify(result)


if __name__ == "__main__":
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "5000"))
    debug = os.getenv("FLASK_DEBUG", "true").lower() == "true"
    app.run(host=host, port=port, debug=debug)
