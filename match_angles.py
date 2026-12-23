"""Group camera views by goal, treating each video folder as a separate match."""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import signal
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from pathlib import Path
from threading import Event

import numpy as np

import batch
import camera_views
import goal_finder as gf
import goal_visibility
import highlights
import recordings
import saved_moments
import scoreline
import synchronization as sync
from collection import safe
from collision import Cancelled, Conflicts, check_destination, output_dir
from folders import HIGHLIGHT_EDITIONS, clips_folder, match_root, video_folders
from saved_moments import save_json


def unreviewed_recordings(saved):
    """Older Highlights marked every recording suggestion as a goal, even on Save timings."""
    return (
        bool(saved.get("recordings"))
        and not saved.get("reviewed_goals")
        and all(status == "Goal" for _, _, status in saved["recordings"])
    )


class MatchFiles:
    """Use the same input paths for the desktop queue and the work that follows."""

    def __init__(self, folder, args, root, ui):
        self.folder = folder
        self.existing = []
        self.saved = {}
        self.labels = []
        self.singles = {}
        self.reuse = False
        self.ui = ui if args.desktop else None
        automatic = not (args.reference or args.kickoff or args.goal or args.possible or args.anchor)
        directory = clips_folder(folder)
        if args.clips_only:
            self.existing = highlights.read_groups(directory, goals_only=args.edition == "goals")
            if not self.existing:
                raise ValueError(
                    "No saved goal clips found. Group the goals first or use the recordings."
                )
        elif args.highlights and automatic and not args.desktop:
            self.existing = highlights.read_groups(directory, goals_only=args.edition == "goals")
        if not self.existing:
            try:
                self.groups = gf.discover(folder, folder / "Goal Review", recursive=False)
            except ValueError:
                # A stand-alone set of exported angles can still be assembled.
                if not (args.desktop and args.highlights and automatic):
                    raise
                self.existing = highlights.read_groups(directory, goals_only=args.edition == "goals")
                if not self.existing:
                    raise
                if (directory / "Goal markers.csv").is_file():
                    saved_moments.offer(ui, folder, self.group_statuses(), "grouped", can_scan=False)
            else:
                self.prepare(args, directory, automatic)
        if self.existing:
            paths = [view.path for _, views in self.existing for view in views]
        else:
            paths = [path for group in self.groups for path in group]
        self.states = dict.fromkeys(paths, "waiting")
        if self.ui is not None:
            self.ui.send("scan_queue", root=str(root), paths=list(map(str, self.states)))

    def group_statuses(self):
        return ["Possible" if name.startswith("Play ") else "Goal" for name, _ in self.existing]

    def prepare(self, args, directory, automatic):
        self.state = batch.saved_review(self.groups).with_suffix(".match.json")
        self.saved = saved_moments.load(self.state, {})
        prompt = args.desktop and automatic
        if prompt:
            sources = [path for group in self.groups for path in group]
            rows = saved_moments.report_rows(self.folder, sources)
            report = saved_moments.match_review(self.folder, rows, sources) if rows else {}
            if not self.saved:
                self.saved = report
            if args.highlights:
                markers = directory / "Goal markers.csv"
                if not markers.exists() and not self.saved:
                    self.existing = highlights.read_groups(directory, goals_only=args.edition == "goals")
                    if self.existing:
                        return
                elif (
                    report
                    and not unreviewed_recordings(self.saved)
                    and not any(
                        row.get("Status") in ("Marker only", "Failed")
                        for row in rows
                        if args.edition != "goals" or row.get("Event") != "Play"
                    )
                    and (
                        not self.state.exists()
                        or self.state.stat().st_mtime_ns <= markers.stat().st_mtime_ns
                    )
                ):
                    self.existing = highlights.read_groups(
                        directory, require_all=True, goals_only=args.edition == "goals"
                    )

        if not self.saved:
            self.labels = batch.decisions(self.folder, self.groups)
            self.singles = batch.single_reviews(self.groups)
            if prompt and not self.labels and not self.singles:
                self.labels = batch.scan_goals(self.groups)
        if not prompt:
            return
        if self.existing:
            statuses = self.group_statuses()
        elif self.saved:
            events = self.saved.get("events", self.saved.get("recordings", []))
            statuses = [row[-1] for row in events]
            if unreviewed_recordings(self.saved):
                statuses = ["Possible"] * len(statuses)
        else:
            statuses = [row["status"] for row in self.labels if row["status"] in ("Goal", "Possible")]
            if not statuses:
                statuses = [s for events in self.singles.values() for _, s in events]
        choice = saved_moments.offer(
            self.ui, self.folder, statuses, "grouped" if self.existing else "clips"
        )
        self.reuse = choice in ("reuse", "review")
        if choice == "scan":
            self.saved, self.labels, self.singles = {}, [], {}
        if choice != "reuse":
            self.existing = []

    def status(self, path, state, detail="", *, percent=None):
        if self.ui is None or self.states[path] == "failed":
            return
        self.states[path] = state
        batch.scan_status(self.ui, path, state, detail=detail, percent=percent)

    def finish(self, error=None, *, skipped=False):
        # A failed folder must not leave a spinner running into the next match.
        for path, state in self.states.items():
            if state == "waiting" or skipped:
                self.status(path, "skipped")
            elif state not in ("done", "failed", "skipped"):
                self.status(path, "failed" if error is not None else "done", error or "")


