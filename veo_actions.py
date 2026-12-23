"""Bridge local Touchline shortcuts to the same GTK review and export workers as Nemo."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

import highlight_edit
from folders import (
    HIGHLIGHT_EDITIONS,
    VIDEO,
    clips_folder,
    excluded,
    is_highlight_export,
    loose_goals,
    match_root,
)

FILE_MODES = {"file-goals", "file-highlights", "file-highlights-plain", "file-score"}
FOLDER_MODES = {
    "here",
    "match",
    "highlights",
    "highlights-plain",
    "clips-highlights",
    "clips-highlights-plain",
}


def open_in_nemo(recording: Path):
    """Ask the file manager to select the original video, leaving playback to Touchline."""
    # nemo-desktop can own the generic FileManager1 name. Target the browser itself.
    try:
        subprocess.run(
            [
                "gdbus",
                "call",
                "--session",
                "--dest",
                "org.Nemo",
                "--object-path",
                "/org/freedesktop/FileManager1",
                "--method",
                "org.freedesktop.FileManager1.ShowItems",
                json.dumps([recording.as_uri()]),
                "",
            ],
            check=True,
            capture_output=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("Could not open Nemo. Check that Nemo is available on this desktop.") from exc


def folder_tools(library, folder, folders, videos):
    """Inspect names only. Never probe or decode recordings while browsing a week."""
    if library.single:
        return {}
    match = match_root(folder)
    if not match.is_relative_to(library.root):
        return {}
    if any(excluded(part) for part in match.relative_to(library.root).parts):
        return {}
    recordings = match == folder and any(
        v["clip_actions"] and not is_highlight_export(v["name"]) for v in videos
    )
    tools = dict(recordings=recordings)
    if match == folder:
        # Use the spelling from the listing. A case-insensitive NAS can accept both spellings.
        names = {f["name"] for f in folders}
        if not {"Clips", "clips"} & names:
            return tools
        directory = match / ("Clips" if "Clips" in names else "clips")
    else:
        directory = folder if folder.name.casefold() == "clips" else folder.parent
    goals = directory / "Goals"
    if directory.is_symlink() or not directory.is_dir() or goals.is_symlink():
        return tools
    try:
        if goals.is_dir() and any(
            re.match(r"Goal\s+\d+", entry.name, re.I) and not entry.is_symlink() and entry.is_dir()
            for entry in goals.iterdir()
        ):
            tools["grouped"] = True
        elif not (directory / "Goal markers.csv").exists():
            loose = loose_goals(directory)
            if loose:
                tools["loose"] = len(loose)
        if tools.get("loose") or tools.get("grouped"):
            tools["path"] = str(directory.relative_to(library.root))
            edit = highlight_edit.existing(match, directory / "Goals")
            if edit:
                tools["edit"] = edit
        # Single-recording exports have their own timeline. Keep them out of the match reel.
        if recordings:
            sources = {v["name"]: v for v in videos}
            for entry in directory.iterdir():
                if entry.name not in sources or entry.is_symlink() or not entry.is_dir():
                    continue
                saved = loose_goals(entry)
                if saved:
                    sources[entry.name].update(
                        goal_count=len(saved),
                        goals_path=str(saved[0][1].parent.relative_to(library.root)),
                    )
    except OSError:
        return tools
    return tools


def command(library, relative, mode, edition="both"):
    if not isinstance(mode, str) or mode not in FILE_MODES | FOLDER_MODES:
        raise ValueError("Unknown Football Clips action.")
    if edition not in HIGHLIGHT_EDITIONS or (edition != "both" and "highlights" not in mode):
        raise ValueError("Choose a valid highlights edition.")
    is_folder = mode in FOLDER_MODES
    target = library.resolve(relative, folder=is_folder)
    folder = target if is_folder else target.parent
    if is_folder:
        if library.single:
            raise ValueError("This window is limited to one video.")
        match = match_root(folder) if "highlights" in mode else folder
        if not match.is_relative_to(library.root) or any(
            excluded(part) for part in match.relative_to(library.root).parts
        ):
            raise ValueError("Choose the original match folder.")
        if clips_folder(match).is_symlink():
            raise ValueError("Choose a match with a local Clips folder.")
    elif target.suffix.lower() not in VIDEO:
        raise ValueError("This video format is unavailable in Football Clips.")
    elif mode == "file-score":
        from reel_score import scored_target

        if not scored_target(target).parent.is_relative_to(library.root):
            raise ValueError("The scored copy would be outside the library.")
    return folder, [
        "/usr/bin/python3",
        str(Path(__file__).with_name("desktop.py")),
        sys.executable,
        mode,
        str(target),
        *([edition] if edition != "both" else []),
    ]


class FootballClips:
    def __init__(self):
        self.lock = threading.Lock()
        self.jobs = {}

    def status(self, folder):
        with self.lock:
            job = self.jobs.get(match_root(folder))
            return dict(job) if job else None

    def launch(self, library, relative, mode, edition="both"):
        folder, args = command(library, relative, mode, edition)
        folder = match_root(folder)
        if not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
            raise ValueError("Open Touchline from your desktop to use the Football Clips dialogs.")
        with self.lock:
            if self.jobs.get(folder, {}).get("running"):
                raise ValueError("A Football Clips window is already working on this folder.")
            env = dict(os.environ, TOUCHLINE_EVENTS="1")
            # The player tracker can add a private CUDA runtime to its process environment.
            if env.pop("VEO_GPU_READY", None):
                env.pop("PYTHONPATH", None)
                env.pop("LD_LIBRARY_PATH", None)
            process = subprocess.Popen(
                args,
                cwd=Path(__file__).parent,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                text=True,
                errors="replace",
                start_new_session=True,
            )
            job = dict(action=mode, path=relative, running=True, message="Opening Football Clips…")
            self.jobs[folder] = job
            threading.Thread(target=self.follow, args=(process, job), daemon=True).start()
            return dict(job)

    def follow(self, process, job):
        try:
            with process.stdout:
                for line in process.stdout:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(event, dict):
                        continue
                    with self.lock:
                        kind = event.get("kind")
                        if kind == "review":
                            job["message"] = "Continue in the Football Clips window on your desktop."
                        elif kind == "progress":
                            job["message"] = event["message"]
                        elif kind == "edit":
                            job["edit"] = event["id"]
                        elif kind in ("done", "failure", "cancelled"):
                            if kind == "done":
                                count = event["exported"]
                                message = (
                                    f"{count} file{'s' if count != 1 else ''} exported."
                                    if count
                                    else "No new files exported."
                                )
                                if event.get("errors"):
                                    message += " Check the Football Clips window for errors."
                            elif kind == "cancelled":
                                message = "Cancelled. Completed exports were kept."
                            else:
                                message = event["message"]
                            job.update(running=False, message=message, error=kind == "failure")
                            break
        finally:
            with self.lock:
                if job["running"]:
                    job.update(
                        running=False,
                        error=True,
                        message="The Football Clips window closed unexpectedly.",
                    )
            process.wait()
