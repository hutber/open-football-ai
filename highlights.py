"""Build one chaptered highlights video from a game's confirmed camera groups."""

from __future__ import annotations

import csv
import json
import math
import re
import subprocess
import tempfile
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

import av
import numpy as np

import batch
import camera_views
import footage
import goal_finder as gf
import goal_visibility
import highlight_edit
import reel_score
import scoreline
from collision import check_destination
from folders import VIDEO, clips_folder, loose_goals
from folders import highlight_filename as filename

FPS = reel_score.FPS
FFMPEG = ["ffmpeg", "-v", "error", "-nostdin", "-xerror"]


@dataclass(frozen=True)
class Angle:
    path: Path
    marker: float
    primary: bool = False
    window: tuple[float, float] | None = None
    slow_motion: bool = False
    position: str = ""
    estimated_marker: bool = False


def opening_order(angles):
    """Prefer a halfway view, with the clock camera breaking ties."""

    def rank(view):
        role = view.position or camera_views.named(view.path.stem)
        if role == "Goal end":
            role = "Other"  # Preserve the remaining replay order.
        return camera_views.priority(role, view.slow_motion), not view.primary

    return sorted(angles, key=rank)


def timed_view(angle, replay, style):
    """Use the same bounded section for visibility, scoring and the final render."""
    if not (angle.slow_motion or gf.slow_name(angle.path)):
        return angle
    if angle.window is not None and style == "full":
        return angle
    length, _ = gf.probe(angle.path)
    # A new five-second export can be paired with an older report or no report.
    if angle.marker >= length and abs(length - sum(gf.SLOW_GOAL)) <= 0.15:
        angle = replace(angle, marker=gf.SLOW_GOAL[0])
    if style == "full":
        return angle
    start, end, marker = footage.shot_window(length, angle.marker, angle.window)
    before, after = (2.5, 1) if replay else gf.SLOW_GOAL
    window = max(start, marker - before), min(end, marker + after)
    return replace(angle, window=window, marker=marker)


def from_markers(directory, rows, *, require_all=False, goals_only=False):
    """Use reviewed goals and explicitly included plays in their original match order."""
    groups = {}
    positions = {}
    for row in rows:
        group = row["Group"]
        candidate = group.startswith("Goal candidate ")
        if not group.startswith("Goal ") or (candidate and (goals_only or row.get("Event") != "Play")):
            continue
        if not row["Clip"] or row["Status"] not in ("Exported", "Skipped"):
            continue
        rel = Path(row["Clip"])
        kind = "Goal candidates" if candidate else "Goals"
        if len(rel.parts) != 3 or rel.parts[:2] != (kind, group) or rel.suffix.lower() not in VIDEO:
            raise ValueError(f"Invalid goal clip path in report: {rel}")
        path = directory / rel
        if path.parent.is_symlink() or path.is_symlink():
            raise ValueError(f"Refusing to follow a link to a goal clip: {path}")
        # Independent recordings can have the same local time, or restart at zero.
        order = int(row["Group order"]) if row.get("Group order") else gf.elapsed(row["Reference time"])
        name = group.replace("Goal candidate ", "Play ", 1) if candidate else group
        key = (order, name)
        views = groups.setdefault(key, {})
        available = path.is_file()
        if require_all and not available:
            return []
        if available:
            # Original reports predate the in-clip time column.
            marker = (
                gf.elapsed(row["In clip"])
                if row.get("In clip")
                else min(9, gf.elapsed(row["File time"]))
            )
            slow = (
                row.get("Slow motion") == "Yes" or gf.slow_name(Path(row["File"])) or gf.slow_name(path)
            )
            position = row.get("Camera position")
            if position not in camera_views.ORDER:
                # Older reports only identify the clock. Probe one clip per camera.
                source = row["File"]
                if source not in positions:
                    positions[source] = camera_views.identify(
                        path, f"{Path(source).stem} {row.get('Camera', '')}"
                    )
                position = positions[source]
            views[path] = Angle(
                path, marker, row["File"] == row["Reference"], slow_motion=slow, position=position
            )
    result = []
    for (_, name), views in sorted(groups.items()):
        if not views:
            raise ValueError(f"No clips remain for {name}. Run Group all goals again.")
        result.append((name, opening_order(views.values())))
    return result


