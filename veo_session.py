"""Local per-recording player records and background analysis."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
import threading
import uuid
from functools import lru_cache
from pathlib import Path

import av
import cv2
import numpy as np

import veo_shirts
from veo_reel import cut_for, export
from veo_tracker import still, touches, track


def directory(kind):
    default = ".cache" if kind == "CACHE" else ".local/state"
    return Path(os.getenv(f"XDG_{kind}_HOME") or Path.home() / default) / "nemo-football-goals" / "veo"


def player(name):
    return dict(
        id=uuid.uuid4().hex,
        name=name,
        reference=None,
        matches=[],
        checked=[],
        runs=[],
        events=[],
        outputs=[],
    )


def add_run(person, anchor, rows, auto):
    """Store a track for playback and add unapproved suggestions once per event."""
    hits = touches(rows)
    person["checked"].append(anchor["t"])
    if auto and not hits:
        return 0
    person["runs"].append(dict(seed=anchor, rows=rows, auto=auto))
    n = 0
    for item in hits:
        if any(abs(item["t"] - e["t"]) < 1.1 for e in person["events"]):
            continue
        person["events"].append(dict(**item, seed=anchor, status="review"))
        n += 1
    person["events"].sort(key=lambda e: e["t"])
    return n


def label(name):
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 48:
        raise ValueError("Give the player a name of up to 48 characters.")
    return name.strip()


class Session:
    def __init__(self, path):
        if path.is_symlink() or not path.is_file() or path.suffix.lower() != ".mp4":
            raise ValueError("Select a single original Veo MP4.")
        self.path = path.resolve()
        st = path.stat()
        self.key = hashlib.sha256(f"{self.path}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:16]
        self.cache = directory("CACHE") / self.key
        self.cache.mkdir(parents=True, exist_ok=True)
        self.preview = self.cache / "preview.mp4"
        self.index = self.cache / "index.npz"
        self.state = directory("STATE") / (self.key + ".json")
        self.state.parent.mkdir(parents=True, exist_ok=True)
        with av.open(str(path)) as movie:
            v = movie.streams.video[0]
            if v.codec_context.name != "h264" or not v.duration:
                raise ValueError("This pilot needs an H.264 Veo export with a known duration.")
            self.duration = float(v.duration * v.time_base)
            self.fps = float(v.average_rate or 30)
            self.w, self.h = v.width, v.height
            audio = movie.streams.audio
            self.audio_codec = "aac" if audio and audio[0].codec_context.name != "aac" else "copy"
        if not veo_shirts.is_veo(path, self.duration):
            raise ValueError("No Veo watermark found. Select an original Veo camera export.")
        self.data = (
            json.loads(self.state.read_text()) if self.state.exists() else dict(active=None, players=[])
        )
        self.lock = threading.RLock()
        self.clip_lock = threading.Lock()
        self.cancel = threading.Event()
        self.busy = False
        self.message = ""
        self.error = ""
        self.version = 0

    def prepare(self):
        if self.preview.is_file():
            return
        self.message = "Preparing the local player. Copying the video stream…"
        with tempfile.TemporaryDirectory(dir=self.cache) as folder:
            tmp = Path(folder) / "ready.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-xerror",
                    "-i",
                    str(self.path),
                    "-map",
                    "0:v:0",
                    "-map",
                    "0:a:0?",
                    "-c:v",
                    "copy",
                    "-c:a",
                    self.audio_codec,
                    *(["-b:a", "160k"] if self.audio_codec == "aac" else []),
                    "-movflags",
                    "+faststart",
                    str(tmp),
                ],
                check=True,
            )
            tmp.replace(self.preview)
        self.message = "Click a player in the video to start."

    def save(self):
        with tempfile.NamedTemporaryFile("w", dir=self.state.parent, delete=False) as f:
            json.dump(self.data, f, allow_nan=False)
        os.replace(f.name, self.state)
        self.version += 1

    @property
    def active(self):
        return next((p for p in self.data["players"] if p["id"] == self.data["active"]), None)

    def status(self):
        return dict(
            busy=self.busy,
            message=self.message,
            error=self.error,
            version=self.version,
            ready=self.preview.is_file(),
        )

    def snapshot(self):
        return dict(
            **self.status(),
            key=self.key,
            filename=self.path.name,
            duration=self.duration,
            fps=self.fps,
            width=self.w,
            height=self.h,
            active=self.active,
            players=[dict(name=p["name"], id=p["id"]) for p in self.data["players"]],
        )

    def start(self, func, *args):
        self.busy = True
        self.cancel.clear()
        self.message = "Starting…"
        self.error = ""

        def run():
            try:
                func(*args)
            except InterruptedError:
                self.message = "Stopped. Completed sections are saved."
            except Exception as exc:
                self.message = ""
                self.error = str(exc)[:300]
            finally:
                with self.lock:
                    self.busy = False
                    self.version += 1

        threading.Thread(target=run, daemon=True).start()

    def progress(self, text):
        if self.cancel.is_set():
            raise InterruptedError()
        self.message = text

    def time(self, value):
        t = float(value)
        if not 0 <= t < self.duration:
            raise ValueError("Time is outside the recording.")
        return t

    def request(self, action, body):
        with self.lock:
            if action == "stop":
                self.cancel.set()
                return
            if self.busy or not self.preview.is_file():
                raise ValueError("Please wait for the current job to finish.")
            if body.get("key") != self.key or body.get("id") != self.data["active"]:
                raise ValueError("This tab is out of date. Reload the page.")
            self.message = self.error = ""
            p = self.active
            if action == "new":
                p = player(label(body["name"]))
                self.data["players"].append(p)
                self.data["active"] = p["id"]
            elif action == "select" and any(r["id"] == body["player"] for r in self.data["players"]):
                self.data["active"] = body["player"]
            elif p is None:
                raise ValueError("Name a player first.")
            elif action == "rename":
                p["name"] = label(body["name"])
            elif action == "track":
                seed = dict(t=self.time(body["t"]), x=int(body["x"]), y=int(body["y"]))
                if not (0 <= seed["x"] < self.w and 0 <= seed["y"] < self.h):
                    raise ValueError("Click inside the picture.")
                return self.start(self.follow, p, seed, bool(body.get("reference")))
            elif action == "scan":
                return self.start(self.scan, p)
            elif action == "mark":
                t = self.time(body["t"])
                if any(abs(t - e["t"]) < 0.4 for e in p["events"]):
                    raise ValueError("This moment is already in the review list.")
                p["events"].append(dict(t=t, box=None, seed=None, status="keep"))
                p["events"].sort(key=lambda e: e["t"])
            elif action == "trim" or (
                action == "review" and body["status"] in ("keep", "skip", "review")
            ):
                item = next((e for e in p["events"] if e["t"] == body["t"]), None)
                if not item:
                    raise ValueError("Unknown touch.")
                if action == "review":
                    item["status"] = body["status"]
                elif body["cut"] is None:
                    item.pop("cut", None)
                else:
                    item["cut"] = cut_for(item["t"], self.duration, body["cut"])
            elif action == "export":
                return self.start(self.render, p)
            else:
                raise ValueError("Unknown action.")
            self.save()

    def find_numbers(self, p, seed, box):
        self.progress("Comparing shirt numbers…")
        number = veo_shirts.number_at(still(self.preview, seed["t"])[1], box)
        if number is None:
            return "No clear shirt number. Try another frame with the player facing away."
        if not self.index.exists():

            def indexing(t):
                self.progress(f"Indexing shirts across the match · {t / self.duration:.0%}")

            veo_shirts.build_index(self.preview, self.index, indexing)
        matches = veo_shirts.matches(self.index, number, seed["t"])
        if not matches:
            return "No similar numbers found. Try a clearer view of the back."
        with self.lock:
            p.update(reference=seed, matches=matches)
            self.save()
        return f"{len(matches)} similar shirts to check."

    def follow(self, p, seed, reference):
        self.progress("Finding the selected player…")
        rows = track(
            self.preview,
            seed["t"],
            seed["x"],
            seed["y"],
            duration=self.duration,
            progress=lambda t, n: self.progress(f"Following player · {n} frames checked"),
        )
        with self.lock:
            count = add_run(p, seed, rows, False)
            self.save()
        note = ""
        if reference or not p["reference"]:
            box = min(rows, key=lambda r: abs(r["t"] - seed["t"]))["box"]
            note = self.find_numbers(p, seed, box)
        self.message = f"Tracked {rows[-1]['t'] - rows[0]['t']:.1f} s · {count} new suggestions. {note}"

    def scan(self, p):
        todo = [a for a in p["matches"] if all(abs(a["t"] - t) > 3 for t in p["checked"])]
        if not todo:
            self.message = "All suggested sightings have been checked."
            return
        count = 0
        for i, a in enumerate(todo, 1):
            notice = f"Checking shirt {i} of {len(todo)} · {count} new suggestions"
            self.progress(notice)
            try:
                rows = track(
                    self.preview,
                    a["t"],
                    a["x"],
                    a["y"],
                    self.duration,
                    lambda *_: self.progress(notice),
                    span=12,
                )
            except ValueError:
                rows = []
            with self.lock:
                count += add_run(p, a, rows, True)
                self.save()
        self.message = f"Checked {len(todo)} sightings · {count} new suggestions to review."

    def render(self, p):
        self.message = "Joining included moments…"
        path = export(
            self.path,
            self.preview,
            p["name"],
            [e["t"] for e in p["events"] if e["status"] == "keep"],
            self.duration,
            edits={e["t"]: e["cut"] for e in p["events"] if "cut" in e},
        )
        with self.lock:
            p["outputs"].append(str(path))
            self.save()
        self.message = "Reel saved in Clips / Player highlights."

    @lru_cache(maxsize=1)
    def patches(self):
        with np.load(self.index, allow_pickle=False) as f:
            return f["imgs"]

    @lru_cache(maxsize=200)
    def thumbnail(self, kind, value):
        if kind == "number":
            picture = self.patches()[int(value)]
        else:
            t = self.time(value)
            with self.lock:
                item = next((e for p in self.data["players"] for e in p["events"] if e["t"] == t), None)
            if not item:
                raise ValueError("Unknown clip.")
            picture = still(self.preview, t)[1]
            if item["box"]:
                x, y, w, h = item["box"]
                size = max(100, round(1.8 * h))
                picture = cv2.getRectSubPix(
                    picture, (round(size * 16 / 9), size), (x + w / 2, y + h / 2)
                )
            picture = cv2.resize(picture, (400, 225))
        return cv2.imencode(".jpg", picture, [cv2.IMWRITE_JPEG_QUALITY, 94])[1].tobytes()
