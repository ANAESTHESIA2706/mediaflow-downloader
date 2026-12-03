const state = {
  pollTimer: null,
  previousCompleted: new Set(),
  cloudMode: false,
  cloudJobs: [],
};

const CLOUD_COOKIES_KEY = "mediaflow_session_cookies";

const PLAYABLE_VIDEO_EXTS = new Set(["MP4", "WEBM", "MOV", "M4V"]);
const PLAYABLE_AUDIO_EXTS = new Set(["MP3", "WAV", "M4A", "OGG", "OPUS", "AAC", "FLAC"]);

const el = {
  tabBtns: document.querySelectorAll(".tab-btn"),
  tabPanels: document.querySelectorAll(".tab-panel"),
  healthWarning: document.getElementById("healthWarning"),
  singleUrl: document.getElementById("singleUrl"),
  singleQuality: document.getElementById("singleQuality"),
  detectedPlatform: document.getElementById("detectedPlatform"),
  pasteBtn: document.getElementById("pasteBtn"),
  previewBtn: document.getElementById("previewBtn"),
  previewCard: document.getElementById("previewCard"),
  previewThumb: document.getElementById("previewThumb"),
  previewPlatform: document.getElementById("previewPlatform"),
  previewTitle: document.getElementById("previewTitle"),
  previewSub: document.getElementById("previewSub"),
  downloadSingleBtn: document.getElementById("downloadSingleBtn"),
  bulkUrls: document.getElementById("bulkUrls"),
  bulkCounter: document.getElementById("bulkCounter"),
  bulkQuality: document.getElementById("bulkQuality"),
  downloadBulkBtn: document.getElementById("downloadBulkBtn"),
  queueSection: document.getElementById("queueSection"),
  jobsList: document.getElementById("jobsList"),
  clearQueueBtn: document.getElementById("clearQueueBtn"),
  fileCountBadge: document.getElementById("fileCountBadge"),
  storageSummary: document.getElementById("storageSummary"),
  libraryGrid: document.getElementById("libraryGrid"),
  refreshLibraryBtn: document.getElementById("refreshLibraryBtn"),
  downloadZipBtn: document.getElementById("downloadZipBtn"),
  clearAllBtn: document.getElementById("clearAllBtn"),
  playerModal: document.getElementById("playerModal"),
  playerTitle: document.getElementById("playerTitle"),
  playerBody: document.getElementById("playerBody"),
  closePlayerBtn: document.getElementById("closePlayerBtn"),
  authDetails: document.getElementById("authDetails"),
  authStatusBadge: document.getElementById("authStatusBadge"),
  authModeSelect: document.getElementById("authModeSelect"),
  authFileOption: document.getElementById("authFileOption"),
  cookiesFileInput: document.getElementById("cookiesFileInput"),
  uploadCookiesBtn: document.getElementById("uploadCookiesBtn"),
  deleteCookiesBtn: document.getElementById("deleteCookiesBtn"),
  toastContainer: document.getElementById("toastContainer"),
};

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatBytes(bytes) {
  if (!bytes) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  const idx = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
  return `${(bytes / Math.pow(1024, idx)).toFixed(idx === 0 ? 0 : 2)} ${units[idx]}`;
}

