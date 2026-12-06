"""
repo_analyzer.py

Fetches a public Git repository directly into memory (RAM) without running
`git clone` or storing any repository files on your PC:
1. Tries downloading the public ZIP archive in RAM (up to 150 MB).
2. If a GitHub repository ZIP exceeds 150 MB, automatically switches to
   GitHub's free Tree API + raw file download so binary/media files are skipped
   and only readable source code files are fetched into memory.
"""

import io
import json
import os
import re
import uuid
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, urlparse

import requests


IGNORED_DIRS = {
    ".git",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    "dist",
    "build",
    ".next",
    ".nuxt",
    "coverage",
}

IGNORED_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".svg", ".webp",
    ".mp3", ".mp4", ".wav", ".avi", ".mov", ".webm",
    ".zip", ".tar", ".gz", ".rar", ".7z",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".exe", ".dll", ".so", ".dylib", ".bin", ".pyc", ".pyo",
    ".woff", ".woff2", ".ttf", ".eot", ".lock",
    ".glb", ".gltf", ".fbx", ".obj", ".blend", ".psd",
}

EXTENSION_TO_LANGUAGE = {
    ".py": "Python",
    ".js": "JavaScript",
    ".jsx": "JavaScript (React)",
    ".ts": "TypeScript",
    ".tsx": "TypeScript (React)",
    ".html": "HTML",
    ".htm": "HTML",
    ".css": "CSS",
    ".scss": "SCSS",
    ".json": "JSON",
    ".md": "Markdown",
    ".txt": "Text",
    ".yml": "YAML",
    ".yaml": "YAML",
    ".toml": "TOML",
    ".sh": "Shell",
    ".ps1": "PowerShell",
    ".bat": "Batch",
    ".java": "Java",
    ".c": "C",
    ".cpp": "C++",
    ".h": "C/C++ Header",
    ".cs": "C#",
    ".go": "Go",
    ".rs": "Rust",
    ".rb": "Ruby",
    ".php": "PHP",
    ".sql": "SQL",
}

COMMON_ENTRY_NAMES = {
    "app.py", "main.py", "server.py", "manage.py", "cli.py",
    "index.js", "server.js", "app.js", "main.ts", "index.ts",
    "index.html", "dockerfile", "makefile",
}

MAX_FILE_BYTES = 200 * 1024           # Skip individual files larger than 200 KB.
MAX_ARCHIVE_BYTES = 150 * 1024 * 1024  # Cap single ZIP download at 150 MB in RAM.
MAX_API_FALLBACK_FILES = 120          # Max text files fetched via raw API fallback.
CHUNK_SIZE = 40
CHUNK_OVERLAP = 8


class ArchiveTooLargeError(RuntimeError):
    """Raised when a repository ZIP archive exceeds MAX_ARCHIVE_BYTES."""


