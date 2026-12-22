"""Store the finished reel's timeline and add a score without scanning recordings."""

from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

import goal_finder as gf
import scoreline
from collision import Cancelled, Conflicts, check_destination, revision
from folders import VIDEO, is_highlight_export, is_video_file

FPS = 30
FORMAT = "nemo-football-score-v1"


@dataclass
class Goal:
    name: str
    start_frame: int
    goal_frame: int
    end_frame: int
    replay_frames: list[int]

    @property
    def scored(self):
        return not self.name.startswith("Play ")


def companion(video):
    return video.with_suffix(".score.json")


def signature(video):
    """Bind the breakdown to the edit, including when moved to another machine."""
    size = video.stat().st_size
    digest = hashlib.sha256(str(size).encode())
    with video.open("rb") as stream:
        for offset in (0, size // 2, max(0, size - 65536)):
            stream.seek(offset)
            digest.update(stream.read(65536))
    return digest.hexdigest()


def existing(path):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(f"Expected a regular breakdown file at {path}.")
    if not path.exists():
        return None, None
    previous = revision(path)
    if path.stat().st_size > 4_000_000:
        raise ValueError(f"Unexpectedly large breakdown file at {path}.")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError(f"Unrecognised breakdown file at {path}.")
    return previous, data


def save(path, reel, goals, suggestion):
    data = dict(
        format=FORMAT,
        video_signature=signature(reel),
        fps=FPS,
        goals=[asdict(g) for g in goals if g.scored],
        plays=[asdict(g) for g in goals if not g.scored],
        score=suggestion,
    )
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def install_pair(tmp, target, previous, metadata, sidecar, old_sidecar):
    """Commit only after both writes succeed. Roll back the JSON on a failed rename."""
    check_destination(target, previous)
    check_destination(sidecar, old_sidecar)
    backup = tmp.parent / "previous.json"
    if old_sidecar is not None:
        sidecar.replace(backup)
    try:
        metadata.replace(sidecar)
        tmp.replace(target)
    except BaseException:
        if backup.exists():
            backup.replace(sidecar)
        elif not metadata.exists():
            sidecar.unlink(missing_ok=True)
        raise


def publish(tmp, target, previous, goals, suggestion):
    sidecar = companion(target)
    old, _ = existing(sidecar)
    metadata = companion(tmp)
    save(metadata, tmp, goals, suggestion)
    install_pair(tmp, target, previous, metadata, sidecar, old)


def read(data, source, frames):
    if data.get("video_signature") != signature(source):
        raise ValueError("This breakdown belongs to a different edit. Check the .score.json file.")
    try:
        scored = [Goal(**item) for item in data["goals"]]
        plays = [Goal(**item) for item in data.get("plays", [])]
        if any(not g.scored for g in scored) or any(g.scored for g in plays):
            raise ValueError
        goals = sorted(scored + plays, key=lambda g: g.start_frame) if plays else scored
        if not goals or data["fps"] != FPS or abs(goals[-1].end_frame - frames) > 1:
            raise ValueError
        start = 0
        for goal in goals:
            stops = [goal.start_frame, goal.goal_frame, *goal.replay_frames, goal.end_frame]
            if (
                not isinstance(goal.name, str)
                or not isinstance(goal.replay_frames, list)
                or not all(type(n) is int for n in stops)
                or goal.start_frame != start
                or start > goal.goal_frame
                or any(a >= b for a, b in zip(stops[1:], stops[2:]))
            ):
                raise ValueError
            start = goal.end_frame
        info = data["score"]
        if (
            not re.fullmatch("[HA?]*", info["scorers"])
            or info["origin"] not in ("suggested", "saved", "default")
            or len(info["reasons"]) != len(scored)
            or not all(isinstance(r, str) for r in info["reasons"])
        ):
            raise ValueError
        if scored:
            scoreline.Scoreline(
                info["scorers"].replace("?", "H"), tuple(info["colours"]), tuple(info["start"])
            ).validate_count(len(scored))
        elif info["scorers"]:
            raise ValueError
        return goals, info
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ValueError("Invalid goal times or score in the .score.json file.") from exc


def probe(source):
    fields = (
        "stream=codec_type,codec_name,duration:format=duration:chapter=start_time:chapter_tags=title"
    )
    info = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_entries", fields, "-of", "json", str(source)]
        )
    )
    video = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    if not video:
        raise ValueError("No video stream found.")
    duration = float(video.get("duration") or info["format"]["duration"])
    if not math.isfinite(duration) or duration < 1 / FPS:
        raise ValueError("Could not determine the highlights duration.")
    sound = next((s["codec_name"] for s in info["streams"] if s["codec_type"] == "audio"), None)
    return round(duration * FPS), info.get("chapters", []), sound


