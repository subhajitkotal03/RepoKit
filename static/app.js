let currentRepoId = null;

const analyzeForm = document.getElementById("analyze-form");
const repoUrlInput = document.getElementById("repo-url");
const analyzeBtn = document.getElementById("analyze-btn");
const analyzeStatus = document.getElementById("analyze-status");

const summarySection = document.getElementById("summary-section");
const qaSection = document.getElementById("qa-section");

const repoNameEl = document.getElementById("repo-name");
const repoLinkEl = document.getElementById("repo-link");
const statFilesEl = document.getElementById("stat-files");
const statLinesEl = document.getElementById("stat-lines");
const languagesRow = document.getElementById("languages-row");
const metaInfoEl = document.getElementById("meta-info");
const repoTreeEl = document.getElementById("repo-tree");
const readmeDetails = document.getElementById("readme-details");
const readmePreviewEl = document.getElementById("readme-preview");

const askForm = document.getElementById("ask-form");
const questionInput = document.getElementById("question-input");
const askBtn = document.getElementById("ask-btn");
const askStatus = document.getElementById("ask-status");
const qaList = document.getElementById("qa-list");

function escapeHtml(text) {
  return String(text)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

// Convert simple markdown (**bold**, `inline code`, ```code blocks```) into safe HTML.
function formatAnswerHtml(rawText) {
  const escaped = escapeHtml(rawText || "");
  const segments = escaped.split(/```(?:[a-zA-Z0-9_-]*)\n?([\s\S]*?)```/g);

  return segments
    .map((segment, index) => {
      if (index % 2 === 1) {
        return `<pre><code>${segment.trim()}</code></pre>`;
      }
      return segment
        .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
        .replace(/`([^`\n]+)`/g, "<code>$1</code>")
        .replace(/\n/g, "<br>");
    })
    .join("");
}

function setStatus(el, message, type = "") {
  el.textContent = message;
  el.className = `status-text ${type}`.trim();
}

function renderSummary(data) {
  repoNameEl.textContent = data.repo_name;
  repoLinkEl.textContent = data.repo_url;
  repoLinkEl.href = data.repo_url;
  statFilesEl.textContent = data.total_files;
  statLinesEl.textContent = data.total_lines;

  languagesRow.innerHTML = "";
  (data.languages || []).forEach((item) => {
    const pill = document.createElement("span");
    pill.className = "pill";
    pill.textContent = `${item.language}: ${item.files}`;
    languagesRow.appendChild(pill);
  });

  const metaParts = [];
  if (data.entry_points && data.entry_points.length > 0) {
    metaParts.push(`Entry files: ${data.entry_points.join(", ")}`);
  }
  if (data.dependencies && data.dependencies.length > 0) {
    metaParts.push(`Packages: ${data.dependencies.slice(0, 8).join(", ")}`);
  }
  metaInfoEl.textContent = metaParts.join(" | ");

  repoTreeEl.textContent = data.tree || "";

  if (data.readme_preview) {
    readmePreviewEl.textContent = data.readme_preview;
    readmeDetails.classList.remove("hidden");
  } else {
    readmeDetails.classList.add("hidden");
  }

  summarySection.classList.remove("hidden");
  qaSection.classList.remove("hidden");
  qaList.innerHTML = "";
}

function appendQaItem(question, result) {
  const item = document.createElement("article");
  item.className = "qa-item";

  const qEl = document.createElement("div");
  qEl.className = "qa-question";
  qEl.textContent = `Q: ${question}`;
  item.appendChild(qEl);

  const aEl = document.createElement("div");
  aEl.className = "qa-answer";
  aEl.innerHTML = formatAnswerHtml(result.answer);
  item.appendChild(aEl);

  if (result.sources && result.sources.length > 0) {
    const sourcesRow = document.createElement("div");
    sourcesRow.className = "sources-row";
    const label = document.createElement("span");
    label.className = "muted";
    label.textContent = "Sources:";
    sourcesRow.appendChild(label);

    result.sources.forEach((src) => {
      const tag = document.createElement("span");
      tag.className = "source-tag";
      tag.textContent = `${src.file_path}:${src.start_line}-${src.end_line}`;
      sourcesRow.appendChild(tag);
    });

    item.appendChild(sourcesRow);
  }

  qaList.prepend(item);
}

analyzeForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const repoUrl = repoUrlInput.value.trim();
  if (!repoUrl) return;

  analyzeBtn.disabled = true;
  analyzeBtn.textContent = "Analyzing...";
  setStatus(analyzeStatus, "Fetching and scanning repository...");

  try {
    const response = await fetch("/api/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ repo_url: repoUrl }),
    });
    const data = await response.json();

    if (!response.ok) {
      throw new Error(data.error || "Failed to analyze repository.");
    }

    currentRepoId = data.repo_id;
    renderSummary(data);
    setStatus(analyzeStatus, `Ready! Indexed ${data.total_files} files.`, "success");
    questionInput.focus();
  } catch (err) {
    setStatus(analyzeStatus, err.message, "error");
  } finally {
    analyzeBtn.disabled = false;
    analyzeBtn.textContent = "Analyze";
  }
});

askForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const question = questionInput.value.trim();
  if (!question || !currentRepoId) return;

  askBtn.disabled = true;
  askBtn.textContent = "Thinking...";
  setStatus(askStatus, "Searching repository for answers...");

  try {
    const response = await fetch("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ repo_id: currentRepoId, question }),
    });
    const data = await response.json();

    if (!response.ok) {
      throw new Error(data.error || "Could not answer question.");
    }

    appendQaItem(question, data);
    questionInput.value = "";
    setStatus(askStatus, "");
  } catch (err) {
    setStatus(askStatus, err.message, "error");
  } finally {
    askBtn.disabled = false;
    askBtn.textContent = "Ask";
  }
});

document.querySelectorAll(".suggest-chip").forEach((btn) => {
  btn.addEventListener("click", () => {
    if (!currentRepoId) return;
    questionInput.value = btn.textContent.trim();
    askForm.requestSubmit();
  });
});