def read_groups(directory, *, require_all=False, goals_only=False):
    if directory.is_symlink() or any((directory / d).is_symlink() for d in ("Goals", "Goal candidates")):
        raise ValueError(f"Refusing to follow a link to grouped clips: {directory}")
    report = directory / "Goal markers.csv"
    if report.is_symlink():
        raise ValueError(f"Refusing to read a linked report: {report}")
    if report.is_file():
        with report.open(encoding="utf-8-sig", newline="") as stream:
            return from_markers(
                directory, csv.DictReader(stream), require_all=require_all, goals_only=goals_only
            )
    # Support manually organised footage without a report. Only use direct camera files.
    goals = directory / "Goals"
    groups = []
    if goals.is_dir():
        for group in sorted(goals.iterdir(), key=lambda p: gf.natural(p.name)):
            if group.is_symlink() or not group.is_dir() or not re.match(r"Goal\s+\d+", group.name, re.I):
                continue
            views = []
            for path in sorted(group.iterdir(), key=lambda p: gf.natural(p.name)):
                name = path.stem.lower()
                if (
                    not path.is_symlink()
                    and path.is_file()
                    and path.suffix.lower() in VIDEO
                    and not name.startswith((".", "whatsapp_", "highlights"))
                    and not name.endswith("_merged")
                ):
                    views.append(
                        Angle(
                            path,
                            9,
                            "reference" in name,
                            slow_motion=gf.slow_name(path),
                            position=camera_views.identify(path),
                        )
                    )
            if views:
                groups.append((group.name, opening_order(views)))
    if not groups:
        # Old single-camera exports have a recording clock in the filename but no in-clip marker.
        for number, (stamp, path) in enumerate(loose_goals(directory), 1):
            marker = min(9, gf.elapsed(stamp.replace("-", ":")))
            groups.append(
                (
                    f"Goal {number:02d} - Recording {stamp}",
                    [Angle(path, marker, True, estimated_marker=True)],
                )
            )
    return groups


def activity(angle):
    """Rank close pitch action. Discount movement that also shifts the skyline."""
    frames = []
    with av.open(str(angle.path)) as movie:
        stream = movie.streams.video[0]
        stream.thread_count = 2
        stream.codec_context.skip_frame = "NONKEY"
        movie.seek(max(0, int((angle.marker - 3) * av.time_base)))
        for frame in movie.decode(stream):
            if frame.time is None or frame.time < angle.marker - 2.1:
                continue
            frames.append(frame.to_ndarray(format="gray", width=256, height=144))
            if frame.time >= angle.marker + 1.35 or len(frames) >= 24:
                break
    if len(frames) < 2:
        return 0.0
    changes = np.abs(np.diff(np.asarray(frames, dtype=np.int16), axis=0)) > 19
    action = changes[:, 44:115, 10:-10].mean()
    shake = changes[:, :30].mean()
    return float(action / (1 + 24 * shake) ** 1.8)


def choose(angles, style):
    angles = opening_order(angles)
    if style != "best" or len(angles) <= 3:
        return angles
    scores = {v: activity(v) for v in angles[1:]}
    first = max(scores, key=scores.get)

    # For labelled goal cameras prefer another view of the same end on a close call.
    # The initial direction names the goal, the next word is the camera position.
    def end(view):
        match = re.match(r"(left|right)[ _-]+(?:left|right|bottom|top)\b", view.path.stem, re.I)
        return match[1].lower() if match else None

    scores.pop(first)
    side = end(first)
    second = max(scores, key=lambda v: scores[v] * (1.25 if side and end(v) == side else 1))
    return [angles[0], first, second]


def goal_time(name):
    """Use the period clock when available, otherwise the source recording time."""
    clock = re.search(r"(\d+)H (\d+)m(\d+)s", name)
    if clock:
        return f"{clock[1]}H  {clock[2]}\\:{clock[3]}"
    recording = re.search(r"Recording (\d+)-(\d\d)-(\d\d)", name)
    if recording:
        return "\\:".join(recording.groups())
    return ""


