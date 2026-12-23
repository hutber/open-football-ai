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

import veo_angles
import veo_lineup
import veo_pitch
import veo_shirts
import veo_stats
from folders import VIDEO
from veo_profile import Profiles, capture, shirt_number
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
        removed_shirts=[],
        checked=[],
        runs=[],
        events=[],
        deleted_touches=[],
        outputs=[],
    )


def visible_shirts(person):
    # Keep the original ranking so restoring a shirt puts it back in place.
    removed = person.get("removed_shirts", [])
    return [a for a in person["matches"] if a not in removed]


def visible_sightings(person):
    hidden = {a["index"] for a in person.get("removed_shirts", []) if a.get("profile")}
    return [a for a in person.get("sightings", []) if a["index"] not in hidden]


def reset_sightings(person):
    """Retain tracks for reviewed cuts when the set of example views changes."""
    person.pop("sightings", None)
    used = [e["seed"] for e in person["events"]]
    person["runs"] = [r for r in person["runs"] if not r["seed"].get("profile") or r["seed"] in used]


def add_run(person, anchor, rows, auto, hits=None):
    """Store a track for playback and add unapproved suggestions once per event."""
    if hits is None:
        hits = touches(rows)
    if not anchor.get("profile"):
        person["checked"].append(anchor["t"])
    if auto and not hits and not anchor.get("profile"):
        return 0
    n = 0
    # Apply the same duplicate window to discarded detections on repeat scans.
    known_times = [e["t"] for e in person["events"]] + person.get("deleted_touches", [])
    for item in hits:
        if any(abs(item["t"] - t) < 1.1 for t in known_times):
            continue
        person["events"].append(dict(**item, seed=anchor, status="review"))
        known_times.append(item["t"])
        n += 1
    person["events"].sort(key=lambda e: e["t"])
    if rows and (not anchor.get("profile") or not any(r["seed"] == anchor for r in person["runs"])):
        person["runs"].append(dict(seed=anchor, rows=rows, auto=auto))
    return n


def add_match_events(person, entry, stamp, reviewed=()):
    """Add the shared match analysis without touching reviewed, trimmed or deleted touches.

    reviewed lists the times of events whose stats have been confirmed, excluded or edited.
    """
    current = [item["t"] for item in entry["events"] if item["estimate"]["live"]]

    def stale(event):
        # An untouched estimate from an earlier analysis that the new one no longer supports.
        return (
            (event.get("seed") or {}).get("match")
            and event["status"] == "review"
            and "cut" not in event
            and not any(abs(event["t"] - t) < 1.1 for t in current)
            and not any(abs(event["t"] - t) < 0.05 for t in reviewed)
        )

    person["events"] = [e for e in person["events"] if not stale(e)]
    known = [e["t"] for e in person["events"]]
    removed = person.get("deleted_touches", [])
    used = [e["seed"] for e in person["events"]]
    person["runs"] = [r for r in person["runs"] if not r["seed"].get("match") or r["seed"] in used]
    added = 0
    for item in entry["events"]:
        estimate = item["estimate"]
        if not estimate["live"]:
            continue
        match = next((e for e in person["events"] if abs(e["t"] - item["t"]) < 1.1), None)
        if match:
            # An earlier scan or a manual mark found the same moment. Keep it and add the analysis.
            match["estimate"] = estimate
            continue
        if any(abs(item["t"] - t) < 1.1 for t in removed):
            continue
        x, y, w, h = item["box"]
        seed = dict(
            t=item["t"],
            x=round(x + w / 2),
            y=round(y + 0.3 * h),
            profile=True,
            match=True,
            index=f"m{item['t']}",
        )
        person["events"].append(
            dict(
                t=item["t"],
                box=item["box"],
                ball=item["ball"],
                seed=seed,
                status="review",
                estimate=estimate,
            )
        )
        person["runs"].append(
            dict(seed=seed, rows=[dict(t=r[0], box=r[1:], ball=None) for r in item["rows"]], auto=True)
        )
        known.append(item["t"])
        added += 1
    person["events"].sort(key=lambda e: e["t"])
    person["match_scan"] = stamp
    person["seen"] = dict(seconds=entry["seconds"], spans=entry["spans"])
    return added


