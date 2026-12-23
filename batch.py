"""Nemo worker. Only the GTK frontend asks users to replace or move their files."""

from __future__ import annotations

import csv
import json
import os
import signal
import subprocess
import sys
import time
from collections import Counter
from dataclasses import asdict, dataclass
from functools import partial
from pathlib import Path
from threading import Lock
from types import SimpleNamespace

import goal_finder as gf
import goal_visibility
import saved_moments
from closeups import FaceSamples, intervals
from collection import Export, collect, safe
from collision import Cancelled, Conflicts, output_dir
from folders import clips_folder, video_folders

NAMES = {
    "Goals": "Goal",
    "Goal candidates": "Goal candidate",
    "Face close-ups": "Face close-up",
    "Reactions": "Reaction",
    "Action": "Action",
}
FAILURES = (OSError, ValueError, KeyError, RuntimeError, subprocess.CalledProcessError)


class Desktop:
    def __init__(self):
        self._output_lock = Lock()

    def send(self, kind, **data):
        # Shared-clock matching reports several cameras from separate threads.
        with self._output_lock:
            print(json.dumps(dict(kind=kind, **data)), flush=True)

    def ask(self, kind, **data):
        self.send(kind, **data)
        response = sys.stdin.readline()
        if not response:
            raise Cancelled()
        return json.loads(response)

    def progress(self, message):
        self.send("progress", message=message)


def classify(hit):
    """These are editing cues. Only decisions supplied by the user can award goals."""
    c = hit["cues"]
    if "net deflection" in c or "ball flight" in c:
        return "Goal candidates"
    shake = c["frame shake"]
    local = c["local movement"]
    voice = c["audio rise"]
    impact = c["impact sound"]
    if c.get("score graphic changed", 0) > 0 or (shake >= 3.5 and max(local, impact) >= 2):
        return "Goal candidates"
    if voice >= 3 and local >= 4 and impact >= 2:
        return "Goal candidates"
    if voice >= 2.5:
        return "Reactions"
    return "Action"


@dataclass
class Moment:
    category: str
    time: float
    before: float | None = None
    after: float | None = None


def moments(peaks, faces, labels):
    found = []
    if labels is None:
        for hit in gf.select(peaks, 36, 10):
            category = classify(hit)
            if category == "Goal candidates":
                found.append(Moment(category, hit["time"]))
            elif category == "Reactions":
                found.append(Moment(category, hit["time"], 3, 6))
            else:
                found.append(Moment(category, hit["time"], 5, 4))
    else:
        for row in labels:
            time = float(row["seconds"])
            if row["status"] == "Goal":
                found.append(Moment("Goals", time))
            elif row["status"] == "Possible":
                found.append(Moment("Goal candidates", time))
        for hit in gf.select(peaks, 36, 10):
            if all(abs(float(r["seconds"]) - hit["time"]) > 6 for r in labels):
                category = classify(hit)
                if category != "Goal candidates":
                    found.append(Moment(category, hit["time"], 5, 5))
    for start, end in intervals(faces):
        found.append(Moment("Face close-ups", start, 2, end - start + 2))
    return sorted(found, key=lambda x: x.time)


def saved_review(groups):
    """Match an imported review only to the exact original source set."""
    key = gf.digest([[gf.fingerprint(p) for p in group] for group in groups])
    state = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
    return state / "nemo-football-goals" / f"{key}.csv"


def single_reviews(groups):
    reviews = {}
    for group in groups:
        for source in group:
            path = saved_review([[source]]).with_suffix(".single.json")
            if path.is_file():
                reviews[source] = saved_moments.single_times(path)
    return reviews


def import_review(folder, report):
    """Import an existing single-camera review without adding files to the video share."""
    groups = gf.discover(folder, folder / "Goal Review", recursive=False)
    with (report / "sources.csv").open(encoding="utf-8-sig", newline="") as f:
        actual = [(int(r["timeline"]), int(r["angle"]), Path(r["source"])) for r in csv.DictReader(f)]
    expected = [(i, 1, p) for i, g in enumerate(groups, 1) for p in g]
    if actual != expected:
        raise ValueError("Source files or timeline order differ from the saved review")
    labels = report / "decisions.csv"
    with labels.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows or any(r["status"] not in ("Goal", "Possible", "Dismissed", "Unreviewed") for r in rows):
        raise ValueError("Invalid decisions file")
    target = saved_review(groups)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(labels.read_bytes())
    return target


