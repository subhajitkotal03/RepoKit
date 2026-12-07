"""
qa_engine.py

Hybrid Question & Answer engine for RepoKit:
1. Searches indexed repository chunks using TF-IDF + filename/symbol matching.
2. Automatically shifts across configured free-tier AI providers
   (Groq -> OpenRouter -> Gemini) whenever one is busy or fails.
3. Falls back to 100% offline code search if no keys are set or all APIs are busy.
"""

import math
import os
import re
from collections import Counter

import requests


STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "code", "do", "does",
    "explain", "file", "files", "for", "from", "how", "i", "in", "is", "it", "its",
    "me", "of", "on", "or", "project", "repo", "repository", "show", "tell", "that",
    "the", "this", "to", "use", "used", "using", "what", "where", "which", "who",
    "why", "with", "work", "works",
}

DEFAULT_PROVIDER_ORDER = ("groq", "openrouter", "gemini", "nvidia")

PROVIDER_DEFAULTS = {
    "groq": {
        "env_key": "GROQ_API_KEY",
        "model_env": "GROQ_MODEL",
        "default_model": "openai/gpt-oss-20b",
        "url": "https://api.groq.com/openai/v1/chat/completions",
    },
    "openrouter": {
        "env_key": "OPENROUTER_API_KEY",
        "model_env": "OPENROUTER_MODEL",
        "default_model": "nvidia/nemotron-3-ultra-550b-a55b:free",
        "url": "https://openrouter.ai/api/v1/chat/completions",
    },
    "gemini": {
        "env_key": "GEMINI_API_KEY",
        "model_env": "GEMINI_MODEL",
        "default_model": "gemini-3.5-flash-lite",
    },
    "nvidia": {
        "env_key": "NVIDIA_API_KEY",
        "model_env": "NVIDIA_MODEL",
        "default_model": "nvidia/nemotron-3-ultra-550b-a55b",
        "url": "https://integrate.api.nvidia.com/v1/chat/completions",
    },
}


def get_configured_providers() -> list[str]:
    """Return configured AI provider names in priority order."""
    raw_order = os.getenv("AI_PROVIDER_ORDER", "").strip()
    if raw_order:
        order = [p.strip().lower() for p in raw_order.split(",") if p.strip()]
    else:
        order = list(DEFAULT_PROVIDER_ORDER)

    configured = []
    for name in order:
        spec = PROVIDER_DEFAULTS.get(name)
        if spec and os.getenv(spec["env_key"], "").strip() and name not in configured:
            configured.append(name)
    return configured


def get_ai_mode() -> str:
    """Return primary active Q&A mode ('groq', 'openrouter', 'gemini', or 'offline')."""
    providers = get_configured_providers()
    return providers[0] if providers else "offline"


def tokenize(text: str) -> list[str]:
    """Convert text into lowercase search tokens without common filler words."""
    raw_tokens = re.findall(r"[a-zA-Z0-9_]{2,}", text.lower())
    filtered = [tok for tok in raw_tokens if tok not in STOP_WORDS]
    return filtered if filtered else raw_tokens


def find_relevant_chunks(question: str, repo_data: dict, top_k: int = 5) -> list[dict]:
    """Rank repository chunks by TF-IDF relevance plus filename matches."""
    chunks = repo_data.get("chunks", [])
    if not chunks:
        return []

    query_tokens = tokenize(question)
    if not query_tokens:
        return chunks[:top_k]

    doc_freq = Counter()
    chunk_tokens_list = []
    for chunk in chunks:
        combined = f"{chunk['file_path']} {chunk['text']}"
        tokens = tokenize(combined)
        chunk_tokens_list.append(tokens)
        unique_tokens = set(tokens)
        for q in set(query_tokens):
            if q in unique_tokens:
                doc_freq[q] += 1

    total_docs = len(chunks)
    scored = []

    for chunk, tokens in zip(chunks, chunk_tokens_list):
        if not tokens:
            continue
        tf_counts = Counter(tokens)
        score = 0.0
        path_lower = chunk["file_path"].lower()

        for q in query_tokens:
            if tf_counts[q] > 0:
                idf = math.log((total_docs + 1) / (doc_freq[q] + 1)) + 1.0
                score += tf_counts[q] * idf
            if q in path_lower:
                score += 2.5

        if score > 0:
            scored.append((score, chunk))

    scored.sort(key=lambda item: item[0], reverse=True)
    if scored:
        return [item[1] for item in scored[:top_k]]

    readme_chunks = [c for c in chunks if "readme" in c["file_path"].lower()]
    return (readme_chunks or chunks)[:top_k]