def label(name):
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 48:
        raise ValueError("Give the player a name of up to 48 characters.")
    return name.strip()


MEDIA = VIDEO | {".divx", ".asf", ".mpe", ".mpv", ".mod"}


def recording_key(path):
    st = path.stat()
    return hashlib.sha256(f"{path}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:16]


class Session:
    def __init__(self, path, *, library=False):
        if (
            path.is_symlink()
            or not path.is_file()
            or path.suffix.lower() not in (MEDIA if library else {".mp4"})
        ):
            raise ValueError("Select a single original Veo MP4.")
        self.path = path.resolve()
        self.library_path = Path(self.path.name)
        self.key = recording_key(self.path)
        self.cache = directory("CACHE") / self.key
        self.cache.mkdir(parents=True, exist_ok=True)
        self.preview = self.cache / "preview.mp4"
        self.index = self.cache / "index.npz"
        self.state = directory("STATE") / (self.key + ".json")
        self.state.parent.mkdir(parents=True, exist_ok=True)
        with av.open(str(path)) as movie:
            if not movie.streams.video:
                raise ValueError("This file has no video track.")
            v = movie.streams.video[0]
            self.recorded_at = movie.metadata.get("creation_time") or v.metadata.get("creation_time", "")
            if not library and (v.codec_context.name != "h264" or not v.duration):
                raise ValueError("This pilot needs an H.264 Veo export with a known duration.")
            self.duration = (
                float(v.duration * v.time_base) if v.duration else (movie.duration or 0) / av.time_base
            )
            if self.duration <= 0 or not v.width or not v.height:
                raise ValueError("Cannot determine the length or size of this video.")
            self.copy_video = v.codec_context.name == "h264" and v.pix_fmt in ("yuv420p", "yuvj420p")
            self.codec = v.codec_context.name
            self.fps = float(v.average_rate or 30)
            self.w, self.h = v.width, v.height
            audio = movie.streams.audio
            self.audio_codec = "aac" if audio and audio[0].codec_context.name != "aac" else "copy"
        if not library and not veo_shirts.is_veo(path, self.duration):
            raise ValueError("No Veo watermark found. Select an original Veo camera export.")
        self.data = (
            json.loads(self.state.read_text()) if self.state.exists() else dict(active=None, players=[])
        )
        self.profiles = Profiles(self.path)
        self.pitch = self.cache / "pitch-v1"
        # Removing a player from this game's roster preserves their portable profile.
        known = {p["id"] for p in self.data["players"]}
        known.update(p["id"] for p in self.data.get("removed_players", []))
        for uid, profile in self.profiles.records.items():
            if uid not in known:
                self.data["players"].append(dict(player(profile["name"]), id=uid))
                if self.data["active"] is None:
                    self.data["active"] = uid
        self.lock = threading.RLock()
        self.clip_lock = threading.Lock()
        self.downloads = {}
        self.angle_lock = threading.Lock()
        self.cancel = threading.Event()
        self.busy = False
        self.message = ""
        self.error = ""
        self.version = 0

    def prepare(self, report=None):
        if self.preview.is_file():
            return
        self.message = "Preparing local playback…"
        video = (
            ["-c:v", "copy"]
            if self.copy_video
            else [
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "19",
                "-threads",
                "6",
                "-pix_fmt",
                "yuv420p",
                "-vf",
                "pad=ceil(iw/2)*2:ceil(ih/2)*2",
                "-force_key_frames",
                "expr:gte(t,n_forced*1)",
            ]
        )
        with tempfile.TemporaryDirectory(dir=self.cache) as folder:
            tmp = Path(folder) / "ready.mp4"
            cmd = [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-progress",
                "pipe:1",
                "-i",
                str(self.path),
                "-map",
                "0:v:0",
                "-map",
                "0:a:0?",
                *video,
                "-c:a",
                self.audio_codec,
                *(["-b:a", "160k"] if self.audio_codec == "aac" else []),
                "-movflags",
                "+faststart",
                str(tmp),
            ]
            with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True) as proc:
                try:
                    for line in proc.stdout:
                        if self.cancel.is_set():
                            raise InterruptedError()
                        if report and line.startswith("out_time_us=") and line[12:].strip().isdigit():
                            report(int(line[12:]) / 1e6)
                    if proc.wait():
                        raise ValueError(
                            "Could not prepare a playable copy. Check the recording and available disk space."
                        )
                finally:
                    if proc.poll() is None:
                        proc.terminate()
            with av.open(str(tmp)) as result:
                stream = result.streams.video[0]
                if (
                    not stream.duration
                    or float(stream.duration * stream.time_base) < self.duration * 0.95 - 2
                ):
                    raise ValueError("Playback copy ended early. Check the source recording.")
                self.w, self.h = stream.width, stream.height
            tmp.replace(self.preview)
        self.message = "Click a player in the video to start."

    def person(self, uid):
        if uid is None:
            return self.active
        for person in self.data["players"]:
            if person["id"] == uid:
                return person
        raise ValueError("This player is no longer available.")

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

    def snapshot(self, uid=None):
        active = self.person(uid)
        if active:
            hidden = {a["index"] for a in active.get("removed_shirts", []) if a.get("profile")}
            kinds = veo_stats.kinds(self.key, active["id"])
            active = dict(
                active,
                events=[dict(e, **kinds.get(round(e["t"] * 1_000_000), {})) for e in active["events"]],
                runs=[r for r in active["runs"] if r["seed"].get("index") not in hidden],
                profile=self.profiles.get(active),
                sightings=visible_sightings(active),
                matches=visible_shirts(active),
                removed_shirts=[
                    a
                    for a in active.get("removed_shirts", [])
                    if a in active["matches"] or a.get("profile")
                ],
            )
        stamp, mine, views = veo_angles.cameras(self.path)
        return dict(
            **self.status(),
            angle_cameras=len(views),
            cameras=[
                dict(index=i, file=v.path.name, label=v.label, spans=veo_angles.coverage(mine, v))
                for i, v in enumerate(views)
            ],
            angles_pending=sum(e.get("angle_stamp") != stamp for e in active["events"])
            if active and views
            else 0,
            key=self.key,
            goals=veo_stats.goal_times(self.key) if active else [],
            filename=self.path.name,
            duration=self.duration,
            fps=self.fps,
            width=self.w,
            height=self.h,
            active=active,
            players=[
                dict(name=p["name"], id=p["id"], position=self.profiles.get(p).get("position", ""))
                for p in self.data["players"]
            ],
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

    def request(self, action, body, uid=None):
        with self.lock:
            if action == "stop":
                self.cancel.set()
                return
            # Scans follow player IDs, so changing a label leaves their work intact.
            live = self.busy and action in ("rename", "remove-shirt", "restore-shirt")
            if (self.busy and not live) or not self.preview.is_file():
                raise ValueError("Please wait for the current job to finish.")
            if body.get("key") != self.key or body.get("id") != (uid or self.data["active"]):
                raise ValueError("This tab is out of date. Reload the page.")
            if not live:
                self.message = self.error = ""
            p = self.person(uid)
            if action == "new":
                p = player(label(body["name"]))
                self.data["players"].append(p)
                self.data["active"] = p["id"]
            elif action == "select" and any(r["id"] == body["player"] for r in self.data["players"]):
                self.data["active"] = body["player"]
            elif p is None:
                raise ValueError("Name a player first.")
            elif action == "rename":
                name = label(body["name"])
                if p["id"] in self.profiles.records:
                    profile = self.profiles.get(p)
                    self.profiles.save(dict(p, name=name), profile["number"], profile["views"])
                p["name"] = name
            elif action == "save-number":
                self.profiles.save(
                    p, body["number"], self.profiles.get(p)["views"], position=body.get("position")
                )
            elif action == "save-view":
                seed = dict(t=self.time(body["t"]), x=int(body["x"]), y=int(body["y"]))
                if not (0 <= seed["x"] < self.w and 0 <= seed["y"] < self.h):
                    raise ValueError("Click a shirt in the video.")
                return self.start(
                    self.save_view,
                    p,
                    seed,
                    body["angle"],
                    shirt_number(body["number"]),
                    body.get("position"),
                )
            elif action == "remove-view":
                self.profiles.remove(p, body["view"])
                reset_sightings(p)
            elif action == "scan-match":
                if not self.profiles.get(p)["views"]:
                    raise ValueError("Save a player view first.")
                return self.start(self.scan_match, p)
            elif action in ("remove-shirt", "restore-shirt"):
                removed = p.setdefault("removed_shirts", [])
                choices = removed if action == "restore-shirt" else p["matches"] + p.get("sightings", [])
                match = next(
                    (a for a in choices if a["index"] == body["index"] and a["t"] == body["t"]),
                    None,
                )
                if match is None:
                    raise ValueError("This shirt is no longer in the results. Reload the page.")
                if action == "remove-shirt" and match not in removed:
                    removed.append(match)
                elif action == "restore-shirt" and match in removed:
                    removed.remove(match)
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
                if t in p.get("deleted_touches", []):
                    p["deleted_touches"].remove(t)
                p["events"].append(dict(t=t, box=None, seed=None, status="keep"))
                p["events"].sort(key=lambda e: e["t"])
            elif action == "restore-touch":
                kept = p.get("deleted_events", [])
                item = next((e for e in kept if e["t"] == body["t"]), None)
                if not item:
                    raise ValueError("This touch can no longer be restored.")
                kept.remove(item)
                if item["t"] in p.get("deleted_touches", []):
                    p["deleted_touches"].remove(item["t"])
                if all(e["t"] != item["t"] for e in p["events"]):
                    p["events"].append(item)
                    p["events"].sort(key=lambda e: e["t"])
                self.thumbnail.cache_clear()
            elif action in ("trim", "delete-touch") or (
                action == "review" and body["status"] in ("keep", "skip", "review")
            ):
                item = next((e for e in p["events"] if e["t"] == body["t"]), None)
                if not item:
                    raise ValueError("Unknown touch.")
                if action == "delete-touch":
                    p["events"].remove(item)
                    p.setdefault("deleted_touches", []).append(item["t"])
                    # Keep the cut, review and linked angles for Undo.
                    p["deleted_events"] = [*p.get("deleted_events", []), item][-50:]
                    self.thumbnail.cache_clear()
                elif action == "review":
                    item["status"] = body["status"]
                elif body["cut"] is None:
                    item.pop("cut", None)
                else:
                    item["cut"] = cut_for(item["t"], self.duration, body["cut"])
            elif action == "link-angles":
                return self.start(self.link_angles, p)
            elif action == "angle":
                angle = self.angle(p["id"], body["t"], body["index"])
                angle["reel"] = bool(body["reel"])
            elif action == "export":
                return self.start(self.render, p)
            else:
                raise ValueError("Unknown action.")
            self.save()

    def save_view(self, p, seed, angle, number, position=None):
        self.progress("Finding the player in this frame…")
        view, image = capture(self.preview, seed, angle)
        self.progress("Saving the player view beside this recording…")
        with self.lock:
            self.profiles.add(p, number, view, image, position=position)
            reset_sightings(p)
            self.save()
        self.message = (
            "Back saved, but the digits were unclear. Try another back view too."
            if angle == "back" and not view["numbered"]
            else "View saved. Scan the full match to include this example."
        )

    def shared_passages(self, profile, excluded=(), when=None):
        if getattr(self, "readings", None) is None:
            raise ValueError("Finish game analysis before checking a shared number.")
        return veo_lineup.shared_passages(self.readings, profile, excluded, when)

    def number_matches(self, p, digits, when):
        profile = self.profiles.get(p)
        if profile.get("variant"):
            return [
                dict(t=a["t"], x=a["x"], y=a["y"], index=a["index"], shared=True)
                for a in self.shared_passages(profile, when=when)
            ]
        return veo_shirts.matches(self.index, digits, when)

    @property
    def scan_team(self):
        return self.data.get("scan_team", veo_shirts.BOTH)

    def has_index(self):
        return veo_shirts.indexed_team(self.index) in (self.scan_team, veo_shirts.BOTH)

    def index_shirts(self, progress):
        veo_shirts.build_index(self.preview, self.index, progress, self.scan_team)
        self.patches.cache_clear()

    def scan_match(self, p):
        self.progress("Loading confirmed player views…")
        profile = self.profiles.get(p)
        patches, numbers = self.profiles.samples(p, self.preview)
        variant = profile.get("variant")
        if self.scan_team != veo_shirts.BOTH:
            numbers = [n for n in numbers if veo_shirts.KITS[n[0]] == self.scan_team]
        if numbers and not variant and not self.has_index():
            self.index_shirts(
                lambda t: self.progress(f"Indexing shirt numbers · {t / self.duration:.0%}")
            )
        references = veo_pitch.reference_features(patches)
        veo_pitch.build_pitch(
            self.preview,
            self.pitch,
            self.duration,
            lambda t: self.progress(f"Finding players across the pitch · {t / self.duration:.0%}"),
        )
        excluded = [a for a in p.get("removed_shirts", []) if not a.get("profile")]
        # Sightings removed in this match show the scan who the player is not.
        wrong = []
        for a in p.get("removed_shirts", []):
            if a.get("profile") and not a.get("saved_view"):
                try:
                    wrong.append(veo_pitch.sighting_image(self.pitch, a))
                except FileNotFoundError:
                    pass
        rejected = veo_pitch.features(np.stack(wrong)) if wrong else None
        if variant:
            candidates = veo_pitch.shared_sightings(
                self.shared_passages(profile, excluded), profile["views"]
            )
        else:
            candidates = veo_pitch.search(
                self.pitch,
                self.duration,
                references,
                veo_pitch.digit_scores(self.index, numbers),
                excluded,
                lambda t: self.progress(f"Comparing player views · {t / self.duration:.0%}"),
                self.scan_team,
                rejected,
            )
        with self.lock:
            reset_sightings(p)
            p["sightings"] = candidates
            candidates = visible_sightings(p)
            self.thumbnail.cache_clear()
            self.save()
        count = 0
        for i, a in enumerate(candidates, 1):
            notice = f"Checking the ball · {i} of {len(candidates)} sightings · {count} new touches"
            self.progress(notice)
            if a in p.get("removed_shirts", []):
                continue  # removed while this scan was running
            rows = veo_pitch.check_sighting(
                self.preview, self.cache, a, self.duration, lambda *_: self.progress(notice)
            )
            seed = dict(t=a["t"], x=a["x"], y=a["y"], profile=True, index=a["index"])
            hits = list(veo_pitch.confirmed_contacts(self.preview, rows, references, variant))
            with self.lock:
                n = add_run(p, seed, rows, True, hits)
                count += n
                a["ball"] = any(e["seed"] == seed for e in p["events"])
                a["checked"] = True
                if n or i % 10 == 0 or i == len(candidates):
                    self.save()
        linked = self.link_angles(p, quiet=True)
        self.message = f"{len(candidates)} possible appearances · {count} new touches to review."
        if linked:
            self.message += f" {linked} with another camera angle."

    def find_numbers(self, p, seed, box):
        self.progress("Comparing shirt numbers…")
        number = veo_shirts.number_at(still(self.preview, seed["t"])[1], box)
        if number is None:
            return "No clear shirt number. Try another frame with the player facing away."
        if self.scan_team != veo_shirts.BOTH and veo_shirts.KITS[number[0]] != self.scan_team:
            return "That shirt belongs to the other team. Change team on the game page to search it."
        if not self.has_index():

            def indexing(t):
                self.progress(f"Indexing shirts across the match · {t / self.duration:.0%}")

            self.index_shirts(indexing)
        matches = self.number_matches(p, number, seed["t"])
        if not matches:
            return "No similar numbers found. Try a clearer view of the back."
        with self.lock:
            p.update(reference=seed, matches=matches)
            self.save()
        return f"{len(visible_shirts(p))} similar shirts to check."

    def passage_filter(self, p):
        """Load shared-number references once for the whole batch of tracks."""
        variant = self.profiles.get(p).get("variant")
        if not variant:
            return lambda rows: None
        patches, _ = self.profiles.samples(p, self.preview)
        references = veo_pitch.reference_features(patches)
        return lambda rows: list(veo_pitch.confirmed_contacts(self.preview, rows, references, variant))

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
        hits = self.passage_filter(p)(rows)
        with self.lock:
            count = add_run(p, seed, rows, False, hits)
            self.save()
        note = ""
        if reference or not p["reference"]:
            box = min(rows, key=lambda r: abs(r["t"] - seed["t"]))["box"]
            note = self.find_numbers(p, seed, box)
        self.message = f"Tracked {rows[-1]['t'] - rows[0]['t']:.1f} s · {count} new suggestions. {note}"

    def scan(self, p):
        todo = [a for a in visible_shirts(p) if all(abs(a["t"] - t) > 3 for t in p["checked"])]
        if not todo:
            self.message = "All suggested sightings have been checked."
            return
        passage_hits = self.passage_filter(p)
        count = 0
        for i, a in enumerate(todo, 1):
            notice = f"Checking shirt {i} of {len(todo)} · {count} new suggestions"
            self.progress(notice)
            if a in p.get("removed_shirts", []):
                continue  # removed while this scan was running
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
            hits = passage_hits(rows)
            with self.lock:
                count += add_run(p, a, rows, True, hits)
                self.save()
        self.link_angles(p, quiet=True)
        self.message = f"Checked {len(todo)} sightings · {count} new suggestions to review."

    def link_angles(self, p, quiet=False):
        """Check each touch once per saved camera alignment. Returns the touches with a close view."""
        stamp, _, views = veo_angles.cameras(self.path)
        if not views:
            if not quiet:
                raise ValueError("Run Group all goals in folder first to synchronize the cameras.")
            return 0
        with self.lock:
            todo = [e["t"] for e in p["events"] if e.get("angle_stamp") != stamp]
        try:
            for i, t in enumerate(todo, 1):
                notice = f"Checking other cameras · touch {i} of {len(todo)}"
                self.progress(notice)
                stamp, found = veo_angles.link(self.path, t, lambda _: self.progress(notice))
                with self.lock:
                    item = next((e for e in p["events"] if e["t"] == t), None)
                    if item:
                        # Keep an earlier choice to leave a camera out of the reel.
                        left = {a["file"] for a in item.get("angles", []) if not a.get("reel", True)}
                        for a in found:
                            a["reel"] = a["file"] not in left
                        item.update(angles=found, angle_stamp=stamp)
                    if i % 10 == 0 or i == len(todo):
                        self.save()
        except (OSError, av.error.FFmpegError, cv2.error) as exc:
            # A scan's own results stay usable when the other cameras are offline.
            if not quiet:
                raise ValueError("Could not read the other cameras. Check the match folder.") from exc
        with self.lock:
            self.save()
            count = sum(bool(e.get("angles")) for e in p["events"])
        if not quiet:
            self.message = (
                f"{count} touches have another camera angle."
                if count
                else "No other camera caught these touches up close."
            )
        return count

    def angle(self, uid, t, index):
        t = self.time(t)
        person = self.person(uid) or {}
        item = next((e for e in person.get("events", []) if e["t"] == t), None)
        if not item or type(index) is not int or not 0 <= index < len(item.get("angles", [])):
            raise ValueError("Unknown camera angle.")
        return item["angles"][index]

    def camera_angle(self, uid, t, index):
        """Any camera that filmed this touch, whether or not it was linked as a close view."""
        t = self.time(t)
        person = self.person(uid) or {}
        _, mine, views = veo_angles.cameras(self.path)
        if not any(e["t"] == t for e in person.get("events", [])):
            raise ValueError("Unknown camera angle.")
        if type(index) is not int or not 0 <= index < len(views):
            raise ValueError("Unknown camera angle.")
        view = views[index]
        local = veo_angles.locate(mine, view, t)
        if local is None:
            raise ValueError("This camera was not recording at this moment.")
        return dict(
            file=view.path.name, label=view.label, position=view.position, t=round(local, 3), reel=False
        )

    def angle_media(self, uid, t, index, kind, extra=False):
        with self.lock:
            angle = dict((self.camera_angle if extra else self.angle)(uid, t, index))
            item = next(e for e in self.person(uid)["events"] if e["t"] == float(t))
            cut = cut_for(item["t"], self.duration, item.get("cut"))
        if kind == "jpg":
            return veo_angles.photo(veo_angles.resolve(self.path, angle), angle["t"])
        return self.angle_clip(angle, item["t"], cut)

    def angle_clip(self, angle, t, cut):
        """Prepare a snapshot of one linked camera without holding the session lock."""
        path = veo_angles.resolve(self.path, angle)
        with self.angle_lock:
            start, end = veo_angles.window(angle, t, cut)
            return veo_angles.clip(path, start, end, self.cache / "angles")

    def render(self, p):
        self.message = "Joining included moments…"
        with self.lock:
            kept = [dict(e) for e in p["events"] if e["status"] == "keep"]
        angles = []
        for e in kept:
            cut = cut_for(e["t"], self.duration, e.get("cut"))
            for a in e.get("angles", []):
                if a.get("reel", True):
                    path = veo_angles.resolve(self.path, a)
                    angles.append((sum(cut) / 2, path, *veo_angles.window(a, e["t"], cut)))
        if angles:
            self.message = f"Joining included moments with {len(angles)} other camera angles…"
        path = export(
            self.path,
            self.preview,
            p["name"],
            [e["t"] for e in kept],
            self.duration,
            edits={e["t"]: e["cut"] for e in p["events"] if "cut" in e},
            angles=angles,
            size=(self.w + self.w % 2, self.h + self.h % 2),
            rate=round(self.fps) or 30,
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
    def thumbnail(self, kind, value, uid=None):
        if kind == "number":
            picture = self.patches()[int(value)]
        elif kind == "sighting":
            with self.lock:
                item = next(
                    (
                        a
                        for a in (self.person(uid) or {}).get("sightings", [])
                        + (self.person(uid) or {}).get("removed_shirts", [])
                        if a["index"] == value
                    ),
                    None,
                )
            if not item:
                raise ValueError("Unknown sighting.")
            picture = None
            if not item.get("saved_view"):
                try:
                    picture = veo_pitch.sighting_image(self.pitch, item)
                except FileNotFoundError:
                    pass
            if picture is None:
                # User-picked views may fall between keyframes or outlive the pitch cache.
                picture = veo_pitch.portrait(still(self.preview, item["t"])[1], item["box"])
        else:
            t = self.time(value)
            with self.lock:
                item = next((e for e in (self.person(uid) or {}).get("events", []) if e["t"] == t), None)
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
