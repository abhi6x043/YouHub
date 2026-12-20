const URL_PATTERN = /^(https?:\/\/)?(www\.|m\.)?(youtube\.com\/|youtu\.be\/)/i;
const ID_PATTERN = /^[\w-]{11}$/;
const CARD_TEMPLATE = document.getElementById("card-template");

function formatDuration(seconds) {
  const total = Number(seconds);
  if (!Number.isFinite(total) || total <= 0) return "";
  const s = Math.round(total);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  return h > 0
    ? `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`
    : `${m}:${String(sec).padStart(2, "0")}`;
}

function formatViews(views) {
  const n = Number(views);
  if (!Number.isFinite(n)) return "";
  const trim = (value) => value.toFixed(1).replace(/\.0$/, "");
  if (n >= 1e9) return `${trim(n / 1e9)}B views`;
  if (n >= 1e6) return `${trim(n / 1e6)}M views`;
  if (n >= 1e3) return `${trim(n / 1e3)}K views`;
  return `${n} views`;
}

class VideoCard extends HTMLElement {
  set data(video) {
    this._data = video;
    this._render();
  }

  get data() {
    return this._data;
  }

  connectedCallback() {
    if (this._data && !this._rendered) this._render();
  }

  _render() {
    const video = this._data;
    if (!video) return;

    this.innerHTML = "";
    this.appendChild(CARD_TEMPLATE.content.cloneNode(true));
    this._rendered = true;

    const thumb = this.querySelector(".thumb");
    thumb.src = video.thumbnail || "";
    thumb.alt = video.title || "Video thumbnail";
    thumb.addEventListener(
      "error",
      () => {
        thumb.style.visibility = "hidden";
      },
      { once: true }
    );

    const duration = this.querySelector(".duration");
    const durationText = formatDuration(video.duration);
    duration.textContent = durationText;
    duration.hidden = !durationText;

    this.querySelector(".card-title").textContent = video.title || "Untitled video";
    this.querySelector(".card-meta").textContent = [
      video.channel,
      formatViews(video.views),
    ]
      .filter(Boolean)
      .join(" · ");

    this._progress = this.querySelector(".progress");
    this._bar = this.querySelector(".progress-fill");
    this._label = this.querySelector(".progress-label");
    this._pct = this.querySelector(".progress-pct");

    this.querySelectorAll(".btn").forEach((button) => {
      button.addEventListener("click", () => {
        this._startDownload(button.dataset.mode, button.dataset.quality);
      });
    });
  }

  _setButtonsDisabled(disabled) {
    this.querySelectorAll(".btn").forEach((button) => {
      button.disabled = disabled;
    });
  }

  _setProgress(percent, label) {
    this._progress.hidden = false;
    this._progress.classList.remove("is-error");
    const clamped = Math.max(0, Math.min(100, Number(percent) || 0));
    this._bar.style.width = `${clamped}%`;
    this._pct.textContent = `${Math.round(clamped)}%`;
    if (label) this._label.textContent = label;
  }

  _clearTimers() {
    clearTimeout(this._pollTimer);
    clearTimeout(this._hideTimer);
  }