function formatDuration(seconds) {
  if (!seconds) return "Unknown duration";
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  return h > 0
    ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`
    : `${m}:${String(s).padStart(2, "0")}`;
}

function showToast(message, type = "info") {
  const toast = document.createElement("div");
  toast.className = `toast ${type}`;
  toast.textContent = message;
  el.toastContainer.appendChild(toast);
  setTimeout(() => toast.remove(), 3800);
}

function detectPlatformClient(url) {
  const lower = url.toLowerCase();
  if (lower.includes("youtube.com") || lower.includes("youtu.be")) return "YouTube";
  if (lower.includes("instagram.com")) return "Instagram";
  if (lower.includes("facebook.com") || lower.includes("fb.watch")) return "Facebook";
  if (lower.includes("twitter.com") || lower.includes("x.com")) return "X / Twitter";
  if (lower.includes("reddit.com") || lower.includes("redd.it")) return "Reddit";
  if (lower.includes("tiktok.com")) return "TikTok";
  if (lower.includes("vimeo.com")) return "Vimeo";
  return "";
}

function updateDetectedPlatform(url) {
  const platform = detectPlatformClient(url.trim());
  if (platform) {
    el.detectedPlatform.textContent = `Detected: ${platform}`;
    el.detectedPlatform.classList.remove("hidden");
  } else {
    el.detectedPlatform.classList.add("hidden");
  }
}

/* Health Check */
async function checkHealth() {
  try {
    const res = await fetch("/api/health");
    if (!res.ok) return;
    const data = await res.json();
    el.healthWarning.classList.toggle("hidden", Boolean(data.ffmpeg_available));
    state.cloudMode = Boolean(data.cloud_mode);
    if (state.cloudMode) {
      configureCloudUi();
    } else if (data.auth) {
      applyAuthStatus(data.auth);
    }
  } catch {
    // Non-fatal
  }
}

function getSessionCookiesText() {
  try {
    return sessionStorage.getItem(CLOUD_COOKIES_KEY) || "";
  } catch {
    return "";
  }
}

function configureCloudUi() {
  const libraryTab = document.querySelector('.tab-btn[data-tab="library"]');
  if (libraryTab) libraryTab.classList.add("hidden");

  el.authModeSelect.parentElement.classList.add("hidden");
  const authHelp = el.authDetails.querySelector(".auth-help");
  if (authHelp) {
    authHelp.innerHTML =
      'In Cloud Mode, if YouTube asks to <em>"Sign in to confirm you\'re not a bot"</em>, attach your own <code>cookies.txt</code> below. It stays in your browser session only and is never shared.';
  }
  updateCloudCookieBadge();
}

function updateCloudCookieBadge() {
  const txt = getSessionCookiesText();
  el.authStatusBadge.classList.remove("active", "warn");
  if (txt) {
    el.authStatusBadge.textContent = "Session cookies.txt Active";
    el.authStatusBadge.classList.add("active");
    el.deleteCookiesBtn.classList.remove("hidden");
  } else {
    el.authStatusBadge.textContent = "Optional (Public Mode)";
    el.deleteCookiesBtn.classList.add("hidden");
  }
}

function applyAuthStatus(auth) {
  el.authFileOption.disabled = !auth.has_cookie_file;
  el.deleteCookiesBtn.classList.toggle("hidden", !auth.has_cookie_file);
  el.authStatusBadge.classList.remove("active", "warn");

  if (auth.mode === "file" && auth.has_cookie_file) {
    el.authModeSelect.value = "file";
    if (auth.has_youtube_login) {
      el.authStatusBadge.textContent = `cookies.txt Active (${auth.cookie_count} cookies)`;
      el.authStatusBadge.classList.add("active");
    } else {
      el.authStatusBadge.textContent = `cookies.txt Missing Login (${auth.cookie_count})`;
      el.authStatusBadge.classList.add("warn");
      el.authDetails.open = true;
    }
  } else if (auth.mode === "browser" && auth.browser) {
    el.authModeSelect.value = `browser:${auth.browser}`;
    const label = auth.browser.charAt(0).toUpperCase() + auth.browser.slice(1);
    el.authStatusBadge.textContent = `Browser: ${label}`;
    el.authStatusBadge.classList.add("active");
  } else if (auth.mode === "auto") {
    el.authModeSelect.value = "auto";
    if (auth.auto_browser) {
      const label = auth.auto_browser.charAt(0).toUpperCase() + auth.auto_browser.slice(1);
      el.authStatusBadge.textContent = `Auto (${label})`;
    } else {
      el.authStatusBadge.textContent = "Auto";
    }
    el.authStatusBadge.classList.add("active");
  } else {
    el.authModeSelect.value = "none";
    el.authStatusBadge.textContent = "No Cookies";
  }
}

function maybePromptCookies(errMessage) {
  const lower = String(errMessage || "").toLowerCase();
  if (lower.includes("not a bot") || lower.includes("cookies")) {
    el.authDetails.open = true;
  }
}

el.authModeSelect.addEventListener("change", async () => {
  const val = el.authModeSelect.value;
  let payload = { mode: "auto", browser: "" };
  if (val === "none") {
    payload = { mode: "none", browser: "" };
  } else if (val === "file") {
    payload = { mode: "file", browser: "" };
  } else if (val.startsWith("browser:")) {
    payload = { mode: "browser", browser: val.split(":")[1] };
  }

  try {
    const res = await fetch("/api/auth/cookies", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Could not update auth mode.");
    applyAuthStatus(data);
    showToast("Authentication setting updated.", "success");
  } catch (err) {
    showToast(err.message, "error");
    checkHealth();
  }
});

el.uploadCookiesBtn.addEventListener("click", () => {
  el.cookiesFileInput.click();
});

el.cookiesFileInput.addEventListener("change", async () => {
  const file = el.cookiesFileInput.files?.[0];
  if (!file) return;

  if (state.cloudMode) {
    try {
      const text = await file.text();
      if (!text.includes("Netscape HTTP Cookie File") && !text.includes("\t")) {
        throw new Error("Invalid Netscape cookies.txt format.");
      }
      sessionStorage.setItem(CLOUD_COOKIES_KEY, text);
      updateCloudCookieBadge();
      showToast("cookies.txt loaded for this browser session only.", "success");
    } catch (err) {
      showToast(err.message || "Could not read cookies.txt.", "error");
    } finally {
      el.cookiesFileInput.value = "";
    }
    return;
  }

  const formData = new FormData();
  formData.append("file", file);
  el.uploadCookiesBtn.disabled = true;

  try {
    const res = await fetch("/api/auth/cookies", {
      method: "POST",
      body: formData,
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Failed to upload cookies.txt.");
    applyAuthStatus(data);
    if (data.has_youtube_login) {
      showToast("cookies.txt uploaded and signed-in YouTube cookies detected!", "success");
    } else {
      showToast(
        `Uploaded ${data.cookie_count} cookie(s), but no signed-in YouTube cookies (LOGIN_INFO/SID) were found. Sign in to YouTube first, then re-export.`,
        "error"
      );
    }
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    el.uploadCookiesBtn.disabled = false;
    el.cookiesFileInput.value = "";
  }
});

el.deleteCookiesBtn.addEventListener("click", async () => {
  if (state.cloudMode) {
    try {
      sessionStorage.removeItem(CLOUD_COOKIES_KEY);
    } catch {
      // ignore
    }
    updateCloudCookieBadge();
    showToast("Session cookies.txt cleared.", "info");
    return;
  }
  try {
    const res = await fetch("/api/auth/cookies", { method: "DELETE" });
    const data = await res.json();
    if (!res.ok) throw new Error("Could not remove cookies.txt.");
    applyAuthStatus(data);
    showToast("cookies.txt removed.", "info");
  } catch (err) {
    showToast(err.message, "error");
  }
});

/* Tab Switching */
el.tabBtns.forEach((btn) => {
  btn.addEventListener("click", () => {
    const target = btn.dataset.tab;
    el.tabBtns.forEach((b) => {
      const active = b === btn;
      b.classList.toggle("active", active);
      b.setAttribute("aria-selected", String(active));
    });
    el.tabPanels.forEach((p) => p.classList.toggle("active", p.id === `tab-${target}`));
    if (target === "library") loadLibrary();
  });
});

/* Live URL Detection & Bulk Link Count */
el.singleUrl.addEventListener("input", () => {
  updateDetectedPlatform(el.singleUrl.value);
  el.previewCard.classList.add("hidden");
});

el.singleUrl.addEventListener("keydown", (e) => {
  if (e.key === "Enter") startSingleDownload();
});

el.pasteBtn.addEventListener("click", async () => {
  if (!navigator.clipboard?.readText) {
    showToast("Clipboard access unavailable in this browser context.", "error");
    return;
  }
  try {
    const text = (await navigator.clipboard.readText()).trim();
    if (!text) return showToast("Clipboard is empty.", "info");
    el.singleUrl.value = text;
    updateDetectedPlatform(text);
    el.previewCard.classList.add("hidden");
    el.singleUrl.focus();
  } catch {
    showToast("Clipboard permission denied. Paste manually with Ctrl+V.", "error");
  }
});

el.bulkUrls.addEventListener("input", () => {
  const count = el.bulkUrls.value
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean).length;
  el.bulkCounter.textContent = `${count} ${count === 1 ? "link" : "links"}`;
});

/* Metadata Preview */
el.previewBtn.addEventListener("click", async () => {
  const url = el.singleUrl.value.trim();
  if (!url) return showToast("Paste a URL first to preview.", "error");

  el.previewBtn.disabled = true;
  el.previewBtn.textContent = "Loading...";

  try {
    const payload = { url };
    if (state.cloudMode) {
      const cookiesText = getSessionCookiesText();
      if (cookiesText) payload.cookies_text = cookiesText;
    }
    const res = await fetch("/api/info", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Could not fetch preview.");

    el.previewThumb.src = data.thumbnail || "";
    el.previewThumb.classList.toggle("hidden", !data.thumbnail);
    el.previewPlatform.textContent = data.platform;
    el.previewTitle.textContent = data.title;
    el.previewSub.textContent = `${data.uploader} • ${formatDuration(data.duration)}`;
    el.previewCard.classList.remove("hidden");
  } catch (err) {
    maybePromptCookies(err.message);
    showToast(err.message, "error");
  } finally {
    el.previewBtn.disabled = false;
    el.previewBtn.textContent = "Preview";
  }
});

function renderJobs(jobs) {
  if (!jobs.length) {
    el.queueSection.classList.add("hidden");
    stopPolling();
    return false;
  }

  el.queueSection.classList.remove("hidden");
  let hasActive = false;
  let newlyFinished = false;

  el.jobsList.innerHTML = jobs
    .map((job) => {
      const isActive = ["queued", "downloading", "processing"].includes(job.status);
      if (isActive) hasActive = true;
      if (!state.cloudMode && job.status === "completed" && !state.previousCompleted.has(job.id)) {
        state.previousCompleted.add(job.id);
        newlyFinished = true;
      }
      if (job.status === "error") {
        maybePromptCookies(job.error);
      }

      const isError = job.status === "error" || job.status === "cancelled";
      const barClass = job.status === "completed" ? "done" : isError ? "err" : "";
      const width = isError ? 100 : Math.max(2, job.progress || 0);

      const actionBtn =
        !state.cloudMode && isActive
          ? `<button class="btn btn-danger btn-xs" data-job-action="cancel" data-job-id="${escapeHtml(job.id)}">Cancel</button>`
          : !state.cloudMode && isError
          ? `<button class="btn btn-secondary btn-xs" data-job-action="retry" data-job-id="${escapeHtml(job.id)}">Retry</button>`
          : "";

      return `
        <div class="job-item">
          <div class="job-top">
            <div>
              <div class="job-title">${escapeHtml(job.title)}</div>
              <div class="job-meta">${escapeHtml(job.platform)} • ${escapeHtml(job.quality_label)}</div>
            </div>
            <div class="job-badges">
              ${actionBtn}
              <span class="status-badge status-${escapeHtml(job.status)}">${escapeHtml(job.status)}</span>
            </div>
          </div>
          <div class="progress-track">
            <div class="progress-fill ${barClass}" style="width: ${width}%"></div>
          </div>
          <div class="job-foot">
            <span>${job.status === "completed" ? (state.cloudMode ? "Saved to your device" : "Saved to downloads/") : `${Math.round(job.progress || 0)}%`}</span>
            <span>${escapeHtml(job.speed)}${job.eta ? ` • ETA ${escapeHtml(job.eta)}` : ""}</span>
          </div>
          ${job.error ? `<div class="job-error">${escapeHtml(job.error)}</div>` : ""}
        </div>
      `;
    })
    .join("");

  if (newlyFinished) {
    loadLibrary();
    showToast("Download completed!", "success");
  }

  return hasActive;
}

async function runCloudDownload(url, quality) {
  const qualityLabel = el.singleQuality.options[el.singleQuality.selectedIndex]?.text || quality;
  const job = {
    id: `${Date.now()}-${Math.random().toString(16).slice(2, 6)}`,
    title: url,
    platform: detectPlatformClient(url) || "Web Media",
    quality_label: qualityLabel,
    status: "downloading",
    progress: 45,
    speed: "Preparing & streaming to browser...",
    eta: "",
    error: null,
  };
  state.cloudJobs.unshift(job);
  renderJobs(state.cloudJobs);

  try {
    const payload = { url, quality };
    const cookiesText = getSessionCookiesText();
    if (cookiesText) payload.cookies_text = cookiesText;

    const res = await fetch("/api/direct-download", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });

    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      throw new Error(errData.error || `Download failed (${res.status})`);
    }

    const encodedName = res.headers.get("X-MediaFlow-Filename");
    const filename = encodedName ? decodeURIComponent(encodedName) : "mediaflow_download";
    const blob = await res.blob();
    const objectUrl = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = objectUrl;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(objectUrl), 10000);

    job.title = filename;
    job.status = "completed";
    job.progress = 100;
    job.speed = "";
    renderJobs(state.cloudJobs);
    showToast("Download saved to your device!", "success");
  } catch (err) {
    job.status = "error";
    job.progress = 100;
    job.speed = "";
    job.error = err.message;
    renderJobs(state.cloudJobs);
    showToast(err.message, "error");
  }
}

/* Single Download */
async function startSingleDownload() {
  const url = el.singleUrl.value.trim();
  const quality = el.singleQuality.value;
  if (!url) return showToast("Please paste a valid media URL.", "error");

  if (state.cloudMode) {
    el.singleUrl.value = "";
    el.detectedPlatform.classList.add("hidden");
    el.previewCard.classList.add("hidden");
    el.downloadSingleBtn.disabled = true;
    try {
      await runCloudDownload(url, quality);
    } finally {
      el.downloadSingleBtn.disabled = false;
    }
    return;
  }

  el.downloadSingleBtn.disabled = true;
  try {
    const res = await fetch("/api/download", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, quality }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Failed to start download.");

    el.singleUrl.value = "";
    el.detectedPlatform.classList.add("hidden");
    el.previewCard.classList.add("hidden");
    showToast("Download added to queue!", "success");
    startPolling();
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    el.downloadSingleBtn.disabled = false;
  }
}

el.downloadSingleBtn.addEventListener("click", startSingleDownload);

/* Bulk Download */
el.downloadBulkBtn.addEventListener("click", async () => {
  const urls = el.bulkUrls.value
    .split("\n")
    .map((u) => u.trim())
    .filter(Boolean);
  if (!urls.length) return showToast("Paste at least one URL.", "error");

  if (state.cloudMode) {
    const quality = el.bulkQuality.value;
    el.bulkUrls.value = "";
    el.bulkCounter.textContent = "0 links";
    el.downloadBulkBtn.disabled = true;
    try {
      for (const u of urls) {
        await runCloudDownload(u, quality);
      }
    } finally {
      el.downloadBulkBtn.disabled = false;
    }
    return;
  }

  el.downloadBulkBtn.disabled = true;
  try {
    const res = await fetch("/api/bulk", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ urls, quality: el.bulkQuality.value }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Bulk queue failed.");

    el.bulkUrls.value = "";
    el.bulkCounter.textContent = "0 links";
    showToast(`Queued ${data.jobs.length} download(s)!`, "success");
    if (data.errors?.length) {
      showToast(`${data.errors.length} invalid URL(s) were skipped.`, "error");
    }
    startPolling();
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    el.downloadBulkBtn.disabled = false;
  }
});

/* Queue Polling & Actions */
async function pollJobs() {
  if (state.cloudMode) {
    renderJobs(state.cloudJobs);
    return;
  }
  try {
    const res = await fetch("/api/jobs");
    const data = await res.json();
    const jobs = data.jobs || [];
    const hasActive = renderJobs(jobs);
    if (!hasActive) stopPolling();
  } catch {
    stopPolling();
  }
}

el.jobsList.addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-job-action]");
  if (!btn) return;
  const action = btn.dataset.jobAction;
  const jobId = btn.dataset.jobId;
  btn.disabled = true;

  try {
    if (action === "cancel") {
      const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" });
      if (!res.ok) throw new Error("Could not cancel job.");
      showToast("Download cancelled.", "info");
    } else if (action === "retry") {
      const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/retry`, { method: "POST" });
      if (!res.ok) throw new Error("Could not retry job.");
      showToast("Download re-queued!", "success");
      startPolling();
    }
    pollJobs();
  } catch (err) {
    showToast(err.message, "error");
    btn.disabled = false;
  }
});

