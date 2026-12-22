"""Group only the files exported by this run. Keep a readable move journal."""

from __future__ import annotations

import csv
import errno
import hashlib
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from collision import check_destination, output_dir, revision
from folders import clips_folder

SEASON = re.compile(r"(?:season[ _-]*)?(?:\d{4}|\d{2,4}[ _-]\d{2,4})", re.I)
GROUPS = {
    "weeks",
    "games",
    "matches",
    "seasons",
    "fixtures",
    "videos",
    "footage",
    "recordings",
    "full match",
    "full matches",
    "highlights",
    "individual clips",
    "individual goal clips",
}
WEEK = re.compile(r"^(week|game|match|fixture)[ _-]*\d", re.I)


def safe(text, fallback="Unknown", limit=110):
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", str(text))
    text = " ".join(text.split()).strip(". ")
    return text.encode()[:limit].decode(errors="ignore").rstrip(". ") or fallback


def context(folder: Path, source: Path):
    """Infer context from the entire path even if the user clicks inside a season."""
    parts = list(folder.parts[1:])
    anchors = [i for i, part in enumerate(parts) if part.casefold() == "football"]
    anchored = bool(anchors)
    if anchored:
        parts = parts[anchors[-1] + 1 :]
    parts = [p for p in parts if p.casefold() not in GROUPS]
    season = next((i for i, p in enumerate(parts) if SEASON.fullmatch(p)), None)
    club = "Unknown club"
    year = "Unknown season"
    game = source.stem
    if season is not None:
        if season:
            club = parts[season - 1]
        year = parts[season]
        tail = parts[season + 1 :]
        if tail:
            game = next((p for p in tail if WEEK.match(p)), tail[-1])
    elif anchored and parts:
        club = parts[0]
        if len(parts) > 1:
            game = next((p for p in parts[1:] if WEEK.match(p)), parts[-1])
    elif parts:
        game = parts[-1]
    return tuple(map(safe, (club, year, game)))


@dataclass
class Export:
    path: Path
    sources: list[tuple[Path, float, float]]
    context: tuple[str, str, str]
    version: tuple
    category: str
    folder: Path

    @classmethod
    def record(cls, path, cuts, category, folder):
        sources = [(p.source, ss, duration) for p, ss, duration in cuts]
        video = sources[0][0]
        return cls(path, sources, context(folder, video), revision(path), category, folder)


def destinations(root, exports):
    """Disambiguate two different cameras with the same match, number and time."""
    seen = set()
    for clip in exports:
        club, season, game = [safe(name) for name in clip.context]
        parts = (club, season, game)
        parent = clips_folder(root).joinpath(*parts, safe(clip.category))
        prefix = " - ".join(part.replace("_", " ") for part in parts)
        suffix = " - " + safe(clip.path.stem, limit=70)
        name = safe(prefix, limit=145) + suffix
        target = parent / (name + ".mp4")
        n = 1
        while str(target).casefold() in seen:
            n += 1
            detail = safe(clip.folder.name, limit=40)
            target = parent / f"{safe(prefix, limit=100)} - {detail}{suffix} ({n}).mp4"
        seen.add(str(target).casefold())
        yield clip, target


def journal(log, state, clip, target):
    if log.is_symlink():
        raise ValueError(f"Refusing to write a linked log {log}")
    with log.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        if handle.tell() == 0:
            writer.writerow(
                [
                    "UTC",
                    "Action",
                    "Original clip",
                    "Collected clip",
                    "Source video",
                    "Start (s)",
                    "Length (s)",
                ]
            )
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for source, start, duration in clip.sources:
            writer.writerow([stamp, state, clip.path, target, source, f"{start:.3f}", f"{duration:.3f}"])
        handle.flush()
        os.fsync(handle.fileno())


def checksum(file):
    with file.open("rb") as stream:
        h = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
        return h.digest()


def transfer(clip, target, previous):
    """Prefer a rename. Across devices, verify a staged copy before unlinking."""
    if clip.path.is_symlink() or revision(clip.path) != clip.version:
        raise ValueError(f"Export changed, leaving it in place: {clip.path}")
    check_destination(target, previous)
    try:
        os.replace(clip.path, target)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".collect-") as work:
        tmp = Path(work) / "clip.mp4"
        shutil.copyfile(clip.path, tmp)
        if checksum(tmp) != checksum(clip.path) or revision(clip.path) != clip.version:
            raise IOError(f"Could not verify copy of {clip.path}")
        check_destination(target, previous)
        os.replace(tmp, target)
        if revision(clip.path) != clip.version:
            raise IOError(f"Source changed. Kept both copies of {clip.path}")
        clip.path.unlink()


def collect(root, exports, conflicts, progress, error):
    """Call only after explicit move confirmation, never rediscover old clips."""
    directory = output_dir(root, clips_folder(root).name)
    log = directory / "origins.txt"
    moved = []
    for clip, target in destinations(root, exports):
        try:
            if root not in clip.path.parents or not clip.path.resolve().is_relative_to(root):
                raise ValueError(f"Outside this run: {clip.path}")
            output_dir(directory, *target.parent.relative_to(directory).parts)
            allowed, prior = conflicts.allow(clip.path, target)
            if not allowed:
                continue
            progress(f"Moving {target.name}")
            # Record intent before touching the source, including in case of a power loss.
            journal(log, "Replacing" if prior else "Moving", clip, target)
            transfer(clip, target, prior)
            moved.append(target)
            journal(log, "Moved", clip, target)
        except (OSError, ValueError) as exc:
            error(f"{clip.path}: {exc}")
    return moved