def _extract_readme_summary(readme: str) -> str:
    """Return the first clean paragraphs of the README."""
    if not readme.strip():
        return ""
    lines = [line.strip() for line in readme.splitlines() if line.strip()]
    cleaned = [line for line in lines if not line.startswith("![") and not line.startswith("[![")]
    return "\n".join(cleaned[:10])


def answer_offline(question: str, repo_data: dict, relevant_chunks: list[dict]) -> str:
    """Build a clear, structured answer using local repository analysis only."""
    q_lower = question.lower()
    repo_name = repo_data.get("repo_name", "this repository")
    languages = repo_data.get("languages", [])
    lang_text = ", ".join(f"{item['language']} ({item['files']})" for item in languages[:5]) or "Unknown"
    deps = repo_data.get("dependencies", [])
    entries = repo_data.get("entry_points", [])
    readme_summary = _extract_readme_summary(repo_data.get("readme", ""))

    if any(word in q_lower for word in ("what does", "about", "purpose", "summary", "overview", "describe")):
        parts = [
            f"**{repo_name}** contains **{repo_data.get('total_files', 0)}** readable files "
            f"({repo_data.get('total_lines', 0)} lines of code).",
            f"**Main languages:** {lang_text}",
        ]
        if entries:
            parts.append(f"**Entry files:** {', '.join(entries)}")
        if deps:
            parts.append(f"**Key packages:** {', '.join(deps[:12])}")
        if readme_summary:
            parts.append(f"\n**From README:**\n{readme_summary}")
        elif relevant_chunks:
            first = relevant_chunks[0]
            parts.append(
                f"\n**Key file excerpt ({first['file_path']} lines {first['start_line']}-{first['end_line']}):**\n"
                f"```\n{first['text'][:500]}\n```"
            )
        return "\n".join(parts)

    if any(word in q_lower for word in ("stack", "framework", "dependenc", "package", "librar", "language", "built with")):
        parts = [f"**Languages detected in {repo_name}:** {lang_text}"]
        if deps:
            parts.append(f"**Dependencies found ({len(deps)}):** {', '.join(deps[:25])}")
        else:
            parts.append("No standard dependency manifest (`requirements.txt`, `package.json`, `pyproject.toml`) was found.")
        if entries:
            parts.append(f"**Entry points:** {', '.join(entries)}")
        return "\n".join(parts)

    if any(word in q_lower for word in ("structure", "folder", "director", "tree", "layout", "organized", "list files")):
        return (
            f"**Directory structure of {repo_name}** ({repo_data.get('total_files', 0)} files):\n"
            f"```\n{repo_data.get('tree', '')}\n```"
        )

    if any(word in q_lower for word in ("run", "start", "install", "setup", "execute", "launch", "usage")):
        parts = []
        if entries:
            parts.append(f"**Likely entry files:** {', '.join(entries)}")
        if deps:
            parts.append(f"**Dependencies to install:** {', '.join(deps[:15])}")
        if readme_summary:
            parts.append(f"**README guidance:**\n{repo_data.get('readme', '')[:1200]}")
        elif relevant_chunks:
            first = relevant_chunks[0]
            parts.append(
                f"**Relevant snippet ({first['file_path']}):**\n```\n{first['text'][:600]}\n```"
            )
        else:
            parts.append("No README setup instructions were found. Check the entry files listed above.")
        return "\n\n".join(parts)

    query_tokens = tokenize(question)
    matching_symbols = [
        sym for sym in repo_data.get("symbols", [])
        if any(tok in sym["name"].lower() or tok in sym["file_path"].lower() for tok in query_tokens)
    ]

    parts = []
    if matching_symbols:
        sym_lines = [
            f"- `{s['signature']}` in `{s['file_path']}` (line {s['line']})"
            for s in matching_symbols[:6]
        ]
        parts.append("**Matching functions / classes:**\n" + "\n".join(sym_lines))

    if relevant_chunks:
        parts.append("**Most relevant code sections found:**")
        for chunk in relevant_chunks[:3]:
            snippet = "\n".join(chunk["text"].splitlines()[:18])
            parts.append(
                f"From `{chunk['file_path']}` (lines {chunk['start_line']}-{chunk['end_line']}):\n"
                f"```\n{snippet}\n```"
            )
    else:
        parts.append(
            f"I could not find an exact match for your question in **{repo_name}**. "
            "Try mentioning a specific file name, function name, or feature."
        )

    return "\n\n".join(parts)


