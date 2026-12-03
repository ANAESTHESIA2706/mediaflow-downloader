import io
import time
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from app import create_app
from downloader import DownloadManager, detect_platform, validate_url


class FakeYoutubeDL:
    """Mock yt_dlp.YoutubeDL for deterministic unit and API tests."""

    def __init__(self, opts, target_dir: Path, audio_ext: str | None = None):
        self.opts = opts
        self.target_dir = target_dir
        self.audio_ext = audio_ext

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def prepare_filename(self, info: dict) -> str:
        title = info.get("title", "Video")
        vid = info.get("id", "123")
        ext = info.get("ext", "mp4")
        return str(self.target_dir / f"{title} [{vid}].{ext}")

    def extract_info(self, url: str, download: bool = False) -> dict:
        info = {
            "id": "abc123",
            "title": "Sample Test Video",
            "uploader": "Test Channel",
            "duration": 95,
            "thumbnail": "https://example.com/thumb.jpg",
            "ext": "webm" if self.audio_ext else "mp4",
        }
        if not download:
            return info

        for hook in self.opts.get("progress_hooks", []):
            hook(
                {
                    "status": "downloading",
                    "downloaded_bytes": 500,
                    "total_bytes": 1000,
                    "_speed_str": "\x1b[0;32m2.5MiB/s\x1b[0m",
                    "_eta_str": "00:02",
                    "info_dict": info,
                }
            )

        out_ext = self.audio_ext or "mp4"
        final_file = self.target_dir / f"Sample Test Video [abc123].{out_ext}"
        final_file.write_bytes(b"fake-media-payload")

        for hook in self.opts.get("progress_hooks", []):
            hook({"status": "finished", "filename": str(final_file), "info_dict": info})

        if self.audio_ext:
            for pp_hook in self.opts.get("postprocessor_hooks", []):
                pp_hook({"status": "finished", "info_dict": {"filepath": str(final_file)}})

        info["requested_downloads"] = [{"filepath": str(final_file)}]
        return info


def test_validate_url():
    assert validate_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert validate_url("http://example.com/video.mp4")
    assert not validate_url("")
    assert not validate_url("file:///C:/Windows/win.ini")
    assert not validate_url("javascript:alert(1)")
    assert not validate_url("https://example.com/with spaces")


def test_detect_platform():
    assert detect_platform("https://youtu.be/abc") == "YouTube"
    assert detect_platform("https://www.instagram.com/reel/xyz/") == "Instagram"
    assert detect_platform("https://fb.watch/abc/") == "Facebook"
    assert detect_platform("https://x.com/user/status/123") == "X / Twitter"
    assert detect_platform("https://www.reddit.com/r/python/comments/1/") == "Reddit"
    assert detect_platform("https://www.tiktok.com/@a/video/1") == "TikTok"
    assert detect_platform("https://vimeo.com/12345") == "Vimeo"
    assert detect_platform("https://example.org/media.mp4") == "Web Media"


def test_path_traversal_protection(tmp_path: Path):
    manager = DownloadManager(tmp_path)
    safe_file = tmp_path / "video.mp4"
    safe_file.write_bytes(b"ok")

    outside = tmp_path.parent / "secret.txt"
    outside.write_text("secret", encoding="utf-8")

    assert manager.resolve_safe_path("video.mp4") == safe_file.resolve()
    assert manager.resolve_safe_path("../secret.txt") is None
    assert manager.resolve_safe_path("..\\secret.txt") is None
    assert manager.resolve_safe_path("sub/video.mp4") is None
    assert manager.resolve_safe_path("") is None


def test_temp_files_ignored_and_cleared(tmp_path: Path):
    manager = DownloadManager(tmp_path)
    (tmp_path / "good.mp4").write_bytes(b"1234")
    (tmp_path / "partial.part").write_bytes(b"12")
    (tmp_path / "meta.ytdl").write_bytes(b"12")
    (tmp_path / "mux.temp").write_bytes(b"12")

    listed = manager.list_files()
    assert [f["name"] for f in listed] == ["good.mp4"]

    deleted = manager.clear_all_files()
    assert deleted == 1
    assert not (tmp_path / "good.mp4").exists()
    assert (tmp_path / "partial.part").exists()
    assert (tmp_path / "mux.temp").exists()