def decisions(folder, groups):
    for path in (
        folder / "Goal Review" / "decisions.csv",
        folder / "decisions.csv",
        saved_review(groups),
    ):
        if not path.is_file():
            continue
        with path.open(encoding="utf-8-sig", newline="") as f:
            rows = csv.DictReader(f)
            if not {"timeline", "seconds", "status"}.issubset(rows.fieldnames or []):
                continue
            labels = list(rows)
        if any(not 1 <= int(row["timeline"]) <= len(groups) for row in labels):
            raise ValueError(f"Review for different recordings: {path}")
        return labels
    return []


def scan_status(ui, source, state, *, detail="", percent=None):
    ui.send("scan_status", path=str(source), state=state, detail=detail, percent=percent)


def ignore_status(source, state, detail="", *, percent=None):
    """No file list for terminal commands or single-recording actions."""


def scan_error(exc):
    if isinstance(exc, subprocess.CalledProcessError):
        if Path(exc.cmd[0]).name == "ffprobe":
            return "Could not read the video information."
        return f"FFmpeg could not process the video (exit code {exc.returncode})."
    return str(exc)


def scan_position(part, status):
    """Report decoded time from the existing scan, with or without face detection."""
    last = 0
    updated = time.monotonic()

    def report(seconds):
        nonlocal last, updated
        percent = min(99, int(100 * seconds / part.duration))
        now = time.monotonic()
        if percent > last and now - updated >= 0.4:
            status(part.source, "scanning", percent=percent)
            last, updated = percent, now

    return report


def encoding_groups(tracks, events):
    """Keep clips from one recording in each output folder on the same encoder."""
    starts = {}
    for event in events:
        cuts, _ = gf.clip_window(tracks, event.time, event)
        if len(cuts) == 1:
            part, start, _ = cuts[0]
            starts.setdefault((event.category, part.source), set()).add(start)
    encode = set()
    for (kind, source), times in starts.items():
        if len(times) < 2:
            continue
        # A stream copy and a fresh encode can have different decoder settings
        # even if they share the same size, frame rate and codec.
        try:
            if not all(gf.clip_info(source, t).copyable for t in times):
                encode.add((kind, source))
        except FAILURES:
            # Report unreadable inputs in the individual clip's export step.
            encode.add((kind, source))
    return encode


def scan_timelines(state, groups, labels):
    data = saved_moments.load(state, {})
    if data.get("labels") != gf.digest(labels):
        return []
    try:
        timelines = [[Moment(**row) for row in track] for track in data["timelines"]]
        if len(timelines) != len(groups) or any(
            e.category not in NAMES or not 0 <= e.time < float("inf")
            for track in timelines
            for e in track
        ):
            return []
        return timelines
    except (KeyError, TypeError, ValueError):
        return []


def scan_goals(groups):
    """Use just the goal suggestions from Run here when starting a goal review."""
    state = saved_review(groups).with_suffix(".moments.json")
    return [
        dict(timeline=i, seconds=e.time, status="Goal" if e.category == "Goals" else "Possible")
        for i, events in enumerate(scan_timelines(state, groups, []), 1)
        for e in events
        if e.category in ("Goals", "Goal candidates")
    ]


def previous_scan(folder, groups, labels, state, ui):
    """Keep action, reaction and face cut lengths on the original chapter timelines."""
    timelines = scan_timelines(state, groups, labels)
    if timelines:
        statuses = [
            "Goal" if e.category == "Goals" else e.category for track in timelines for e in track
        ]
        if statuses:
            if saved_moments.offer(ui, folder, statuses, "batch") == "reuse":
                return timelines, {}
            return None, {}
    if labels:
        statuses = [r["status"] for r in labels if r["status"] in ("Goal", "Possible")]
        if saved_moments.offer(ui, folder, statuses, "markers") == "reuse":
            return [
                moments([], [], [r for r in labels if int(r["timeline"]) == i])
                for i in range(1, len(groups) + 1)
            ], {}
        return None, {}
    sources = [p for group in groups for p in group]
    rows = saved_moments.report_rows(folder, sources)
    times = single_reviews(groups)
    for source in sources:
        if source not in times:
            times[source] = saved_moments.file_times(rows, source)
    statuses = [status for events in times.values() for _, status in events]
    if saved_moments.offer(ui, folder, statuses, "markers") == "reuse":
        return None, times
    return None, {}