  async _startDownload(mode, quality) {
    this._clearTimers();
    this._setButtonsDisabled(true);
    this._setProgress(0, "Starting…");

    try {
      const response = await fetch("/api/download", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url: this._data.url,
          mode,
          quality,
        }),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.error || "Could not start download.");
      this._poll(body.job_id);
    } catch (error) {
      this._fail(error.message);
    }
  }

  async _poll(jobId) {
    try {
      const response = await fetch(`/api/download/${jobId}`);
      if (!response.ok) throw new Error("Download status is unavailable.");
      const job = await response.json();

      if (job.status === "error") {
        throw new Error(job.error || "Download failed.");
      }

      if (job.status === "done") {
        this._setProgress(100, "Downloaded — saving file…");
        this._saveFile(jobId);
        this._complete();
        return;
      }

      if (job.status === "downloading") {
        const detail = [
          job.speed,
          job.eta ? `${job.eta} left` : "",
        ]
          .filter(Boolean)
          .join(" · ");
        this._setProgress(job.progress, detail || "Downloading…");
      } else if (job.status === "processing") {
        this._setProgress(100, "Processing…");
      } else {
        this._setProgress(job.progress || 0, "Queued…");
      }

      this._pollTimer = setTimeout(() => this._poll(jobId), 650);
    } catch (error) {
      this._fail(error.message);
    }
  }

  _saveFile(jobId) {
    const link = document.createElement("a");
    link.href = `/api/download/${jobId}/file`;
    link.download = "";
    link.style.display = "none";
    document.body.appendChild(link);
    link.click();
    link.remove();
  }

  _complete() {
    this._label.textContent = "Downloaded";
    this._setButtonsDisabled(false);
    this._hideTimer = setTimeout(() => {
      this._progress.hidden = true;
    }, 4000);
  }

  _fail(message) {
    this._progress.hidden = false;
    this._progress.classList.add("is-error");
    this._bar.style.width = "0%";
    this._pct.textContent = "";
    this._label.textContent = message || "Download failed.";
    this._setButtonsDisabled(false);
  }
}

customElements.define("video-card", VideoCard);

const form = document.getElementById("search-form");
const input = document.getElementById("query");
const results = document.getElementById("results");
const statusEl = document.getElementById("status");

function setStatus(message, kind = "") {
  statusEl.textContent = message || "";
  statusEl.className = `status${kind ? ` is-${kind}` : ""}`;
}

function renderSkeletons(count) {
  const fragment = document.createDocumentFragment();
  for (let i = 0; i < count; i += 1) {
    const skeleton = document.createElement("div");
    skeleton.className = "skeleton-card";
    skeleton.innerHTML = `
      <div class="skeleton skeleton-thumb"></div>
      <div class="skeleton skeleton-line"></div>
      <div class="skeleton skeleton-line short"></div>
    `;
    fragment.appendChild(skeleton);
  }
  results.appendChild(fragment);
}

function renderVideos(videos) {
  results.innerHTML = "";
  const fragment = document.createDocumentFragment();
  videos.forEach((video) => {
    const card = document.createElement("video-card");
    card.data = video;
    fragment.appendChild(card);
  });
  results.appendChild(fragment);
}

function normalizeInput(raw) {
  const value = raw.trim();
  if (!value) return null;
  if (URL_PATTERN.test(value)) {
    return {
      kind: "url",
      url: /^https?:\/\//i.test(value) ? value : `https://${value}`,
    };
  }
  if (ID_PATTERN.test(value)) {
    return { kind: "url", url: `https://www.youtube.com/watch?v=${value}` };
  }
  return { kind: "search", query: value };
}

async function runSearch(raw) {
  const parsed = normalizeInput(raw);
  if (!parsed) {
    setStatus("Type a search or paste a YouTube link.", "error");
    return;
  }

  results.innerHTML = "";
  renderSkeletons(parsed.kind === "url" ? 1 : 8);
  setStatus(parsed.kind === "url" ? "Loading video…" : "Searching YouTube…", "loading");

  try {
    const endpoint =
      parsed.kind === "url"
        ? `/api/info?url=${encodeURIComponent(parsed.url)}`
        : `/api/search?q=${encodeURIComponent(parsed.query)}`;
    const response = await fetch(endpoint);
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.error || "Something went wrong.");

    if (parsed.kind === "url") {
      renderVideos([body]);
      setStatus("");
    } else {
      const videos = body.results || [];
      renderVideos(videos);
      setStatus(videos.length ? "" : "No videos found. Try a different search.");
    }
  } catch (error) {
    results.innerHTML = "";
    setStatus(error.message || "Something went wrong.", "error");
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  runSearch(input.value);
});

input.focus();