@dataclass
class Camera:
    part: gf.Part
    label: str
    spans: list[sync.Span] = field(default_factory=list)
    copies: list[Path] = field(default_factory=list)
    manual: str = ""
    position: str = "Other"

    @property
    def source(self):
        return self.part.source

    @property
    def slow_motion(self):
        # Two manual clock readings also identify a retimed, renamed camera.
        return self.part.slow_motion or (
            bool(self.manual) and any(s.end - s.start >= 1.5 * (s.last - s.first) for s in self.spans)
        )

    def locate(self, time):
        matches = [(span, span.local(time)) for span in self.spans if span.first <= time < span.last]
        return matches[0] if len(matches) == 1 else (None, None)

    def to_reference(self, time):
        matches = [span.reference(time) for span in self.spans if span.start <= time < span.end]
        return matches[0] if len(matches) == 1 else None


def cameras(groups, preferred=None, status=batch.ignore_status):
    parts = []
    video_ids = {}
    for group in groups:
        for path in group:
            status(path, "checking")
            parts.append(gf.describe(path, False))
            video_ids[path] = sync.video_id(path)
            status(path, "waiting")
    if preferred is not None and preferred not in [p.source for p in parts]:
        raise ValueError("Choose a reference recording from this match folder")
    # The clock needs coverage and sound. The opening view is chosen separately.
    longest = max((p.duration for p in parts if not p.slow_motion), default=0)
    positions = {p.source: camera_views.identify(p.source) for p in parts}

    def rank(p):
        return (
            p.source != preferred,
            p.slow_motion,
            not p.has_audio,
            p.duration < longest * 0.75,
            camera_views.priority(positions[p.source]),
            p.source.stat().st_size / p.duration,
        )

    seen = {}
    angles = []
    for part in sorted(parts, key=rank):
        key = video_ids[part.source]
        if key in seen and abs(seen[key].part.duration - part.duration) < 0.15:
            seen[key].copies.append(part.source)
            status(part.source, "skipped", f"Same view as {seen[key].source.name}")
            continue
        name = part.source.stem
        name = name.removeprefix(part.source.parent.name + "_").removesuffix("_merged")
        label = safe(name.replace("_", " "), limit=92)
        if any(c.label.casefold() == label.casefold() for c in angles):
            base = label
            suffix = 2
            while any(c.label.casefold() == label.casefold() for c in angles):
                label = f"{base} ({suffix})"
                suffix += 1
        camera = Camera(part, label, position=positions[part.source])
        angles.append(camera)
        if key is not None:
            seen[key] = camera
    return angles


def cache_dir():
    cache = (
        Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
        / "nemo-football-goals"
        / "matches"
    )
    cache.mkdir(parents=True, exist_ok=True)
    return cache


def reference_data(audio, pictures):
    kickoffs, _ = sync.starts(audio, pictures)
    return dict(
        features=sync.fingerprint(audio, dense=True),
        kickoffs=kickoffs,
        proposals=sync.suggestions(audio, pictures, kickoffs),
    )


def align(angles, progress, video_status=batch.ignore_status):
    cache = cache_dir()
    main = angles[0]
    main.spans = [sync.Span(0, main.part.duration, 0, main.part.duration)]
    if not main.part.has_audio or main.part.slow_motion:
        video_status(main.source, "done")
        for camera in angles[1:]:
            video_status(camera.source, "skipped", "No reference audio for matching")
        return [], []
    video_status(main.source, "matching")
    path = cache / f"{main.part.key}-pitch2.npz"
    if not path.exists():
        progress(f"Finding midfield views and whistles in {main.source.name}")
        data = reference_data(sync.audio(main.source), sync.picture_signals(main.source))
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as f:
            np.savez(f, **data)
        Path(f.name).replace(path)
    with np.load(path) as saved:
        kickoffs = saved["kickoffs"].tolist()
        options = saved["proposals"].tolist()
        reference = sync.Reference(saved["features"])
    video_status(main.source, "done")

    stopped = Event()

    def status(message):
        if stopped.is_set():
            raise Cancelled()
        progress(message)

    def one(camera):
        if stopped.is_set():
            return
        if camera.part.slow_motion:
            video_status(camera.source, "done", "Slow motion · use manual sync")
            return
        video_status(camera.source, "matching")
        target = cache / f"{main.part.key}-{camera.part.key}-sync1.json"
        if not target.exists():
            try:
                # The per-recording review may have already decoded this camera's sound.
                audio = cache / f"{camera.part.key}-audio1.npy"
                if audio.is_file():
                    spans = sync.align_features(
                        np.load(audio, mmap_mode="r"), camera.part.duration, reference
                    )
                else:
                    spans = sync.align(camera.source, camera.part.duration, reference, status)
            except (OSError, ValueError) as exc:
                video_status(camera.source, "failed", str(exc))
                progress(f"Could not align {camera.label} · {exc}")
                return
            save_json(target, [asdict(s) for s in spans])
        camera.spans = sync.continuous_sections(
            [sync.Span(**row) for row in json.loads(target.read_text())]
        )
        video_status(camera.source, "done")

    with ThreadPoolExecutor(3) as pool:
        try:
            list(pool.map(one, angles[1:]))
        finally:
            stopped.set()
    return kickoffs, options