function startPolling() {
  pollJobs();
  if (!state.pollTimer) {
    state.pollTimer = setInterval(pollJobs, 1000);
  }
}

function stopPolling() {
  if (state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

el.clearQueueBtn.addEventListener("click", async () => {
  if (state.cloudMode) {
    state.cloudJobs = state.cloudJobs.filter((j) =>
      ["queued", "downloading", "processing"].includes(j.status)
    );
    renderJobs(state.cloudJobs);
    return;
  }
  await fetch("/api/jobs", { method: "DELETE" });
  pollJobs();
});

/* Library Management */
async function loadLibrary() {
  try {
    const res = await fetch("/api/files");
    const data = await res.json();
    const files = data.files || [];

    el.fileCountBadge.textContent = data.count || 0;
    el.storageSummary.textContent = `${data.count || 0} file(s) • ${formatBytes(data.total_size || 0)}`;
    el.downloadZipBtn.classList.toggle("hidden", files.length === 0);
    el.clearAllBtn.disabled = files.length === 0;

    if (!files.length) {
      el.libraryGrid.innerHTML = `<div class="empty-state">No downloads yet. Paste a link in Single or Bulk tab to get started.</div>`;
      return;
    }

    el.libraryGrid.innerHTML = files
      .map((file) => {
        const isPlayable = PLAYABLE_VIDEO_EXTS.has(file.ext) || PLAYABLE_AUDIO_EXTS.has(file.ext);
        const playButton = isPlayable
          ? `<button class="btn btn-secondary btn-sm" type="button" data-action="play" data-filename="${escapeHtml(file.name)}" data-ext="${escapeHtml(file.ext)}">Play</button>`
          : "";

        return `
          <div class="file-card">
            <div>
              <div class="file-head">
                <span class="ext-badge">${escapeHtml(file.ext)}</span>
                <span class="file-size">${formatBytes(file.size)}</span>
              </div>
              <div class="file-name" title="${escapeHtml(file.name)}">${escapeHtml(file.name)}</div>
              <div class="file-date">${escapeHtml(file.modified)}</div>
            </div>
            <div class="file-actions">
              ${playButton}
              <a class="btn btn-primary btn-sm" href="/api/files/${encodeURIComponent(file.name)}">Save</a>
              <button class="btn btn-danger btn-sm" type="button" data-action="delete" data-filename="${escapeHtml(file.name)}">Delete</button>
            </div>
          </div>
        `;
      })
      .join("");
  } catch {
    showToast("Failed to load library.", "error");
  }
}

el.libraryGrid.addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-action]");
  if (!btn) return;
  const action = btn.dataset.action;
  const filename = btn.dataset.filename;

  if (action === "delete") {
    btn.disabled = true;
    if (!el.playerModal.classList.contains("hidden") && el.playerTitle.textContent === filename) {
      closePlayer();
    }
    try {
      const res = await fetch(`/api/files/${encodeURIComponent(filename)}`, { method: "DELETE" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || "Delete failed.");
      showToast("File deleted.", "success");
      loadLibrary();
    } catch (err) {
      showToast(err.message, "error");
      btn.disabled = false;
    }
  } else if (action === "play") {
    openPlayer(filename, btn.dataset.ext);
  }
});

