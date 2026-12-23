"""Browse one directory at a time. A game is always addressed by its recording."""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from pathlib import Path

import highlight_edit
import veo_progress
from folders import VIDEO
from veo_actions import FootballClips, folder_tools
from veo_game import Game
from veo_highlights import Edits
from veo_profile import write
from veo_session import MEDIA, directory, recording_key

FOOTBALL = Path("/mnt/nas/Videos/Football")
CLUBS = ("Bulletboys", "Winchmore Hill", "Norsemen", "Mayfield")


def club_name(name):
    key = re.sub(r"[_ -]", "", name.casefold())
    return next((s for s in CLUBS if s.lower().replace(" ", "") == key), None)


def natural(name):
    return tuple(int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", name))


def game_entry(folder, videos):
    """The folder's game and the recordings that belong to it, as well as the system can tell.

    The match recording is the one already opened as a game, or failing that the one that is
    not named after a camera position. Recordings that line up with it by sound or in the
    camera report are its cameras. Before anything has been lined up, every recording in the
    folder is assumed to be the same match. A person's own choice always wins.
    """
    import camera_views
    import veo_angles
    from folders import is_highlight_export

    own = [v for v in videos if not is_highlight_export(v["name"])]
    if len(own) < 2:
        return None
    started = sorted((v for v in own if v["game"]), key=lambda v: not v["game"].get("complete"))
    plain = [v for v in own if not camera_views.named(v["name"]) or camera_views.named(v["name"]) == "Veo"]
    main = (started or sorted(plain or own, key=lambda v: (Path(v["name"]).suffix.lower() != ".mp4", v["name"])))[0]
    try:
        views = veo_angles.linked(folder / main["name"])[2]
    except (OSError, ValueError):
        views = []
    lined_up = {view.path.name: view.label for view in views}
    chosen = veo_angles.choices(folder)
    main["in_game"] = dict(kind="match", why="")
    for video in videos:
        name = video["name"]
        if video is main:
            continue
        if is_highlight_export(name):
            if name.startswith(main["name"] + " - "):
                video["in_game"] = dict(kind="export", why="made from the match recording")
            continue
        if name in chosen["exclude"]:
            continue
        if name in chosen["include"]:
            why = "lined up by sound" if name in lined_up else "added by you, not lined up yet"
        elif name in lined_up:
            why = "lined up by sound"
        elif not views and not (video["game"] or {}).get("complete"):
            why = "assumed, not lined up yet"
        else:
            continue
        video["in_game"] = dict(kind="camera", why=why, label=lined_up.get(name, ""))
    return dict(
        path=main["path"],
        name=main["name"],
        game=main["game"],
        count=sum("in_game" in v for v in videos),
        lined_up=bool(views),
    )


def folder_order(name):
    # Compare the week numbers before the score or opponent, regardless of the separator.
    label = re.sub(r"^week[\s_-]*(?=\d)", "week ", name, flags=re.IGNORECASE)
    return natural(label), name


class Library:
    def __init__(self, root, *, single=None):
        self.root = root.resolve()
        self.single = single
        self.clips = FootballClips()
        self.edits = Edits(self.root)
        self.key = hashlib.sha256(str(single or self.root).encode()).hexdigest()[:16]
        self.history = directory("STATE") / ("library-" + self.key + ".json")
        self.history.parent.mkdir(parents=True, exist_ok=True)
        self.games = {}
        self.mutex = threading.RLock()
        self.worker = threading.Lock()
        self.recent = {}
        try:
            records = json.loads(self.history.read_text())
            if isinstance(records, dict):
                self.recent = {
                    path: key
                    for path, key in records.items()
                    if isinstance(key, str) and re.fullmatch("[0-9a-f]{16}", key)
                }
        except (OSError, ValueError):
            pass

    def idle(self):
        """Nothing is being scanned, rendered or waited on, so a restart would lose no work."""
        with self.mutex:
            games = list(self.games.values())
        for game in games:
            jobs = getattr(game, "jobs", None)
            if game.busy or game.clip_lock.locked() or getattr(game, "downloads", None):
                return False
            if jobs and jobs.waiting is not None:
                return False
        with self.clips.lock:
            if any(job.get("running") for job in self.clips.jobs.values()):
                return False
        with self.edits.lock:
            if any(job.get("running") for job in self.edits.jobs.values()):
                return False
        return not self.edits.rendering.locked() and not self.worker.locked()

    def resolve(self, relative, folder=False):
        if not isinstance(relative, str) or "\x00" in relative or (not relative and not folder):
            raise ValueError("Invalid library path.")
        path = self.root
        for part in relative.split("/") if relative else ():
            if not part or part.startswith(".") or part.casefold() == "touchline":
                raise ValueError("Choose an item in the football library.")
            path = path / part
            if path.is_symlink():
                raise ValueError("Links outside the library are unavailable.")
        if self.single and path not in (self.root, self.single):
            raise ValueError("This session is limited to one recording.")
        if not path.resolve().is_relative_to(self.root):
            raise ValueError("Outside the library.")
        if folder:
            if not path.is_dir():
                raise ValueError("Folder unavailable. Check the NAS mount and try again.")
        elif path.suffix.lower() not in MEDIA or not path.is_file():
            raise ValueError("Recording unavailable. Check the folder and try again.")
        return path

    def move_video(self, relative, name, included):
        """A person drags a recording into or out of the folder's game."""
        import veo_angles

        folder = self.resolve(relative, True)
        if type(included) is not bool or Path(name).name != name or not (folder / name).is_file():
            raise ValueError("Choose a video in this folder.")
        with self.mutex:
            if any(g.busy and g.path.parent == folder for g in self.games.values()):
                raise ValueError("Wait for this game to finish processing before moving its videos.")
        veo_angles.choose(folder, name, included)
        return self.browse(relative)

    def browse(self, relative):
        folder = self.resolve(relative, True)
        folders = []
        videos = []
        breakdowns = set()
        history = self.recent_games()
        by_path = {q["path"]: q for q in history}
        with os.scandir(folder) as entries:
            for f in entries:
                if f.name.startswith(".") or f.name.casefold() == "touchline" or f.is_symlink():
                    continue
                path = Path(f.path)
                if self.single and path != self.single:
                    continue
                rel = str(path.relative_to(self.root))
                try:
                    if f.is_dir(follow_symlinks=False):
                        folders.append(
                            dict(path=rel, name=f.name, club=club_name(f.name) if not relative else None)
                        )
                    elif f.name.endswith(".score.json") and f.is_file(follow_symlinks=False):
                        breakdowns.add(f.name)
                    elif path.suffix.lower() in MEDIA and f.is_file(follow_symlinks=False):
                        info = by_path.get(rel)
                        if info and info.get("key") != recording_key(path):
                            info = None
                        videos.append(dict(path=rel, name=f.name, size=f.stat().st_size, game=info))
                except FileNotFoundError:
                    continue
        entry = game_entry(folder, videos)
        for video in videos:
            name = Path(video["name"])
            video["clip_actions"] = name.suffix.lower() in VIDEO
            video["breakdown"] = name.with_suffix(".score.json").name in breakdowns
            if video["clip_actions"]:
                video["edit"] = highlight_edit.existing(folder, folder / video["name"])
        progress_error = ""
        try:
            tags = veo_progress.load(self.root, [f["path"] for f in folders if not f["club"]])
            for item in folders:
                if not item["club"]:
                    item["progress"] = tags.get(item["path"], "not_started")
        except veo_progress.ProgressUnavailable as exc:
            # The file browser and video analysis work even when PostgreSQL is offline.
            progress_error = str(exc)
        club = club_name(relative)
        return dict(
            club=club,
            game_entry=entry,
            clip_tools=folder_tools(self, folder, folders, videos),
            clip_job=self.clips.status(folder),
            progress_error=progress_error,
            root=str(self.root),
            path=relative,
            folders=sorted(folders, key=lambda d: folder_order(d["name"])),
            videos=sorted(videos, key=lambda d: natural(d["name"])),
            recent=history[:5]
            if not relative
            else [item for item in history if club and item["path"].startswith(relative + "/")][:5],
        )

    def set_progress(self, relative, status):
        if not relative:
            raise ValueError("Choose a folder in the football library.")
        self.resolve(relative, folder=True)
        veo_progress.save(self.root, relative, status)
        return dict(path=relative, progress=status)

    def remember(self, game):
        rel = str(game.path.relative_to(self.root))
        with self.mutex:
            self.recent.pop(rel, None)
            self.recent = {rel: game.key, **dict(list(self.recent.items())[:49])}
            game.cache_summary()
            write(self.history, json.dumps(self.recent).encode())

    def recent_games(self):
        with self.mutex:
            result = []
            for rel, key in self.recent.items():
                if key in self.games:
                    card = self.games[key].summary()
                else:
                    # No probing or recursive walks of the NAS to draw the landing page.
                    try:
                        card = json.loads((directory("CACHE") / key / "overview.json").read_text())
                    except (ValueError, OSError):
                        card = dict(filename=Path(rel).name)
                result.append(dict(card, path=rel))
            return result

    def game(self, relative):
        path = self.resolve(relative)
        key = recording_key(path)
        with self.mutex:
            if key not in self.games:
                game = Game(path, self.worker, library=not self.single)
                game.library_path = path.relative_to(self.root)
                self.games[key] = game
            return self.games[key]

    def by_key(self, key):
        game = self.games.get(key)
        if not game:
            relative = next((path for path, known in self.recent.items() if known == key), None)
            if not relative:
                raise ValueError("Reopen this game from the library.")
            game = self.game(relative)
        # Recheck the selected recording before serving media or writing sidecars.
        path = self.resolve(str(game.path.relative_to(self.root)))
        if recording_key(path) != key:
            raise ValueError("This recording has changed. Reopen it from the library.")
        return game