def validate_repo_url(url: str) -> str:
    """Validate that the input is a safe http:// or https:// repository URL."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("Please enter a Git repository URL.")

    if cleaned.startswith("-"):
        raise ValueError("Invalid repository URL.")

    if any(ch.isspace() for ch in cleaned):
        raise ValueError("Repository URL cannot contain spaces.")

    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Please enter a valid http:// or https:// Git repository URL.")

    return cleaned


def _parse_github_parts(repo_url: str) -> tuple[str, str, str] | None:
    """Return (owner, repo, ref) if URL points to github.com, else None."""
    parsed = urlparse(repo_url)
    if "github.com" not in parsed.netloc.lower():
        return None
    path = parsed.path.rstrip("/")
    if path.endswith(".git"):
        path = path[:-4]
    parts = [p for p in path.split("/") if p]
    if len(parts) < 2:
        return None
    owner, repo = parts[0], parts[1]
    ref = "/".join(parts[3:]) if len(parts) >= 4 and parts[2] == "tree" else "HEAD"
    return owner, repo, ref


def extract_repo_name(repo_url: str) -> str:
    """Extract a clean repository name from a URL for display."""
    parsed = urlparse(repo_url)
    path = parsed.path.rstrip("/")
    if path.endswith(".git"):
        path = path[:-4]

    parts = [p for p in path.split("/") if p]
    if len(parts) >= 2 and parts[0] not in ("", "repos"):
        name = parts[1] if len(parts) >= 4 and parts[2] == "tree" else parts[-1]
    elif parts:
        name = parts[-1]
    else:
        name = "repository"

    safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", name)
    return safe_name or "repository"


def build_archive_urls(repo_url: str) -> list[str]:
    """Build free public ZIP download URLs for GitHub, GitLab, Bitbucket, and Codeberg."""
    valid_url = validate_repo_url(repo_url)
    parsed = urlparse(valid_url)
    host = parsed.netloc.lower()
    path = parsed.path.rstrip("/")

    if path.lower().endswith(".zip"):
        return [valid_url]

    if path.endswith(".git"):
        path = path[:-4]

    parts = [p for p in path.split("/") if p]

    gh = _parse_github_parts(valid_url)
    if gh:
        owner, repo, ref = gh
        if ref != "HEAD":
            return [
                f"https://github.com/{owner}/{repo}/archive/refs/heads/{ref}.zip",
                f"https://github.com/{owner}/{repo}/archive/HEAD.zip",
            ]
        return [
            f"https://github.com/{owner}/{repo}/archive/HEAD.zip",
            f"https://api.github.com/repos/{owner}/{repo}/zipball",
        ]

    if "gitlab.com" in host and len(parts) >= 2:
        project_path = quote("/".join(parts[:2]), safe="")
        return [
            f"https://gitlab.com/api/v4/projects/{project_path}/repository/archive.zip",
        ]

    if "bitbucket.org" in host and len(parts) >= 2:
        owner, repo = parts[0], parts[1]
        return [
            f"https://bitbucket.org/{owner}/{repo}/get/HEAD.zip",
        ]

    if "codeberg.org" in host and len(parts) >= 2:
        owner, repo = parts[0], parts[1]
        return [
            f"https://codeberg.org/{owner}/{repo}/archive/main.zip",
            f"https://codeberg.org/{owner}/{repo}/archive/master.zip",
        ]

    raise ValueError(
        "Unsupported repository host. Please use a public GitHub, GitLab, Bitbucket, Codeberg, or direct .zip URL."
    )


def fetch_repository_zip(repo_url: str) -> tuple[str, bytes]:
    """Download the repository ZIP archive directly into RAM without saving to disk."""
    archive_urls = build_archive_urls(repo_url)
    headers = {"User-Agent": "RepoKit/1.0"}
    last_error = "Could not download repository archive."

    for candidate_url in archive_urls:
        try:
            with requests.get(candidate_url, headers=headers, stream=True, timeout=45) as resp:
                if resp.status_code == 404:
                    last_error = "Repository not found or it is private (404)."
                    continue
                if resp.status_code == 403:
                    last_error = "Access denied or rate limit reached (403)."
                    continue
                resp.raise_for_status()

                content_len = resp.headers.get("Content-Length")
                if content_len and content_len.isdigit() and int(content_len) > MAX_ARCHIVE_BYTES:
                    raise ArchiveTooLargeError(
                        "Repository archive exceeds the 150 MB in-memory limit."
                    )

                buffer = io.BytesIO()
                total_bytes = 0
                for chunk in resp.iter_content(chunk_size=64 * 1024):
                    if not chunk:
                        continue
                    total_bytes += len(chunk)
                    if total_bytes > MAX_ARCHIVE_BYTES:
                        raise ArchiveTooLargeError(
                            "Repository archive exceeds the 150 MB in-memory limit."
                        )
                    buffer.write(chunk)

                zip_bytes = buffer.getvalue()
                if zipfile.is_zipfile(io.BytesIO(zip_bytes)):
                    return uuid.uuid4().hex[:8], zip_bytes
                last_error = "Downloaded response was not a valid ZIP archive."
        except RuntimeError:
            raise
        except requests.RequestException as exc:
            last_error = f"Network error while fetching repository: {exc}"

    raise RuntimeError(last_error)


def build_tree_text(rel_paths: list[str], max_lines: int = 120) -> str:
    """Build a simple indented directory tree string from sorted relative paths."""
    if not rel_paths:
        return "(empty repository)"

    lines = []
    seen_dirs = set()

    for rel_path in rel_paths:
        parts = rel_path.split("/")
        for depth in range(len(parts) - 1):
            dir_key = "/".join(parts[: depth + 1])
            if dir_key not in seen_dirs:
                seen_dirs.add(dir_key)
                indent = "  " * depth
                lines.append(f"{indent}{parts[depth]}/")
        indent = "  " * (len(parts) - 1)
        lines.append(f"{indent}{parts[-1]}")

        if len(lines) >= max_lines:
            lines.append("... (tree truncated for readability)")
            break

    return "\n".join(lines)


def split_into_chunks(file_path: str, content: str, start_id: int) -> list[dict]:
    """Split file text into overlapping line chunks for accurate search & citations."""
    lines = content.splitlines()
    if not lines:
        return []

    chunks = []
    step = max(1, CHUNK_SIZE - CHUNK_OVERLAP)
    chunk_id = start_id

    for idx in range(0, len(lines), step):
        slice_lines = lines[idx : idx + CHUNK_SIZE]
        text = "\n".join(slice_lines).strip()
        if text:
            chunks.append(
                {
                    "id": chunk_id,
                    "file_path": file_path,
                    "start_line": idx + 1,
                    "end_line": idx + len(slice_lines),
                    "text": text,
                }
            )
            chunk_id += 1
        if idx + CHUNK_SIZE >= len(lines):
            break

    return chunks


def extract_symbols(file_path: str, content: str) -> list[dict]:
    """Find top-level functions and classes to help answer structural questions."""
    symbols = []
    patterns = (
        r"^(?:async\s+)?def\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*\(",
        r"^class\s+([a-zA-Z_][a-zA-Z0-9_]*)",
        r"^(?:export\s+)?(?:async\s+)?function\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*\(",
    )
    compiled = [re.compile(p) for p in patterns]

    for line_no, line in enumerate(content.splitlines(), start=1):
        stripped = line.strip()
        for regex in compiled:
            match = regex.match(stripped)
            if match:
                symbols.append(
                    {
                        "name": match.group(1),
                        "signature": stripped[:100],
                        "file_path": file_path,
                        "line": line_no,
                    }
                )
                break
    return symbols


def parse_dependencies(rel_path: str, content: str) -> list[str]:
    """Extract package names from common dependency files."""
    lower_name = os.path.basename(rel_path).lower()
    deps = []

    if lower_name == "requirements.txt":
        for line in content.splitlines():
            clean = line.strip()
            if clean and not clean.startswith("#") and not clean.startswith("-"):
                pkg = re.split(r"[=<>!~;\s]+", clean)[0]
                if pkg:
                    deps.append(pkg)

    elif lower_name == "package.json":
        try:
            data = json.loads(content)
            for section in ("dependencies", "devDependencies"):
                if isinstance(data.get(section), dict):
                    deps.extend(data[section].keys())
        except json.JSONDecodeError:
            pass

    elif lower_name == "pyproject.toml":
        in_deps = False
        for line in content.splitlines():
            stripped = line.strip()
            if stripped.startswith("dependencies") and "[" in stripped:
                in_deps = True
                continue
            if in_deps:
                if "]" in stripped:
                    in_deps = False
                    continue
                pkg = stripped.strip('",\' ')
                pkg = re.split(r"[=<>!~;\s]+", pkg)[0]
                if pkg:
                    deps.append(pkg)

    return deps


def _strip_archive_root(raw_path: str, shared_root: str | None) -> str:
    """Remove the top-level wrapper folder added inside GitHub/GitLab ZIP archives."""
    clean = raw_path.replace("\\", "/").strip("/")
    if shared_root and clean.startswith(shared_root + "/"):
        return clean[len(shared_root) + 1 :]
    return clean


def _should_skip_path(rel_path: str) -> bool:
    """Return True if any directory segment or file extension should be skipped."""
    parts = [p for p in rel_path.split("/") if p]
    if not parts:
        return True
    if any(part in IGNORED_DIRS for part in parts[:-1]):
        return True
    ext = os.path.splitext(parts[-1])[1].lower()
    return ext in IGNORED_EXTENSIONS


def _index_text_files(
    file_entries: list[tuple[str, str]],
    repo_name: str,
    repo_url: str,
    skipped_files: int = 0,
    tree_paths: list[str] | None = None,
) -> dict:
    """Build the full repository summary, tree, symbols, and chunks from (path, text) pairs."""
    rel_files = []
    language_counts = Counter()
    total_lines = 0
    readme_content = ""
    dependencies = []
    entry_points = []
    chunks = []
    symbols = []
    next_chunk_id = 1

    for rel_path, content in sorted(file_entries, key=lambda item: item[0]):
        filename = rel_path.split("/")[-1]
        ext = os.path.splitext(filename)[1].lower()

        rel_files.append(rel_path)
        total_lines += len(content.splitlines())

        lang = EXTENSION_TO_LANGUAGE.get(ext, ext.lstrip(".").upper() or "Other")
        language_counts[lang] += 1

        lower_base = filename.lower()
        if lower_base.startswith("readme") and not readme_content:
            readme_content = content[:4000]

        if lower_base in COMMON_ENTRY_NAMES and rel_path.count("/") <= 1:
            entry_points.append(rel_path)

        dependencies.extend(parse_dependencies(rel_path, content))
        symbols.extend(extract_symbols(rel_path, content))

        file_chunks = split_into_chunks(rel_path, content, next_chunk_id)
        chunks.extend(file_chunks)
        next_chunk_id += len(file_chunks)

    unique_deps = list(dict.fromkeys(dependencies))
    top_languages = [
        {"language": lang, "files": count}
        for lang, count in language_counts.most_common(8)
    ]

    return {
        "repo_name": repo_name or "repository",
        "repo_url": repo_url,
        "storage_mode": "memory-only",
        "total_files": len(rel_files),
        "skipped_files": skipped_files,
        "total_lines": total_lines,
        "languages": top_languages,
        "files": rel_files,
        "tree": build_tree_text(sorted(tree_paths or rel_files)),
        "readme": readme_content,
        "dependencies": unique_deps[:50],
        "entry_points": entry_points,
        "symbols": symbols[:250],
        "chunks": chunks,
    }


def analyze_zip_bytes(zip_bytes: bytes, repo_name: str = "", repo_url: str = "") -> dict:
    """Read and index all readable text files from an in-memory ZIP archive."""
    text_entries = []
    skipped_files = 0

    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        file_infos = sorted(
            (info for info in zf.infolist() if not info.is_dir()),
            key=lambda info: info.filename,
        )

        top_folders = {
            info.filename.replace("\\", "/").strip("/").split("/")[0]
            for info in file_infos
            if "/" in info.filename.replace("\\", "/").strip("/")
        }
        shared_root = next(iter(top_folders)) if len(top_folders) == 1 else None

        for info in file_infos:
            rel_path = _strip_archive_root(info.filename, shared_root)
            if _should_skip_path(rel_path) or info.file_size > MAX_FILE_BYTES:
                skipped_files += 1
                continue

            raw_bytes = zf.read(info.filename)
            if b"\x00" in raw_bytes[:2048]:
                skipped_files += 1
                continue

            text_entries.append((rel_path, raw_bytes.decode("utf-8", errors="replace")))

    return _index_text_files(
        text_entries,
        repo_name=repo_name,
        repo_url=repo_url,
        skipped_files=skipped_files,
    )


def _priority_score(path: str) -> tuple[int, int, str]:
    """Rank important files (README, package manifests, entry points, shallow code) first."""
    lower = path.lower()
    base = lower.split("/")[-1]
    if base.startswith("readme"):
        return (0, path.count("/"), path)
    if base in ("package.json", "requirements.txt", "pyproject.toml"):
        return (1, path.count("/"), path)
    if base in COMMON_ENTRY_NAMES:
        return (2, path.count("/"), path)
    return (3, path.count("/"), path)


def analyze_github_via_api(repo_url: str) -> tuple[str, dict]:
    """Fetch only text/code files from a huge GitHub repo using Tree + raw URLs in memory."""
    gh = _parse_github_parts(repo_url)
    if not gh:
        raise RuntimeError("Repository archive exceeds 150 MB and API fallback only supports GitHub.")

    owner, repo, ref = gh
    headers = {"User-Agent": "RepoKit/1.0"}
    tree_url = f"https://api.github.com/repos/{owner}/{repo}/git/trees/{quote(ref, safe='')}?recursive=1"
    resp = requests.get(tree_url, headers=headers, timeout=30)
    if resp.status_code == 404:
        raise RuntimeError("Repository not found or it is private (404).")
    if resp.status_code == 403:
        raise RuntimeError("GitHub API rate limit reached while reading repository file list.")
    resp.raise_for_status()

    tree_items = resp.json().get("tree", [])
    candidate_paths = []
    all_tree_paths = []
    skipped_files = 0

    for item in tree_items:
        if item.get("type") != "blob":
            continue
        path = item.get("path", "")
        size = item.get("size", 0)
        if _should_skip_path(path):
            skipped_files += 1
            continue
        all_tree_paths.append(path)
        if size > MAX_FILE_BYTES:
            skipped_files += 1
            continue
        candidate_paths.append(path)

    candidate_paths.sort(key=_priority_score)
    selected_paths = candidate_paths[:MAX_API_FALLBACK_FILES]
    skipped_files += max(0, len(candidate_paths) - len(selected_paths))

    def download_one(path: str) -> tuple[str, str] | None:
        raw_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{quote(path, safe='/')}"
        try:
            r = requests.get(raw_url, headers=headers, timeout=15)
            if not r.ok or b"\x00" in r.content[:2048]:
                return None
            return (path, r.content.decode("utf-8", errors="replace"))
        except requests.RequestException:
            return None

    text_entries = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for result in pool.map(download_one, selected_paths):
            if result is not None:
                text_entries.append(result)
            else:
                skipped_files += 1

    analysis = _index_text_files(
        text_entries,
        repo_name=extract_repo_name(repo_url),
        repo_url=repo_url,
        skipped_files=skipped_files,
        tree_paths=all_tree_paths,
    )
    return uuid.uuid4().hex[:8], analysis


def fetch_and_analyze_repository(repo_url: str) -> tuple[str, dict]:
    """Fetch and analyze a repository in memory, using API fallback for huge GitHub repos."""
    clean_url = validate_repo_url(repo_url)
    try:
        repo_id, zip_bytes = fetch_repository_zip(clean_url)
        repo_name = extract_repo_name(clean_url)
        return repo_id, analyze_zip_bytes(zip_bytes, repo_name=repo_name, repo_url=clean_url)
    except ArchiveTooLargeError:
        return analyze_github_via_api(clean_url)