function openPlayer(filename, ext) {
  el.playerTitle.textContent = filename;
  el.playerBody.innerHTML = "";
  const mediaUrl = `/api/files/${encodeURIComponent(filename)}?inline=1`;
  const isVideo = PLAYABLE_VIDEO_EXTS.has(ext);
  const mediaEl = document.createElement(isVideo ? "video" : "audio");
  mediaEl.controls = true;
  mediaEl.autoplay = true;
  mediaEl.src = mediaUrl;
  el.playerBody.appendChild(mediaEl);
  el.playerModal.classList.remove("hidden");
}

function closePlayer() {
  el.playerModal.classList.add("hidden");
  el.playerBody.innerHTML = "";
}

el.closePlayerBtn.addEventListener("click", closePlayer);
el.playerModal.addEventListener("click", (e) => {
  if (e.target === el.playerModal) closePlayer();
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !el.playerModal.classList.contains("hidden")) {
    closePlayer();
  }
});

el.refreshLibraryBtn.addEventListener("click", loadLibrary);

el.clearAllBtn.addEventListener("click", async () => {
  if (!confirm("Delete all downloaded files from your local downloads folder?")) return;
  try {
    const res = await fetch("/api/files/clear", { method: "POST" });
    const data = await res.json();
    showToast(`Cleared ${data.deleted} file(s).`, "success");
    loadLibrary();
    pollJobs();
  } catch {
    showToast("Could not clear files.", "error");
  }
});

/* Initial Load */
document.addEventListener("DOMContentLoaded", async () => {
  await checkHealth();
  if (!state.cloudMode) {
    loadLibrary();
    startPolling();
  }
});
