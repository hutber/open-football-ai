"""Link a reviewed touch to other synchronized cameras that saw it up close."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import cv2

import camera_views
from folders import clips_folder, is_video_file

RANGES = "Estimated ranges (file → reference)"
# Share of the frame height taken by the player on the ball. On a wide-angle goal
# camera a penalty taker measures about 0.15 and a player at halfway about 0.05.
CLOSE = 0.1


@dataclass(frozen=True)
class View:
    path: Path
    label: str
    position: str
    spans: tuple


def clock(text):
    t = 0.0
    for item in text.strip().split(":"):
        t = 60 * t + float(item)
    return t


def ranges(text):
    """Read the alignment saved by Group all goals: file start – end → reference start – end."""
    spans = []
    for part in (text or "").split("|"):
        local, _, reference = part.partition("→")
        try:
            a, b = map(clock, local.split("–"))
            c, d = map(clock, reference.split("–"))
        except ValueError:
            continue
        if b > a and d > c:
            spans.append((a, b, c, d))
    return tuple(spans)


def convert(spans, t, *, to_reference):
    """Overlapping sections are ambiguous, so they link nothing."""
    hits = []
    for a, b, c, d in spans:
        lo, hi, x, y = (a, b, c, d) if to_reference else (c, d, a, b)
        if lo <= t < hi:
            # An open-ended span is the recording's own clock.
            hits.append(t - lo + x if hi == float("inf") else x + (t - lo) * (y - x) / (hi - lo))
    return hits[0] if len(hits) == 1 else None


def choices_file():
    root = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    return root / "nemo-football-goals" / "veo" / "folder-games.json"


def choices(folder):
    """Recordings a person moved into or out of a folder's game: dict(include, exclude) of names."""
    try:
        saved = json.loads(choices_file().read_text()).get(str(folder), {})
    except (OSError, ValueError):
        saved = {}
    return dict(include=list(saved.get("include", [])), exclude=list(saved.get("exclude", [])))


def choose(folder, name, included):
    """Remember that this recording belongs, or does not belong, to the folder's game."""
    target = choices_file()
    try:
        everything = json.loads(target.read_text())
    except (OSError, ValueError):
        everything = {}
    mine = choices(folder)
    for key in ("include", "exclude"):
        mine[key] = [n for n in mine[key] if n != name]
    mine["include" if included else "exclude"].append(name)
    everything[str(folder)] = mine
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp = tempfile.mkstemp(dir=target.parent, suffix=".json")
    with os.fdopen(handle, "w") as stream:
        json.dump(everything, stream)
    os.replace(tmp, target)


def cameras(source):
    """This recording's other views, without those a person moved out of its game."""
    import zlib

    stamp, mine, views = linked(source)
    left_out = set(choices(source.parent)["exclude"])
    if left_out & {view.path.name for view in views}:
        # Touches linked to a camera that has since been moved out are checked again.
        stamp += zlib.crc32(",".join(sorted(left_out)).encode())
        views = [view for view in views if view.path.name not in left_out]
    return stamp, mine if views else (), views


def linked(source):
    """Return the report's version, this recording's alignment and the other views on its clock."""
    directory = clips_folder(source.parent)
    report = directory / "Camera timings.csv"
    try:
        if directory.is_symlink() or report.is_symlink() or not report.is_file():
            return by_sound(source)
        stamp = report.stat().st_mtime_ns
        with report.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
    except (OSError, csv.Error, UnicodeDecodeError):
        return 0, (), []
    own = next((r for r in rows if r.get("File") == source.name), None)
    mine = ranges(own.get(RANGES)) if own else ()
    views = []
    for row in rows if mine else []:
        name = row.get("File") or ""
        if (
            row is own
            or row.get("Same view as")
            or name == own.get("Same view as")
            or row.get("Clock file") != own.get("Clock file")
            or Path(name).name != name
        ):
            continue
        spans = ranges(row.get(RANGES))
        path = source.parent / name
        if spans and is_video_file(path):
            label = row.get("Camera") or path.stem
            views.append(View(path, label, camera_views.named(f"{path.stem} {label}"), spans))
    return stamp, mine, views