def _build_ai_prompt(question: str, repo_data: dict, relevant_chunks: list[dict]) -> str:
    """Create a concise context prompt for AI providers."""
    lang_text = ", ".join(
        f"{item['language']} ({item['files']})" for item in repo_data.get("languages", [])[:6]
    )
    deps_text = ", ".join(repo_data.get("dependencies", [])[:25]) or "None detected"
    readme_preview = repo_data.get("readme", "")[:1500] or "No README found."

    snippets = [
        f"--- File: {chunk['file_path']} (lines {chunk['start_line']}-{chunk['end_line']}) ---\n{chunk['text']}"
        for chunk in relevant_chunks
    ]
    context_block = "\n\n".join(snippets)

    return (
        "You are RepoKit, a helpful assistant that answers questions about a Git repository.\n"
        "Answer clearly in simple English using ONLY the repository context below. "
        "Mention exact file paths when helpful. If something is not shown, say so honestly.\n\n"
        f"Repository Name: {repo_data.get('repo_name')}\n"
        f"Total Files: {repo_data.get('total_files')} | Total Lines: {repo_data.get('total_lines')}\n"
        f"Languages: {lang_text}\n"
        f"Dependencies: {deps_text}\n"
        f"Entry Points: {', '.join(repo_data.get('entry_points', [])) or 'Not detected'}\n\n"
        f"Directory Tree:\n{repo_data.get('tree', '')[:1800]}\n\n"
        f"README Preview:\n{readme_preview}\n\n"
        f"Relevant Code Snippets:\n{context_block}\n\n"
        f"User Question: {question}"
    )


def _call_openai_compatible(url: str, api_key: str, model: str, prompt: str, extra_headers: dict | None = None) -> str:
    """Call an OpenAI-compatible chat completions endpoint (Groq, OpenRouter, etc.)."""
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    if extra_headers:
        headers.update(extra_headers)

    response = requests.post(
        url,
        headers=headers,
        json={
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.2,
        },
        timeout=25,
    )
    response.raise_for_status()
    data = response.json()
    text = data["choices"][0]["message"]["content"].strip()
    if not text:
        raise ValueError("Provider returned an empty response.")
    return text


def answer_with_groq(prompt: str, api_key: str) -> str:
    """Send prompt to Groq's fast OpenAI-compatible API."""
    spec = PROVIDER_DEFAULTS["groq"]
    model = os.getenv(spec["model_env"], "").strip() or spec["default_model"]
    return _call_openai_compatible(spec["url"], api_key, model, prompt)


