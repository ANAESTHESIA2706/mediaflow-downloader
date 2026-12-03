# MediaFlow — Local Full-Stack Media Downloader

![Python](https://img.shields.io/badge/Python-3.11+-blue?logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-REST%20API-black?logo=flask)
![yt-dlp](https://img.shields.io/badge/Engine-yt--dlp%20%2B%20FFmpeg-red)
![License](https://img.shields.io/badge/License-MIT-green)

**MediaFlow** is a self-hosted, ad-free local web application built with **Python (Flask)**, **yt-dlp**, **FFmpeg**, and vanilla **HTML/CSS/JS**. It enables single and bulk downloading of public, non-DRM media with real-time progress tracking, resolution control, audio extraction (MP3/WAV), and an in-browser media library.

## Key Engineering Features
- **Asynchronous Job Queue:** Runs downloads in a bounded background thread pool (`ThreadPoolExecutor`) with `yt-dlp` progress and post-processor hooks so the Flask server stays responsive and streams live percentage, speed, and ETA.
- **Format & Quality Control:** Supports Best Available MP4, 1080p, 720p, 480p, MP3 (320/192 kbps), and uncompressed WAV via FFmpeg post-processing.
- **Metadata Previews:** Fetches video thumbnail, title, duration, and creator metadata before starting a download.
- **Local Library, In-Browser Playback & ZIP Export:** Browse downloaded files, preview video/audio directly in the browser, cancel or retry jobs, remove individual items, or export everything as a streamed ZIP archive without exhausting RAM.
- **Security Hardening:** Localhost-only binding (`127.0.0.1`), HTTP/HTTPS URL validation, `pathlib` directory-traversal protection, and XSS-safe DOM rendering.

## Prerequisites
- **Python 3.11+**
- **FFmpeg** installed and added to system `PATH`:
  - Windows: `winget install ffmpeg`
  - macOS: `brew install ffmpeg`
  - Linux: `sudo apt install ffmpeg`
- **Node.js** or **Deno** *(recommended for YouTube)*: `yt-dlp` uses an installed JS runtime (`node`, `deno`, `bun`, or `quickjs`) to solve YouTube challenges and unlock full format quality.

## Quick Start

### Deploy to Vercel
MediaFlow includes a `Dockerfile.vercel` container configuration with Python 3.11, FFmpeg, and Node.js. When running on Vercel (`VERCEL=1` / `MEDIAFLOW_CLOUD=1`), it automatically switches to stateless **Cloud Streaming Mode** (`/api/direct-download`), streaming files directly to each visitor's browser and cleaning up temporary files immediately.

### Option A: 1-Click Windows Launcher
Double-click `start.bat` to create the virtual environment (if needed), install dependencies, open `http://127.0.0.1:5000`, and start the server.

### Option B: Manual Setup

```bash
# 1. Clone the repository
git clone https://github.com/ANAESTHESIA2706/mediaflow-downloader.git
cd mediaflow-downloader

# 2. Create and activate a virtual environment
python -m venv venv
# Windows PowerShell:
.\venv\Scripts\Activate.ps1
# macOS / Linux:
source venv/bin/activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Run the local server
python app.py
```

Open **http://127.0.0.1:5000** in your browser.

### Mobile / Local Wi-Fi Access
The UI is responsive for mobile viewports (`320px+`). By default the server binds strictly to `127.0.0.1` for local security; to access it from your phone on your private home Wi-Fi, run:

```powershell
$env:MEDIAFLOW_HOST="0.0.0.0"; python app.py
```

Then open `http://<YOUR_PC_LOCAL_IP>:5000` in your phone's browser.

## How to Use

1. **Single Download:** Paste a media URL (or click **Paste**), optionally click **Preview** to inspect the thumbnail, creator, and duration, choose a video resolution (`Best`, `1080p`, `720p`, `480p`) or audio format (`MP3 320/192 kbps`, `WAV`), and click **Download Now**.
2. **Bulk Queue:** Switch to the **Bulk Queue** tab, paste multiple URLs (one per line), pick a target quality/format, and click **Queue All Downloads**. Live progress, speed, ETA, **Cancel**, and **Retry** controls appear in **Active & Recent Queue**.
3. **Library & Export:** Open the **Library** tab to play downloaded video/audio directly in the browser (**Play**), download individual files (**Save**), remove files (**Delete** / **Clear All**), or bundle everything into a streamed archive (**Download All (.zip)**).
4. **Zero-Config YouTube & Instagram Auth (`Auto` Mode):** By default, MediaFlow runs in **Auto** mode — it downloads directly first and **automatically falls back to your installed browser cookies** (`Firefox`, `Chrome`, `Edge`, `Brave`, etc.) if YouTube or Instagram asks for sign-in.
   - If Chrome or Edge on Windows blocks cookie reading while open (due to Windows cookie encryption/locking), either sign in via **Firefox** (works even while open) or expand **YouTube & Site Authentication (Cookies)** to upload a `cookies.txt` file once.
   - MediaFlow keeps `cookies.txt` strictly local (ignored by `.gitignore`) and never exposes cookie contents over the API.

## REST API Endpoints

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| GET | `/api/health` | Checks server status, FFmpeg availability, and cookie auth mode |
| GET | `/api/auth/cookies` | Returns current cookie authentication mode (never exposes cookie contents) |
| POST | `/api/auth/cookies` | Uploads `cookies.txt` or selects `--cookies-from-browser` mode |
| DELETE | `/api/auth/cookies` | Removes stored `cookies.txt` |
| POST | `/api/info` | Fetches media metadata preview for a URL |
| POST | `/api/download` | Queues a single download job |
| POST | `/api/bulk` | Queues multiple URLs simultaneously |
| GET | `/api/jobs` | Returns live status, progress, speed, and ETA of jobs |
| DELETE | `/api/jobs` | Clears finished, failed, and cancelled jobs from the queue |
| POST | `/api/jobs/<id>/cancel` | Cancels a queued or active download job |
| POST | `/api/jobs/<id>/retry` | Re-queues a failed or cancelled job |
| GET | `/api/files` | Lists downloaded files and storage usage |
| GET | `/api/files/zip` | Streams all local downloads as a `.zip` archive |
| GET | `/api/files/<name>` | Downloads a file (pass `?inline=1` for browser playback) |
| DELETE | `/api/files/<name>` | Safely removes a specific downloaded file |
| POST | `/api/files/clear` | Deletes all downloaded files and clears finished jobs |

## Running Tests

```bash
pytest
```

## Disclaimer

This project is built for personal archiving and educational purposes. It only supports publicly accessible, non-DRM content. Users are responsible for complying with copyright laws and platform Terms of Service.