def group_events(hits, gap=6):
    """Cluster by reference time. A reviewed goal takes priority over a suggestion."""
    groups = []
    for time, status in sorted(hits):
        if not groups or time - groups[-1][0][0] > gap:
            groups.append([])
        groups[-1].append((time, status))
    result = []
    for group in groups:
        confirmed = [t for t, s in group if s == "Goal"]
        times = confirmed or [t for t, _ in group]
        result.append((round(float(np.median(times)), 3), "Goal" if confirmed else "Possible"))
    return result


def from_review(groups, angles, rows):
    paths = {p: c for c in angles for p in [c.source, *c.copies]}
    hits = []
    for row in rows:
        if row["status"] not in {"Goal", "Possible"}:
            continue
        local = float(row["seconds"])
        for p in groups[int(row["timeline"]) - 1]:
            camera = paths[p]
            if 0 <= local < camera.part.duration:
                t = camera.to_reference(local)
                if t is not None and 0 <= t < angles[0].part.duration:
                    hits.append((t, row["status"]))
                break
            local -= camera.part.duration
    return group_events(hits)


def match_clock(seconds, kickoffs):
    if not kickoffs or seconds < kickoffs[0]:
        return "Recording " + gf.clock(seconds).replace(":", "-")
    half = sum(t <= seconds for t in kickoffs)
    minutes, seconds = divmod(round(seconds - kickoffs[half - 1]), 60)
    return f"{half}H {minutes:02d}m{seconds:02d}s"


def checked_times(times, duration):
    result = [gf.elapsed(t) for t in times]
    if any(not math.isfinite(t) or not 0 <= t < duration for t in result):
        raise ValueError("A time is outside the reference recording")
    if result != sorted(set(result)):
        raise ValueError("Kick-offs must be different and in chronological order")
    return result


def timings(angles, kickoffs):
    """One row per recording, including alternate containers of the same video."""
    rows = []
    duration = angles[0].part.duration
    for c in angles:
        method = "Matched" if c.spans else "Unmatched"
        if c is angles[0]:
            method = "Reference"
        elif c.manual:
            method = "Manual"
        ranges = []
        for span in c.spans:
            first, last = max(0, span.first), min(duration, span.last)
            if last <= first:
                continue
            start = span.local(first)
            end = span.end if last == span.last else span.local(last)
            ranges.append(
                f"{gf.clock(start)} – {gf.clock(end)}  →  {gf.clock(first)} – {gf.clock(last)}"
            )
        starts = []
        for t in kickoffs:
            _, local = c.locate(t)
            missing = "Not covered" if c.spans else "Unmatched"
            starts.append(gf.clock(local) if local is not None else missing)
        for path in [c.source, *c.copies]:
            alias = c.source.name if path != c.source else ""
            rows.append([c.label, path.name, alias, method, " | ".join(ranges), *starts])
    return rows


def report(directory, name, header, rows, conflicts, source, reuse):
    path = directory / name
    with tempfile.TemporaryDirectory(dir=directory, prefix=".markers-") as work:
        tmp = Path(work) / name
        with tmp.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(header)
            writer.writerows(rows)
        if reuse and not path.is_symlink() and path.is_file() and tmp.read_bytes() == path.read_bytes():
            return
        allowed, previous = conflicts.allow(source, path)
        if not allowed:
            return
        check_destination(path, previous)
        tmp.replace(path)


def export(
    folder,
    angles,
    kickoffs,
    hits,
    ui,
    conflicts,
    *,
    write_clips=True,
    highlight_style=None,
    score_time=True,
    edition="both",
    reuse=False,
    video_status=batch.ignore_status,
):
    kickoffs = checked_times(kickoffs, angles[0].part.duration)
    hits = group_events(hits)
    checked_times([t for t, _ in hits], angles[0].part.duration)
    plays = [(angles, time, status) for time, status in hits]
    return export_plays(
        folder,
        [angles],
        plays,
        ui,
        conflicts,
        kickoffs,
        write_clips,
        highlight_style,
        score_time=score_time,
        edition=edition,
        reuse=reuse,
        video_status=video_status,
    )