def labels(name, index, replay, *, with_score, show_time=True):
    """Only digits parsed from the marker reach FFmpeg's filter syntax."""
    if not show_time:
        return []
    num = re.match(r"(Goal|Play) (\d+)", name)
    label_type, number = (num[1].upper(), int(num[2])) if num else ("GOAL", index)
    font = "font='DejaVu Sans'"
    x = 396 if with_score else 54
    parts = []
    parts.extend(
        [
            f"drawbox=x={x}:y=50:w=8:h=58:color=0xB5F45C:t=fill",
            f"drawbox=x={x + 8}:y=50:w=162:h=58:color=0x0A1929@0.94:t=fill",
            f"drawtext={font}:text='{label_type} {number:02d}':fontsize=28:fontcolor=white:x={x + 89}-tw/2:y=79-th/2",
        ]
    )
    label = f"REPLAY {replay}" if replay else goal_time(name)
    if label:
        parts.extend(
            [
                f"drawbox=x={x + 170}:y=50:w=178:h=58:color=0xB5F45C:t=fill",
                f"drawtext={font}:text='{label}':fontsize=26:fontcolor=0x0A1929:x={x + 259}-tw/2:y=79-th/2",
            ]
        )
    return parts


def badge(name, index, replay, score=None, change_frame=0, *, show_time=True):
    # The index is the number of confirmed goals through this play. Only a goal can change it.
    parts = (
        [scoreline.overlay(score, index, replay or name.startswith("Play "), change_frame)]
        if score and show_time
        else []
    )
    parts.extend(labels(name, index, replay, with_score=bool(score), show_time=show_time))
    return ",".join(parts)


def render_shot(angle, name, index, replay, style, output, score=None, *, show_time=True):
    length, sound = gf.probe(angle.path)
    start, end, marker = footage.shot_window(
        length, angle.marker, angle.window, replay and style != "full"
    )
    frames = round((end - start) * FPS)
    if frames < 1:
        raise ValueError(f"Empty camera clip: {angle.path}")
    duration = frames / FPS
    # Markers are absolute for single recordings and local for exported views.
    change_frame = min(frames - 1, max(0, math.ceil((marker - start) * FPS - 1e-6)))
    # Render in bounded pieces so a season of high frame rate cameras never
    # needs to be open at once. Keep audio uncompressed until the final join.
    cmd = FFMPEG + ["-threads", "4", "-ss", str(start), "-i", str(angle.path)]
    if not sound:
        cmd += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    video = (
        f"fps=fps={FPS}:start_time=0,scale=1920:1080:force_original_aspect_ratio=decrease:force_divisible_by=2,"
        "pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p,"
        f"tpad=stop_mode=clone:stop_duration=1,trim=end_frame={frames}"
    )
    overlay = badge(name, index, replay, score, change_frame, show_time=show_time)
    if overlay:
        video += "," + overlay
    audio = (
        f"aresample=48000:async=1:first_pts=0,aformat=channel_layouts=stereo,apad,"
        f"atrim=end_sample={frames * 1600},afade=t=in:d=0.06,afade=t=out:st={max(0, duration - 0.10)}:d=0.1"
    )
    cmd += [
        "-map",
        "0:v:0",
        "-map",
        "0:a:0" if sound else "1:a:0",
        "-t",
        str(duration),
        "-filter_threads",
        "3",
        "-vf",
        video,
        "-af",
        audio,
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-threads",
        "6",
        "-crf",
        "19",
        "-g",
        "60",
        "-c:a",
        "pcm_s16le",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        str(output),
    ]
    subprocess.run(cmd, check=True)
    return frames, change_frame


def join(work, pieces, chapters, target):
    (work / "list.txt").write_text("".join(f"file {p.name}\n" for p in pieces))
    metadata = [";FFMETADATA1"]
    for start, end, title in chapters:
        metadata.extend(
            ["[CHAPTER]", f"TIMEBASE=1/{FPS}", f"START={start}", f"END={end}", f"title={title}"]
        )
    (work / "chapters.txt").write_text("\n".join(metadata) + "\n")
    subprocess.run(
        FFMPEG
        + [
            "-f",
            "concat",
            "-safe",
            "1",
            "-i",
            "list.txt",
            "-f",
            "ffmetadata",
            "-i",
            "chapters.txt",
            "-map",
            "0:v",
            "-map",
            "0:a",
            "-map_chapters",
            "1",
            "-map_metadata",
            "1",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-af",
            "loudnorm=I=-16:TP=-1.5:LRA=11",
            "-ar",
            "48000",
            "-movflags",
            "+faststart",
            str(target),
        ],
        check=True,
        cwd=work,
    )
    verify(target, chapters)


