import io
import os
import unittest
import zipfile
from unittest.mock import patch

import app as repokit_app
from qa_engine import (
    _detect_question_stage,
    answer_question,
    answer_with_openrouter,
    find_relevant_chunks,
    get_configured_providers,
)
from repo_analyzer import (
    ArchiveTooLargeError,
    analyze_zip_bytes,
    build_archive_urls,
    extract_repo_name,
    fetch_and_analyze_repository,
    validate_repo_url,
)


OFFLINE_ENV = {
    "GROQ_API_KEY": "",
    "OPENROUTER_API_KEY": "",
    "GEMINI_API_KEY": "",
    "NVIDIA_API_KEY": "",
}


def make_sample_zip() -> bytes:
    """Create an in-memory ZIP archive mimicking a GitHub repository download."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "DemoApp-main/README.md",
            "# DemoApp\n\nDemoApp is a tiny calculator API written in Python.\n",
        )
        zf.writestr(
            "DemoApp-main/requirements.txt",
            "flask==3.0.0\nrequests>=2.31.0\n",
        )
        zf.writestr(
            "DemoApp-main/app.py",
            (
                "def calculate_tax(amount, rate=0.1):\n"
                '    """Return tax amount for a subtotal."""\n'
                "    return amount * rate\n\n"
                "def main():\n"
                "    print(calculate_tax(100))\n"
            ),
        )
        zf.writestr("DemoApp-main/.git/HEAD", "ref: refs/heads/main\n")
        zf.writestr("DemoApp-main/logo.png", b"\x89PNG\r\n\x1a\n\x00\x00")
    return buf.getvalue()


class RepoKitTests(unittest.TestCase):
    def setUp(self):
        self.sample_zip = make_sample_zip()
        repokit_app.REPOS.clear()
        self.client = repokit_app.app.test_client()

    def test_validate_and_archive_urls(self):
        self.assertEqual(
            validate_repo_url("  https://github.com/pallets/click.git  "),
            "https://github.com/pallets/click.git",
        )
        self.assertEqual(extract_repo_name("https://github.com/pallets/click.git"), "click")

        gh_urls = build_archive_urls("https://github.com/pallets/click")
        self.assertIn("https://github.com/pallets/click/archive/HEAD.zip", gh_urls)

        gl_urls = build_archive_urls("https://gitlab.com/group/myproj")
        self.assertIn("gitlab.com/api/v4/projects/group%2Fmyproj/repository/archive.zip", gl_urls[0])

        with self.assertRaises(ValueError):
            validate_repo_url("")
        with self.assertRaises(ValueError):
            validate_repo_url("ftp://example.com/repo.git")
        with self.assertRaises(ValueError):
            validate_repo_url("--upload-pack=bad")
        with self.assertRaises(ValueError):
            validate_repo_url("https://github.com/user/my repo")

    def test_analyze_zip_bytes_in_memory_skips_ignored_files(self):
        analysis = analyze_zip_bytes(
            self.sample_zip,
            repo_name="DemoApp",
            repo_url="https://github.com/demo/DemoApp",
        )
        self.assertEqual(analysis["storage_mode"], "memory-only")
        self.assertEqual(analysis["total_files"], 3)
        self.assertNotIn(".git/HEAD", analysis["files"])
        self.assertNotIn("logo.png", analysis["files"])
        self.assertIn("flask", analysis["dependencies"])
        self.assertIn("requests", analysis["dependencies"])
        self.assertIn("app.py", analysis["entry_points"])
        self.assertTrue(any(s["name"] == "calculate_tax" for s in analysis["symbols"]))
        self.assertGreaterEqual(len(analysis["chunks"]), 3)

    def test_offline_qa_answers_questions_with_sources(self):
        analysis = analyze_zip_bytes(self.sample_zip, repo_name="DemoApp")
        chunks = find_relevant_chunks("How does calculate_tax work?", analysis)
        self.assertEqual(chunks[0]["file_path"], "app.py")

        with patch.dict(os.environ, OFFLINE_ENV):
            res_overview = answer_question("What does this project do?", analysis)
            self.assertEqual(res_overview["mode"], "offline")
            self.assertIn("DemoApp", res_overview["answer"])

            res_stack = answer_question("What is the tech stack?", analysis)
            self.assertIn("flask", res_stack["answer"])

            res_code = answer_question("Explain calculate_tax", analysis)
            self.assertIn("calculate_tax", res_code["answer"])
            self.assertTrue(any(s["file_path"] == "app.py" for s in res_code["sources"]))

    def test_multi_provider_failover_shifts_when_busy(self):
        analysis = analyze_zip_bytes(self.sample_zip, repo_name="DemoApp")
        env_all = {
            "GROQ_API_KEY": "g-key",
            "OPENROUTER_API_KEY": "o-key",
            "GEMINI_API_KEY": "gem-key",
            "AI_PROVIDER_ORDER": "groq,openrouter,gemini",
        }

        with patch.dict(os.environ, env_all):
            self.assertEqual(get_configured_providers(), ["groq", "openrouter", "gemini"])

            # 1) Groq is busy -> shifts to OpenRouter
            with patch.dict(
                "qa_engine.PROVIDER_CALLERS",
                {
                    "groq": lambda p, k: (_ for _ in ()).throw(RuntimeError("429 busy")),
                    "openrouter": lambda p, k: "OpenRouter answered cleanly.",
                    "gemini": lambda p, k: "Gemini answered.",
                },
            ):
                res1 = answer_question("What does this do?", analysis)
                self.assertEqual(res1["mode"], "openrouter")
                self.assertEqual(res1["answer"], "OpenRouter answered cleanly.")
                self.assertEqual(res1["providers_tried"], ["groq", "openrouter"])
                self.assertIn("shifted to openrouter", res1["note"])

            # 2) Groq and OpenRouter are busy -> shifts to Gemini
            with patch.dict(
                "qa_engine.PROVIDER_CALLERS",
                {
                    "groq": lambda p, k: (_ for _ in ()).throw(RuntimeError("429 busy")),
                    "openrouter": lambda p, k: (_ for _ in ()).throw(RuntimeError("503 busy")),
                    "gemini": lambda p, k: "Gemini answered cleanly.",
                },
            ):
                res2 = answer_question("What does this do?", analysis)
                self.assertEqual(res2["mode"], "gemini")
                self.assertEqual(res2["answer"], "Gemini answered cleanly.")
                self.assertEqual(res2["providers_tried"], ["groq", "openrouter", "gemini"])

            # 3) All AI providers busy -> falls back to Offline mode
            with patch.dict(
                "qa_engine.PROVIDER_CALLERS",
                {
                    "groq": lambda p, k: (_ for _ in ()).throw(RuntimeError("busy")),
                    "openrouter": lambda p, k: (_ for _ in ()).throw(RuntimeError("busy")),
                    "gemini": lambda p, k: (_ for _ in ()).throw(RuntimeError("busy")),
                },
            ):
                res3 = answer_question("What does this do?", analysis)
                self.assertEqual(res3["mode"], "offline")
                self.assertIn("DemoApp", res3["answer"])
                self.assertIn("offline code search", res3["note"])

    def test_openrouter_nemotron_falls_back_to_openrouter_free(self):
        called_models = []

        def fake_call(url, api_key, model, prompt, extra_headers=None):
            called_models.append(model)
            if model == "nvidia/nemotron-3-ultra-550b-a55b:free":
                raise RuntimeError("429 busy")
            return "Backup model answered"

        with patch.dict(os.environ, {"OPENROUTER_MODEL": ""}):
            with patch("qa_engine._call_openai_compatible", side_effect=fake_call):
                out = answer_with_openrouter("Hi", "o-key")

        self.assertEqual(out, "Backup model answered")
        self.assertEqual(
            called_models,
            ["nvidia/nemotron-3-ultra-550b-a55b:free", "openrouter/free"],
        )

    def test_staged_questions_in_chat(self):
        self.assertEqual(_detect_question_stage("give me questions"), "all")
        self.assertEqual(_detect_question_stage("give me basic questions"), "basic")
        self.assertEqual(_detect_question_stage("advanced questions"), "advanced")
        self.assertEqual(_detect_question_stage("hard questions"), "hard")
        self.assertIsNone(_detect_question_stage("How does calculate_tax work?"))

        analysis = analyze_zip_bytes(self.sample_zip, repo_name="DemoApp")
        with patch.dict(os.environ, OFFLINE_ENV):
            res = answer_question("give me questions", analysis)
            self.assertEqual(res["mode"], "offline")
            self.assertIn("**Basic Questions**", res["answer"])
            self.assertIn("**Advanced Questions**", res["answer"])
            self.assertIn("**Hard Questions**", res["answer"])
            self.assertIn("calculate_tax", res["answer"])

    def test_large_archive_triggers_github_api_fallback(self):
        expected_analysis = analyze_zip_bytes(
            self.sample_zip,
            repo_name="BigRepo",
            repo_url="https://github.com/demo/BigRepo",
        )
        with patch("repo_analyzer.fetch_repository_zip", side_effect=ArchiveTooLargeError("too big")):
            with patch(
                "repo_analyzer.analyze_github_via_api",
                return_value=("api99999", expected_analysis),
            ) as mock_api:
                rid, data = fetch_and_analyze_repository("https://github.com/demo/BigRepo")

        mock_api.assert_called_once_with("https://github.com/demo/BigRepo")
        self.assertEqual(rid, "api99999")
        self.assertEqual(data["total_files"], 3)

    def test_flask_endpoints_end_to_end(self):
        with patch.dict(os.environ, OFFLINE_ENV):
            health = self.client.get("/api/health")
            self.assertEqual(health.status_code, 200)
            self.assertEqual(health.headers.get("Access-Control-Allow-Origin"), "*")
            health_json = health.get_json()
            self.assertEqual(health_json["status"], "ok")
            self.assertEqual(health_json["storage_mode"], "memory-only")
            self.assertEqual(health_json["providers"], [])

            preflight = self.client.options("/api/analyze")
            self.assertEqual(preflight.status_code, 204)
            self.assertEqual(preflight.headers.get("Access-Control-Allow-Origin"), "*")

        with self.client.get("/manifest.json") as manifest:
            self.assertEqual(manifest.status_code, 200)
            self.assertEqual(manifest.get_json()["short_name"], "RepoKit")

        with self.client.get("/sw.js") as sw:
            self.assertEqual(sw.status_code, 200)
            self.assertIn(b"CACHE_NAME", sw.data)
            self.assertIn(b"fetch", sw.data)

        sample_analysis = analyze_zip_bytes(
            self.sample_zip, repo_name="DemoApp", repo_url="https://github.com/demo/DemoApp"
        )
        with patch("app.fetch_and_analyze_repository", return_value=("mem12345", sample_analysis)):
            analyze_res = self.client.post(
                "/api/analyze", json={"repo_url": "https://github.com/demo/DemoApp"}
            )

        self.assertEqual(analyze_res.status_code, 200)
        body = analyze_res.get_json()
        self.assertEqual(body["repo_id"], "mem12345")
        self.assertEqual(body["storage_mode"], "memory-only")
        self.assertEqual(body["total_files"], 3)

        with patch.dict(os.environ, OFFLINE_ENV):
            file_res = self.client.get("/api/file?repo_id=mem12345&path=app.py")
            self.assertEqual(file_res.status_code, 200)
            file_body = file_res.get_json()
            self.assertEqual(file_body["file_path"], "app.py")
            self.assertTrue(any("calculate_tax" in line for line in file_body["lines"]))

            missing_file = self.client.get("/api/file?repo_id=mem12345&path=missing.py")
            self.assertEqual(missing_file.status_code, 404)

            ask_res = self.client.post(
                "/api/ask",
                json={"repo_id": "mem12345", "question": "Where is calculate_tax defined?"},
            )

        self.assertEqual(ask_res.status_code, 200)
        ask_body = ask_res.get_json()
        self.assertIn("calculate_tax", ask_body["answer"])
        self.assertGreater(len(ask_body["sources"]), 0)

        missing_res = self.client.post(
            "/api/ask", json={"repo_id": "unknown", "question": "Hello?"}
        )
        self.assertEqual(missing_res.status_code, 404)


if __name__ == "__main__":
    unittest.main()