def export_plays(
    folder,
    sets,
    plays,
    ui,
    conflicts,
    kickoffs,
    write_clips,
    highlight_style,
    tracks=None,
    *,
    score_time=True,
    edition="both",
    reuse=False,
    video_status=batch.ignore_status,
):
    directory = output_dir(folder, clips_folder(folder).name)
    source = sets[0][0].source
    angles = [c for group in sets for c in group]
    header = [
        "Camera",
        "File",
        "Same view as",
        "Alignment",
        "Estimated ranges (file → reference)",
    ]
    header.extend(f"Kick-off {i + 1}" for i in range(len(kickoffs)))
    timing_rows = []
    if tracks is not None:
        header.append("Clock file")
    for group in sets:
        rows = timings(group, kickoffs)
        if tracks is not None:
            for row in rows:
                if len(group) == 1:
                    row[3] = "Independent"
                row.append(group[0].source.name)
        timing_rows.extend(rows)
    manual = {c.source.name: c.manual for c in angles if c.manual}
    if manual:
        header.append("Manual sync")
        for row in timing_rows:
            row.append(manual.get(row[1], ""))
    report(directory, "Camera timings.csv", header, timing_rows, conflicts, source, reuse)
    counts = Counter()
    numbers = Counter()
    markers = []
    clip_sources = {}
    errors = []
    for order, (group, time, status) in enumerate(plays, 1):
        main = group[0]
        first = min(
            (c for c in group if c.locate(time)[1] is not None),
            key=lambda c: camera_views.priority(c.position, c.slow_motion),
            default=None,
        )
        kind = "Goals" if status == "Goal" else "Goal candidates"
        numbers[kind] += 1
        clock = match_clock(time, kickoffs)
        name = f"{batch.NAMES[kind]} {numbers[kind]:02d} - {clock}"
        if tracks is not None:
            name += f" - {main.label}"
        kept = False
        for c in group:
            span, local = c.locate(time)
            result = "Not covered" if c.spans else "Unmatched"
            clip = ""
            marker = ""
            if local is not None:
                result = "Marker only"
                # Preserve all timestamps for a later general edit without cutting extra angles now.
                if write_clips and (edition != "goals" or status == "Goal"):
                    video_status(c.source, "checking")
                    try:
                        cuts, offset = recordings.clip_window(c, span, local, tracks or {})
                        marker = gf.clock(offset, precise=True)
                        ui.progress(f"Checking for football · {name} · {c.label}")
                        reason = goal_visibility.cut_reason(
                            cuts, offset, slow=c.slow_motion, confirmed=c is first and status == "Goal"
                        )
                        if reason:
                            result = reason
                            ui.progress(f"{result} · {name} · {c.label}")
                        else:
                            target = output_dir(directory, kind, name) / (c.label + ".mp4")
                            video_status(c.source, "exporting")
                            ui.progress(f"{name} · {c.label}")
                            if reuse and gf.matches_goal(cuts, target):
                                result = "Reused"
                            else:
                                result = (
                                    "Exported" if gf.write_goal(cuts, target, conflicts) else "Skipped"
                                )
                            if result == "Skipped" and c.slow_motion:
                                # A retained export from before the shorter cuts has a longer lead-in.
                                if gf.probe(target)[0] > sum(gf.SLOW_GOAL) + 0.15:
                                    _, offset = recordings.clip_window(
                                        c, span, local, tracks or {}, trim=gf.NORMAL_GOAL
                                    )
                                    marker = gf.clock(offset, precise=True)
                            clip_sources[target] = c.source
                            clip = str(target.relative_to(directory))
                            kept = True
                        counts[result] += 1
                        video_status(c.source, "done", result)
                    except batch.FAILURES as exc:
                        video_status(c.source, "failed", batch.scan_error(exc))
                        errors.append(f"{name} / {c.label}: {exc}")
                        result = "Failed"
            markers.append(
                [
                    name,
                    clock,
                    main.source.name,
                    gf.clock(time, precise=True),
                    c.label,
                    c.source.name,
                    gf.clock(local, precise=True) if local is not None else "",
                    "Exported" if result == "Reused" else result,
                    clip,
                    marker,
                    order,
                    "Yes" if c.slow_motion else "No",
                    "Goal" if status == "Goal" else "Play",
                    c.position,
                ]
            )
        if kept or not write_clips:
            counts[kind] += 1
    header = [
        "Group",
        "Match time",
        "Reference",
        "Reference time",
        "Camera",
        "File",
        "File time",
        "Status",
        "Clip",
        "In clip",
        "Group order",
        "Slow motion",
        "Event",
        "Camera position",
    ]
    if plays or (tracks is not None and (directory / "Goal markers.csv").exists()):
        report(directory, "Goal markers.csv", header, markers, conflicts, source, reuse)
    if highlight_style and write_clips:
        if errors:
            errors.append("Highlights skipped because some angles failed to export")
        else:
            # Use this run's goal list even when the user kept an older CSV.
            groups = highlights.from_markers(directory, (dict(zip(header, row)) for row in markers))

            def clip_status(path, state, detail=""):
                # Several different goals can come from the same recording.
                video_status(clip_sources[path], "done" if state == "skipped" else state, detail)

            counts.update(
                highlights.build(
                    folder,
                    groups,
                    highlight_style,
                    ui,
                    conflicts,
                    score_time=score_time,
                    edition=edition,
                    video_status=clip_status,
                )
            )
    return dict(
        folders=1,
        location=str(folder if highlight_style and write_clips else directory),
        counts={
            "Camera views": len(angles),
            **(
                {"Independent recordings": sum(len(group) == 1 for group in sets)}
                if tracks is not None
                else {"Unmatched": sum(not c.spans for c in angles)}
            ),
            **counts,
        },
        errors=errors,
        exported=counts["Exported"] + counts["Highlights videos"],
        moved=0,
    )


