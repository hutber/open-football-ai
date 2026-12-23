"""Nemo actions scoped to one recording, including one chapter of a longer match."""

from __future__ import annotations

import argparse
import signal
from collections import Counter
from pathlib import Path

import aerial
import batch
import goal_finder as gf
import goal_visibility
import highlights
import match_angles as ma
import reel_score
import saved_moments
from collision import Cancelled, Conflicts, output_dir
from folders import HIGHLIGHT_EDITIONS, clips_folder, is_video_file


def report_times(part):
    """Use only the selected camera's own clock. Never open a clip from the report."""
    rows = saved_moments.report_rows(part.source.parent, [part.source])
    return saved_moments.file_times(rows, part.source, part.duration)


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


def review(part, make_highlights, ui, counts, *, edition="both"):
    state = batch.saved_review([[part.source]]).with_suffix(".single.json")
    events = ma.group_events(saved_moments.single_times(state, part.duration) or report_times(part))
    suggestions = not events
    if suggestions:
        events = ma.group_events(
            (row["seconds"], row["status"])
            for row in batch.scan_goals([[part.source]])
            if row["seconds"] < part.duration
        )
    needs_review = suggestions or (edition == "goals" and not any(s == "Goal" for _, s in events))
    choice = saved_moments.offer(
        ui,
        part.source,
        (s for _, s in events),
        "highlights" if make_highlights and not needs_review else "clips",
    )
    if choice in ("reuse", "review"):
        if make_highlights and not needs_review and choice == "reuse":
            return events, True
        return edit_times(part, make_highlights, ui, events, state), True

    events = ma.group_events(find_events(part, ui))
    if make_highlights and events:
        visible = []
        for time, status in events:
            ui.progress(f"Checking for football · {part.source.name} · {gf.clock(time)}")
            cuts, marker = gf.clip_window([part], time, batch.Moment("Goal candidates", time))
            reason = goal_visibility.cut_reason(cuts, marker)
            if reason:
                counts[reason] += 1
            else:
                visible.append((time, status))
        if not visible:
            return [], False
        events = visible
    return edit_times(part, make_highlights, ui, events, state), False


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
    saved_moments.save_json(state, events)
    return events


def run(source, make_highlights, ui, *, score_time=True, edition="both"):
    if not is_video_file(source):
        raise ValueError("Select one video file.")
    source = source.resolve(strict=True)
    # No directory discovery, neighbouring GoPro chapters or paired low-res proxies.
    part = gf.describe(source, allow_proxy=False)
    counts = Counter()
    events, reuse = review(part, make_highlights, ui, counts, edition=edition)
    if make_highlights and edition == "goals":
        events = [(time, status) for time, status in events if status == "Goal"]
        if not events:
            counts["Matches without confirmed goals"] += 1
    base = None
    stage = "highlights" if make_highlights else "export"
    conflicts = Conflicts(lambda src, target: ui.ask("conflict", stage=stage, source=src, target=target))
    groups = []
    numbers = Counter()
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
            if reuse and gf.matches_goal(cuts, target):
                counts["Reused"] += 1
                continue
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
                edition=edition,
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode", choices=("file-goals", "file-highlights", "file-highlights-plain", "file-score")
    )
    parser.add_argument("source", type=Path)
    parser.add_argument("--edition", choices=HIGHLIGHT_EDITIONS, default="both")
    args = parser.parse_args()
    mode = args.mode
    if args.edition != "both" and not mode.startswith("file-highlights"):
        parser.error("--edition requires a highlights action")
    ui = batch.Desktop()

    def stop(*_):
        raise Cancelled()

    signal.signal(signal.SIGTERM, stop)
    try:
        source = args.source
        if mode == "file-score":
            result = reel_score.add(source, ui)
        else:
            result = run(
                source,
                mode != "file-goals",
                ui,
                score_time=mode == "file-highlights",
                edition=args.edition,
            )
    except Cancelled:
        ui.send("cancelled")
    except Exception as exc:
        ui.send("failure", message=str(exc))
        raise
    else:
        ui.send("done", **result)


if __name__ == "__main__":
    main()