def older_reel(source, frames, chapters, ui):
    """Older reels have one chapter per goal, without a frame for the finish."""
    names = [c.get("tags", {}).get("title", "") for c in chapters]
    known = names and all(re.match(r"Goal \d+", name) for name in names)
    guesses = []
    if known:
        starts = [round(float(c["start_time"]) * FPS) for c in chapters]
        starts[0] = 0
        for name, start, end in zip(names, starts, starts[1:] + [frames]):
            recorded = re.search(r"Recording (\d+-\d+-[\d.]+)", name)
            offset = min(9, gf.elapsed(recorded[1].replace("-", ":"))) if recorded else 9
            guess = start + round(offset * FPS)
            guesses.append(guess if guess < end else (start + end) // 2)
    reply = ui.ask(
        "single",
        source=str(source),
        highlights=True,
        events=[],
        destination=str(source.parent),
        duration=frames / FPS,
        breakdown=(
            "Check these estimated goal times in the highlights. Keep one time per chapter."
            if known
            else "This video has no saved goal breakdown. Enter the goal times in this video in order."
        ),
        extra=", ".join(gf.clock(t / FPS) for t in guesses),
    )
    if reply is None:
        raise Cancelled()
    times = [round(gf.elapsed(x.strip()) * FPS) for x in reply["extra"].split(",") if x.strip()]
    if not times or times != sorted(set(times)) or times[-1] >= frames:
        raise ValueError("Enter distinct goal times in order within this video.")
    if not known:
        starts = [0] + times[1:]
        names = [f"Goal {i:02d}" for i in range(1, len(times) + 1)]
    if len(times) != len(starts):
        raise ValueError("Enter one goal time per chapter.")
    goals = []
    for name, start, marker, end in zip(names, starts, times, starts[1:] + [frames]):
        if not start <= marker < end:
            raise ValueError(f"The goal time for {name} is outside its chapter.")
        goals.append(Goal(name, start, marker, end, []))
    return goals, dict(
        origin="default",
        scorers="?" * len(goals),
        reasons=["Choose"] * len(goals),
        colours=scoreline.DEFAULT_COLOURS,
        start=(0, 0),
    )


def filters(goals, score):
    import highlights

    parts = [
        f"fps={FPS}:start_time=0",
        "scale=1920:1080:force_original_aspect_ratio=decrease:force_divisible_by=2",
        "pad=1920:1080:(ow-iw)/2:(oh-ih)/2",
        "setsar=1",
        "format=yuv420p",
        # Cover the entire old GOAL/REPLAY badge including the gap between panels.
        "drawbox=x=54:y=50:w=348:h=58:color=0x0A1929:t=fill",
        *scoreline.panel(score),
    ]

    def during(items, start, end):
        if start < end:
            parts.extend(f"{item}:enable='between(n,{start},{end - 1})'" for item in items)

    changes = [0, *(g.goal_frame for g in goals if g.scored), goals[-1].end_frame]
    for scored, (start, end) in enumerate(zip(changes, changes[1:])):
        during([scoreline.digits(score, scored)], start, end)
    for index, goal in enumerate(goals, 1):
        title = goal.name
        if not highlights.goal_time(title):
            title += " - Recording " + gf.clock(goal.goal_frame / FPS).replace(":", "-")
        boundaries = [goal.start_frame, *goal.replay_frames, goal.end_frame]
        for replay, (start, end) in enumerate(zip(boundaries, boundaries[1:])):
            during(highlights.labels(title, index, replay, with_score=True), start, end)
    return ",".join(parts)


def render(source, tmp, goals, score, frames, chapters, sound):
    script = tmp.parent / "overlay.txt"
    script.write_text(filters(goals, score))
    audio = ["-c:a", "copy"] if sound in (None, "aac", "mp3", "ac3", "alac") else ["-c:a", "aac"]
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-threads",
            "4",
            "-i",
            str(source),
            "-map",
            "0:V:0",
            "-map",
            "0:a:0?",
            "-map_chapters",
            "0",
            "-filter_threads",
            "3",
            "-filter_script:v",
            str(script),
            "-c:v",
            "libx264",
            "-threads:v",
            "6",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            *audio,
            "-movflags",
            "+faststart",
            str(tmp),
        ],
        check=True,
    )
    count, actual, audio_codec = probe(tmp)
    if abs(count - frames) > 1 or len(actual) != len(chapters) or bool(sound) != bool(audio_codec):
        raise ValueError("Could not verify the scored highlights.")