def process_folder(folder, groups, args, ui, conflicts, exports, errors, counts, no_view):
    labels = decisions(folder, groups)
    state = saved_review(groups).with_suffix(".moments.json")
    timelines, local = previous_scan(folder, groups, labels, state, ui)
    reuse = timelines is not None or bool(local)
    if not reuse and any(r["status"] in ("Goal", "Possible") for r in labels):
        # Scan again must not reinsert the very same times from an imported review.
        labels = []
    scanned = []
    base = clips_folder(folder)
    numbers = Counter()
    for timeline, group in enumerate(groups, 1):
        try:
            tracks = []
            peaks = []
            faces = []
            offset = 0
            for source in group:
                scan_status(ui, source, "checking" if reuse else "scanning")
                action = "Using saved times" if reuse else "Scanning"
                ui.progress(f"{action} · {folder.name} / {source.name}")
                part = gf.describe(source)
                part.start = offset
                tracks.append(part)
                offset += part.duration
                if reuse:
                    continue
                samples = FaceSamples(gf.FPS)
                position = scan_position(part, partial(scan_status, ui))
                hits = gf.scan_part(part, args, samples, progress=position)
                if part.net_coverage == 0:
                    no_view.append(str(source))
                peaks.extend(dict(h, time=part.start + h["time"]) for h in hits)
                faces.extend(part.start + t for t in samples.hits)
                if len(group) > 1:
                    scan_status(ui, source, "scanned")
            rows = [r for r in labels if int(r["timeline"]) == timeline]
            if any(not 0 <= float(r["seconds"]) < offset for r in rows):
                raise ValueError("Review times are outside this recording")
            if timelines is not None:
                found = timelines[timeline - 1]
            elif local:
                found = [
                    Moment("Goals" if status == "Goal" else "Goal candidates", part.start + time)
                    for part in tracks
                    for time, status in local[part.source]
                    if time < part.duration
                ]
            else:
                found = moments(peaks, faces, rows or None)
                scanned.append([asdict(event) for event in found])
            if any(not 0 <= event.time < offset for event in found):
                raise ValueError("Invalid saved moment for this recording")
        except FAILURES as exc:
            reason = scan_error(exc)
            errors.append(f"{source}: {reason}")
            for path in group:
                if path == source or len(tracks) == len(group):
                    scan_status(ui, path, "failed", detail=reason)
                else:
                    scan_status(ui, path, "skipped", detail=f"Linked chapter failed: {source.name}")
            continue
        failed = {}
        rejected = {}
        accepted = set()
        if found:
            for path in group:
                scan_status(ui, path, "exporting")
        encode = encoding_groups(tracks, found)
        for event in found:
            kind = event.category
            numbers[kind] += 1
            source_part = gf.at(tracks, event.time) or tracks[0]
            stamp = gf.clock(event.time, precise=source_part.slow_motion).replace(":", "-")
            name = f"{NAMES[kind]} {numbers[kind]:02d} - {stamp}.mp4"
            cuts = []
            try:
                cuts, marker = gf.clip_window(tracks, event.time, event)
                ui.progress(f"Checking for football · {folder.name} / {name}")
                reason = goal_visibility.cut_reason(
                    cuts, marker, goal=kind in ("Goals", "Goal candidates")
                )
                if reason:
                    counts[reason] += 1
                    rejected.update((p.source, reason) for p, _, _ in cuts)
                    ui.progress(f"{reason} · {folder.name} / {name}")
                    continue
                accepted.update(p.source for p, _, _ in cuts)
                directory = output_dir(folder, base.name)
                # Honour flat exports made by the original scanner, including its collision prompt.
                if not (directory / name).exists():
                    directory = output_dir(directory, kind)
                target = directory / name
                if reuse and gf.matches_goal(cuts, target):
                    counts["Reused"] += 1
                    continue
                ui.progress(f"Exporting {folder.name} / {name}")
                allow_copy = (kind, source_part.source) not in encode
                if gf.write_goal(cuts, target, conflicts, allow_copy=allow_copy):
                    exports.append(Export.record(target, cuts, kind, folder))
                    counts[kind] += 1
                else:
                    counts["Skipped"] += 1
            except FAILURES as exc:
                reason = scan_error(exc)
                errors.append(f"{name} in {folder}: {reason}")
                for path in [part.source for part, _, _ in cuts] or group:
                    failed[path] = f"{name}: {reason}"
        for path in group:
            if path in failed:
                scan_status(ui, path, "failed", detail=failed[path])
            elif path in rejected and path not in accepted:
                scan_status(ui, path, "skipped", detail=rejected[path])
            else:
                scan_status(ui, path, "done")
    if len(scanned) == len(groups):
        saved_moments.save_json(state, dict(labels=gf.digest(labels), timelines=scanned))


