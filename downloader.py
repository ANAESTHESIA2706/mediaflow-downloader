import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import yt_dlp

ANSI_ESCAPE_RE = re.compile(r"\x1B(?:\[[0-?]*[ -/]*[@-~]|[@-Z\\-_])")
TEMP_SUFFIXES = (".part", ".ytdl", ".temp")
ALLOWED_COOKIE_BROWSERS = ("firefox", "chrome", "edge", "brave", "opera", "vivaldi")
MAX_COOKIE_FILE_BYTES = 2 * 1024 * 1024
YOUTUBE_LOGIN_COOKIE_NAMES = frozenset(
    {"LOGIN_INFO", "SID", "__Secure-1PSID", "__Secure-3PSID", "SAPISID", "HSID", "SSID"}
)
AUTH_ERROR_MARKERS = (
    "sign in to confirm",
    "not a bot",
    "login_required",
    "login required",
    "use --cookies",
    "cookies-from-browser",
    "http error 429",
    "too many requests",
    "empty media response",
    "authentication",
)


def is_auth_required_error(exc: Exception | str) -> bool:
    """Return True if an extraction/download error indicates login or cookie auth is needed."""
    msg = ANSI_ESCAPE_RE.sub("", str(exc)).lower()
    return any(marker in msg for marker in AUTH_ERROR_MARKERS)


def summarize_browser_cookie_error(browser: str, exc: Exception) -> str:
    """Turn raw yt-dlp browser-cookie extraction errors into a short, readable reason."""
    msg = str(exc).lower()
    name = browser.capitalize()
    if "dpapi" in msg or "decrypt" in msg:
        return f"{name}: Windows cookie encryption blocked access"
    if "could not copy" in msg or "permission" in msg or "locked" in msg:
        return f"{name}: close browser or use Firefox (DB locked)"
    if "could not find" in msg or "no such file" in msg or "not exist" in msg:
        return f"{name}: not installed"
    return f"{name}: unavailable"


def detect_js_runtimes() -> dict[str, dict[str, str]]:
    """Discover installed JS runtimes (deno/node/bun/quickjs) for yt-dlp EJS solving."""
    runtimes: dict[str, dict[str, str]] = {}
    for name, binary in (("deno", "deno"), ("node", "node"), ("bun", "bun"), ("quickjs", "qjs")):
        path = shutil.which(binary)
        if path:
            runtimes[name] = {"path": path}
    return runtimes


class DownloadCancelledError(Exception):
    """Raised when a download job is cancelled by the user."""


QUALITY_PROFILES = {
    "best": {
        "label": "Best Video (MP4)",
        "format": "bestvideo+bestaudio/best",
        "merge_output_format": "mp4",
        "audio_only": False,
    },
    "1080p": {
        "label": "1080p Full HD (MP4)",
        "format": "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best",
        "merge_output_format": "mp4",
        "audio_only": False,
    },
    "720p": {
        "label": "720p HD (MP4)",
        "format": "bestvideo[height<=720]+bestaudio/best[height<=720]/best",
        "merge_output_format": "mp4",
        "audio_only": False,
    },
    "480p": {
        "label": "480p SD (MP4)",
        "format": "bestvideo[height<=480]+bestaudio/best[height<=480]/best",
        "merge_output_format": "mp4",
        "audio_only": False,
    },
    "mp3_320": {
        "label": "Audio MP3 (320 kbps)",
        "format": "bestaudio/best",
        "codec": "mp3",
        "bitrate": "320",
        "audio_only": True,
    },
    "mp3_192": {
        "label": "Audio MP3 (192 kbps)",
        "format": "bestaudio/best",
        "codec": "mp3",
        "bitrate": "192",
        "audio_only": True,
    },
    "wav": {
        "label": "Audio WAV (Uncompressed)",
        "format": "bestaudio/best",
        "codec": "wav",
        "bitrate": "0",
        "audio_only": True,
    },
}