def sound_file(source):
    """Where Touchline keeps its own alignment when the match folder has no camera report."""
    st = source.stat()
    key = hashlib.sha256(f"{source}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:20]
    root = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return root / "nemo-football-goals" / "matches" / f"{key}-touchline-sound1.json"


def others(source):
    try:
        return sorted(p for p in source.parent.iterdir() if p != source and is_video_file(p))
    except OSError:
        return []


def by_sound(source):
    """Cameras aligned by Touchline itself. The recording is its own clock."""
    try:
        saved = sound_file(source)
        stamp = saved.stat().st_mtime_ns
        rows = json.loads(saved.read_text())
    except (OSError, ValueError):
        return 0, (), []
    views = []
    for row in rows:
        path = source.parent / Path(row["file"]).name
        spans = tuple(tuple(span) for span in row["spans"])
        try:
            same = path.stat().st_size == row["size"]
        except OSError:
            continue
        if spans and same:
            label = path.stem.removeprefix(source.parent.name).removesuffix("_merged")
            label = label.strip("_ ").replace("_", " ") or path.stem
            views.append(View(path, label, camera_views.named(f"{path.stem} {label}"), spans))
    return stamp, ((0.0, float("inf"), 0.0, float("inf")),) if views else (), views


def needs_sound(source):
    """True when other recordings sit beside this one and nothing says how they line up."""
    directory = clips_folder(source.parent)
    try:
        if (directory / "Camera timings.csv").is_file() or sound_file(source).is_file():
            return False
    except OSError:
        return False
    return bool(others(source))


def align_by_sound(source, progress=lambda _: None):
    """Match every other recording in the folder to this one by its sound.

    Reads the originals and saves the result in the local cache. Slow-motion cameras are left
    out, as their sound does not run at match speed.
    """
    import goal_finder
    import synchronization as sync

    progress("Listening to the match recording…")
    reference = sync.Reference(sync.fingerprint(sync.audio(source), dense=True))
    rows = []
    for path in others(source):
        progress(f"Lining up {path.name}…")
        try:
            part = goal_finder.describe(path, False)
            if part.slow_motion or not part.has_audio:
                continue
            spans = sync.continuous_sections(sync.align(path, part.duration, reference))
            size = path.stat().st_size
        except (OSError, ValueError):
            continue
        if spans:
            rows.append(
                dict(file=path.name, size=size, spans=[[s.start, s.end, s.first, s.last] for s in spans])
            )
    target = sound_file(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp = tempfile.mkstemp(dir=target.parent, suffix=".json")
    with os.fdopen(handle, "w") as stream:
        json.dump(rows, stream)
    os.replace(tmp, target)
    return len(rows)


def locate(mine, view, t):
    reference = convert(mine, t, to_reference=True)
    return None if reference is None else convert(view.spans, reference, to_reference=False)


def coverage(mine, view):
    """Stretches of this recording the camera also filmed: match start, end, camera start, end."""
    found = []
    for a, b, c, d in mine:
        for lo, hi, x, y in view.spans:
            first, last = max(c, x), min(d, y)
            if last <= first:
                continue
            ends = []
            for r in (first, last):
                m = a + r - c if d == float("inf") else a + (r - c) * (b - a) / (d - c)
                ends.append((m, lo + (r - x) * (hi - lo) / (y - x)))
            found.append([round(v, 3) for v in (ends[0][0], ends[1][0], ends[0][1], ends[1][1])])
    return sorted(found)


def closeness(players, balls, height):
    """Size of the largest player with the ball at their body, as a share of the frame."""
    best = 0.0
    for x, y, size, _ in balls:
        for px, py, w, h, *_ in players:
            # A ball is about an eighth of a player's height. This rejects heads and far-off spots.
            if (
                px - w <= x <= px + 2 * w
                and py + 0.2 * h <= y <= py + 1.15 * h
                and 0.05 * h <= size <= 0.3 * h
            ):
                best = max(best, h / height)
    return best


def score(path, when):
    """Check around the moment too, as the ball is often hidden for a frame."""
    from veo_pitch import wide_detections
    from veo_tracker import frames

    # One seek serves all five pictures. A 4K camera on the NAS takes seconds to seek.
    start = max(0, when - 0.6)
    pictures = sorted(
        frames(path, start, when + 0.6, rate=1 / 0.3), key=lambda item: abs(item[0] - when)
    )
    best = 0.0
    for _, frame in pictures:
        best = max(best, closeness(*wide_detections(frame), frame.shape[0]))
        if best >= CLOSE:
            break
    return best


def link(source, t, progress=lambda _: None):
    """Other cameras covering this moment at close range, best first."""
    from concurrent.futures import ThreadPoolExecutor

    stamp, mine, views = cameras(source)
    covering = [(view, local) for view in views if (local := locate(mine, view, t)) is not None]
    if not covering:
        return stamp, []
    progress(", ".join(view.label for view, _ in covering))

    def check(item):
        try:
            return score(item[0].path, item[1])
        except (OSError, ValueError):
            return 0.0

    with ThreadPoolExecutor(min(6, len(covering))) as pool:
        values = list(pool.map(check, covering))
    found = [
        dict(
            file=view.path.name,
            label=view.label,
            position=view.position,
            t=round(local, 3),
            score=round(float(value), 3),
            reel=True,
        )
        for (view, local), value in zip(covering, values)
        if value >= CLOSE
    ]
    return stamp, sorted(found, key=lambda a: -a["score"])


def resolve(source, angle):
    """Only open a file that the current report still lists beside the recording."""
    view = next((v for v in cameras(source)[2] if v.path.name == angle["file"]), None)
    if view is None:
        raise ValueError("This camera is no longer beside the recording. Find other angles again.")
    return view.path


def window(angle, t, cut):
    """Apply the touch's own cut around the synchronized moment."""
    start = max(0, angle["t"] - (t - cut[0]))
    return start, max(start + 0.1, angle["t"] + cut[1] - t)


def photo(path, when):
    from veo_tracker import still

    picture = still(path, when)[1]
    h, w = picture.shape[:2]
    picture = cv2.resize(picture, (400, max(2, round(400 * h / w))), interpolation=cv2.INTER_AREA)
    return cv2.imencode(".jpg", picture, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()


def clip(path, start, end, folder):
    """A small browser-playable copy. Cameras record in codecs a browser may not play."""
    st = path.stat()
    key = f"{path}|{st.st_size}|{st.st_mtime_ns}|{start:.3f}|{end:.3f}"
    target = folder / (hashlib.sha256(key.encode()).hexdigest()[:24] + ".mp4")
    if target.is_file():
        return target
    folder.mkdir(parents=True, exist_ok=True)
    handle, tmp = tempfile.mkstemp(dir=folder, suffix=".mp4")
    os.close(handle)
    try:
        subprocess.run(
            ["ffmpeg", "-v", "error", "-nostdin", "-y", "-ss", f"{start:.3f}", "-i", str(path)]
            + ["-t", f"{end - start:.3f}", "-map", "0:v:0", "-map", "0:a:0?"]
            + ["-vf", "scale=-2:'min(720,ih)',format=yuv420p", "-c:v", "libx264"]
            + ["-preset", "veryfast", "-crf", "21", "-threads", "4", "-c:a", "aac", "-b:a", "128k"]
            + ["-movflags", "+faststart", tmp],
            check=True,
        )
        os.replace(tmp, target)
    except subprocess.CalledProcessError as exc:
        raise ValueError("Could not prepare this camera angle.") from exc
    finally:
        Path(tmp).unlink(missing_ok=True)
    return target
