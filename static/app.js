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

const fileViewer = document.getElementById("file-viewer");
const fileViewerTitle = document.getElementById("file-viewer-title");
const fileViewerBody = document.getElementById("file-viewer-body");
const fileViewerClose = document.getElementById("file-viewer-close");

function escapeHtml(text) {
  return String(text)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatInlineMarkdown(escapedLine) {
  return escapedLine
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/`([^`\n]+)`/g, "<code>$1</code>");
}

function formatTextSegment(escapedText) {
  const lines = escapedText.split("\n");
  const out = [];
  let listType = null;

  const closeList = () => {
    if (listType) {
      out.push(`</${listType}>`);
      listType = null;
    }
  };

  lines.forEach((line) => {
    const headingMatch = line.match(/^#{1,4}\s+(.+)$/);
    const ulMatch = line.match(/^[-*]\s+(.+)$/);
    const olMatch = line.match(/^\d+\.\s+(.+)$/);

    if (headingMatch) {
      closeList();
      out.push(`<h4>${formatInlineMarkdown(headingMatch[1])}</h4>`);
    } else if (ulMatch) {
      if (listType !== "ul") {
        closeList();
        listType = "ul";
        out.push("<ul>");
      }
      out.push(`<li>${formatInlineMarkdown(ulMatch[1])}</li>`);
    } else if (olMatch) {
      if (listType !== "ol") {
        closeList();
        listType = "ol";
        out.push("<ol>");
      }
      out.push(`<li>${formatInlineMarkdown(olMatch[1])}</li>`);
    } else {
      closeList();
      out.push(line.trim() === "" ? "<br>" : `${formatInlineMarkdown(line)}<br>`);
    }
  });

  closeList();
  return out.join("");
}

// Convert markdown (**bold**, `code`, ```blocks```, headings, lists) into safe HTML.
function formatAnswerHtml(rawText) {
  const escaped = escapeHtml(rawText || "");
  const segments = escaped.split(/```(?:[a-zA-Z0-9_-]*)\n?([\s\S]*?)```/g);

  return segments
    .map((segment, index) => {
      if (index % 2 === 1) {
        return `<pre><code>${segment.trim()}</code></pre>`;
      }
      return formatTextSegment(segment);
    })
    .join("");
}

function setStatus(el, message, type = "") {
  el.textContent = message;
  el.className = `status-text ${type}`.trim();
}

async function copyText(text, btn) {
  try {
    await navigator.clipboard.writeText(text);
    btn.textContent = "Copied";
    setTimeout(() => {
      btn.textContent = "Copy";
    }, 1500);
  } catch {
    btn.textContent = "Failed";
  }
}

async function openFilePreview(filePath, startLine, endLine) {
  if (!currentRepoId) return;

  try {
    const params = new URLSearchParams({ repo_id: currentRepoId, path: filePath });
    const response = await fetch(`/api/file?${params.toString()}`);
    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.error || "Could not load file.");
    }

    fileViewerTitle.textContent = `${data.file_path} (lines ${startLine}-${endLine})`;
    fileViewerBody.innerHTML = "";
    let firstHighlighted = null;

    (data.lines || []).forEach((lineText, idx) => {
      const lineNum = idx + 1;
      const row = document.createElement("div");
      const inRange = lineNum >= startLine && lineNum <= endLine;
      row.className = inRange ? "code-line highlighted" : "code-line";

      const numSpan = document.createElement("span");
      numSpan.className = "line-num";
      numSpan.textContent = String(lineNum);

      const textSpan = document.createElement("span");
      textSpan.className = "line-text";
      textSpan.textContent = lineText;

      row.appendChild(numSpan);
      row.appendChild(textSpan);
      fileViewerBody.appendChild(row);

      if (inRange && !firstHighlighted) {
        firstHighlighted = row;
      }
    });

    fileViewer.classList.remove("hidden");
    if (firstHighlighted) {
      firstHighlighted.scrollIntoView({ block: "center" });
    }
  } catch (err) {
    setStatus(askStatus, err.message, "error");
  }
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
  fileViewer.classList.add("hidden");
  qaList.innerHTML = "";
}

function appendQaItem(question, result) {
  const item = document.createElement("article");
  item.className = "qa-item";

  const topRow = document.createElement("div");
  topRow.className = "qa-top";

  const qEl = document.createElement("div");
  qEl.className = "qa-question";
  qEl.textContent = `Q: ${question}`;

  const copyBtn = document.createElement("button");
  copyBtn.type = "button";
  copyBtn.className = "btn-ghost";
  copyBtn.textContent = "Copy";
  copyBtn.addEventListener("click", () => copyText(result.answer || "", copyBtn));

  topRow.appendChild(qEl);
  topRow.appendChild(copyBtn);
  item.appendChild(topRow);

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
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "source-tag";
      btn.textContent = `${src.file_path}:${src.start_line}-${src.end_line}`;
      btn.addEventListener("click", () =>
        openFilePreview(src.file_path, src.start_line, src.end_line)
      );
      sourcesRow.appendChild(btn);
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

fileViewerClose.addEventListener("click", () => {
  fileViewer.classList.add("hidden");
});

document.querySelectorAll(".suggest-chip").forEach((btn) => {
  btn.addEventListener("click", () => {
    if (!currentRepoId) return;
    questionInput.value = btn.textContent.trim();
    askForm.requestSubmit();
  });
});

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}