def verify(target, chapters):
    probe = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type,duration:chapter=start_time:chapter_tags=title",
                "-of",
                "json",
                str(target),
            ]
        )
    )
    streams = {s["codec_type"]: float(s.get("duration", 0)) for s in probe["streams"]}
    actual = probe.get("chapters", [])
    if (
        len(actual) != len(chapters)
        or any(abs(streams.get(t, 0) - chapters[-1][1] / FPS) > 0.25 for t in ("video", "audio"))
        or any(
            c.get("tags", {}).get("title") != title or abs(float(c["start_time"]) - start / FPS) > 0.05
            for c, (start, _, title) in zip(actual, chapters)
        )
    ):
        raise ValueError("Could not verify the length and chapters of the highlights video")


def build(
    folder,
    groups,
    style,
    ui,
    conflicts,
    *,
    score_time=True,
    edition="both",
    video_status=batch.ignore_status,
):
    """Install only a complete, verified video. Never touch the angle files."""
    return build_in(
        folder,
        groups,
        style,
        ui,
        conflicts,
        clips_folder(folder) / "Goals",
        score_time=score_time,
        edition=edition,
        video_status=video_status,
    )


def football_groups(groups, style, ui, video_status=batch.ignore_status):
    """Filter before ranking so a rejected camera never takes a replay slot."""
    kept = []
    skipped = Counter()
    for name, angles in groups:
        views = []
        for angle in opening_order(angles):
            video_status(angle.path, "checking")
            ui.progress(f"Checking for football · {name} · {angle.path.name}")
            angle = timed_view(angle, bool(views), style)
            reason = goal_visibility.view_reason(
                angle,
                short_replay=bool(views) and style != "full",
                confirmed=not views and not name.startswith("Play "),
            )
            if reason == goal_visibility.OFF_CAMERA and angle.estimated_marker:
                # Older stream copies can start a keyframe or two before the requested cut.
                length, _ = gf.probe(angle.path)
                if angle.marker + 2 < length:
                    angle = replace(angle, marker=angle.marker + 2)
                    reason = goal_visibility.view_reason(angle, confirmed=True)
            if not reason:
                views.append(angle)
                video_status(angle.path, "done")
            else:
                video_status(angle.path, "skipped", reason)
                skipped[reason] += 1
                ui.progress(f"{reason} · {name} · {angle.path.name}")
        if views:
            kept.append((name, views))
    return kept, skipped


def assemble(shots, goals_only=False):
    """Rebase chapter, score and replay positions after dropping non-scoring plays."""
    parts, timeline = [], []
    frames = 0
    for name, path, length, change, replay in shots:
        if goals_only and name.startswith("Play "):
            continue
        if replay:
            timeline[-1].replay_frames.append(frames)
            timeline[-1].end_frame = frames + length
        else:
            timeline.append(reel_score.Goal(name, frames, frames + change, frames + length, []))
        parts.append(path)
        frames += length
    chapters = [(event.start_frame, event.end_frame, event.name) for event in timeline]
    return parts, chapters, timeline


