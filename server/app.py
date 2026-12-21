"""YouHub backend.

A single Flask server that serves the static frontend and provides a small
JSON API on top of yt-dlp:

    GET  /api/search?q=...        top 10 YouTube results for a query
    GET  /api/info?url=...        metadata for a single video
    POST /api/download            start a background download job
    GET  /api/download/<id>       poll job progress
    GET  /api/download/<id>/file  download the finished file
"""

import os
import re
import shutil
import sys
import tempfile
import threading
import time
import uuid
import webbrowser
from pathlib import Path

import yt_dlp
from flask import Flask, jsonify, request, send_file, send_from_directory


def resource_dir():
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent


BASE_DIR = resource_dir()
STATIC_DIR = BASE_DIR / "static"
SAVE_FILE = (
    Path(sys.executable).resolve().parent / "entries.txt"
    if getattr(sys, "frozen", False)
    else BASE_DIR / "entries.txt"
)

JOB_TTL = 60 * 60  # keep finished files for one hour
JOBS = {}
JOBS_LOCK = threading.Lock()

YOUTUBE_ID_RE = re.compile(r"(?:v=|youtu\.be/|embed/|shorts/|live/)([\w-]{11})")
YOUTUBE_URL_RE = re.compile(
    r"^https?://(?:www\.|m\.)?(?:youtube\.com|youtu\.be)/", re.IGNORECASE
)

app = Flask(__name__, static_folder=None)


def extract_video_id(url):
    match = YOUTUBE_ID_RE.search(url or "")
    return match.group(1) if match else None


def is_youtube_url(url):
    return bool(YOUTUBE_URL_RE.match(url or "")) and extract_video_id(url) is not None


def log_entry(url, title):
    try:
        with open(SAVE_FILE, "a", encoding="utf-8") as handle:
            handle.write(f"{url} | {title}\n")
    except OSError:
        pass


def normalize_entry(entry):
    video_id = entry.get("id")
    thumbnails = entry.get("thumbnails") or []
    thumbnail = entry.get("thumbnail")
    if not thumbnail and thumbnails:
        thumbnail = thumbnails[-1].get("url")
    if not thumbnail and video_id:
        thumbnail = f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"

    url = entry.get("webpage_url") or entry.get("original_url")
    if not url and video_id:
        url = f"https://www.youtube.com/watch?v={video_id}"

    return {
        "id": video_id,
        "url": url,
        "title": entry.get("title") or "Untitled video",
        "thumbnail": thumbnail,
        "duration": entry.get("duration"),
        "views": entry.get("view_count"),
        "channel": entry.get("channel") or entry.get("uploader") or "",
    }


def ydl_base_options():
    return {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "no_color": True,
        "socket_timeout": 20,
        "retries": 2,
    }


def format_speed(speed):
    if not speed:
        return ""
    value = float(speed)
    for unit in ("B/s", "KB/s", "MB/s", "GB/s"):
        if value < 1024 or unit == "GB/s":
            return f"{value:.1f} {unit}"
        value /= 1024
    return ""


def format_eta(seconds):
    if seconds is None:
        return ""
    total = int(seconds)
    if total < 0:
        return ""
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


@app.get("/api/search")
def api_search():
    query = (request.args.get("q") or "").strip()
    if not query:
        return jsonify({"error": "Enter something to search for."}), 400
    if len(query) > 200:
        return jsonify({"error": "Search query is too long."}), 400

    options = ydl_base_options()
    options["extract_flat"] = "in_playlist"
    options["skip_download"] = True

    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(f"ytsearch10:{query}", download=False)
    except Exception as exc:  # noqa: BLE001 - surface a clean message to the UI
        return jsonify({"error": f"Search failed: {exc}"}), 502

    results = [normalize_entry(entry) for entry in info.get("entries") or [] if entry]
    return jsonify({"results": results})


@app.get("/api/info")
def api_info():
    url = (request.args.get("url") or "").strip()
    if not is_youtube_url(url):
        return jsonify({"error": "That does not look like a YouTube link."}), 400

    options = ydl_base_options()
    options["skip_download"] = True

    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": f"Could not load that video: {exc}"}), 502

    payload = normalize_entry(info)
    log_entry(payload["url"], payload["title"])
    return jsonify(payload)


def find_downloaded_file(directory):
    candidates = []
    for name in os.listdir(directory):
        path = os.path.join(directory, name)
        if os.path.isfile(path) and not name.endswith((".part", ".ytdl")):
            candidates.append(path)
    if not candidates:
        return None
    return max(candidates, key=os.path.getsize)


