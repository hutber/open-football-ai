"""Serve the local Touchline football library and player workspaces on loopback."""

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
from urllib.parse import parse_qs, urlencode, urlsplit

import veo_reload
import veo_stats
from veo_actions import open_in_nemo
from veo_clip import Clip, filmstrip
from veo_download import download_part
from veo_frontend import available_port, existing_port, serve
from veo_library import FOOTBALL, Library
from veo_progress import ProgressUnavailable
from veo_reel import CUT_REACH
from veo_session import directory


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


class AnalysisServer(ThreadingHTTPServer):
    # A browser can request a whole grid of thumbnails through Next at once.
    request_queue_size = 64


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
        frontend = f"127.0.0.1:{getattr(self.server, 'frontend_port', self.server.server_port)}"
        navigation = (
            not write
            and self.headers.get("Sec-Fetch-Mode") == "navigate"
            and "/reel/" in urlsplit(self.path).path
        )
        if (
            self.headers.get("Host") == host
            and self.headers.get("X-Forwarded-Host", frontend) == frontend
            and (navigation or self.headers.get("Sec-Fetch-Site", "none") in ("none", "same-origin"))
            and (
                not write
                or (
                    self.headers.get("Origin") == "http://" + frontend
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

    def scoped(self, path):
        match = re.fullmatch(r"/g/([a-f0-9]{16})/(game|[a-f0-9]{32})(/.*)", path)
        if not match:
            if self.server.session:
                return self.server.session, None, path
            raise ValueError("Choose a game in the library.")
        game = self.server.library.by_key(match[1])
        uid = None if match[2] == "game" else match[2]
        if uid:
            game.person(uid)
        return game, uid, match[3]

    def do_GET(self):
        if not self.allowed():
            return
        address = urlsplit(self.path)
        route = address.path
        library = self.server.library
        try:
            if route == "/favicon.ico":
                return self.reply(b"", "image/x-icon", 204)
            if route in ("/api/folder", "/api/game", "/api/recent", "/api/football-clips"):
                relative = parse_qs(address.query).get("path", [""])[0]
                if route == "/api/football-clips":
                    return self.reply(library.clips.status(library.resolve(relative, folder=True)))
                if route == "/api/folder":
                    return self.reply(library.browse(relative))
                if route == "/api/recent":
                    return self.reply(library.recent_games())
                return self.reply(library.game(relative).overview())
            if route == "/api/highlights":
                return self.reply(library.edits.describe(parse_qs(address.query).get("id", [""])[0]))
            edit = re.fullmatch(
                r"/api/highlights/([a-f0-9]{20})/(\d+)/(\d+)/(media\.mp4|thumb\.jpg|strip\.jpg)", route
            )
            if edit:
                where = edit[1], int(edit[2]), int(edit[3])
                if edit[4] == "media.mp4":
                    return self.movie(library.edits.proxy(*where))
                picture = library.edits.thumbnail if edit[4] == "thumb.jpg" else library.edits.strip
                return self.reply(picture(*where), "image/jpeg")
            edit = re.fullmatch(r"/api/highlights/([a-f0-9]{20})/reel/(\d+)\.mp4", route)
            if edit:
                return self.movie(library.edits.target(edit[1], int(edit[2])))
            session, uid, route = self.scoped(route)
            if route == "/overview":
                return self.reply(session.overview())
            if route == "/stats" and uid:
                return self.reply(veo_stats.report(session.key, uid))
            photo = re.fullmatch(r"/shirt-photo/([0-9]+)", route)
            if photo:
                return self.reply(session.shirt_photo(int(photo[1])), "image/jpeg")
            if route == "/poster":
                return self.reply(session.poster(), "image/jpeg")
            if route in ("/state", "/status"):
                with session.lock:
                    data = json.dumps(
                        session.snapshot(uid) if route == "/state" else session.status()
                    ).encode()
                return self.reply(data)
            if route == "/media":
                return self.movie(session.preview)
            photo = re.fullmatch(r"/profile/([a-f0-9]{32})/([a-f0-9]{32})", route)
            if photo:
                with session.lock:
                    person = session.person(photo[1])
                    if uid and uid != person["id"]:
                        return self.send_error(404)
                    image = session.profiles.image(person, photo[2])
                return self.reply(image, "image/png")
            sighting = re.fullmatch(r"/sighting/(p[0-9.]+-\d+-\d+)", route)
            if sighting:
                return self.reply(session.thumbnail("sighting", sighting[1], uid), "image/jpeg")
            strip = re.fullmatch(
                r"/filmstrip/([a-f0-9]{32})/([0-9.]+)/(12|20|30)(?:/([0-9.]+))?", route
            )
            if strip:
                t, radius = session.time(strip[2]), int(strip[3])
                with session.lock:
                    player = session.person(uid)
                    if (
                        not player
                        or player["id"] != strip[1]
                        or not any(e["t"] == t for e in player["events"])
                    ):
                        return self.send_error(404)
                # The trim timeline can scroll away from the touch, up to the cut limit.
                middle = float(strip[4]) if strip[4] else t
                if abs(middle - t) > CUT_REACH - radius + 0.001:
                    return self.send_error(404)
                return self.reply(
                    filmstrip(
                        session.preview,
                        max(0, middle - radius),
                        min(middle + radius, session.duration),
                    ),
                    "image/jpeg",
                )
            output = re.fullmatch(r"/reel/([a-f0-9]{32})/(\d+)\.mp4", route)
            if output:
                p = next(p for p in session.data["players"] if p["id"] == output[1])
                return self.movie(Path(p["outputs"][int(output[2])]))
            angle = re.fullmatch(r"/(angle|camera)/([0-9.]+)/(\d+)\.(jpg|mp4)", route)
            if angle:
                media = session.angle_media(uid, angle[2], int(angle[3]), angle[4], angle[1] == "camera")
                return self.reply(media, "image/jpeg") if angle[4] == "jpg" else self.movie(media)
            thumb = re.fullmatch(r"/(number|event)/([0-9.]+)", route)
            if thumb:
                return self.reply(session.thumbnail(thumb[1], thumb[2], uid), "image/jpeg")
        except (ConnectionResetError, BrokenPipeError):
            return
        except ProgressUnavailable as exc:
            return self.reply({"error": str(exc)}, status=503)
        except (ValueError, OSError, IndexError, StopIteration) as exc:
            return self.reply({"error": str(exc)[:300] or "Unavailable."}, status=404)
        self.send_error(404)

    do_HEAD = do_GET

    def clip(self, session, body, route, uid):
        if route == "/clip" and "download" in body:
            status, data, headers = download_part(session, uid, body)
            if not headers:
                return self.reply(data, status=status)
            self.send_response(status)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            return self.wfile.write(data)
        with session.lock:
            if not session.preview.is_file():
                raise ValueError("The local video is still being prepared.")
            clip = Clip(session, body, uid)
        if route == "/clip-preview":
            poster = clip.poster()
            self.send_response(200)
            self.send_header("X-Tracked", "yes" if clip.tracked else "no")
            self.send_header("X-Clip-Framing", json.dumps(clip.framing))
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
            limit = 32768 if self.path.endswith("/game/process") else 4096
            if self.path.endswith(("/clip-preview", "/clip")):
                # Four optional 65³ RGB lookup tables packed as base64, plus clip settings.
                limit += 4 * (4 * 65**3)
            if not 0 < n <= limit:
                raise ValueError("Invalid request length.")
            body = json.loads(self.rfile.read(n))
            if not isinstance(body, dict):
                raise ValueError("Invalid input.")
            library = self.server.library
            if self.path == "/api/football-clips":
                return self.reply(
                    library.clips.launch(
                        library, body["path"], body["action"], body.get("edition", "both")
                    )
                )
            if self.path == "/api/highlights":
                return self.reply(library.edits.update(body))
            if self.path == "/api/folder-game":
                return self.reply(library.move_video(body["path"], body["video"], body["included"]))
            if self.path == "/api/folder-progress":
                return self.reply(library.set_progress(body["path"], body["progress"]))
            if self.path == "/api/analyse":
                game = library.game(body["path"])
                library.remember(game)
                game.begin()
                return self.reply(game.overview())
            s, uid, route = self.scoped(self.path)
            if route == "/open-in-nemo" and uid is None:
                open_in_nemo(s.path)
                return self.reply({"opened": True})
            if route == "/process" and uid is None:
                s.jobs.submit(body["players"], body.get("export", False))
                library.remember(s)
                return self.reply(s.overview())
            if route == "/stats" and uid:
                with s.lock:
                    if s.busy:
                        raise ValueError("Wait for processing to finish before editing this event.")
                    return self.reply(veo_stats.review(s.key, uid, body))
            if route == "/goal" and uid is None:
                return self.reply(s.name_goal(body))
            if route == "/formation" and uid is None:
                return self.reply(s.set_lineup(body))
            if route == "/team" and uid is None:
                s.choose_team(body["team"], body["previous"])
                library.remember(s)
                return self.reply(s.overview())
            if route == "/ensure-touches" and uid:
                return self.reply(s.ensure_touches(uid))
            if route == "/prepare" and uid is None:
                s.begin(playback_only=True)
                return self.reply(s.status())
            if route in ("/clip-preview", "/clip"):
                return self.clip(s, body, route, uid)
            if route == "/lineup":
                return self.reply(s.starting(body["kit"], float(body["kickoff"])))
            if route == "/add-player":
                created = s.add_player(body)
                library.remember(s)
                return self.reply({"id": created})
            if uid is None and route in ("/remove-player", "/restore-player"):
                s.set_player_removed(body["id"], removed=route == "/remove-player")
                return self.reply(s.overview())
            with s.lock:
                s.request(route.lstrip("/"), body, uid)
                status = dict(s.status(), selected=s.data["active"])
            self.reply(status)
        except (ConnectionResetError, BrokenPipeError):
            return
        except ProgressUnavailable as exc:
            self.reply({"error": str(exc)}, status=503)
        except (TypeError, KeyError, ValueError, OverflowError, OSError) as exc:
            self.reply({"error": str(exc)[:300]}, status=400)


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("path", type=Path, nargs="?")
    args.add_argument("--root", type=Path, default=FOOTBALL)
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
    root = opt.root.resolve()
    path = opt.path.absolute() if opt.path else None
    # An explicit file outside Football retains the original single-recording launcher.
    standalone = path and not path.is_relative_to(root)
    if standalone:
        root = path.parent
    library = Library(root, single=path if standalone else None)
    relative = str(path.relative_to(root)) if path else ""
    target = "/game?" + urlencode({"path": relative}) + "#analyse" if relative and opt.open else "/"
    cache = directory("CACHE")
    cache.mkdir(parents=True, exist_ok=True)
    with (cache / ("library-" + library.key + ".lock")).open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            port = existing_port(lock)
            url = f"http://127.0.0.1:{port}{target}"
            print(url, flush=True)
            if opt.open:
                webbrowser.open(url)
            return
        lock.seek(0)
        lock.truncate()
        server = AnalysisServer(("127.0.0.1", 0), Local)
        port = available_port(opt.port)
        server.library = library
        server.session = None
        if relative:
            try:
                server.session = library.game(relative)
                library.remember(server.session)
            except (ValueError, OSError, IndexError) as exc:
                if standalone:
                    if opt.open:
                        subprocess.run(
                            [
                                "zenity",
                                "--error",
                                "--title=Player highlights",
                                "--no-markup",
                                "--text",
                                str(exc),
                            ]
                        )
                    sys.exit(str(exc))
                print(str(exc), file=sys.stderr)

        started = veo_reload.newest()
        with server:
            if not os.getenv("TOUCHLINE_NO_RELOAD"):
                veo_reload.watch(library, server, started)
            serve(server, port, lock, target, opt.open)
    if getattr(server, "reloading", False):
        veo_reload.restart()


if __name__ == "__main__":
    main()