def manual_timings(angles, pairs):
    """One shared moment fixes the offset. Two establish the playback rate too."""
    by_name = {c.source.name: c for c in angles[1:]}
    changes = []
    for name, pair in pairs.items():
        if name not in by_name:
            raise ValueError(f"Unknown camera {name}")
        camera = by_name[name]
        points = [item.split("=") for item in pair.split(",")]
        if len(points) > 2 or any(len(point) != 2 for point in points):
            raise ValueError(f"Use one or two file time = reference time pairs for {name}")
        end = camera.part.duration
        local, reference = zip(*points)
        local = [gf.elapsed(t) for t in local]
        reference = [gf.elapsed(t) for t in reference]
        if local[-1] >= end or reference[-1] >= angles[0].part.duration:
            raise ValueError(f"Sync time outside the recording for {name}")
        scale = 1.0
        if len(points) == 2:
            if local[1] <= local[0] or reference[1] <= reference[0]:
                raise ValueError(f"Enter both sync moments in increasing order for {name}")
            scale = (reference[1] - reference[0]) / (local[1] - local[0])
        first = reference[0] - local[0] * scale
        last = first + end * scale
        if not math.isfinite(last) or last <= first:
            raise ValueError(f"Invalid camera timing for {name}")
        changes.append((camera, sync.Span(0, end, first, last)))
    for camera, span in changes:
        camera.spans = [span]
        camera.manual = pairs[camera.source.name]


def parse_list(value):
    return [gf.elapsed(s.strip()) for s in value.split(",") if s.strip()]


def format_list(values):
    return ", ".join(gf.clock(t, precise=True) for t in values)


def run_match(files, args, ui, conflicts, batch_folder=None):
    folder = files.folder
    if files.existing:
        counts = highlights.build(
            folder,
            files.existing,
            args.style,
            ui,
            conflicts,
            score_time=args.score_time,
            edition=args.edition,
            video_status=files.status,
        )
        return dict(
            folders=1,
            location=str(folder),
            counts=counts,
            exported=counts.get("Highlights videos", 0),
            moved=0,
            errors=[],
        )
    state, saved = files.state, files.saved
    preferred = args.reference or saved.get("reference")
    ui.progress("Checking recording lengths and duplicate video streams")
    angles = cameras(files.groups, folder / preferred if preferred else None, files.status)
    shared = not args.by_recording
    choose = False
    while True:
        if shared:
            result = run_shared(
                folder, args, ui, conflicts, batch_folder, state, saved, files, angles, choose=choose
            )
        else:
            result = run_recordings(
                folder, args, ui, conflicts, batch_folder, state, saved, files, angles
            )
        if result == {"shared": True}:
            shared = choose = True
        elif result == {"recordings": True}:
            shared = False
        else:
            return result


def run_recordings(folder, args, ui, conflicts, batch_folder, state, saved, files, angles):
    """Review partial or unsynchronised cameras on their own timelines."""
    groups = files.groups
    legacy = (args.desktop or args.highlights) and unreviewed_recordings(saved)
    if "recordings" in saved:
        events = saved["recordings"]
        if legacy:
            ui.progress("Reviewing older highlights · check which moments were goals")
            events = [(name, t, "Possible") for name, t, _ in events]
        for camera in angles:
            files.status(camera.source, "done", "Using saved goal times")
    elif saved.get("reference"):
        events = [(saved["reference"], t, status) for t, status in saved["events"]]
        events.extend(saved.get("unmapped", []))
    else:
        events = recordings.proposals(
            groups, angles, ui.progress, files.status, files.labels, files.singles
        )
    if args.highlights and (legacy or not saved) and not any(s == "Goal" for _, _, s in events):
        main = angles[0]
        if main.source not in files.singles and not files.labels:
            events.extend(recordings.labelled_goals(folder, main, cache_dir(), ui.progress))
    sets = recordings.match_recordings(angles, cache_dir(), ui.progress, files.status)
    plays = recordings.grouped_events(groups, sets, events, group_events)
    write_clips = not args.markers_only
    if args.desktop:
        by_path = {c.source: c for c in angles}
        fields = dict(
            batch_folder=batch_folder,
            highlights=args.highlights,
            folder=str(folder),
            files=[
                [path.name, gf.clock(by_path[path].part.duration)]
                for group in groups
                for path in group
                if path in by_path
            ],
            linked=sum(len(group) - 1 for group in sets),
            trims={c.source.name: gf.SLOW_GOAL if c.slow_motion else gf.NORMAL_GOAL for c in angles},
            events=[
                [group[0].source.name, gf.clock(t, precise=True), status == "Goal"]
                for group, t, status in plays
            ],
        )
        while True:
            response = ui.ask("recordings", **fields)
            if response is None:
                raise Cancelled()
            if response == {"skip": True}:
                return None
            if response == {"shared": True}:
                return response
            fields.update(response)
            try:
                events = [
                    (file, value, "Goal" if goal else "Possible")
                    for file, value, goal in response["events"]
                ]
                plays = recordings.grouped_events(groups, sets, events, group_events)
                write_clips = response["clips"]
                if write_clips and not plays:
                    raise ValueError("Add a goal time or save just the timings.")
                if write_clips and args.edition == "goals" and not any(s == "Goal" for _, _, s in plays):
                    raise ValueError("Tick at least one goal to create goals-only highlights.")
                break
            except ValueError as exc:
                fields["error"] = str(exc)

    if args.save or args.desktop:
        state.parent.mkdir(parents=True, exist_ok=True)
        save_json(
            state,
            {"recordings": [(name, gf.elapsed(t), s) for name, t, s in events], "reviewed_goals": True},
        )
    return export_plays(
        folder,
        sets,
        plays,
        ui,
        conflicts,
        [],
        write_clips,
        args.style if args.highlights else None,
        recordings.chapter_tracks(groups, angles),
        score_time=args.score_time,
        edition=args.edition,
        reuse=files.reuse,
        video_status=files.status,
    )


