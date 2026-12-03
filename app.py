import mimetypes
import os
import shutil
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import quote

from flask import Flask, Response, jsonify, render_template, request, send_file, stream_with_context

from downloader import QUALITY_PROFILES, DownloadManager, is_cloud_mode, is_ffmpeg_available

BASE_DIR = Path(__file__).parent
DOWNLOAD_DIR = BASE_DIR / "downloads"
COOKIE_FILE = BASE_DIR / "cookies.txt"
ALREADY_COMPRESSED_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".mp3", ".m4a", ".opus", ".aac"}


def create_app(download_dir: Path | None = None, cookie_file: Path | None = None) -> Flask:
    """Create and configure the MediaFlow Flask application."""
    flask_app = Flask(__name__)
    cloud_mode = is_cloud_mode()
    target_dir = download_dir or (
        Path(tempfile.gettempdir()) / "mediaflow_downloads" if cloud_mode else DOWNLOAD_DIR
    )
    target_cookie_file = cookie_file or (
        target_dir.parent / "cookies.txt"
        if download_dir
        else (
            Path(tempfile.gettempdir()) / "mediaflow_cookies_unused.txt"
            if cloud_mode
            else COOKIE_FILE
        )
    )
    manager = DownloadManager(target_dir, cookie_file=target_cookie_file)
    flask_app.extensions["download_manager"] = manager

    @flask_app.route("/")
    def index():
        return render_template("index.html", quality_profiles=QUALITY_PROFILES, cloud_mode=cloud_mode)

    @flask_app.route("/api/health", methods=["GET"])
    def api_health():
        return jsonify(
            {
                "status": "ok",
                "cloud_mode": cloud_mode,
                "ffmpeg_available": is_ffmpeg_available(),
                "auth": (
                    {
                        "mode": "cloud",
                        "browser": "",
                        "auto_browser": "",
                        "has_cookie_file": False,
                        "cookie_count": 0,
                        "has_youtube_login": False,
                        "allowed_browsers": [],
                    }
                    if cloud_mode
                    else manager.get_auth_status()
                ),
            }
        ), 200

    @flask_app.route("/api/auth/cookies", methods=["GET"])
    def api_get_cookies():
        if cloud_mode:
            return jsonify({"mode": "cloud", "cloud_mode": True, "has_cookie_file": False}), 200
        return jsonify(manager.get_auth_status()), 200

    @flask_app.route("/api/auth/cookies", methods=["POST"])
    def api_set_cookies():
        if cloud_mode:
            return jsonify({"error": "In cloud mode, cookies stay in your browser session only."}), 400
        if "file" in request.files:
            uploaded = request.files["file"]
            try:
                status = manager.save_cookies_file(uploaded.read())
                return jsonify(status), 200
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400

        data = request.get_json(silent=True) or {}
        mode = data.get("mode", "none")
        browser = data.get("browser", "")
        try:
            status = manager.set_cookie_auth(mode, browser)
            return jsonify(status), 200
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @flask_app.route("/api/auth/cookies", methods=["DELETE"])
    def api_delete_cookies():
        if cloud_mode:
            return jsonify({"mode": "cloud", "cloud_mode": True, "has_cookie_file": False}), 200
        return jsonify(manager.delete_cookies_file()), 200

    @flask_app.route("/api/info", methods=["POST"])
    def api_info():
        data = request.get_json(silent=True) or {}
        url = (data.get("url") or "").strip()
        cookies_text = (data.get("cookies_text") or "").strip() or None if cloud_mode else None
        if not url:
            return jsonify({"error": "URL is required."}), 400
        try:
            info = manager.fetch_info(url, cookies_text=cookies_text)
            return jsonify(info), 200
        except Exception as exc:
            return jsonify({"error": str(exc)}), 400

    @flask_app.route("/api/direct-download", methods=["POST"])
    def api_direct_download():
        if request.is_json:
            data = request.get_json(silent=True) or {}
        else:
            data = request.form

        url = (data.get("url") or "").strip()
        quality = (data.get("quality") or "best").strip()
        cookies_text = (data.get("cookies_text") or "").strip() or None if cloud_mode else None

        if not url:
            return jsonify({"error": "Please enter a valid URL."}), 400

        try:
            tmpdir, output_path, _ = manager.download_to_temp(
                url,
                quality,
                cookies_text=cookies_text,
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"error": str(exc)}), 400

        file_size = output_path.stat().st_size
        mime_type = mimetypes.guess_type(output_path.name)[0] or "application/octet-stream"
        encoded_name = quote(output_path.name)
        ascii_fallback = output_path.name.encode("ascii", "ignore").decode("ascii") or "mediaflow_download"

        def generate():
            try:
                with output_path.open("rb") as fh:
                    while True:
                        chunk = fh.read(64 * 1024)
                        if not chunk:
                            break
                        yield chunk
            finally:
                shutil.rmtree(tmpdir, ignore_errors=True)

        headers = {
            "Content-Disposition": f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded_name}",
            "Content-Length": str(file_size),
            "X-MediaFlow-Filename": encoded_name,
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        }
        return Response(stream_with_context(generate()), mimetype=mime_type, headers=headers)

    @flask_app.route("/api/download", methods=["POST"])
    def api_download():
        data = request.get_json(silent=True) or {}
        url = (data.get("url") or "").strip()
        quality = (data.get("quality") or "best").strip()

        if not url:
            return jsonify({"error": "Please enter a valid URL."}), 400

        try:
            job = manager.start_download(url, quality)
            return jsonify({"status": "started", "job": job}), 202
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"error": f"Server error: {exc}"}), 500

    @flask_app.route("/api/bulk", methods=["POST"])
    def api_bulk():
        data = request.get_json(silent=True) or {}
        raw_urls = data.get("urls") or []
        quality = (data.get("quality") or "best").strip()

        if not isinstance(raw_urls, list) or not raw_urls:
            return jsonify({"error": "Provide at least one URL."}), 400

        started = []
        errors = []
        for raw in raw_urls:
            url = str(raw).strip()
            if not url:
                continue
            try:
                started.append(manager.start_download(url, quality))
            except Exception as exc:
                errors.append({"url": url, "error": str(exc)})

        if not started:
            return jsonify({"error": "No valid URLs found.", "details": errors}), 400

        return jsonify({"status": "started", "jobs": started, "errors": errors}), 202

    @flask_app.route("/api/jobs", methods=["GET"])
    def api_jobs():
        return jsonify({"jobs": manager.get_jobs()}), 200

    @flask_app.route("/api/jobs", methods=["DELETE"])
    def api_clear_jobs():
        manager.clear_finished_jobs()
        return jsonify({"status": "cleared"}), 200

    @flask_app.route("/api/jobs/<job_id>/cancel", methods=["POST"])
    def api_cancel_job(job_id: str):
        if manager.cancel_job(job_id):
            return jsonify({"status": "cancelled", "job_id": job_id}), 200
        return jsonify({"error": "Active job not found."}), 404

    @flask_app.route("/api/jobs/<job_id>/retry", methods=["POST"])
    def api_retry_job(job_id: str):
        job = manager.retry_job(job_id)
        if job:
            return jsonify({"status": "started", "job": job}), 202
        return jsonify({"error": "Job not found."}), 404

    @flask_app.route("/api/files", methods=["GET"])
    def api_list_files():
        files = manager.list_files()
        total_size = sum(f["size"] for f in files)
        return jsonify({"files": files, "total_size": total_size, "count": len(files)}), 200

    @flask_app.route("/api/files/zip", methods=["GET"])
    def api_download_zip():
        files = manager.list_files()
        if not files:
            return jsonify({"error": "No downloaded files to archive."}), 404

        tmp = tempfile.SpooledTemporaryFile(max_size=64 * 1024 * 1024)
        archived = 0
        with zipfile.ZipFile(tmp, "w") as zf:
            for item in files:
                path = manager.resolve_safe_path(item["name"])
                if path:
                    compress_type = (
                        zipfile.ZIP_STORED
                        if path.suffix.lower() in ALREADY_COMPRESSED_EXTS
                        else zipfile.ZIP_DEFLATED
                    )
                    zf.write(path, arcname=path.name, compress_type=compress_type)
                    archived += 1

        if not archived:
            tmp.close()
            return jsonify({"error": "No downloaded files to archive."}), 404

        tmp.seek(0)
        return send_file(
            tmp,
            mimetype="application/zip",
            as_attachment=True,
            download_name="mediaflow_downloads.zip",
        )

    @flask_app.route("/api/files/<path:filename>", methods=["GET"])
    def api_get_file(filename: str):
        path = manager.resolve_safe_path(filename)
        if not path:
            return jsonify({"error": "File not found."}), 404
        inline = request.args.get("inline") == "1"
        return send_file(path, as_attachment=not inline, download_name=path.name)

    @flask_app.route("/api/files/<path:filename>", methods=["DELETE"])
    def api_delete_file(filename: str):
        try:
            if manager.delete_file(filename):
                return jsonify({"status": "deleted", "filename": filename}), 200
            return jsonify({"error": "File not found."}), 404
        except PermissionError:
            return jsonify({"error": "File is currently in use and cannot be deleted."}), 409

    @flask_app.route("/api/files/clear", methods=["POST"])
    def api_clear_files():
        deleted = manager.clear_all_files()
        return jsonify({"status": "cleared", "deleted": deleted}), 200

    return flask_app


app = create_app()

if __name__ == "__main__":
    host = os.environ.get("MEDIAFLOW_HOST", "127.0.0.1")
    port = int(os.environ.get("MEDIAFLOW_PORT", "5000"))
    print(f"\nMediaFlow Local Downloader running at: http://{host}:{port}\n")
    app.run(host=host, port=port, debug=False, threaded=True)
