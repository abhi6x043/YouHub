# YouHub

A small, self-contained web app to search YouTube and download videos or audio.
One Flask server serves the static frontend **and** the JSON API, backed by
[yt-dlp](https://github.com/yt-dlp/yt-dlp) and ffmpeg.

## Features

- Search YouTube and get the top 10 results, or paste a direct video link
- Clean, responsive UI built with native web components (no frontend build step)
- Download video (HD/SD) or audio (MP3) without leaving the page
- Live progress bar with speed/ETA while the download runs in the background
- Single server, single port, no CORS or separate frontend dev server

## Requirements

- Python 3.8+
- `ffmpeg` and `ffprobe` available in `PATH`
- Network access to YouTube

### Install ffmpeg (Linux)

```sh
sudo apt-get update
sudo apt-get install ffmpeg
```

## Run locally

```sh
pip install flask yt-dlp
python server/app.py
```

Open <http://localhost:5174>.

Set `PORT` to change the port:

```sh
PORT=8080 python server/app.py
```

## Docker

```sh
docker build -t youhub .
docker run -p 5174:5174 youhub
```

Open <http://localhost:5174>.

## API

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/search?q=...` | Top 10 YouTube results for a query |
| `GET` | `/api/info?url=...` | Metadata for a single video |
| `POST` | `/api/download` | Start a background job (`{url, mode, quality}`) |
| `GET` | `/api/download/<id>` | Poll job status/progress |
| `GET` | `/api/download/<id>/file` | Download the finished file |

`mode` is `video` or `audio`; `quality` is `hq` or `sd` (ignored for audio).

## Project layout

```
server/
  app.py            Flask app + yt-dlp jobs
  static/
    index.html
    style.css
    app.js          native web components
Dockerfile
```

## Notes

- Finished files are kept in a temp directory for one hour, then cleaned up.
- Downloads run in background threads; the page polls job progress and triggers
  the browser download when the file is ready.