def build_download_options(job, tmpdir):
    mode = job["mode"]
    quality = job["quality"]

    options = ydl_base_options()
    options["outtmpl"] = os.path.join(tmpdir, "%(title)s.%(ext)s")
    options["progress_hooks"] = [lambda data: update_job_progress(job["id"], data)]

    if mode == "audio":
        options["format"] = "bestaudio/best"
        options["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ]
    elif quality == "sd":
        options["format"] = (
            "bestvideo[height<=480]+bestaudio/best[height<=480]/bestvideo+bestaudio/best"
        )
        options["merge_output_format"] = "mp4"
    else:
        options["format"] = "bestvideo+bestaudio/best"
        options["merge_output_format"] = "mp4"

    return options


def update_job_progress(job_id, data):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return

        status = data.get("status")
        if status == "downloading":
            total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
            downloaded = data.get("downloaded_bytes") or 0
            job["progress"] = round(downloaded / total * 100, 1) if total else 0.0
            job["status"] = "downloading"
            job["speed"] = format_speed(data.get("speed"))
            job["eta"] = format_eta(data.get("eta"))
        elif status == "finished":
            job["progress"] = 100.0
            job["status"] = "processing"
            job["speed"] = ""
            job["eta"] = ""


def run_download(job_id):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
    if not job:
        return

    tmpdir = tempfile.mkdtemp(prefix="youhub-")
    job["dir"] = tmpdir

    try:
        with yt_dlp.YoutubeDL(build_download_options(job, tmpdir)) as ydl:
            info = ydl.extract_info(job["url"], download=True)

        path = find_downloaded_file(tmpdir)
        if not path:
            raise RuntimeError("The downloaded file could not be found.")

        with JOBS_LOCK:
            job.update(
                status="done",
                progress=100.0,
                speed="",
                eta="",
                title=info.get("title") or job.get("title") or "",
                filename=os.path.basename(path),
                path=path,
            )
        threading.Timer(JOB_TTL, cleanup_job, args=(job_id,)).start()
    except Exception as exc:  # noqa: BLE001
        with JOBS_LOCK:
            job.update(status="error", error=str(exc), speed="", eta="")
        shutil.rmtree(tmpdir, ignore_errors=True)


def cleanup_job(job_id):
    with JOBS_LOCK:
        job = JOBS.pop(job_id, None)
    if job and job.get("dir"):
        shutil.rmtree(job["dir"], ignore_errors=True)


@app.post("/api/download")
def api_start_download():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    mode = data.get("mode", "video")
    quality = data.get("quality", "hq")

    if not is_youtube_url(url):
        return jsonify({"error": "A valid YouTube link is required."}), 400
    if mode not in ("video", "audio"):
        return jsonify({"error": "Unknown download mode."}), 400
    if quality not in ("hq", "sd"):
        return jsonify({"error": "Unknown video quality."}), 400

    job_id = uuid.uuid4().hex
    with JOBS_LOCK:
        JOBS[job_id] = {
            "id": job_id,
            "url": url,
            "mode": mode,
            "quality": quality,
            "status": "queued",
            "progress": 0.0,
            "speed": "",
            "eta": "",
            "title": "",
            "filename": "",
            "error": "",
            "created": time.time(),
        }

    threading.Thread(target=run_download, args=(job_id,), daemon=True).start()
    return jsonify({"job_id": job_id}), 202


@app.get("/api/download/<job_id>")
def api_download_status(job_id):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return jsonify({"error": "Download not found."}), 404
        payload = {
            key: job.get(key)
            for key in (
                "id",
                "status",
                "progress",
                "speed",
                "eta",
                "title",
                "filename",
                "error",
                "mode",
                "quality",
            )
        }
    return jsonify(payload)


@app.get("/api/download/<job_id>/file")
def api_download_file(job_id):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return jsonify({"error": "Download not found."}), 404
        path = job.get("path")
        filename = job.get("filename") or "video.mp4"
        ready = job.get("status") == "done" and path and os.path.isfile(path)
    if not ready:
        return jsonify({"error": "Download is not ready yet."}), 409
    return send_file(
        path,
        as_attachment=True,
        download_name=filename,
        mimetype="application/octet-stream",
    )


@app.get("/")
def serve_index():
    return send_from_directory(STATIC_DIR, "index.html")


@app.get("/<path:path>")
def serve_static(path):
    if path.startswith("api/"):
        return jsonify({"error": "API endpoint not found."}), 404
    target = (STATIC_DIR / path).resolve()
    try:
        target.relative_to(STATIC_DIR.resolve())
    except ValueError:
        return jsonify({"error": "Not found."}), 404
    if target.is_file():
        return send_from_directory(STATIC_DIR, path)
    return send_from_directory(STATIC_DIR, "index.html")


def check_ffmpeg():
    if getattr(sys, "frozen", False):
        for name in ("ffmpeg.exe", "ffprobe.exe", "ffmpeg", "ffprobe"):
            if (BASE_DIR / name).is_file():
                os.environ["PATH"] = f"{BASE_DIR}{os.pathsep}{os.environ.get('PATH', '')}"
                break
    missing = [tool for tool in ("ffmpeg", "ffprobe") if not shutil.which(tool)]
    if missing:
        raise RuntimeError(
            f"Required tool(s) not found in PATH: {', '.join(missing)}. "
            "Install ffmpeg and try again."
        )


check_ffmpeg()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5174))
    if getattr(sys, "frozen", False):
        threading.Timer(1.0, webbrowser.open, args=(f"http://localhost:{port}",)).start()
    app.run(host="0.0.0.0", port=port, threaded=True)