def scored_target(source):
    """Keep new scored copies at match level even for older exports in Clips."""
    directory = source.parent
    base = source.stem.removesuffix(" - No score or time")
    if is_highlight_export(source.name):
        if directory.name.casefold() == "clips":
            directory = directory.parent
        elif directory.parent.name.casefold() == "clips" and directory.suffix.lower() in VIDEO:
            base = f"{directory.name} - {base}"
            directory = directory.parent.parent
    return directory / (base + " - With score and time.mp4")


def add(source, ui):
    """Work solely from the selected edit, even if the camera files are gone."""
    if not is_video_file(source):
        raise ValueError("Select one highlights video.")
    source = source.resolve(strict=True)
    initial = revision(source)
    target = scored_target(source)
    conflicts = Conflicts(
        lambda src, dest: ui.ask("conflict", stage="highlights", source=src, target=dest)
    )
    allowed, previous = conflicts.allow(source, target)
    result = dict(folders=1, location=str(target.parent), moved=0, errors=[])
    if not allowed:
        return dict(result, exported=0, counts={"Highlights skipped": 1})
    sidecar = companion(source)
    old, data = existing(sidecar)
    frames, chapters, sound = probe(source)
    if data is None:
        goals, info = older_reel(source, frames, chapters, ui)
    else:
        ui.progress("Using the saved goal breakdown")
        goals, info = read(data, source, frames)
    finishes = [g for g in goals if g.scored]
    if not finishes:
        raise ValueError(
            "No confirmed goals in this edit. Tick the goals in the highlights review first."
        )
    with TemporaryDirectory(prefix=".score-", dir=source.parent) as staging:
        work = Path(staging)
        preview = work / "preview.png"
        marker = finishes[0].goal_frame / FPS
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-ss",
                str(max(0, marker - 1)),
                "-i",
                str(source),
                "-map",
                "0:V:0",
                "-frames:v",
                "1",
                "-vf",
                "scale=720:-2",
                "-threads",
                "1",
                str(preview),
            ],
            check=True,
        )
        events = [dict(name=g.name, path=str(source), marker=g.goal_frame / FPS) for g in finishes]
        score = scoreline.confirm(
            source, events, info, preview if preview.exists() else None, ui, adding=True
        )
        ui.progress(f"Adding the score and time to {source.name}")
        tmp = work / target.name
        render(source, tmp, goals, score, frames, chapters, sound)
        metadata = work / "breakdown.json"
        save(
            metadata,
            source,
            goals,
            dict(asdict(score), origin="saved", reasons=["Saved"] * len(finishes)),
        )
        check_destination(source, initial)
        install_pair(tmp, target, previous, metadata, sidecar, old)
    return dict(result, exported=1, counts={"Scored highlights": 1, "Goals": len(finishes)})