def on_shared_clock(angles, events, manual):
    """Convert file-local decisions without guessing times outside a reliable match."""
    mapped = deepcopy(angles)
    manual_timings(mapped, manual)
    cameras_by_name = {p.name: c for c in mapped for p in (c.source, *c.copies)}
    hits, unmapped = [], []
    for name, local, status in events:
        camera = cameras_by_name[name]
        t = camera.to_reference(gf.elapsed(local))
        if t is None or not 0 <= t < mapped[0].part.duration or camera.locate(t)[1] is None:
            unmapped.append((name, local, status))
        else:
            hits.append((t, status))
    return group_events(hits), unmapped


def run_shared(folder, args, ui, conflicts, batch_folder, state, saved, files, angles, *, choose=False):
    groups = files.groups
    if choose:
        names = [p.name for c in angles for p in [c.source, *c.copies]]
        choice = ui.ask("reference", names=names, batch_folder=batch_folder)
        if choice is None:
            raise Cancelled()
        if choice == {"skip": True}:
            return None
        if choice != names[0]:
            angles = cameras(groups, folder / choice, files.status)
    main = angles[0]
    if saved.get("reference") and main.source.name != saved["reference"]:
        # A change of clock must not reinterpret old seconds on a different camera.
        old = [(saved["reference"], t, s) for t, s in saved["events"]]
        saved = dict(
            recordings=old + saved.get("unmapped", []),
            reviewed_goals=True,
            first_view=saved.get("first_view", ""),
        )
    ui.progress(f"Reference · {main.source.name}")
    if files.reuse and "events" in saved and len(angles) == 1 and "kickoffs" in saved:
        main.spans = [sync.Span(0, main.part.duration, 0, main.part.duration)]
        files.status(main.source, "done", "Using saved goal times")
        detected, proposals = [], []
    else:
        detected, proposals = align(angles, ui.progress, files.status)
    starts = args.kickoff if args.kickoff is not None else saved.get("kickoffs", detected)
    kickoffs = checked_times(starts, main.part.duration)
    manual = saved.get("anchors", {}).copy()
    for pair in args.anchor:
        key, _, value = pair.rpartition("@")
        if not key:
            raise ValueError("Use --anchor 'filename@file-time=reference-time'")
        manual[key] = value
    first_view = saved.get("first_view", "")
    unmapped = []
    if args.goal or args.possible:
        hits = [
            (gf.elapsed(t), s)
            for s, values in [("Goal", args.goal), ("Possible", args.possible)]
            for t in values
        ]
    elif "events" in saved:
        hits = saved["events"]
        if saved.get("unmapped"):
            restored, unmapped = on_shared_clock(angles, saved["unmapped"], manual)
            hits = group_events([*hits, *restored])
    elif "recordings" in saved:
        events = saved["recordings"]
        if unreviewed_recordings(saved):
            events = [(name, t, "Possible") for name, t, _ in events]
            if args.highlights:
                events.extend(recordings.labelled_goals(folder, main, cache_dir(), ui.progress))
        hits, unmapped = on_shared_clock(angles, events, manual)
    else:
        labels = files.labels
        if labels:
            # Reviews can come from any angle, including a manually aligned one.
            mapped = deepcopy(angles)
            manual_timings(mapped, manual)
            hits = from_review(groups, mapped, labels)
        else:
            # Keep the chances found by the camera scans in the extended edit.
            # Explicit clock arguments can still request just the midfield scan.
            reviewed = files.singles.get(main.source)
            events = []
            if not (args.reference or args.kickoff or args.anchor):
                events = recordings.proposals(
                    groups, angles, ui.progress, files.status, files.labels, files.singles
                )
            elif reviewed is not None:
                events = [(main.source.name, t, s) for t, s in reviewed]
            if reviewed is None:
                events.extend((main.source.name, t, "Possible") for t in proposals)
                if args.highlights and not any(s == "Goal" for _, _, s in events):
                    events.extend(recordings.labelled_goals(folder, main, cache_dir(), ui.progress))
            hits, unmapped = on_shared_clock(angles, events, manual)
    if unmapped:
        ui.progress(
            f"{len(unmapped)} moments outside the shared clock · available in Review by recording"
        )
    write_clips = not args.markers_only
    if args.desktop:
        view = []
        for c in angles[1:]:
            matches = [c.locate(k)[1] for k in kickoffs]
            automatic = (
                "Unmatched"
                if not c.spans
                else " / ".join(gf.clock(t) if t is not None else "—" for t in matches) or "Matched"
            )
            view.append([c.source.name, automatic, manual.get(c.source.name, "")])
        fields = dict(
            batch_folder=batch_folder,
            highlights=args.highlights,
            reference=str(main.source),
            cameras=view,
            first_view=first_view,
            automatic_view=min(
                angles, key=lambda c: camera_views.priority(c.position, c.slow_motion)
            ).source.name,
            duration=gf.clock(main.part.duration),
            trim=gf.SLOW_GOAL if main.slow_motion else gf.NORMAL_GOAL,
            unmapped=len(unmapped),
            kickoffs=format_list(kickoffs),
            goals=format_list(t for t, s in hits if s == "Goal"),
            possible=format_list(t for t, s in hits if s == "Possible"),
        )
        while True:
            response = ui.ask("match", **fields)
            if response is None:
                raise Cancelled()
            if response == {"skip": True}:
                return None
            if response in ({"recordings": True}, {"shared": True}):
                return response
            fields.update(response)
            try:
                kickoffs = checked_times(parse_list(response["kickoffs"]), main.part.duration)
                hits = [
                    (t, s)
                    for key, s in (("goals", "Goal"), ("possible", "Possible"))
                    for t in parse_list(response.get(key, ""))
                ]
                for t, _ in hits:
                    checked_times([t], main.part.duration)
                manual = {name: value for name, _, value in response["cameras"] if value.strip()}
                write_clips = response["clips"]
                if unmapped and manual:
                    restored, unmapped = on_shared_clock(angles, unmapped, manual)
                    if restored:
                        hits = group_events([*hits, *restored])
                        fields.update(
                            unmapped=len(unmapped),
                            goals=format_list(t for t, s in hits if s == "Goal"),
                            possible=format_list(t for t, s in hits if s == "Possible"),
                            error="Manual sync brought more moments onto the match clock. Check their times.",
                        )
                        continue
                if write_clips and not hits:
                    raise ValueError("Enter a goal or a possible goal, or save just the timings.")
                if write_clips and args.edition == "goals" and not any(s == "Goal" for _, s in hits):
                    raise ValueError("Add a goal time or tick a goal in Review moments.")
                first_view = response.get("first_view", first_view)
                manual_timings(angles, manual)
                break
            except ValueError as exc:
                fields["error"] = str(exc)
    else:
        manual_timings(angles, manual)
    for time, _ in hits:
        checked_times([time], main.part.duration)
    if first_view:
        for camera in angles:
            if first_view in (camera.source.name, *(p.name for p in camera.copies)):
                camera.position = "First"
                break
        else:
            raise ValueError(f"Unknown opening camera {first_view}")
    ui.progress(f"Kick-offs in {main.source.name} · {format_list(kickoffs) or 'No times set'}")
    if args.save or args.desktop:
        state.parent.mkdir(parents=True, exist_ok=True)
        save_json(
            state,
            dict(
                reference=main.source.name,
                kickoffs=kickoffs,
                events=group_events(hits),
                anchors=manual,
                reviewed_goals=True,
                first_view=first_view,
                unmapped=unmapped,
            ),
        )
    return export(
        folder,
        angles,
        kickoffs,
        hits,
        ui,
        conflicts,
        write_clips=write_clips,
        highlight_style=args.style if args.highlights else None,
        score_time=args.score_time,
        edition=args.edition,
        reuse=files.reuse,
        video_status=files.status,
    )


