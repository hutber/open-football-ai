"""Nemo actions scoped to one recording, including one chapter of a longer match."""

from __future__ import annotations

import csv
import json
import signal
import sys
from collections import Counter
from pathlib import Path

import aerial
import batch
import footage
import goal_finder as gf
import goal_visibility
import highlights
import match_angles as ma
import reel_score
from collision import Cancelled, Conflicts, output_dir
from folders import clips_folder, is_video_file


def report_times(part):
    """Use only the selected camera's own clock. Never open a clip from the report."""
    clips = clips_folder(part.source.parent)
    report = clips / "Goal markers.csv"
    if clips.is_symlink() or report.is_symlink() or not report.is_file():
        return []
    if part.source.stat().st_mtime_ns > report.stat().st_mtime_ns:
        return []
    events = []
    with report.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            if row.get("Status") in (footage.SKIPPED, goal_visibility.OFF_CAMERA):
                continue
            if row.get("File") != part.source.name or not row.get("File time"):
                continue
            group = row.get("Group") or ""
            if not group.startswith("Goal "):
                continue
            try:
                time = gf.elapsed(row["File time"])
            except ValueError:
                continue
            if time < part.duration:
                events.append((time, "Possible" if group.startswith("Goal candidate ") else "Goal"))
    return events


def find_events(part, ui):
    # A wide recording can use the same cached midfield/restart detector as grouping.
    if (
        part.has_audio
        and not part.slow_motion
        and part.duration >= 60
        and not aerial.use_drone(part, "auto")
    ):
        _, suggestions = ma.align([ma.Camera(part, part.source.name)], ui.progress)
        if suggestions:
            return [(t, "Possible") for t in suggestions if t < part.duration]
    ui.progress(f"Checking for goal events in {part.source.name}")
    peaks = gf.scan_part(part, batch.scan_options())
    candidates = [p for p in peaks if batch.classify(p) == "Goal candidates"]
    return [(hit["time"], "Possible") for hit in gf.select(candidates, 36, 10)]


def review(part, make_highlights, ui):
    state = batch.saved_review([[part.source]]).with_suffix(".single.json")
    if state.is_file():
        events = json.loads(state.read_text())
    else:
        events = report_times(part) or find_events(part, ui)
    # Keep suggestions in the extended edit. Only explicit goals can change the score.
    if make_highlights:
        times = [
            (t, status)
            for t, status in events
            if status in ("Goal", "Possible") and 0 <= t < part.duration
        ]
        if times:
            return ma.group_events(times)
        events = times
    return edit_times(part, make_highlights, ui, events, state)


def edit_times(part, make_highlights, ui, events, state):
    fields = dict(
        source=str(part.source),
        highlights=make_highlights,
        duration=part.duration,
        trim=gf.SLOW_GOAL if part.slow_motion else gf.NORMAL_GOAL,
        destination=f"{clips_folder(part.source.parent).name}/{part.source.name}",
        events=[[gf.clock(t, precise=True), status == "Goal"] for t, status in ma.group_events(events)],
    )
    reply = ui.ask("single", **fields)
    if reply is None:
        raise Cancelled()
    events = [(gf.elapsed(t), "Goal" if selected else "Possible") for t, selected in reply["events"]]
    events.extend((t, "Goal") for t in ma.parse_list(reply["extra"]))
    if any(t >= part.duration for t, _ in events):
        raise ValueError("A goal time is outside this recording.")
    if not events:
        raise Cancelled()
    events = ma.group_events(events)
    state.parent.mkdir(parents=True, exist_ok=True)
    ma.save_json(state, events)
    return events


def run(source, make_highlights, ui, *, score_time=True):
    if not is_video_file(source):
        raise ValueError("Select one video file.")
    source = source.resolve(strict=True)
    # No directory discovery, neighbouring GoPro chapters or paired low-res proxies.
    part = gf.describe(source, allow_proxy=False)
    events = review(part, make_highlights, ui)
    base = None
    stage = "highlights" if make_highlights else "export"
    conflicts = Conflicts(lambda src, target: ui.ask("conflict", stage=stage, source=src, target=target))
    groups = []
    numbers = Counter()
    counts = Counter()
    if make_highlights and all(status == "Possible" for _, status in events):
        state = batch.saved_review([[part.source]]).with_suffix(".single.json")
        if not state.exists():
            visible = []
            for time, status in events:
                ui.progress(f"Checking for football · {source.name} · {gf.clock(time)}")
                cuts, marker = gf.clip_window([part], time, batch.Moment("Goal candidates", time))
                reason = goal_visibility.cut_reason(cuts, marker)
                if reason:
                    counts[reason] += 1
                else:
                    visible.append((time, status))
            events = edit_times(part, True, ui, visible, state) if visible else []
    for time, status in events:
        kind = "Goals" if status == "Goal" else "Goal candidates"
        cuts, marker = gf.clip_window([part], time, batch.Moment(kind, time))
        ui.progress(f"Checking for football · {source.name} · {gf.clock(time)}")
        reason = goal_visibility.cut_reason(cuts, marker, confirmed=status == "Goal")
        if reason:
            counts[reason] += 1
            ui.progress(f"{reason} · {source.name} · {gf.clock(time)}")
            continue
        numbers[kind] += 1
        stamp = gf.clock(time, precise=part.slow_motion).replace(":", "-")
        name = f"{batch.NAMES[kind]} {numbers[kind]:02d} - Recording {stamp}"
        if make_highlights:
            if status != "Goal":
                name = f"Play {numbers[kind]:02d} - Recording {stamp}"
            _, start, length = cuts[0]
            view = highlights.Angle(source, time, True, (start, start + length), part.slow_motion)
            groups.append((name, [view]))
        else:
            if base is None:
                base = output_dir(source.parent, clips_folder(source.parent).name, source.name)
            target = output_dir(base, kind) / (name + ".mp4")
            ui.progress(f"Exporting {name}")
            counts[kind if gf.write_goal(cuts, target, conflicts) else "Skipped"] += 1
    if make_highlights and groups:
        counts.update(
            highlights.build_in(
                source.parent,
                groups,
                "full",
                ui,
                conflicts,
                source,
                score_time=score_time,
                single_recording=True,
            )
        )
        counts.pop("Replays", None)
    return dict(
        folders=1,
        location=str(base or source.parent),
        counts=dict(counts),
        moved=0,
        errors=[],
        exported=counts["Highlights videos"] + counts["Goals"] + counts["Goal candidates"],
    )


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in (
        "file-goals",
        "file-highlights",
        "file-highlights-plain",
        "file-score",
    ):
        sys.exit("Choose one video from the Football Clips menu.")
    mode = sys.argv[1]
    ui = batch.Desktop()

    def stop(*_):
        raise Cancelled()

    signal.signal(signal.SIGTERM, stop)
    try:
        source = Path(sys.argv[2])
        if mode == "file-score":
            result = reel_score.add(source, ui)
        else:
            result = run(source, mode != "file-goals", ui, score_time=mode == "file-highlights")
    except Cancelled:
        ui.send("cancelled")
    except Exception as exc:
        ui.send("failure", message=str(exc))
        raise
    else:
        ui.send("done", **result)


if __name__ == "__main__":
    main()
