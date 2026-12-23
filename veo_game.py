"""One local recording, its shared analysis, and the players saved for it."""

from __future__ import annotations

import json
import math
import os
import shutil
import time
import uuid
from functools import lru_cache

import cv2
import numpy as np

import veo_analysis
import veo_lineup
import veo_pitch
import veo_shirts
import veo_stats
from veo_processing import PlayerJobs, reel_key, scanned
from veo_profile import shirt_number, write
from veo_progress import ProgressUnavailable
from veo_session import Session, directory, label, player, visible_sightings
from veo_shirts import BOTH, KITS
from veo_tracker import still

STAGES = ("Local playback", "Shirt numbers", "Pitch scan", "Player suggestions")


# Outfield lines from defence to attack. Matches frontend/lib/lineup.mjs.
FORMATIONS = ("4-4-2", "4-3-3", "4-2-3-1", "4-5-1", "4-1-4-1", "3-5-2", "3-4-3", "5-3-2", "5-4-1")


def clip_length(path, usual=25.0):
    """Seconds a saved goal clip runs for. A clip that cannot be read counts as the usual length."""
    import goal_finder

    try:
        return min(60.0, max(8.0, float(goal_finder.describe(path, False).duration)))
    except (OSError, ValueError, TypeError):
        return usual


class Game(Session):
    def __init__(self, path, worker, *, library=True):
        super().__init__(path, library=library)
        self.worker = worker
        self.sample_file = self.cache / "team-preview-v1.json"
        try:
            self.examples = json.loads(self.sample_file.read_text())
        except (OSError, ValueError):
            self.examples = None
        self.sample_seconds = 0
        self.load_numbers()
        self.stage = None
        self.fraction = 0
        self.measured = None
        self.operation = ""
        self.owner = None
        self.jobs = PlayerJobs(self)
        self.match = veo_analysis.MatchAnalysis(self.key, self.preview, self.duration)
        self.blocks = math.ceil(self.duration / veo_pitch.BLOCK)
        self.completed = self.count_blocks()
        # An existing, fully analysed match keeps its results without a new prompt.
        self.team_required = (
            self.duration > veo_pitch.TEAM_PREVIEW
            and "scan_team" not in self.data
            and not (self.readings is not None and self.completed == self.blocks)
        )
        self.gpu = not os.getenv("VEO_CPU") and (directory("CACHE") / "gpu" / "onnxruntime").is_dir()
        self.size = self.path.stat().st_size
        # Initial rates are approximate. Each in-flight stage replaces them with measured speed.
        self.costs = [
            max(2, self.size / 70e6 if self.copy_video else self.duration * 0.55),
            max(2, self.duration * 0.05),
            max(2, self.duration * (0.045 if self.gpu else 0.25)),
            max(2, self.duration * 0.0005),
        ]

    def load_numbers(self):
        # A full catalogue covers either team. Keep partial results separate.
        full = self.cache / "shirt-readings-v1.json"
        self.catalogue = (
            full if self.scan_team == BOTH else self.cache / f"shirt-readings-v1-{self.scan_team}.json"
        )
        self.readings = None
        if self.has_index():
            for path in dict.fromkeys((full, self.catalogue)):
                try:
                    rows = json.loads(path.read_text())
                except (OSError, ValueError):
                    continue
                self.readings = [a for a in rows if self.scan_team in (BOTH, a["kit"])]
                self.update_numbers()
                if path == full and self.scan_team != BOTH:
                    # A single side warming up can look like an early kick-off.
                    self.opening = veo_lineup.opening_minute(rows, self.duration)
                return
        self.update_numbers()

    def update_numbers(self):
        if self.readings:
            veo_lineup.separate_numbers(self.readings, self.pitch, self.index)
        self.numbers = veo_lineup.shortlist(self.readings or [])
        self.opening = veo_lineup.opening_minute(self.readings or [], self.duration, self.scan_team)

    @lru_cache(maxsize=128)
    def saved_kit(self, uid, view):
        # Older profiles predate the kit field. Compare the saved shirt, not the background.
        try:
            raw = self.profiles.image(self.person(uid), view)
            image = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
            if image is None:
                return None
            h, w = image.shape[:2]
            patch = cv2.cvtColor(image[h // 5 : 2 * h // 5, w // 4 : 3 * w // 4], cv2.COLOR_BGR2HSV)
            hue, sat, val = cv2.split(patch)
            colour = (sat >= 70) & (val > 50)
            if ((hue >= 108) & (hue <= 154) & colour).mean() > 0.25:
                return "Purple"
            if (((hue < 12) | (hue > 165)) & colour).mean() > 0.25:
                return "Red"
        except (OSError, ValueError, cv2.error):
            pass
        return None

    def player_kit(self, p, views):
        if kit := self.profiles.get(p).get("kit"):
            return kit
        if p.get("kit"):
            return p["kit"]
        for v in views:
            kit = self.saved_kit(p["id"], v["id"])
            if kit:
                return kit
        return None

    @lru_cache(maxsize=32)
    def shirt_photo(self, index):
        shot = next((a for a in self.readings or [] if a["index"] == index), None)
        if not shot:
            raise ValueError("Unknown shirt")
        frame = still(self.preview, shot["t"])[1]
        x, y, w, h = shot["box"]
        crop = cv2.getRectSubPix(frame, (round(h * 1.3), round(h * 1.3)), (x + w / 2, y + h / 2))
        return cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 94])[1].tobytes()

    def count_blocks(self):
        return sum(
            veo_pitch.block_file(self.pitch, n * veo_pitch.BLOCK).is_file() for n in range(self.blocks)
        )

    def parts(self):
        return [
            int(self.preview.is_file()),
            int(self.has_index()),
            self.completed / self.blocks,
            int(self.readings is not None),
        ]

    def summary(self):
        parts = self.parts()
        stage = self.stage
        measured = self.measured
        if stage is not None:
            parts[stage] = max(parts[stage], self.fraction)
        remaining = sum(c * (1 - f) for c, f in zip(self.costs, parts))
        ready = not self.team_required and all(f >= 1 for f in parts)
        percent = 100 if ready else min(99, int(100 * (1 - remaining / sum(self.costs))))
        if not ready and measured is not None and stage is not None:
            remaining += measured - self.costs[stage] * (1 - self.fraction)
        return dict(
            key=self.key,
            filename=self.path.name,
            duration=self.duration,
            size=self.size,
            width=self.w,
            height=self.h,
            ready=self.preview.is_file(),
            team=None if self.team_required else self.scan_team,
            needs_team=self.team_required and self.examples is not None,
            complete=ready,
            percent=percent,
            eta=max(0, math.ceil(remaining)),
            busy=self.busy,
            players=len(self.data["players"]),
            numbers=len(self.numbers),
            error=self.error,
            operation=self.operation if self.busy else "",
        )

    def cache_summary(self):
        # A restarted server can display recent games before reopening any recording.
        summary = self.summary()
        summary.update(busy=False, operation="")
        try:
            write(self.cache / "overview.json", json.dumps(summary, allow_nan=False).encode())
        except OSError:
            pass

    def save(self):
        super().save()
        self.cache_summary()

    def overview(self):
        with self.lock:
            players = []
            for p in self.data["players"]:
                profile = self.profiles.get(p)
                views = profile["views"]
                sightings = visible_sightings(p)
                checked = sum(bool(a.get("checked")) for a in sightings)
                players.append(
                    dict(
                        id=p["id"],
                        name=p["name"],
                        number=profile["number"],
                        variant=profile.get("variant"),
                        position=profile.get("position", ""),
                        photo=views[0]["id"] if views else None,
                        views=len(views),
                        kit=self.player_kit(p, views),
                        touches=len(p["events"]),
                        included=sum(e["status"] == "keep" for e in p["events"]),
                        sightings=len(sightings),
                        checked=checked,
                        scanned=scanned(p),
                        reels=len(p["outputs"]),
                        scan_warning=self.scan_warning(p),
                        running=self.busy and self.owner == p["id"],
                    )
                )
            return dict(
                self.summary(),
                players=players,
                processing=self.jobs.snapshot(),
                match=self.match.summary(),
                goals=self.goals(),
                teams=self.teams(),
                lineup=self.lineup(),
                cameras=self.camera_names(),
                removed_players=[
                    dict(
                        id=p["id"],
                        name=p["name"],
                        number=self.profiles.get(p)["number"],
                        position=self.profiles.get(p).get("position", ""),
                        touches=len(p["events"]),
                    )
                    for p in reversed(self.data.get("removed_players", []))
                ],
                numbers=self.numbers,
                team_examples=self.examples or {},
                sample_seconds=self.sample_seconds,
                opening=self.opening,
                message=self.message,
                codec=self.codec,
                stages=list(STAGES),
                done=self.parts(),
                stage=self.stage,
                gpu=self.gpu,
                active=self.data["active"],
            )

    def set_player_removed(self, uid, *, removed):
        """Move a single player's review history in or out of the local roster."""
        with self.lock:
            players = self.data["players"].copy()
            archived = self.data.get("removed_players", []).copy()
            source, target = (players, archived) if removed else (archived, players)
            # A second tab or a retried request can already be in the desired state.
            if any(p["id"] == uid for p in target):
                return
            person = next((p for p in source if p["id"] == uid), None)
            if person is None:
                raise ValueError("This player list has changed. Refresh the game.")
            if self.busy or self.clip_lock.locked():
                raise ValueError("Wait for processing to finish before changing the roster.")
            source.remove(person)
            target.append(person)
            active = self.data["active"]
            if active == uid or active is None:
                active = players[0]["id"] if players else None
            previous = self.data
            self.data = dict(previous, players=players, removed_players=archived, active=active)
            try:
                self.save()
            except Exception:
                self.data = previous
                raise
            self.thumbnail.cache_clear()

    def match_profiles(self):
        """Saved players in the shape the shared analysis needs. Order must not change the result."""
        found = []
        with self.lock:
            for p in sorted(self.data["players"], key=lambda p: p["id"]):
                profile = self.profiles.get(p)
                views = [dict(t=v["t"], box=v.get("box")) for v in profile["views"]]
                if not views and not profile["number"]:
                    continue
                found.append(
                    dict(
                        id=p["id"],
                        number=profile["number"],
                        variant=profile.get("variant"),
                        kit=self.player_kit(p, profile["views"]),
                        views=views,
                    )
                )
        return found

    def known_goals(self):
        """Spans of this recording that a saved goal clip or a goal review says hold a goal."""
        import batch
        import folders

        spans = []
        clips = folders.clips_folder(self.path.parent)
        # Goal clips tidied away into Clips/Old still say when this match's goals were.
        for stamp, clip in folders.loose_goals(clips) or folders.loose_goals(clips / "Old"):
            hours, minutes, seconds = map(float, stamp.split("-"))
            start = hours * 3600 + minutes * 60 + seconds
            # A numbered clip is named after where it starts. The ball goes in before it ends,
            # on the test match anywhere from 15 to 23 seconds in.
            if start < self.duration:
                spans.append([start + 4, min(self.duration, start + clip_length(clip)), "saved goal clip"])
        try:
            review = batch.saved_review([[self.path]]).with_suffix(".single.json")
            marked = json.loads(review.read_text())
        except (OSError, ValueError):
            marked = []
        for entry in marked:
            if (
                len(entry) == 2
                and entry[1] == "Goal"
                and not any(a - 6 <= entry[0] <= b + 6 for a, b, _ in spans)
            ):
                spans.append([entry[0] - 10, entry[0] + 2, "goal review"])
        return sorted(spans)

    def camera_names(self):
        """Other recordings in the folder that share this game's clock."""
        import veo_angles

        try:
            return [view.label for view in veo_angles.cameras(self.path)[2]]
        except (OSError, ValueError):
            return []

    def goals(self):
        try:
            return veo_stats.goal_times(self.key)
        except ProgressUnavailable:
            return []

    def teams(self):
        try:
            return veo_stats.team_table(self.key)
        except ProgressUnavailable:
            return dict(teams=[], players={})

    def name_goal(self, body):
        """Put a goal moment against its scorer and the player who set it up, as confirmed."""
        apart = ("", "other", "opposition")
        with self.lock:
            if self.busy:
                raise ValueError("Wait for processing to finish before naming a scorer.")
            listed = self.goals()
            goal = next((g for g in listed if abs(g["t"] - float(body["t"])) < 0.001), None)
            if body.get("add") is True:
                # A goal the analysis did not find, such as one before the first saved clip.
                t = self.time(body["t"])
                if any(abs(g["t"] - t) <= veo_stats.GOAL_REACH for g in listed):
                    raise ValueError("A goal is already listed within 20 seconds of this time.")
                goal = dict(t=t)
            if goal is None:
                raise ValueError("This goal is no longer listed. Reload the page.")
            if body.get("remove") is True:
                if goal.get("source") != "added by hand":
                    raise ValueError("Only a goal added by hand can be removed.")
                veo_stats.remove_goal(self.key, goal)
                return self.overview()
            names = dict(scorer=body.get("scorer", ""), assist=body.get("assist", ""))
            people = {role: None if uid in apart else self.person(uid) for role, uid in names.items()}
            if any(uid not in apart and not people[role] for role, uid in names.items()):
                raise ValueError("Choose a player from this game.")
            if names["assist"] == "opposition" or (people["scorer"] and names["scorer"] == names["assist"]):
                raise ValueError("Choose a different player for the assist.")
            start, end = goal.get("span") or [goal["t"] - 12, goal["t"] + 3]
            times = {}
            for role, back in (("scorer", 0.0), ("assist", 3.0)):
                p = people[role]
                if not p:
                    times[role] = None
                    continue
                near = [e for e in p["events"] if start - 12 <= e["t"] <= end and e["status"] != "skip"]
                if near:
                    event = near[-1]
                else:
                    # The tracking missed this player here. The goal still counts for them.
                    t = min(self.duration - 0.1, max(0.0, goal["t"] - back))
                    event = dict(t=t, box=None, seed=None, status="keep")
                    p["events"].append(event)
                    p["events"].sort(key=lambda e: e["t"])
                event["status"] = "keep"
                self.save()
                veo_stats.sync(self, p)
                times[role] = round(event["t"] * 1_000_000)
                # An assist comes before the finish.
                end = event["t"] - 0.05 if role == "scorer" else end
            veo_stats.name_goal(self.key, goal, names, times)
        return self.overview()

    def lineup(self):
        """The saved formation and where each current player stands, as fractions of the pitch."""
        saved = self.data.get("lineup") or {}
        here = {p["id"] for p in self.data["players"]}
        spots = {uid: spot for uid, spot in (saved.get("spots") or {}).items() if uid in here}
        return dict(formation=saved.get("formation", FORMATIONS[0]), spots=spots)

    def set_lineup(self, body):
        formation, spots = body.get("formation"), body.get("spots")
        if formation not in FORMATIONS or type(spots) is not dict or len(spots) > 11:
            raise ValueError("Choose a formation and up to eleven players.")
        with self.lock:
            here = {p["id"] for p in self.data["players"]}
            for uid, spot in spots.items():
                good = (
                    uid in here
                    and type(spot) is list
                    and len(spot) == 2
                    and all(type(v) in (int, float) and 0 <= v <= 1 for v in spot)
                )
                if not good:
                    raise ValueError("Place players from this game on the pitch.")
            self.data["lineup"] = dict(
                formation=formation, spots={uid: [round(v, 4) for v in spot] for uid, spot in spots.items()}
            )
            self.save()
        return self.overview()

    def match_result(self):
        return self.match.run(self.match_profiles(), self.scan_team, self.progress, self.known_goals())

    def scan_warning(self, p):
        if self.team_required:
            return "Choose a team on the game page before scanning the match."
        if self.scan_team != BOTH and p:
            kit = self.player_kit(p, self.profiles.get(p)["views"])
            if kit and kit != self.scan_team:
                return f"Change the team on the game page to scan {kit} shirts."
        return ""

    def needs_touch_search(self, p):
        # Older profiles may already have a saved scan, including one with zero hits.
        return bool(
            p
            and self.profiles.get(p)["views"]
            and "sightings" not in p
            and not p.get("touch_scan")
            and not p.get("checked")
            and (
                p["id"] not in self.jobs.choices
                or any(self.jobs.choices[p["id"]][k] for k in ("stats", "highlights"))
            )
            and not self.scan_warning(p)
            and self.summary()["complete"]
        )

    def snapshot(self, uid=None):
        data = super().snapshot(uid)
        data["needs_touch_search"] = self.needs_touch_search(self.person(uid))
        data["scan_warning"] = self.scan_warning(self.person(uid))
        return data

    def status(self):
        return dict(
            super().status(),
            scanning_player=self.owner
            if self.busy and self.operation in ("Finding touches", "Processing players")
            else None,
        )

    def request(self, action, body, uid=None):
        with self.lock:
            result = super().request(action, body, uid)
            try:
                if action == "rename":
                    p = self.person(uid)
                    if p["id"] in self.jobs.choices:
                        veo_stats.rename_player(self.key, p)
                elif action in ("mark", "delete-touch", "restore-touch", "review", "angle", "trim"):
                    self.jobs.sync(self.person(uid))
            except ProgressUnavailable as exc:
                self.error = f"Saved locally. {exc} Process again to sync."
            return result

    def ensure_touches(self, uid):
        """Only an opened editor requests this. Multiple tabs can safely request it."""
        with self.lock:
            p = self.person(uid)
            if not self.busy and self.needs_touch_search(p):
                self.start(self.scan_match, p)
            return self.snapshot(uid)

    def start(self, func, *args):
        if func in (self.scan_match, self.scan) and (warning := self.scan_warning(args[0])):
            raise ValueError(warning)
        self.operation = "Game analysis" if func == self.analyse else "Player processing"
        self.jobs.accepting = func == self.analyse and not args and not self.team_required
        if func == self.analyse and self.team_required and not args:
            self.operation = "Checking first 5 minutes"
        self.owner = args[0]["id"] if args and isinstance(args[0], dict) else None
        if func == self.scan_match:
            # Persist before queueing so Stop also works while waiting for the GPU.
            self.operation = "Finding touches"
            args[0]["touch_scan"] = "started"
            self.save()

        def run():
            acquired = False
            try:
                while not self.worker.acquire(timeout=0.25):
                    self.progress("Waiting for another game to finish…")
                acquired = True
                self.progress("Starting…")
                func(*args)
                if func == self.analyse:
                    self.jobs.run()
                elif func in (self.follow, self.scan, self.scan_match, self.link_angles):
                    self.jobs.sync(args[0], analyse=True)
            finally:
                with self.lock:
                    self.jobs.finish()
                    self.stage = None
                    self.measured = None
                    self.owner = None
                if acquired:
                    self.worker.release()
                self.cache_summary()

        return super().start(run)

    def begin(self, *, playback_only=False):
        with self.lock:
            if self.busy:
                return
            if playback_only:
                if not self.preview.exists():
                    self.start(self.analyse, True)
                    self.operation = "Local playback"
            elif not self.summary()["complete"] and not (
                self.team_required and self.examples is not None
            ):
                self.start(self.analyse)

    def choose_team(self, team, previous):
        with self.lock:
            if team not in (*KITS, BOTH):
                raise ValueError("Choose Purple, Red or both teams.")
            if self.busy:
                raise ValueError("Wait for the current scan to finish or stop it first.")
            if self.team_required and self.examples is None:
                raise ValueError("Check the first five minutes before choosing a team.")
            if previous != (None if self.team_required else self.scan_team):
                raise ValueError("The team changed in another tab. Refresh the game.")
            old, required = self.data, self.team_required
            self.data = dict(old, scan_team=team)
            self.team_required = False
            try:
                self.load_numbers()
                self.save()
            except Exception:
                self.data, self.team_required = old, required
                self.load_numbers()
                raise
            self.shirt_photo.cache_clear()
            self.begin()

    def find_numbers(self, p, seed, box):
        return self.scan_warning(p) or super().find_numbers(p, seed, box)

    def analyse(self, playback_only=False):
        if self.team_required and not playback_only:
            if self.examples is None:
                self.sample_seconds = 0

                def progress(t):
                    self.sample_seconds = int(t)
                    self.progress("Checking shirt colours…")

                examples = veo_pitch.team_examples(
                    self.preview if self.preview.exists() else self.path, progress
                )
                self.progress("Saving team examples…")
                write(self.sample_file, json.dumps(examples).encode())
                self.examples = examples
            self.message = "Choose a team to continue."
            return

        def begin_stage(stage):
            self.stage = stage
            self.fraction = self.parts()[stage]
            self.measured = None
            first = None
            started = time.monotonic()

            def report(t):
                nonlocal first
                self.fraction = min(0.999, max(self.fraction, t / self.duration))
                if first is None:
                    first = self.fraction
                elapsed = time.monotonic() - started
                if elapsed > 2 and self.fraction > first + 0.002:
                    self.measured = elapsed * (1 - self.fraction) / (self.fraction - first)
                self.progress(f"{STAGES[stage]} · {self.fraction:.0%}")

            report(0)
            return report

        if not self.preview.exists():
            free = shutil.disk_usage(self.cache).free
            if free < (self.size * 0.9 if self.copy_video else 0) + 100_000_000:
                raise ValueError("Free some space on the local cache drive and resume.")
            self.prepare(begin_stage(0))
        if playback_only:
            return
        if not self.has_index():
            self.index_shirts(begin_stage(1))
            self.readings = None
        if self.completed < self.blocks:
            try:
                veo_pitch.build_pitch(self.preview, self.pitch, self.duration, begin_stage(2))
            finally:
                self.completed = self.count_blocks()
        if self.readings is None:
            found = veo_lineup.collect(
                self.index, self.pitch, self.duration, begin_stage(3), self.scan_team
            )
            self.progress("Saving player suggestions…")
            write(self.catalogue, json.dumps(found, allow_nan=False).encode())
            with self.lock:
                self.readings = found
                self.update_numbers()
        self.stage = None
        self.measured = None
        self.message = "Game analysis complete."

    def scan_match(self, p):
        try:
            super().scan_match(p)
            with self.lock:
                p["touch_scan"] = "complete"
                self.save()
        finally:
            self.completed = self.count_blocks()

    def render(self, p):
        # A rename during export must not mark the old reel as current for the new name.
        signature = reel_key(p)
        super().render(p)
        with self.lock:
            p["batch_reel"] = signature
            self.save()
        if self.jobs.choices.get(p["id"], {}).get("highlights"):
            veo_stats.store_clips(self.key, p)

    def starting(self, kit, kickoff):
        if kit not in veo_lineup.KITS or not 0 <= kickoff < self.duration:
            raise ValueError("Choose a kit and a kick-off time within the video.")
        if self.scan_team not in (BOTH, kit):
            raise ValueError("Change the team on the game page to search these shirts.")
        if self.readings is None or self.team_required:
            raise ValueError("Finish game analysis first.")
        return veo_lineup.shortlist(self.readings, kit, kickoff)

    def add_player(self, body):
        """Only create a profile after the viewer confirms the name and number."""
        with self.lock:
            if not self.preview.is_file():
                raise ValueError("Wait for local playback to be ready.")
            p = player(label(body["name"]))
            number = shirt_number(body.get("number", ""))
            if body.get("index") is not None:
                item = next((a for a in self.readings or [] if a["index"] == body["index"]), None)
                if not item:
                    raise ValueError("This suggestion is no longer available.")
                variant = item.get("variant") if number == item["number"] else None
                if variant == "unclear":
                    raise ValueError("Choose a clear view of one of the players sharing this number.")
                for existing in self.data["players"]:
                    profile = self.profiles.get(existing)
                    if (
                        number
                        and number == profile["number"]
                        and self.player_kit(existing, profile["views"]) == item["kit"]
                        and (not variant or variant == profile.get("variant"))
                    ):
                        raise ValueError(
                            "This shirt already belongs to "
                            + existing["name"]
                            + ". Open the saved player."
                        )
                p["kit"] = item["kit"]
                anchor = {k: item[k] for k in ("t", "x", "y")}
                t, frame = still(self.preview, item["t"])
                image = veo_pitch.portrait(frame, item["box"])
                digits = veo_shirts.number_at(frame, item["box"])
                view = dict(
                    anchor,
                    id=uuid.uuid4().hex,
                    angle="back",
                    box=item["box"],
                    numbered=digits is not None,
                )
                p["reference"] = anchor
                if variant:
                    details = dict(kit=item["kit"], variant=variant)
                    self.profiles.add(
                        p, number, view, image, shared=details, position=body.get("position", "")
                    )
                    p["matches"] = self.number_matches(p, digits, t)
                else:
                    if digits is not None:
                        p["matches"] = veo_shirts.matches(self.index, digits, t)
                    self.profiles.add(p, number, view, image)
            elif number:
                self.profiles.save(p, number, [])
            self.data["players"].append(p)
            # Jobs use their submitted player IDs. Adding a profile must not switch
            # the active player or change the selection being processed.
            if self.data["active"] is None or (not self.busy and body.get("activate", True)):
                self.data["active"] = p["id"]
            self.save()
            return p["id"]

    @lru_cache(maxsize=12)
    def poster(self):
        path = self.preview if self.preview.is_file() else self.path
        when = veo_pitch.TEAM_PREVIEW / 2 if self.team_required else self.duration * 0.35
        frame = still(path, when)[1]
        h, w = frame.shape[:2]
        image = cv2.resize(frame, (720, max(1, round(h * 720 / w))), interpolation=cv2.INTER_AREA)
        return cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 86])[1].tobytes()