def answer_with_openrouter(prompt: str, api_key: str) -> str:
    """Send prompt to OpenRouter (defaults to NVIDIA Nemotron 3 Ultra 550B free, with openrouter/free backup)."""
    spec = PROVIDER_DEFAULTS["openrouter"]
    primary_model = os.getenv(spec["model_env"], "").strip() or spec["default_model"]
    candidates = [primary_model]
    if primary_model != "openrouter/free":
        candidates.append("openrouter/free")

    headers = {"HTTP-Referer": "http://127.0.0.1:5000", "X-Title": "RepoKit"}
    last_error = None
    for model in candidates:
        try:
            return _call_openai_compatible(
                spec["url"], api_key, model, prompt, extra_headers=headers
            )
        except Exception as exc:
            last_error = exc
    raise last_error


def answer_with_nvidia(prompt: str, api_key: str) -> str:
    """Send prompt directly to NVIDIA NIM API (Nemotron 3 Ultra 550B)."""
    spec = PROVIDER_DEFAULTS["nvidia"]
    model = os.getenv(spec["model_env"], "").strip() or spec["default_model"]
    return _call_openai_compatible(spec["url"], api_key, model, prompt)


def answer_with_gemini(prompt: str, api_key: str) -> str:
    """Send prompt to Google Gemini REST API."""
    spec = PROVIDER_DEFAULTS["gemini"]
    model = os.getenv(spec["model_env"], "").strip() or spec["default_model"]
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    response = requests.post(
        url,
        json={"contents": [{"parts": [{"text": prompt}]}]},
        timeout=25,
    )
    response.raise_for_status()
    data = response.json()
    text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
    if not text:
        raise ValueError("Gemini returned an empty response.")
    return text


PROVIDER_CALLERS = {
    "groq": answer_with_groq,
    "openrouter": answer_with_openrouter,
    "gemini": answer_with_gemini,
    "nvidia": answer_with_nvidia,
}


def _detect_question_stage(question: str) -> str | None:
    """Return 'basic', 'advanced', 'hard', or 'all' when user asks for repo questions."""
    q = (question or "").strip().lower()
    if "question" not in q:
        return None
    if not (
        re.search(r"\b(give|generate|suggest|create|make|list|show|ask)\b", q)
        or re.match(r"^(basic|advance|advanced|hard|practice|interview)\s+questions?\b", q)
    ):
        return None
    has_basic = "basic" in q or "easy" in q or "beginner" in q
    has_adv = "advance" in q or "intermediate" in q
    has_hard = "hard" in q or "expert" in q
    if has_basic and not (has_adv or has_hard):
        return "basic"
    if has_adv and not (has_basic or has_hard):
        return "advanced"
    if has_hard and not (has_basic or has_adv):
        return "hard"
    return "all"


def _offline_staged_questions(repo_data: dict, stage: str) -> str:
    """Build concise repo-specific Basic, Advanced, and Hard questions offline."""
    name = repo_data.get("repo_name", "this repository")
    files = repo_data.get("files", [])
    entries = repo_data.get("entry_points", [])
    deps = repo_data.get("dependencies", [])
    symbols = repo_data.get("symbols", [])
    main_file = entries[0] if entries else (files[0] if files else "the main file")
    other_file = next((f for f in files if f != main_file and "readme" not in f.lower()), main_file)
    sym_a = symbols[0] if symbols else None
    sym_b = symbols[1] if len(symbols) > 1 else sym_a

    stages = {
        "basic": [
            f"What is the main purpose of {name}?",
            f"What languages and dependencies does {name} use?",
            f"How do I install and run {name} starting from `{main_file}`?",
        ],
        "advanced": [
            f"How does `{sym_a['name']}` in `{sym_a['file_path']}` work?" if sym_a else f"How are files structured around `{main_file}`?",
            f"How do `{main_file}` and `{other_file}` interact?" if other_file != main_file else f"How are errors or config handled in `{main_file}`?",
            f"How does {name} use `{deps[0]}`?" if deps else f"Trace the main execution flow inside `{main_file}`.",
        ],
        "hard": [
            f"What edge cases or bottlenecks could break `{sym_b['name']}` (`{sym_b['file_path']}`)?" if sym_b else f"What edge cases or failure modes exist in `{main_file}`?",
            f"Trace the end-to-end data flow in {name} and highlight potential security or scaling risks.",
            f"What would you refactor first in `{other_file}` to improve reliability and maintainability?",
        ],
    }
    keys = [stage] if stage in stages else ["basic", "advanced", "hard"]
    return "\n\n".join(
        f"**{k.title()} Questions**\n" + "\n".join(f"{i}. {q}" for i, q in enumerate(stages[k], 1))
        for k in keys
    )