def test_flask_routes_and_zip_streaming(tmp_path: Path):
    app = create_app(download_dir=tmp_path)
    app.config["TESTING"] = True
    client = app.test_client()

    res = client.get("/")
    assert res.status_code == 200
    assert b"MediaFlow" in res.data

    health = client.get("/api/health").get_json()
    assert health["status"] == "ok"
    assert isinstance(health["ffmpeg_available"], bool)

    # Empty library ZIP returns 404
    assert client.get("/api/files/zip").status_code == 404

    # Add two test files
    (tmp_path / "clip.mp4").write_bytes(b"mp4bytes")
    (tmp_path / "audio.wav").write_bytes(b"wavbytes")

    files_res = client.get("/api/files").get_json()
    assert files_res["count"] == 2
    assert files_res["total_size"] == 16

    zip_res = client.get("/api/files/zip")
    assert zip_res.status_code == 200
    assert zip_res.mimetype == "application/zip"
    with zipfile.ZipFile(io.BytesIO(zip_res.data), "r") as zf:
        assert sorted(zf.namelist()) == ["audio.wav", "clip.mp4"]
        assert zf.read("clip.mp4") == b"mp4bytes"

    # Inline vs attachment
    with client.get("/api/files/clip.mp4?inline=1") as inline_res:
        assert inline_res.status_code == 200
        assert "attachment" not in inline_res.headers.get("Content-Disposition", "")

    # Traversal attempt blocked
    assert client.get("/api/files/..%2Fapp.py").status_code == 404

    # Delete single file
    del_res = client.delete("/api/files/clip.mp4")
    assert del_res.status_code == 200
    assert not (tmp_path / "clip.mp4").exists()


def test_info_and_download_lifecycle(tmp_path: Path):
    app = create_app(download_dir=tmp_path)
    app.config["TESTING"] = True
    client = app.test_client()

    def ydl_factory(opts):
        return FakeYoutubeDL(opts, tmp_path, audio_ext="mp3")

    with patch("downloader.yt_dlp.YoutubeDL", side_effect=ydl_factory):
        info_res = client.post("/api/info", json={"url": "https://www.youtube.com/watch?v=abc123"})
        assert info_res.status_code == 200
        info_data = info_res.get_json()
        assert info_data["title"] == "Sample Test Video"
        assert info_data["platform"] == "YouTube"

        dl_res = client.post(
            "/api/download",
            json={"url": "https://www.youtube.com/watch?v=abc123", "quality": "mp3_320"},
        )
        assert dl_res.status_code == 202
        job_id = dl_res.get_json()["job"]["id"]

        for _ in range(30):
            jobs = client.get("/api/jobs").get_json()["jobs"]
            job = next(j for j in jobs if j["id"] == job_id)
            if job["status"] == "completed":
                break
            time.sleep(0.05)

        assert job["status"] == "completed"
        assert job["filename"] == "Sample Test Video [abc123].mp3"
        assert (tmp_path / "Sample Test Video [abc123].mp3").is_file()

        retry_res = client.post(f"/api/jobs/{job_id}/retry")
        assert retry_res.status_code == 202


def test_bulk_validation(tmp_path: Path):
    app = create_app(download_dir=tmp_path)
    app.config["TESTING"] = True
    client = app.test_client()

    def ydl_factory(opts):
        return FakeYoutubeDL(opts, tmp_path)

    with patch("downloader.yt_dlp.YoutubeDL", side_effect=ydl_factory):
        res = client.post(
            "/api/bulk",
            json={
                "urls": [
                    "https://www.youtube.com/watch?v=1",
                    "not-a-valid-url",
                    "ftp://invalid.example.com/file",
                ],
                "quality": "720p",
            },
        )
        assert res.status_code == 202
        data = res.get_json()
        assert len(data["jobs"]) == 1
        assert len(data["errors"]) == 2


def test_cookie_auth_endpoints_and_ydl_opts(tmp_path: Path):
    cookie_path = tmp_path / "cookies.txt"
    dl_dir = tmp_path / "downloads"
    app = create_app(download_dir=dl_dir, cookie_file=cookie_path)
    app.config["TESTING"] = True
    client = app.test_client()

    # Initial status defaults to 'auto' when no cookies.txt exists
    status = client.get("/api/auth/cookies").get_json()
    assert status["mode"] == "auto"
    assert status["has_cookie_file"] is False

    # Reject invalid cookie file
    bad_res = client.post(
        "/api/auth/cookies",
        data={"file": (io.BytesIO(b'{"invalid": true}'), "cookies.txt")},
        content_type="multipart/form-data",
    )
    assert bad_res.status_code == 400

    # Upload valid Netscape cookies.txt
    valid_cookies = (
        b"# Netscape HTTP Cookie File\n"
        b".youtube.com\tTRUE\t/\tTRUE\t1893456000\tSID\texample_value\n"
    )
    ok_res = client.post(
        "/api/auth/cookies",
        data={"file": (io.BytesIO(valid_cookies), "cookies.txt")},
        content_type="multipart/form-data",
    )
    assert ok_res.status_code == 200
    assert ok_res.get_json()["mode"] == "file"
    assert ok_res.get_json()["has_cookie_file"] is True
    assert ok_res.get_json()["has_youtube_login"] is True
    assert ok_res.get_json()["cookie_count"] == 1

    # Reject empty Netscape file with 0 cookies
    empty_res = client.post(
        "/api/auth/cookies",
        data={"file": (io.BytesIO(b"# Netscape HTTP Cookie File\n"), "cookies.txt")},
        content_type="multipart/form-data",
    )
    assert empty_res.status_code == 400

    # Warn via has_youtube_login=False when only non-login cookies exist
    anon_cookies = (
        b"# Netscape HTTP Cookie File\n"
        b".youtube.com\tTRUE\t/\tTRUE\t1893456000\tPREF\ttz=UTC\n"
    )
    anon_res = client.post(
        "/api/auth/cookies",
        data={"file": (io.BytesIO(anon_cookies), "cookies.txt")},
        content_type="multipart/form-data",
    )
    assert anon_res.status_code == 200
    assert anon_res.get_json()["has_youtube_login"] is False
    assert anon_res.get_json()["cookie_count"] == 1

    # Verify cookiefile is passed to yt_dlp.YoutubeDL
    captured_opts = []

    def ydl_factory(opts):
        captured_opts.append(dict(opts))
        return FakeYoutubeDL(opts, dl_dir)

    with patch("downloader.yt_dlp.YoutubeDL", side_effect=ydl_factory):
        res = client.post("/api/info", json={"url": "https://www.youtube.com/watch?v=abc123"})
        assert res.status_code == 200
        assert captured_opts[-1]["cookiefile"] == str(cookie_path.resolve())

        # Switch to browser cookies
        b_res = client.post("/api/auth/cookies", json={"mode": "browser", "browser": "firefox"})
        assert b_res.status_code == 200
        assert b_res.get_json()["mode"] == "browser"

        res = client.post("/api/info", json={"url": "https://www.youtube.com/watch?v=abc123"})
        assert res.status_code == 200
        assert captured_opts[-1]["cookiesfrombrowser"] == ("firefox",)

    # Invalid browser rejected
    assert client.post("/api/auth/cookies", json={"mode": "browser", "browser": "ie6"}).status_code == 400

    # Switch back to file mode, then delete cookies.txt -> falls back to 'auto'
    assert client.post("/api/auth/cookies", json={"mode": "file"}).status_code == 200
    del_res = client.delete("/api/auth/cookies")
    assert del_res.status_code == 200
    assert del_res.get_json()["has_cookie_file"] is False
    assert del_res.get_json()["mode"] == "auto"


