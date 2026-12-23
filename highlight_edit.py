"""Remember how a highlights video was cut, so its shots can be adjusted and rendered again."""

from __future__ import annotations

import json
import math
import os
import re
import tempfile
from pathlib import Path

import footage
import goal_finder as gf

FORMAT = "touchline-highlights-edit-v1"
# Footage offered on each side of the automatic cut.
MARGIN = 20
TITLE = r"(?:Goal|Play) \d+(?: - (?:\d+H \d+m\d+s|Recording [\d.-]+))?"


def folder():
    state = Path(os.getenv("XDG_STATE_HOME") or Path.home() / ".local/state")
    return state / "nemo-football-goals" / "edits"


def edit_id(directory, source, score_time):
    """One edit per match, source and graphics choice. A newer run replaces it."""
    return gf.digest((str(directory), str(source), bool(score_time)))


def location(key):
    return folder() / f"{key}.json"


def existing(directory, source):
    """The most recently saved edit for these highlights, with or without graphics."""
    found = []
    for score_time in (True, False):
        key = edit_id(directory, source, score_time)
        try:
            found.append((location(key).stat().st_mtime_ns, key))
        except OSError:
            continue
    return max(found)[1] if found else None


def view(path, marker, window, length, *, used, slow_motion=False, position="", primary=False, **more):
    # Round inwards. A cut never extends past the last frame of its camera file.
    limit = math.floor(min(length, window[1] + MARGIN) * 1000) / 1000
    start, end = round(max(0, window[0]), 3), min(round(window[1], 3), limit)
    return dict(
        path=str(path),
        marker=round(marker, 3),
        window=[start, end],
        original=[start, end],
        range=[round(max(0, start - MARGIN), 3), limit],
        slow_motion=bool(slow_motion),
        position=position,
        primary=bool(primary),
        used=used,
        **more,
    )


def rendered_view(angle, replay, style, used):
    """The section that the renderer takes from this camera."""
    length, _ = gf.probe(angle.path)
    start, end, marker = footage.shot_window(
        length, angle.marker, angle.window, bool(replay) and style != "full"
    )
    return view(
        angle.path,
        marker,
        (start, min(end, length)),
        length,
        used=used,
        slow_motion=angle.slow_motion or gf.slow_name(angle.path),
        position=angle.position,
        primary=angle.primary,
    )


def create(directory, source, shots, style, targets, score, suggestion, *, score_time, single_recording):
    """Describe each rendered shot and the views that were available but left out."""
    scorers = score.scorers if score else suggestion.get("scorers", "")
    reasons = suggestion.get("reasons", [])
    segments = []
    goals = 0
    for name, angles, chosen in shots:
        views = [rendered_view(angle, replay, style, True) for replay, angle in enumerate(chosen)]
        views += [rendered_view(a, 1, style, False) for a in angles if a not in chosen]
        segment = dict(name=name, kind="play" if name.startswith("Play ") else "goal", enabled=True)
        if segment["kind"] == "goal":
            segment["scorer"] = scorers[goals] if goals < len(scorers) else "?"
            segment["reason"] = reasons[goals] if goals < len(reasons) else "Choose"
            goals += 1
        segments.append(dict(segment, views=views))
    colours = score.colours if score else suggestion["colours"]
    start = score.start if score else suggestion["start"]
    return dict(
        format=FORMAT,
        id=edit_id(directory, source, score_time),
        directory=str(directory),
        source=str(source),
        single_recording=single_recording,
        score_time=score_time,
        scored=score is not None,
        colours=list(colours),
        start=list(start),
        origin=suggestion.get("origin", "default"),
        targets={label: str(target) for label, target in targets.items()},
        changed=False,
        segments=segments,
    )


def store(plan):
    path = location(plan["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as output:
        json.dump(plan, output, ensure_ascii=False, indent=1, allow_nan=False)
    Path(output.name).replace(path)


def load(key):
    path = location(key)
    try:
        if path.is_symlink() or path.stat().st_size > 4_000_000:
            raise ValueError
        plan = json.loads(path.read_text(encoding="utf-8"))
        if plan["format"] != FORMAT or plan["id"] != key or not plan["segments"]:
            raise ValueError
        for segment in plan["segments"]:
            for item in segment["views"]:
                lo, hi = item["range"]
                a, b = item["window"]
                if not lo <= a < b <= hi:
                    raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError("These highlights have no saved edit. Create the highlights again.") from None
    return plan


def included(plan):
    return [
        segment
        for segment in plan["segments"]
        if segment["enabled"] and any(v["used"] for v in segment["views"])
    ]


def rebuild(plan, progress=lambda message: None):
    """Render the adjusted cuts over the videos of this edit. Never touch the camera files."""
    import highlights
    import reel_score
    import scoreline
    from collision import check_destination, revision

    directory = Path(plan["directory"])
    segments = included(plan)
    finishes = [s for s in segments if s["kind"] == "goal"]
    targets = {}
    for label, name in plan["targets"].items():
        target = Path(name)
        if label == "Goals only" and not finishes:
            continue
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise ValueError(f"Expected a video file at {target}")
        targets[label] = target, revision(target) if target.exists() else None
    if not segments or not targets:
        raise ValueError("Include at least one goal in the highlights.")
    extended = any(label != "Goals only" for label in targets)
    scorers = "".join(s["scorer"] for s in finishes)
    score = None
    if plan["scored"] and finishes:
        score = scoreline.Scoreline(scorers, tuple(plan["colours"]), tuple(plan["start"]))
    suggestion = dict(
        reasons=[s["reason"] for s in finishes],
        colours=plan["colours"],
        start=plan["start"],
        scorers=scorers,
        origin=plan["origin"],
    )
    with (
        tempfile.TemporaryDirectory(prefix="football-reel-") as scratch,
        tempfile.TemporaryDirectory(prefix=".highlights-", dir=directory) as staging,
    ):
        work = Path(scratch)
        shots = []
        goals = plays = 0
        for segment in segments:
            name = segment["name"]
            if segment["kind"] == "play":
                if not extended:
                    continue
                plays += 1
                name = re.sub(r"^Play \d+", f"Play {plays:02d}", name)
            else:
                goals += 1
                name = re.sub(r"^Goal \d+", f"Goal {goals:02d}", name)
            match = re.match(TITLE, name)
            title = match[0] if match else f"Goal {goals:02d}"
            for replay, item in enumerate(v for v in segment["views"] if v["used"]):
                path = Path(item["path"])
                if path.is_symlink() or not path.is_file():
                    raise ValueError(f"The camera file is missing: {path}")
                angle = highlights.Angle(
                    path,
                    item["marker"],
                    item["primary"],
                    tuple(item["window"]),
                    item["slow_motion"],
                    item["position"],
                )
                part = work / f"shot{len(shots):05}.mkv"
                progress(f"{title} · {path.stem}")
                length, change = highlights.render_shot(
                    angle, title, goals, replay, "full", part, score, show_time=plan["score_time"]
                )
                shots.append((title, part, length, change, replay))
        prepared = []
        for label, (target, previous) in targets.items():
            progress(f"Joining and checking {target.name}")
            parts, chapters, timeline = highlights.assemble(shots, label == "Goals only")
            tmp = Path(staging) / target.name
            highlights.join(work, parts, chapters, tmp)
            prepared.append((tmp, target, previous, timeline))
        for tmp, target, previous, timeline in prepared:
            if score is None:
                reel_score.publish(tmp, target, previous, timeline, suggestion)
            else:
                check_destination(target, previous)
                tmp.replace(target)
    return [target for _, target, _, _ in prepared]