def _staged_questions_prompt(repo_data: dict, stage: str) -> str:
    """Build a focused prompt asking AI for Basic, Advanced, and Hard repo questions."""
    symbols = "\n".join(f"- {s['signature']} ({s['file_path']}:{s['line']})" for s in repo_data.get("symbols", [])[:20]) or "None"
    stage_note = f"Focus on the {stage.upper()} stage." if stage != "all" else "Group into three headings: **Basic Questions**, **Advanced Questions**, and **Hard Questions** (3 questions each)."
    return (
        "You are RepoKit. Create practical questions a developer can ask to study THIS repository.\n"
        f"{stage_note} Reference real file names or function names from the context below.\n\n"
        f"Repository: {repo_data.get('repo_name')}\n"
        f"Dependencies: {', '.join(repo_data.get('dependencies', [])[:20]) or 'None'}\n"
        f"Entry Points: {', '.join(repo_data.get('entry_points', [])) or 'None'}\n"
        f"Tree:\n{repo_data.get('tree', '')[:1200]}\n\nKey Symbols:\n{symbols}\n\n"
        f"README Preview:\n{repo_data.get('readme', '')[:1000]}"
    )


def answer_question(question: str, repo_data: dict) -> dict:
    """Try configured AI providers in order (shifting when busy), else answer offline."""
    clean_question = (question or "").strip()
    if not clean_question:
        raise ValueError("Please enter a question.")

    stage_req = _detect_question_stage(clean_question)
    relevant_chunks = [] if stage_req else find_relevant_chunks(clean_question, repo_data, top_k=5)
    configured = get_configured_providers()
    if configured:
        prompt = _staged_questions_prompt(repo_data, stage_req) if stage_req else _build_ai_prompt(clean_question, repo_data, relevant_chunks)
    else:
        prompt = ""

    answer_text = ""
    active_mode = "offline"
    failed_providers = []

    for provider in configured:
        api_key = os.getenv(PROVIDER_DEFAULTS[provider]["env_key"], "").strip()
        caller = PROVIDER_CALLERS[provider]
        try:
            answer_text = caller(prompt, api_key)
            active_mode = provider
            break
        except Exception:
            failed_providers.append(provider)

    note = ""
    if active_mode == "offline":
        answer_text = _offline_staged_questions(repo_data, stage_req) if stage_req else answer_offline(clean_question, repo_data, relevant_chunks)
        if failed_providers:
            note = (
                f"AI providers busy/unavailable ({', '.join(failed_providers)}); "
                "answered using offline code search."
            )
    elif failed_providers:
        note = (
            f"{', '.join(failed_providers)} busy/unavailable; "
            f"automatically shifted to {active_mode}."
        )

    sources = [
        {
            "file_path": chunk["file_path"],
            "start_line": chunk["start_line"],
            "end_line": chunk["end_line"],
        }
        for chunk in relevant_chunks[:4]
    ]

    result = {
        "answer": answer_text,
        "sources": sources,
        "mode": active_mode,
        "providers_tried": failed_providers + ([active_mode] if active_mode != "offline" else []),
    }
    if note:
        result["note"] = note
    return result