def build_in(
    directory,
    groups,
    style,
    ui,
    conflicts,
    source,
    *,
    score_time=True,
    edition="both",
    video_status=batch.ignore_status,
    single_recording=False,
):
    """Use the same checked render for grouped clips and windows in one recording."""
    if edition == "goals":
        groups = [(name, views) for name, views in groups if not name.startswith("Play ")]
    if not groups:
        ui.progress("No confirmed goals for highlights")
        return {"Matches without confirmed goals": 1}
    mixed = any(name.startswith("Play ") for name, _ in groups)
    targets = {}
    if edition == "both":
        editions = ["Extended", "Goals only"] if mixed else [""]
    else:
        editions = [{"general": "Extended", "goals": "Goals only"}[edition]]
    for label in editions:
        if label == "Goals only" and not any(n.startswith("Goal ") for n, _ in groups):
            continue
        name = filename(score_time, label)
        target = directory / (f"{source.name} - {name}" if single_recording else name)
        allowed, previous = conflicts.allow(source, target)
        if allowed:
            targets[label] = (target, previous)
    if not targets:
        return {"Highlights skipped": 1}
    groups, counts = football_groups(groups, style, ui, video_status)
    if not groups:
        return {**counts, "Highlights skipped": 1}
    finishes = [(name, views) for name, views in groups if not name.startswith("Play ")]
    if len(finishes) == len(groups) and "Goals only" in targets:
        # Filtering removed every other play. Both edits would now be identical.
        targets.pop("Extended", None)
    if not finishes:
        targets.pop("Goals only", None)
        counts["Matches without confirmed goals"] += 1
        if not targets:
            return {**counts, "Highlights skipped": 1}
    with (
        tempfile.TemporaryDirectory(prefix="football-reel-") as scratch,
        tempfile.TemporaryDirectory(prefix=".highlights-", dir=directory) as staging,
    ):
        work = Path(scratch)
        score = None
        if not finishes:
            proposal = (
                dict(
                    reasons=[],
                    colours=scoreline.DEFAULT_COLOURS,
                    start=(0, 0),
                    scorers="",
                    origin="default",
                ),
                None,
            )
        elif isinstance(ui, batch.Desktop):
            # Keep previously approved scores keyed to the same set of camera clips.
            state_dir = directory
            if single_recording:
                state_dir = clips_folder(directory) / source.name
            elif source.name == "Goals":
                state_dir = source.parent
            state = scoreline.state_file(state_dir, finishes)
            saved = scoreline.load(state, len(finishes))
            proposal = scoreline.suggest(finishes, work, saved, ui, preview_needed=score_time)
            if score_time:
                score = scoreline.review(finishes, source, work, saved, ui, proposal=proposal)
        elif score_time and isinstance(getattr(ui, "score", None), scoreline.Scoreline):
            score = ui.score
            score.validate_count(len(finishes))
        else:
            proposal = scoreline.suggest(finishes, work, None, ui, preview_needed=False)
        shots = []
        cuts = []
        goals = plays = 0
        for name, angles in groups:
            if name.startswith("Play "):
                if "Extended" not in targets:
                    continue
                plays += 1
                name = re.sub(r"^Play \d+", f"Play {plays:02d}", name)
            else:
                goals += 1
                name = re.sub(r"^Goal \d+", f"Goal {goals:02d}", name)
            match = re.match(r"(?:Goal|Play) \d+(?: - (?:\d+H \d+m\d+s|Recording [\d.-]+))?", name)
            title = match[0] if match else f"Goal {goals:02d}"
            if len(angles) > 1:
                ui.progress(f"Choosing views for {title}")
            chosen = choose(angles, style)
            cuts.append((name, angles, chosen))
            for replay, angle in enumerate(chosen):
                part = work / f"shot{len(shots):05}.mkv"
                video_status(angle.path, "rendering")
                ui.progress(f"{name} · {angle.path.stem}")
                length, change_frame = render_shot(
                    angle, title, goals, replay, style, part, score, show_time=score_time
                )
                shots.append((title, part, length, change_frame, replay))
                video_status(angle.path, "done")
        prepared = []
        for label, (target, previous) in targets.items():
            ui.progress(f"Joining and checking {target.name}")
            parts, chapters, timeline = assemble(shots, label == "Goals only")
            tmp = Path(staging) / target.name
            join(work, parts, chapters, tmp)
            prepared.append((tmp, target, previous, timeline))
        for tmp, target, previous, timeline in prepared:
            if score is None:
                reel_score.publish(tmp, target, previous, timeline, proposal[0])
            else:
                check_destination(target, previous)
                tmp.replace(target)
        if score and isinstance(ui, batch.Desktop):
            try:
                scoreline.save(state, score)
            except OSError as exc:
                ui.progress(f"Highlights created. Could not remember the score choices ({exc}).")
        if isinstance(ui, batch.Desktop):
            # Touchline opens this edit for fine-tuning. The finished videos never depend on it.
            try:
                plan = highlight_edit.create(
                    directory,
                    source,
                    cuts,
                    style,
                    {label: target for label, (target, _) in targets.items()},
                    score,
                    proposal[0],
                    score_time=score_time,
                    single_recording=single_recording,
                )
                highlight_edit.store(plan)
                ui.send("edit", id=plan["id"])
            except (OSError, ValueError, subprocess.CalledProcessError) as exc:
                ui.progress(f"Highlights created. The editor is unavailable ({exc}).")
    return {
        **counts,
        "Highlights videos": len(prepared),
        "Goals in highlights": goals,
        **({"Other plays": plays} if plays else {}),
        "Replays": len(shots) - goals - plays,
    }