def test_auto_browser_cookie_fallback(tmp_path: Path):
    dl_dir = tmp_path / "downloads"
    cookie_path = tmp_path / "cookies.txt"
    app = create_app(download_dir=dl_dir, cookie_file=cookie_path)
    app.config["TESTING"] = True
    client = app.test_client()

    seen_opts = []

    class AutoFallbackFakeYDL(FakeYoutubeDL):
        def extract_info(self, url: str, download: bool = False) -> dict:
            if "cookiesfrombrowser" not in self.opts:
                raise RuntimeError("ERROR: [youtube] xyz: Sign in to confirm you're not a bot.")
            return super().extract_info(url, download=download)

    def ydl_factory(opts):
        seen_opts.append(dict(opts))
        return AutoFallbackFakeYDL(opts, dl_dir)

    with (
        patch("downloader.yt_dlp.YoutubeDL", side_effect=ydl_factory),
        patch("downloader.yt_dlp.cookies.extract_cookies_from_browser", return_value=[]),
    ):
        res = client.post("/api/info", json={"url": "https://www.youtube.com/watch?v=xyz"})
        assert res.status_code == 200
        assert res.get_json()["title"] == "Sample Test Video"
        assert "cookiesfrombrowser" not in seen_opts[0]
        assert seen_opts[1]["cookiesfrombrowser"] == ("firefox",)

        # Subsequent call remembers auto_browser
        auth_status = client.get("/api/auth/cookies").get_json()
        assert auth_status["auto_browser"] == "firefox"


def test_cloud_mode_direct_streaming_download(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("MEDIAFLOW_CLOUD", "1")
    app = create_app(download_dir=tmp_path)
    app.config["TESTING"] = True
    client = app.test_client()

    health = client.get("/api/health").get_json()
    assert health["cloud_mode"] is True
    assert health["auth"]["mode"] == "cloud"

    # Server-side cookie persistence is blocked in cloud mode
    assert client.post("/api/auth/cookies", json={"mode": "browser", "browser": "firefox"}).status_code == 400

    seen_opts = []

    class CloudFakeYDL(FakeYoutubeDL):
        def __init__(self, opts):
            outtmpl = opts["outtmpl"]
            target_dir = Path(outtmpl).parent
            super().__init__(opts, target_dir)

    def ydl_factory(opts):
        seen_opts.append(dict(opts))
        assert Path(opts["cookiefile"]).is_file()
        return CloudFakeYDL(opts)

    valid_cookies = (
        "# Netscape HTTP Cookie File\n"
        ".youtube.com\tTRUE\t/\tTRUE\t1893456000\tSID\texample_value\n"
    )

    with patch("downloader.yt_dlp.YoutubeDL", side_effect=ydl_factory):
        res = client.post(
            "/api/direct-download",
            json={
                "url": "https://www.youtube.com/watch?v=abc123",
                "quality": "720p",
                "cookies_text": valid_cookies,
            },
        )
        assert res.status_code == 200
        assert res.data == b"fake-media-payload"
        assert "X-MediaFlow-Filename" in res.headers
        assert "attachment" in res.headers.get("Content-Disposition", "")
        # Temp dir cleaned up after stream completes
        assert not Path(seen_opts[0]["cookiefile"]).parent.exists()