def validate_url(url: str) -> bool:
    """Allow only valid HTTP/HTTPS URLs to prevent local file/SSRF abuse."""
    if not isinstance(url, str):
        return False
    stripped = url.strip()
    if not stripped or any(ch.isspace() for ch in stripped):
        return False
    try:
        parsed = urlparse(stripped)
        return parsed.scheme in ("http", "https") and bool(parsed.netloc)
    except Exception:
        return False


def detect_platform(url: str) -> str:
    """Identify the media platform from a URL hostname."""
    host = urlparse(url.strip()).netloc.lower()
    if "youtube.com" in host or "youtu.be" in host:
        return "YouTube"
    if "instagram.com" in host:
        return "Instagram"
    if "facebook.com" in host or "fb.watch" in host:
        return "Facebook"
    if "twitter.com" in host or "x.com" in host:
        return "X / Twitter"
    if "reddit.com" in host or "redd.it" in host:
        return "Reddit"
    if "tiktok.com" in host:
        return "TikTok"
    if "vimeo.com" in host:
        return "Vimeo"
    return "Web Media"


def is_ffmpeg_available() -> bool:
    """Return True if FFmpeg is available on PATH."""
    return shutil.which("ffmpeg") is not None


def is_cloud_mode() -> bool:
    """Return True when running in a stateless cloud/Vercel environment."""
    return os.environ.get("VERCEL") == "1" or os.environ.get("MEDIAFLOW_CLOUD") == "1"


def is_valid_netscape_cookies(content: str) -> bool:
    """Check that uploaded cookie text resembles a Netscape cookies.txt file."""
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if "Netscape HTTP Cookie File" in line or "HTTP Cookie File" in line:
            return True
        if not line.startswith("#") and len(raw_line.split("\t")) >= 7:
            return True
    return False


def inspect_cookies_text(content: str) -> dict:
    """Summarize cookie count and whether signed-in YouTube auth cookies exist."""
    count = 0
    has_youtube_login = False
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = raw_line.split("\t")
        if len(parts) >= 7:
            count += 1
            domain = parts[0].lower()
            name = parts[5]
            if ("youtube.com" in domain or "google.com" in domain) and name in YOUTUBE_LOGIN_COOKIE_NAMES:
                has_youtube_login = True
    return {"cookie_count": count, "has_youtube_login": has_youtube_login}