def run(args, ui):
    root = args.folder.expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Choose a folder containing match recordings")
    if args.edition != "both" and not args.highlights:
        raise ValueError("Use --edition with --highlights.")
    if args.clips_only and not args.highlights:
        raise ValueError("Use --clips-only with --highlights.")
    if args.by_recording and (
        args.reference or args.kickoff or args.goal or args.possible or args.anchor
    ):
        raise ValueError("Omit --by-recording when setting shared clock times.")
    if args.highlights:
        if args.markers_only:
            raise ValueError("Highlights need video exports. Omit --markers-only.")
        root = match_root(root)
    recursive = args.desktop == "tree" or args.recursive
    if not args.score_time and (not args.highlights or args.scorers is not None):
        raise ValueError("Use --no-score-time with --highlights and omit --scorers.")
    if args.scorers is not None:
        if recursive or args.desktop or not args.highlights:
            raise ValueError("Use --scorers with --highlights on one match in the terminal.")
        ui.score = scoreline.Scoreline(
            args.scorers.upper(),
            tuple(c.removeprefix("#") for c in (args.shirts or scoreline.DEFAULT_COLOURS)),
            tuple(args.start_score or (0, 0)),
        )
    elif args.shirts or args.start_score:
        raise ValueError("Supply --scorers with the shirt colours or starting score.")
    else:
        ui.score = None
    if recursive and (args.reference or args.kickoff or args.goal or args.possible or args.anchor):
        raise ValueError("Use a single match folder to set specific cameras or times")
    if args.desktop:
        if args.highlights:
            args.style = ui.ask(
                "style", recursive=recursive, filename=highlights.filename(args.score_time)
            )
            if args.style not in ("best", "all", "full"):
                raise Cancelled()
        conflicts = Conflicts(
            lambda source, target: ui.ask(
                "conflict",
                stage="highlights"
                if Path(target).name
                in (
                    highlights.filename(args.score_time, edition)
                    for edition in ("", "Extended", "Goals only")
                )
                else "export",
                source=source,
                target=target,
                all_matches=recursive,
            )
        )
    else:
        ask = gf.ask_terminal if sys.stdin.isatty() else lambda *_: "skip"
        conflicts = Conflicts(ask)
        if args.replace:
            conflicts.remaining = "replace"
        if args.skip_existing:
            conflicts.remaining = "skip"
    # Queue every match before starting the first scan, including folders
    # where Highlights will read existing goal clips instead of recordings.
    ui.progress(f"Looking for videos in {root}")
    errors = []
    folders = [root]
    if recursive:
        folders = video_folders(
            root, True, lambda exc: errors.append(str(exc)), include_goals=args.highlights
        )
    jobs = []
    for folder in folders:
        try:
            jobs.append(MatchFiles(Path(folder), args, root, ui))
        except batch.FAILURES as exc:
            if not recursive:
                raise
            errors.append(f"{folder}: {exc}")

    counts = Counter()
    for index, files in enumerate(jobs, 1):
        folder = files.folder
        heading = None
        if recursive:
            heading = f"Folder {index} of {len(jobs)} · {folder}"
            if args.desktop:
                ui.send("folder", current=index, total=len(jobs), path=str(folder))
            else:
                ui.progress(heading)
        try:
            result = run_match(files, args, ui, conflicts, heading)
        except batch.FAILURES as exc:
            files.finish(batch.scan_error(exc))
            if not recursive:
                raise
            errors.append(f"{folder}: {exc}")
            continue
        files.finish(skipped=result is None)
        if not recursive:
            return result
        if result is None:
            counts["Folders skipped"] += 1
            continue
        counts.update(result["counts"])
        errors.extend(f"{folder}: {error}" for error in result["errors"])
    return dict(
        folders=len(jobs),
        location=str(root),
        counts=dict(counts),
        errors=errors,
        exported=counts["Exported"] + counts["Highlights videos"],
        moved=0,
    )


