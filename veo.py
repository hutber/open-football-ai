"""Serve one Veo recording and its player highlight workspace on loopback only."""

import argparse
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from veo_clip import Clip, filmstrip
from veo_session import Session, directory


def byte_range(header, size):
    if not header:
        return 0, size - 1
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header)
    if not match or not any(match.groups()):
        raise ValueError()
    start, end = match.groups()
    if not start:
        if not int(end):
            raise ValueError()
        return max(0, size - int(end)), size - 1
    a, b = int(start), min(int(end), size - 1) if end else size - 1
    if a > b:
        raise ValueError()
    return a, b


class Local(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def end_headers(self):
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; style-src 'self' 'unsafe-inline'",
        )
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def allowed(self, write=False):
        host = f"127.0.0.1:{self.server.server_port}"
        navigation = (
            not write
            and self.headers.get("Sec-Fetch-Mode") == "navigate"
            and (self.path == "/" or self.path.startswith("/reel/"))
        )
        if (
            self.headers.get("Host") == host
            and (navigation or self.headers.get("Sec-Fetch-Site", "none") in ("none", "same-origin"))
            and (
                not write
                or (
                    self.headers.get("Origin") == "http://" + host
                    and self.headers.get_content_type() == "application/json"
                )
            )
        ):
            return True
        self.send_error(403)
        return False

    def reply(self, payload, mime="application/json", status=200):
        if not isinstance(payload, bytes):
            payload = json.dumps(payload, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def movie(self, path):
        if not path.is_file() or path.is_symlink():
            return self.send_error(404)
        with path.open("rb") as f:
            size = os.fstat(f.fileno()).st_size
            header = self.headers.get("Range")
            try:
                start, end = byte_range(header, size)
            except ValueError:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            self.send_response(206 if header else 200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Type", "video/mp4")
            remaining = end - start + 1
            self.send_header("Content-Length", str(remaining))
            if header:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            if self.command == "HEAD":
                return
            f.seek(start)
            while remaining > 0:
                block = f.read(min(remaining, 256 * 1024))
                if not block:
                    break
                self.wfile.write(block)
                remaining -= len(block)

    def do_GET(self):
        if not self.allowed():
            return
        session = self.server.session
        route = urlsplit(self.path).path
        try:
            if route == "/favicon.ico":
                return self.reply(b"", "image/x-icon", 204)
            if route in ("/", "/veo.css", "/veo.js"):
                name, mime = {
                    "/": ("veo.html", "text/html"),
                    "/veo.css": ("veo.css", "text/css"),
                    "/veo.js": ("veo.js", "text/javascript"),
                }[route]
                return self.reply(Path(__file__).with_name(name).read_bytes(), mime + "; charset=utf-8")
            if route in ("/state", "/status"):
                with session.lock:
                    data = json.dumps(
                        session.snapshot() if route == "/state" else session.status()
                    ).encode()
                return self.reply(data)
            if route == "/media":
                return self.movie(session.preview)
            strip = re.fullmatch(r"/filmstrip/([a-f0-9]{32})/([0-9.]+)/(12|20|30)", route)
            if strip:
                t, radius = session.time(strip[2]), int(strip[3])
                with session.lock:
                    player = session.active
                    if (
                        not player
                        or player["id"] != strip[1]
                        or not any(e["t"] == t for e in player["events"])
                    ):
                        return self.send_error(404)
                return self.reply(
                    filmstrip(session.preview, max(0, t - radius), min(t + radius, session.duration)),
                    "image/jpeg",
                )
            output = re.fullmatch(r"/reel/([a-f0-9]{32})/(\d+)\.mp4", route)
            if output:
                p = next(p for p in session.data["players"] if p["id"] == output[1])
                return self.movie(Path(p["outputs"][int(output[2])]))
            thumb = re.fullmatch(r"/(number|event)/([0-9.]+)", route)
            if thumb:
                return self.reply(session.thumbnail(thumb[1], thumb[2]), "image/jpeg")
        except (ConnectionResetError, BrokenPipeError):
            return
        except (ValueError, OSError, IndexError, StopIteration):
            pass
        self.send_error(404)

    do_HEAD = do_GET

    def clip(self, session, body):
        with session.lock:
            if not session.preview.is_file():
                raise ValueError("The local video is still being prepared.")
            clip = Clip(session, body)
        if self.path == "/clip-preview":
            poster = clip.poster()
            self.send_response(200)
            self.send_header("X-Tracked", "yes" if clip.tracked else "no")
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(poster)))
            self.end_headers()
            self.wfile.write(poster)
            return
        if not session.clip_lock.acquire(blocking=False):
            raise ValueError("Another clip is being prepared. Try again in a moment.")
        try:
            # Use a private, automatically deleted file. A download never changes the reel.
            with tempfile.TemporaryFile(dir=session.cache) as output:
                clip.write(output)
                size = output.seek(0, os.SEEK_END)
                output.seek(0)
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Disposition", f'attachment; filename="{clip.filename}"')
                self.send_header("Content-Length", str(size))
                self.end_headers()
                shutil.copyfileobj(output, self.wfile, length=256 * 1024)
        finally:
            session.clip_lock.release()

    def do_POST(self):
        if not self.allowed(True):
            return
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if not 0 < n <= 4096:
                raise ValueError("Invalid request length.")
            body = json.loads(self.rfile.read(n))
            if not isinstance(body, dict):
                raise ValueError("Invalid input.")
            s = self.server.session
            if self.path in ("/clip-preview", "/clip"):
                return self.clip(s, body)
            s.request(self.path.lstrip("/"), body)
            self.reply(s.status())
        except (ConnectionResetError, BrokenPipeError):
            return
        except (TypeError, KeyError, ValueError, OverflowError, OSError) as exc:
            self.reply({"error": str(exc)[:300]}, status=400)


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("path", type=Path)
    args.add_argument("--port", type=int, default=8765)
    args.add_argument("--open", action="store_true")
    opt = args.parse_args()
    # The optional GPU runtime is isolated from all other Football Clips actions.
    gpu = directory("CACHE") / "gpu"
    if (gpu / "onnxruntime").is_dir() and not os.getenv("VEO_CPU") and not os.getenv("VEO_GPU_READY"):
        libs = [*sorted((gpu / "nvidia").glob("*/lib")), gpu / "onnxruntime/capi"]
        env = dict(
            os.environ,
            VEO_GPU_READY="1",
            PYTHONPATH=str(gpu) + os.pathsep + os.environ.get("PYTHONPATH", ""),
            LD_LIBRARY_PATH=os.pathsep.join(
                [*map(str, libs), *filter(None, [os.getenv("LD_LIBRARY_PATH")])]
            ),
        )
        os.execve(sys.executable, [sys.executable, *sys.argv], env)
    try:
        session = Session(opt.path)
    except (ValueError, OSError, IndexError) as exc:
        if opt.open:
            subprocess.run(
                ["zenity", "--error", "--title=Veo player highlights", "--no-markup", "--text", str(exc)]
            )
        sys.exit(str(exc))
    with (session.cache / "server").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.seek(0)
            port = int(lock.read())
            url = f"http://127.0.0.1:{port}/"
            print(url, flush=True)
            if opt.open:
                webbrowser.open(url)
            return
        try:
            server = ThreadingHTTPServer(("127.0.0.1", opt.port), Local)
        except OSError:
            server = ThreadingHTTPServer(("127.0.0.1", 0), Local)
        server.session = session
        lock.seek(0)
        lock.truncate()
        lock.write(str(server.server_port))
        lock.flush()
        if not session.preview.exists():
            session.start(session.prepare)
        url = f"http://127.0.0.1:{server.server_port}/"
        print(url, flush=True)
        if opt.open:
            webbrowser.open(url)
        with server:
            server.serve_forever()


if __name__ == "__main__":
    main()