class DownloadManager:
    """Manages threaded yt-dlp downloads, job tracking, and local file storage."""

    def __init__(
        self,
        download_dir: Path,
        cookie_file: Path | None = None,
        max_workers: int = 3,
    ):
        self.download_dir = download_dir.resolve()
        self.download_dir.mkdir(parents=True, exist_ok=True)
        self.cookie_file = cookie_file.resolve() if cookie_file else (self.download_dir.parent / "cookies.txt")
        self.cookie_mode = self._initial_cookie_mode()
        self.cookie_browser = ""
        self._auto_browser = ""
        self.jobs: dict[str, dict] = {}
        self._cancelled_jobs: set[str] = set()
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="mediaflow-dl",
        )

    def _initial_cookie_mode(self) -> str:
        if self.cookie_file.is_file():
            try:
                info = inspect_cookies_text(self.cookie_file.read_text(encoding="utf-8", errors="ignore"))
                if info["cookie_count"] > 0:
                    return "file"
            except OSError:
                pass
        return "auto"

    def get_auth_status(self) -> dict:
        """Return current yt-dlp cookie authentication settings without exposing secrets."""
        with self._lock:
            has_file = self.cookie_file.is_file()
            if self.cookie_mode == "file" and not has_file:
                self.cookie_mode = "auto"
            cookie_info = {"cookie_count": 0, "has_youtube_login": False}
            if has_file:
                try:
                    cookie_info = inspect_cookies_text(
                        self.cookie_file.read_text(encoding="utf-8", errors="ignore")
                    )
                except OSError:
                    pass
            return {
                "mode": self.cookie_mode,
                "browser": self.cookie_browser,
                "auto_browser": self._auto_browser,
                "has_cookie_file": has_file,
                "cookie_count": cookie_info["cookie_count"],
                "has_youtube_login": cookie_info["has_youtube_login"],
                "allowed_browsers": list(ALLOWED_COOKIE_BROWSERS),
            }

    def set_cookie_auth(self, mode: str, browser: str = "") -> dict:
        """Configure yt-dlp cookie authentication mode ('auto', 'none', 'file', or 'browser')."""
        mode = (mode or "auto").strip().lower()
        browser = (browser or "").strip().lower()

        with self._lock:
            if mode in ("auto", "none"):
                self.cookie_mode = mode
                self.cookie_browser = ""
                if mode == "none":
                    self._auto_browser = ""
            elif mode == "file":
                if not self.cookie_file.is_file():
                    raise ValueError("No cookies.txt file uploaded yet.")
                self.cookie_mode = "file"
                self.cookie_browser = ""
            elif mode == "browser":
                if browser not in ALLOWED_COOKIE_BROWSERS:
                    raise ValueError(
                        f"Unsupported browser '{browser}'. Choose one of: {', '.join(ALLOWED_COOKIE_BROWSERS)}."
                    )
                self.cookie_mode = "browser"
                self.cookie_browser = browser
            else:
                raise ValueError("Invalid auth mode. Expected 'auto', 'none', 'file', or 'browser'.")

        return self.get_auth_status()

    def save_cookies_file(self, raw_bytes: bytes) -> dict:
        """Validate and store a Netscape cookies.txt file locally, then activate file auth."""
        if not raw_bytes:
            raise ValueError("Uploaded cookies.txt file is empty.")
        if len(raw_bytes) > MAX_COOKIE_FILE_BYTES:
            raise ValueError("cookies.txt exceeds the 2 MB limit.")

        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("cookies.txt must be a valid UTF-8 text file.") from exc

        if not is_valid_netscape_cookies(text):
            raise ValueError(
                "Invalid format. Please upload a Netscape-format cookies.txt file exported from your browser."
            )
        summary = inspect_cookies_text(text)
        if summary["cookie_count"] == 0:
            raise ValueError(
                "This cookies.txt contains 0 cookies. Make sure you export cookies while on youtube.com and signed in."
            )

        self.cookie_file.parent.mkdir(parents=True, exist_ok=True)
        self.cookie_file.write_text(text, encoding="utf-8")
        with self._lock:
            self.cookie_mode = "file"
            self.cookie_browser = ""
        return self.get_auth_status()

    def delete_cookies_file(self) -> dict:
        """Remove the stored cookies.txt file and fall back to auto mode if file mode was active."""
        if self.cookie_file.is_file():
            self.cookie_file.unlink()
        with self._lock:
            if self.cookie_mode == "file":
                self.cookie_mode = "auto"
        return self.get_auth_status()

    def _apply_cookie_opts(
        self,
        ydl_opts: dict,
        browser_override: str | None = None,
        cookies_text: str | None = None,
        temp_cookie_dir: Path | None = None,
    ):
        """Attach JS runtimes and cookiefile/browser auth options to yt-dlp."""
        js_runtimes = detect_js_runtimes()
        if js_runtimes:
            ydl_opts["js_runtimes"] = js_runtimes
            ydl_opts["remote_components"] = ["ejs:github"]

        if cookies_text:
            if not is_valid_netscape_cookies(cookies_text):
                raise ValueError(
                    "Invalid format. Please upload a Netscape-format cookies.txt file exported from your browser."
                )
            cookie_root = temp_cookie_dir or Path(tempfile.mkdtemp(prefix="mf_cookie_"))
            cookie_path = cookie_root / "cookies.txt"
            cookie_path.write_text(cookies_text, encoding="utf-8")
            ydl_opts["cookiefile"] = str(cookie_path)
            ydl_opts["_temp_cookie_dir"] = str(cookie_root)
            return

        if is_cloud_mode():
            return

        if browser_override is not None:
            if browser_override in ALLOWED_COOKIE_BROWSERS:
                ydl_opts["cookiesfrombrowser"] = (browser_override,)
            return

        with self._lock:
            mode = self.cookie_mode
            browser = self.cookie_browser
            auto_browser = self._auto_browser
            has_file = self.cookie_file.is_file()

        if mode == "file" and has_file:
            ydl_opts["cookiefile"] = str(self.cookie_file)
        elif mode == "browser" and browser in ALLOWED_COOKIE_BROWSERS:
            ydl_opts["cookiesfrombrowser"] = (browser,)
        elif mode == "auto" and auto_browser in ALLOWED_COOKIE_BROWSERS:
            ydl_opts["cookiesfrombrowser"] = (auto_browser,)

    def _run_ydl_with_auto_fallback(self, url: str, build_opts, run_fn, on_retry=None):
        """Execute a yt-dlp operation, automatically falling back to installed browser cookies in auto mode."""
        with self._lock:
            mode = self.cookie_mode
            cached_auto = self._auto_browser

        initial_opts = build_opts(None)
        try:
            return run_fn(initial_opts)
        except DownloadCancelledError:
            raise
        except Exception as initial_exc:
            if is_cloud_mode() or mode != "auto" or not is_auth_required_error(initial_exc):
                raise

            candidates = [b for b in ALLOWED_COOKIE_BROWSERS if b != cached_auto]
            notes: list[str] = []

            for browser in candidates:
                if on_retry:
                    on_retry(browser)
                try:
                    # Verify the browser cookie store is readable before running extraction
                    yt_dlp.cookies.extract_cookies_from_browser(browser)
                except Exception as probe_exc:
                    notes.append(summarize_browser_cookie_error(browser, probe_exc))
                    continue

                try:
                    result = run_fn(build_opts(browser))
                    with self._lock:
                        self._auto_browser = browser
                    return result
                except DownloadCancelledError:
                    raise
                except Exception as browser_exc:
                    if is_auth_required_error(browser_exc):
                        notes.append(f"{browser.capitalize()}: not signed in for this site")
                        continue
                    raise

            clean_err = ANSI_ESCAPE_RE.sub("", str(initial_exc)).strip()
            if notes:
                detail = "; ".join(notes[:3])
                raise RuntimeError(
                    f"{clean_err} | Auto browser-cookie attempts: {detail}. "
                    "Sign in via Firefox or upload cookies.txt in Authentication settings."
                ) from initial_exc
            raise

    def fetch_info(self, url: str, cookies_text: str | None = None) -> dict:
        """Fetch media metadata without downloading the media file."""
        url = url.strip()
        if not validate_url(url):
            raise ValueError("Please enter a valid http:// or https:// URL.")

        temp_cookie_dir: Path | None = None
        if cookies_text:
            temp_cookie_dir = Path(tempfile.mkdtemp(prefix="mf_info_cookie_"))

        def build_opts(browser_override: str | None) -> dict:
            opts = {
                "quiet": True,
                "no_warnings": True,
                "noplaylist": True,
                "skip_download": True,
            }
            self._apply_cookie_opts(
                opts,
                browser_override=browser_override,
                cookies_text=cookies_text,
                temp_cookie_dir=temp_cookie_dir,
            )
            opts.pop("_temp_cookie_dir", None)
            return opts

        def run_extract(opts: dict) -> dict:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
                if not isinstance(info, dict):
                    raise ValueError("Could not extract media metadata.")
                return info

        try:
            info = self._run_ydl_with_auto_fallback(url, build_opts, run_extract)
        finally:
            if temp_cookie_dir:
                shutil.rmtree(temp_cookie_dir, ignore_errors=True)

        return {
            "title": info.get("title") or "Untitled Media",
            "uploader": info.get("uploader") or info.get("channel") or "Unknown Creator",
            "duration": info.get("duration") or 0,
            "thumbnail": info.get("thumbnail") or "",
            "platform": detect_platform(url),
            "url": url,
        }

    def download_to_temp(
        self,
        url: str,
        quality: str = "best",
        cookies_text: str | None = None,
    ) -> tuple[Path, Path, str]:
        """Download media synchronously into an isolated temp folder for direct HTTP streaming."""
        url = url.strip()
        if not validate_url(url):
            raise ValueError(f"Invalid URL: {url}")

        if quality not in QUALITY_PROFILES:
            quality = "best"

        profile = QUALITY_PROFILES[quality]
        tmpdir = Path(tempfile.mkdtemp(prefix="mf_stream_"))
        hook_state: dict = {}

        def postprocessor_hook(d: dict):
            if d.get("status") == "finished":
                filepath = (d.get("info_dict") or {}).get("filepath")
                if filepath:
                    hook_state["postprocessed_file"] = filepath

        def progress_hook(d: dict):
            if d.get("status") == "finished" and d.get("filename"):
                hook_state["downloaded_file"] = d["filename"]

        try:
            ydl_opts = {
                "outtmpl": str(tmpdir / "%(title).80s [%(id)s].%(ext)s"),
                "windowsfilenames": True,
                "noplaylist": True,
                "quiet": True,
                "no_warnings": True,
                "format": profile["format"],
                "progress_hooks": [progress_hook],
                "postprocessor_hooks": [postprocessor_hook],
            }
            if profile["audio_only"]:
                pp = {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": profile["codec"],
                }
                if profile["bitrate"] != "0":
                    pp["preferredquality"] = profile["bitrate"]
                ydl_opts["postprocessors"] = [pp]
            else:
                ydl_opts["merge_output_format"] = profile["merge_output_format"]

            self._apply_cookie_opts(
                ydl_opts,
                cookies_text=cookies_text,
                temp_cookie_dir=tmpdir,
            )
            ydl_opts.pop("_temp_cookie_dir", None)

            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=True) or {}
                title = info.get("title") or "Downloaded Media"
                candidates: list[str] = []
                if hook_state.get("postprocessed_file"):
                    candidates.append(hook_state["postprocessed_file"])
                requested = info.get("requested_downloads")
                if requested and isinstance(requested, list) and requested[0].get("filepath"):
                    candidates.append(requested[0]["filepath"])
                if hook_state.get("downloaded_file"):
                    candidates.append(hook_state["downloaded_file"])
                if isinstance(info, dict):
                    prepared = ydl.prepare_filename(info)
                    ext = profile["codec"] if profile["audio_only"] else profile["merge_output_format"]
                    candidates.append(str(Path(prepared).with_suffix(f".{ext}")))
                    candidates.append(prepared)

                output_path: Path | None = None
                for cand in candidates:
                    p = Path(cand)
                    if p.is_file() and p.resolve().parent == tmpdir.resolve() and p.name != "cookies.txt":
                        output_path = p
                        break

                if not output_path:
                    for entry in tmpdir.iterdir():
                        if entry.is_file() and entry.name != "cookies.txt":
                            output_path = entry
                            break

                if not output_path:
                    raise RuntimeError("Download finished but no output media file was produced.")

                return tmpdir, output_path, title
        except Exception:
            shutil.rmtree(tmpdir, ignore_errors=True)
            raise

    def start_download(self, url: str, quality: str = "best") -> dict:
        """Queue a single background download job and return its initial state."""
        url = url.strip()
        if not validate_url(url):
            raise ValueError(f"Invalid URL: {url}")

        if quality not in QUALITY_PROFILES:
            quality = "best"

        job_id = str(uuid.uuid4())[:8]
        profile = QUALITY_PROFILES[quality]

        job = {
            "id": job_id,
            "url": url,
            "platform": detect_platform(url),
            "quality": quality,
            "quality_label": profile["label"],
            "title": "Fetching media info...",
            "status": "queued",
            "progress": 0.0,
            "speed": "",
            "eta": "",
            "filename": None,
            "error": None,
            "created_at": time.time(),
        }

        with self._lock:
            self.jobs[job_id] = job

        self._executor.submit(self._run_download, job_id, url, quality)
        return dict(job)

    def cancel_job(self, job_id: str) -> bool:
        """Request cancellation for a queued or active download job."""
        with self._lock:
            job = self.jobs.get(job_id)
            if not job:
                return False
            if job["status"] not in ("queued", "downloading", "processing"):
                return False
            self._cancelled_jobs.add(job_id)
            if job["status"] == "queued":
                job["status"] = "cancelled"
                job["speed"] = ""
                job["eta"] = ""
                job["error"] = "Cancelled by user."
            return True

    def retry_job(self, job_id: str) -> dict | None:
        """Re-queue an existing failed or cancelled job with the same URL and quality."""
        with self._lock:
            job = self.jobs.get(job_id)
            if not job:
                return None
            url = job["url"]
            quality = job["quality"]
        return self.start_download(url, quality)

    def _is_cancelled(self, job_id: str) -> bool:
        with self._lock:
            return job_id in self._cancelled_jobs

    def _update_job(self, job_id: str, **updates):
        with self._lock:
            if job_id in self.jobs:
                self.jobs[job_id].update(updates)

    def _build_ydl_opts(
        self,
        job_id: str,
        quality: str,
        hook_state: dict,
        browser_override: str | None = None,
    ) -> dict:
        profile = QUALITY_PROFILES[quality]

        def progress_hook(d: dict):
            if self._is_cancelled(job_id):
                raise DownloadCancelledError("Cancelled by user.")

            info_dict = d.get("info_dict") or {}
            title = info_dict.get("title")
            if title and not hook_state.get("title_set"):
                hook_state["title_set"] = True
                self._update_job(job_id, title=title)

            status = d.get("status")
            if status == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                downloaded = d.get("downloaded_bytes") or 0
                if total and total > 0:
                    pct = round((downloaded / total) * 100, 1)
                else:
                    raw_pct = ANSI_ESCAPE_RE.sub("", d.get("_percent_str", "0%")).strip().replace("%", "")
                    try:
                        pct = float(raw_pct)
                    except ValueError:
                        pct = 0.0

                speed = ANSI_ESCAPE_RE.sub("", d.get("_speed_str", "")).strip()
                eta = ANSI_ESCAPE_RE.sub("", d.get("_eta_str", "")).strip()
                self._update_job(
                    job_id,
                    status="downloading",
                    progress=min(pct, 99.9),
                    speed=speed,
                    eta=eta,
                )
            elif status == "finished":
                if d.get("filename"):
                    hook_state["downloaded_file"] = d["filename"]
                self._update_job(
                    job_id,
                    status="processing",
                    progress=99.9,
                    speed="Merging / Converting...",
                    eta="",
                )

        def postprocessor_hook(d: dict):
            if d.get("status") == "finished":
                filepath = (d.get("info_dict") or {}).get("filepath")
                if filepath:
                    hook_state["postprocessed_file"] = filepath

        ydl_opts = {
            "outtmpl": str(self.download_dir / "%(title).80s [%(id)s].%(ext)s"),
            "windowsfilenames": True,
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "format": profile["format"],
            "progress_hooks": [progress_hook],
            "postprocessor_hooks": [postprocessor_hook],
        }
        self._apply_cookie_opts(ydl_opts, browser_override=browser_override)

        if profile["audio_only"]:
            pp = {
                "key": "FFmpegExtractAudio",
                "preferredcodec": profile["codec"],
            }
            if profile["bitrate"] != "0":
                pp["preferredquality"] = profile["bitrate"]
            ydl_opts["postprocessors"] = [pp]
        else:
            ydl_opts["merge_output_format"] = profile["merge_output_format"]

        return ydl_opts

    def _resolve_output_filename(self, ydl, info: dict, quality: str, hook_state: dict) -> str | None:
        """Determine the final output filename on disk after post-processing."""
        profile = QUALITY_PROFILES[quality]
        candidates: list[str] = []

        if hook_state.get("postprocessed_file"):
            candidates.append(hook_state["postprocessed_file"])

        requested = info.get("requested_downloads") if isinstance(info, dict) else None
        if requested and isinstance(requested, list) and requested[0].get("filepath"):
            candidates.append(requested[0]["filepath"])

        if hook_state.get("downloaded_file"):
            candidates.append(hook_state["downloaded_file"])

        if isinstance(info, dict):
            prepared = ydl.prepare_filename(info)
            if profile["audio_only"]:
                candidates.append(str(Path(prepared).with_suffix(f".{profile['codec']}")))
            else:
                candidates.append(str(Path(prepared).with_suffix(f".{profile['merge_output_format']}")))
            candidates.append(prepared)

        for candidate in candidates:
            path = Path(candidate)
            if path.is_file() and path.resolve().parent == self.download_dir:
                return path.name

        return Path(candidates[0]).name if candidates else None

    def _run_download(self, job_id: str, url: str, quality: str):
        if self._is_cancelled(job_id):
            self._update_job(
                job_id,
                status="cancelled",
                error="Cancelled by user.",
                speed="",
                eta="",
            )
            return

        hook_state: dict = {}
        try:
            self._update_job(job_id, status="downloading")

            def build_opts(browser_override: str | None) -> dict:
                hook_state.clear()
                return self._build_ydl_opts(
                    job_id,
                    quality,
                    hook_state,
                    browser_override=browser_override,
                )

            def run_download(opts: dict) -> tuple[str, str | None]:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(url, download=True)
                    title = (info.get("title") if isinstance(info, dict) else None) or "Downloaded Media"
                    filename = self._resolve_output_filename(ydl, info or {}, quality, hook_state)
                    return title, filename

            def on_retry(browser: str):
                self._update_job(
                    job_id,
                    speed=f"Retrying with {browser.capitalize()} cookies...",
                    eta="",
                )

            title, filename = self._run_ydl_with_auto_fallback(
                url, build_opts, run_download, on_retry=on_retry
            )
            self._update_job(
                job_id,
                title=title,
                status="completed",
                progress=100.0,
                speed="",
                eta="",
                filename=filename,
            )
        except DownloadCancelledError:
            self._update_job(
                job_id,
                status="cancelled",
                error="Cancelled by user.",
                speed="",
                eta="",
            )
        except Exception as exc:
            if self._is_cancelled(job_id):
                self._update_job(
                    job_id,
                    status="cancelled",
                    error="Cancelled by user.",
                    speed="",
                    eta="",
                )
                return
            clean_err = ANSI_ESCAPE_RE.sub("", str(exc)).strip()
            self._update_job(
                job_id,
                status="error",
                error=clean_err or "Download failed.",
                speed="",
                eta="",
            )

    def get_jobs(self) -> list[dict]:
        with self._lock:
            return [
                dict(job)
                for job in sorted(self.jobs.values(), key=lambda j: j["created_at"], reverse=True)
            ]

    def clear_finished_jobs(self):
        with self._lock:
            active_ids = {
                jid
                for jid, job in self.jobs.items()
                if job["status"] in ("queued", "downloading", "processing")
            }
            self.jobs = {jid: self.jobs[jid] for jid in active_ids}
            self._cancelled_jobs.intersection_update(active_ids)

    def resolve_safe_path(self, filename: str) -> Path | None:
        """Prevent directory traversal by confirming file resides inside download_dir."""
        if not filename or Path(filename).name != filename:
            return None
        candidate = (self.download_dir / filename).resolve()
        if candidate.parent != self.download_dir or not candidate.is_file():
            return None
        return candidate

    def list_files(self) -> list[dict]:
        files = []
        for entry in self.download_dir.iterdir():
            if not entry.is_file():
                continue
            if entry.suffix.lower() in TEMP_SUFFIXES:
                continue
            stat = entry.stat()
            files.append(
                {
                    "name": entry.name,
                    "size": stat.st_size,
                    "ext": entry.suffix.lstrip(".").upper() or "FILE",
                    "modified": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
                    "mtime": stat.st_mtime,
                }
            )
        files.sort(key=lambda f: f["mtime"], reverse=True)
        return files

    def delete_file(self, filename: str) -> bool:
        target = self.resolve_safe_path(filename)
        if not target:
            return False
        target.unlink()
        return True

    def clear_all_files(self) -> int:
        deleted = 0
        for entry in self.download_dir.iterdir():
            if entry.is_file() and entry.suffix.lower() not in TEMP_SUFFIXES:
                try:
                    entry.unlink()
                    deleted += 1
                except OSError:
                    pass
        self.clear_finished_jobs()
        return deleted