def scan_options():
    cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "nemo-football-goals"
    (cache / ".goal-cache").mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(out=cache, mode="auto", roi=[], scoreboard=None, minimum=6.5, skip=[])


def run(root, recursive, ui):
    root = root.expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError(f"Choose a directory: {root}")
    args = scan_options()
    errors = []
    no_view = []
    counts = Counter()
    exports = []
    ui.progress(f"Looking for videos in {root}")
    # Display the same ordered list we will scan, including individual GoPro
    # chapters but excluding paired proxies, generated outputs and links.
    jobs = []
    for path in video_folders(root, recursive, lambda exc: errors.append(str(exc))):
        folder = Path(path)
        try:
            groups = gf.discover(folder, folder / "Goal Review", recursive=False)
        except FAILURES as exc:
            errors.append(f"{folder}: {exc}")
            continue
        jobs.append((folder, groups))
        ui.send("scan_queue", root=str(root), paths=[str(p) for group in groups for p in group])

    def policy(stage):
        return Conflicts(
            lambda source, target: ui.ask("conflict", stage=stage, source=source, target=target)
        )

    conflicts = policy("export")
    moved = []
    for i, (folder, groups) in enumerate(jobs, 1):
        ui.send("folder", current=i, total=len(jobs), path=str(folder))
        try:
            process_folder(folder, groups, args, ui, conflicts, exports, errors, counts, no_view)
        except FAILURES as exc:
            errors.append(f"{folder}: {exc}")
            for group in groups:
                for source in group:
                    scan_status(ui, source, "failed", detail=str(exc))
    if recursive and exports:
        # The prompt contains only clips this run actually wrote, grouped by match.
        matches = {}
        for clip in exports:
            key = (str(clip.folder), *clip.context)
            matches[key] = matches.get(key, 0) + 1
        groups = [[*key, n] for key, n in matches.items()]
        answer = ui.ask("collect", root=str(clips_folder(root)), groups=groups, count=len(exports))
        if answer is not None:
            if len(groups) != len(answer) or any(len(v) != 3 for v in answer):
                raise ValueError("Invalid destination groups")
            changes = {tuple(g[:4]): tuple(map(safe, new)) for g, new in zip(groups, answer)}
            for clip in exports:
                clip.context = changes[(str(clip.folder), *clip.context)]
            moved = collect(root, exports, policy("collection"), ui.progress, errors.append)
    return dict(
        folders=len(jobs),
        counts=dict(counts),
        exported=len(exports),
        moved=len(moved),
        errors=errors,
        no_view=no_view,
        location=str(clips_folder(root) if moved or (not recursive and exports) else root),
    )


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "import-review":
        print(import_review(Path(sys.argv[2]).resolve(), Path(sys.argv[3]).resolve()))
        return
    if len(sys.argv) != 3 or sys.argv[1] not in ("here", "tree"):
        sys.exit("Use the Nemo actions, or batch.py import-review MATCH_FOLDER REPORT_FOLDER")
    ui = Desktop()

    def stop(*_):
        raise Cancelled()

    signal.signal(signal.SIGTERM, stop)
    try:
        result = run(Path(sys.argv[2]), sys.argv[1] == "tree", ui)
    except Cancelled:
        ui.send("cancelled")
    except Exception as exc:
        ui.send("failure", message=str(exc))
        raise
    else:
        ui.send("done", **result)


if __name__ == "__main__":
    main()
