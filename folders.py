"""Lightweight path and media checks for Nemo. Keep this free of scientific imports."""

import os
import re
from pathlib import Path

VIDEO = frozenset(
    (
        ".mov",
        ".mp4",
        ".mkv",
        ".m4v",
        ".mts",
        ".m2ts",
        ".avi",
        ".webm",
        ".mpg",
        ".mpeg",
        ".ts",
        ".lrv",
        ".wmv",
        ".3gp",
        ".vob",
        ".flv",
        ".ogv",
    )
)
IGNORE = {"clips", "goal review", "previews", "cacheclip"}
HIGHLIGHT_EDITIONS = ("both", "general", "goals")


def highlight_filename(score_time, edition=""):
    title = "Highlights" + (f" - {edition}" if edition else "")
    return title + (".mp4" if score_time else " - No score or time.mp4")


_HIGHLIGHTS = {
    highlight_filename(score_time, edition).casefold()
    for edition in ("", "Extended", "Goals only")
    for score_time in (True, False)
}


def is_highlight_export(name):
    """Exclude finished edits from folder scans, keeping direct file actions available."""
    name = name.casefold()
    if name.endswith(" - with score and time.mp4") or name in _HIGHLIGHTS:
        return True
    # Single-recording exports include the original filename to avoid collisions.
    recording, separator, suffix = name.rpartition(" - highlights")
    return bool(
        separator and os.path.splitext(recording)[1] in VIDEO and "highlights" + suffix in _HIGHLIGHTS
    )


def is_video_file(path):
    return path.suffix.casefold() in VIDEO and not path.is_symlink() and path.is_file()


def excluded(name):
    return name.startswith(".") or name.casefold() in IGNORE


def match_root(path):
    """Allow building highlights from an open Clips or Clips/Goals directory."""
    path = Path(path)
    if path.name == "Goals" and path.parent.name.casefold() == "clips":
        path = path.parent
    return path.parent if path.name.casefold() == "clips" else path


def video_folders(root, recursive, onerror=None, *, include_goals=False):
    """Yield each directory containing direct video files exactly once."""
    if any(
        component.casefold() in {"clips", "goal review"}
        for component in os.path.abspath(root).split(os.sep)
    ):
        return
    pending = [os.fspath(root)]
    while pending:
        folder = pending.pop()
        if excluded(os.path.basename(folder)) or os.path.isdir(os.path.join(folder, ".goal-cache")):
            continue
        try:
            children = []
            found = False
            if include_goals:
                clips = clips_folder(Path(folder))
                goals = clips / "Goals"
                if not clips.is_symlink() and not goals.is_symlink() and goals.is_dir():
                    yield folder
                    found = True
            with os.scandir(folder) as entries:
                for entry in entries:
                    if excluded(entry.name) or entry.is_symlink():
                        continue
                    if entry.is_file() and os.path.splitext(entry.name)[1].lower() in VIDEO:
                        if not found and not is_highlight_export(entry.name):
                            yield folder
                            found = True
                    elif recursive and entry.is_dir():
                        children.append(entry.path)
            pending.extend(sorted(children, key=str.casefold, reverse=True))
        except OSError as exc:
            if onerror:
                onerror(exc)


def clips_folder(folder):
    # Honour an existing lower-case clips directory on case-sensitive filesystems.
    canonical = folder / "Clips"
    if not canonical.exists() and (folder / "clips").is_dir():
        return folder / "clips"
    return canonical


def loose_goals(directory):
    """Recognise numbered goal exports only, never candidates, merged reels or unrelated videos."""
    if directory.is_symlink() or not directory.is_dir():
        return []
    stamp = r"(\d{1,3}-[0-5]\d-[0-5]\d(?:\.\d{1,3})?)"
    pattern = re.compile(rf"(?:\d+ {stamp} - Goal|Goal \d+ - (?:Recording )?{stamp})", re.I)
    for folder in (directory / "Goals", directory):
        if folder.is_symlink() or not folder.is_dir():
            continue
        clips = []
        for path in folder.iterdir():
            match = pattern.fullmatch(path.stem)
            if match and is_video_file(path):
                time = match[1] or match[2]
                clips.append((time, path))
        if clips:
            return sorted(clips, key=lambda item: (tuple(map(float, item[0].split("-"))), item[1].name))
    return []


if __name__ == "__main__":
    # Nemo evaluates exec conditions synchronously. Bound work on large NAS trees.
    import signal
    import sys

    if len(sys.argv) == 3 and sys.argv[1] == "file":
        selected = Path(sys.argv[2])
        sys.exit(0 if selected.is_absolute() and is_video_file(selected) else 1)
    if len(sys.argv) != 3 or sys.argv[1] not in ("here", "tree", "highlights", "highlights-tree"):
        sys.exit(1)
    path = sys.argv[2]
    if not os.path.isabs(path) or not os.path.isdir(path):
        sys.exit(1)
    tree = sys.argv[1].endswith("tree")
    highlights = sys.argv[1].startswith("highlights")
    signal.signal(signal.SIGALRM, lambda *_: sys.exit(0 if tree else 1))
    signal.setitimer(signal.ITIMER_REAL, 0.12)
    if highlights:
        root = match_root(path)
        if root != Path(path):
            sys.exit(0 if not tree and (clips_folder(root) / "Goals").is_dir() else 1)
    sys.exit(0 if next(video_folders(path, tree, include_goals=highlights), None) else 1)