class Console:
    def progress(self, message):
        print(message, flush=True)


def parser():
    p = argparse.ArgumentParser(
        description="Group goals across cameras in one match folder. Use file times in seconds or HH:MM:SS.s."
    )
    p.add_argument("folder", type=Path, nargs="?", default=Path("."))
    p.add_argument(
        "--edition", choices=HIGHLIGHT_EDITIONS, default="both", help="Which highlights video to export"
    )
    p.add_argument(
        "--clips-only",
        action="store_true",
        help="Build from existing goal clips without scanning cameras",
    )
    p.add_argument(
        "--highlights",
        action="store_true",
        help="Save extended and goals-only highlights in the match folder beside Clips",
    )
    p.add_argument(
        "--no-score-time",
        dest="score_time",
        action="store_false",
        help="Skip score review and export highlights without any added on-screen graphics",
    )
    p.add_argument(
        "--style",
        choices=["best", "all", "full"],
        default="best",
        help="Two ranked replays (best), short replays from all views (all) or every full clip (full)",
    )
    p.add_argument("--scorers", help="Running score in goal order, e.g. HAA for Home, Away, Away")
    p.add_argument(
        "--shirts", nargs=2, metavar=("HOME", "AWAY"), help="Shirt colours in hex, e.g. 221B4B D58722"
    )
    p.add_argument(
        "--start-score", nargs=2, type=int, metavar=("HOME", "AWAY"), help="Score before the first goal"
    )
    p.add_argument(
        "--recursive", action="store_true", help="Process each match separately including subfolders"
    )
    p.add_argument(
        "--reference", help="Filename to use as the shared clock instead of the automatic choice"
    )
    p.add_argument(
        "--by-recording",
        action="store_true",
        help="Review independent recordings instead of using the shared match clock",
    )
    p.add_argument("--kickoff", action="append", help="Reference time of each kick-off, in order")
    p.add_argument("--goal", action="append", default=[], help="Confirmed reference time (repeatable)")
    p.add_argument(
        "--possible", action="append", default=[], help="Unconfirmed reference time (repeatable)"
    )
    p.add_argument(
        "--anchor",
        action="append",
        default=[],
        help="Set filename@file-time=reference-time or add a second pair after a comma for retimed video",
    )
    p.add_argument("--markers-only", action="store_true", help="Only write the CSV reports")
    p.add_argument(
        "--save", action="store_true", help="Remember these choices for this set of recordings"
    )
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--replace", action="store_true", help="Replace conflicting outputs")
    mode.add_argument("--skip-existing", action="store_true", help="Keep conflicting outputs")
    desktop = p.add_mutually_exclusive_group()
    desktop.add_argument("--desktop", action="store_const", const="match", help=argparse.SUPPRESS)
    desktop.add_argument(
        "--desktop-tree", dest="desktop", action="store_const", const="tree", help=argparse.SUPPRESS
    )
    return p


def main():
    args = parser().parse_args()
    ui = batch.Desktop() if args.desktop else Console()

    def stop(*_):
        raise Cancelled()

    signal.signal(signal.SIGTERM, stop)
    try:
        result = run(args, ui)
    except (Cancelled, KeyboardInterrupt):
        if args.desktop:
            ui.send("cancelled")
        return 130
    except Exception as exc:
        if args.desktop:
            ui.send("failure", message=str(exc))
        else:
            print(str(exc), file=sys.stderr)
        return 1
    if args.desktop:
        ui.send("done", **result)
    else:
        print(json.dumps(result, indent=2))
    return int(bool(result["errors"]))


if __name__ == "__main__":
    sys.exit(main())
