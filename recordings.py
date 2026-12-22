"""Group recordings by reliable shared sound without requiring a match-wide clock."""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

import numpy as np

import batch
import goal_finder as gf
import synchronization as sync


def local_view(camera):
    duration = camera.part.duration
    return replace(camera, spans=[sync.Span(0, duration, 0, duration)])


def finish_in_clip(powers):
    """Estimate a finish inside an already labelled clip, never classify a goal from volume."""
    step = 256 / 12000
    level = 20 * np.log10(1 + powers[:, 7:65]).mean(axis=1)
    cumulative = np.r_[0, np.cumsum(level, dtype=float)]
    width = round(1.5 / step)
    # Ignore start/end fades, and prefer a sustained reaction over a single shout.
    n = len(level)
    i = np.arange(max(width, round(0.26 * n)), min(n - width, round(0.80 * n)))
    if not len(i):
        return n * step / 2
    rise = (cumulative[i + width] + cumulative[i - width] - 2 * cumulative[i]) / width
    best = np.argmax(rise - 10 * np.abs(i / n - 0.55))
    return float(i[best] * step - 0.48) if rise[best] >= 5 else n * step / 2


def labelled_goals(folder, main, cache, progress):
    """Match individual, explicitly goal-labelled excerpts to this game's clock."""
    directory = folder / "Highlights"
    if not main.part.has_audio or main.slow_motion or directory.is_symlink() or not directory.is_dir():
        return []
    clips = sorted(
        p
        for p in directory.iterdir()
        if re.fullmatch(r"\d+[ _-]+\d{1,2}[-.]\d\d[-.]\d\d[ _-]+goal", p.stem, re.I)
        and p.suffix.lower() in gf.VIDEO
        and not p.is_symlink()
        and p.is_file()
    )
    if not clips:
        return []
    features = sound_features(main, cache, progress)
    if features is None:
        return []
    reference = sync.Reference(features)
    events = []
    for clip in clips:
        progress(f"Checking labelled goal · {clip.name}")
        try:
            length, sound = gf.probe(clip)
            if not sound or not 8 <= length <= 60:
                continue
            powers = sync.audio(clip, duration=length)
            start = reference.match(sync.fingerprint(powers, dense=True), labelled_clip=True)
            if start is None or start < -0.25 or start + length > main.part.duration + 0.25:
                continue
            events.append((main.source.name, round(start + finish_in_clip(powers), 3), "Goal"))
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            progress(f"Could not match {clip.name} · {exc}")
    return events


def sound_features(camera, cache, progress):
    """Read each soundtrack once, even if several unrelated cameras need comparing."""
    pitch = cache / f"{camera.part.key}-pitch2.npz"
    if pitch.is_file():
        with np.load(pitch) as saved:
            return saved["features"]
    target = cache / f"{camera.part.key}-audio1.npy"
    if not target.is_file():
        progress(f"Checking shared sound · {camera.source.name}")
        try:
            features = sync.fingerprint(sync.audio(camera.source), dense=True)
        except (ValueError, OSError) as exc:
            progress(f"Using recording time for {camera.source.name} · {exc}")
            return None
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as stream:
            np.save(stream, features)
        Path(stream.name).replace(target)
    return np.load(target, mmap_mode="r")


def match_recordings(angles, cache, progress, video_status=batch.ignore_status):
    """Start another independent clock whenever a recording cannot be placed."""
    pending = sorted(angles, key=lambda c: -c.part.duration)
    sets = []
    features = {}

    def audio(camera):
        if camera.source not in features:
            video_status(camera.source, "matching")
            features[camera.source] = sound_features(camera, cache, progress)
            video_status(camera.source, "done")
        return features[camera.source]

    def eligible(camera):
        return camera.part.has_audio and not camera.part.slow_motion and camera.part.duration >= 25

    while pending:
        first = pending.pop(0)
        group = [local_view(first)]
        sets.append(group)
        if not eligible(first):
            continue
        peers = [
            c
            for c in pending
            if eligible(c) and gf.sequence(c.source)[0] != gf.sequence(first.source)[0]
        ]
        if not peers or audio(first) is None:
            continue
        ref = sync.Reference(audio(first))
        for peer in peers:
            samples = audio(peer)
            if samples is None:
                continue
            video_status(peer.source, "matching")
            progress(f"Comparing {peer.source.name} with {first.source.name}")
            spans = sync.continuous_sections(sync.align_features(samples, peer.part.duration, ref))
            video_status(peer.source, "done")
            if spans:
                group.append(replace(peer, spans=spans))
                pending.remove(peer)
    return sets


def chapter_tracks(groups, angles):
    tracks = {}
    parts = {c.source: c.part for c in angles}
    for group in groups:
        if len(group) < 2 or not all(p in parts for p in group):
            continue
        start = 0
        track = []
        for path in group:
            part = replace(parts[path], start=start)
            track.append(part)
            tracks[path] = (track, start)
            start += part.duration
    return tracks


def clip_window(camera, span, local, tracks, *, trim=None):
    """Allow a cut to cross consecutive chapters, never a gap in a camera match."""
    before, after = trim or (gf.SLOW_GOAL if camera.slow_motion else gf.NORMAL_GOAL)
    if camera.source in tracks and span.start == 0 and span.end == camera.part.duration:
        parts, start = tracks[camera.source]
        return gf.clip_window(parts, start + local, batch.Moment("Goals", local, before, after))
    start = max(span.start, local - before)
    duration = min(span.end, local + after) - start
    return [(camera.part, start, duration)], local - start


def proposals(folder, groups, angles, progress, video_status=batch.ignore_status):
    """Keep imported decisions on the file where the event happened."""
    by_path = {p: c for c in angles for p in [c.source, *c.copies]}
    events = []
    reviewed = set()
    for row in batch.decisions(folder, groups):
        group = groups[int(row["timeline"]) - 1]
        reviewed.update(by_path[p].source for p in group)
        if row["status"] not in ("Goal", "Possible"):
            continue
        t = gf.elapsed(row["seconds"])
        for path in group:
            camera = by_path[path]
            if t < camera.part.duration:
                events.append((camera.source.name, t, row["status"]))
                break
            t -= camera.part.duration
        else:
            raise ValueError(f"Review time is outside {group[0].name}")

    options = batch.scan_options()
    # The camera ranking picks a reference. Scan in the displayed file order.
    sources = [p for group in groups for p in group if by_path[p].source == p]
    for i, source in enumerate(sources, 1):
        camera = by_path[source]
        if camera.source in reviewed:
            video_status(camera.source, "done", "Using imported review")
            continue
        video_status(camera.source, "checking")
        state = batch.saved_review([[camera.source]]).with_suffix(".single.json")
        if state.is_file():
            events.extend((camera.source.name, t, status) for t, status in json.loads(state.read_text()))
            video_status(camera.source, "done", "Using saved goal times")
            continue
        video_status(camera.source, "scanning")
        progress(f"Checking recording {i} of {len(angles)} · {camera.source.name}")
        position = batch.scan_position(camera.part, video_status)
        hits = gf.scan_part(camera.part, options, progress=position)
        candidates = [h for h in hits if batch.classify(h) == "Goal candidates"]
        for hit in gf.select(candidates, 36, 10):
            if hit["time"] < camera.part.duration:
                events.append((camera.source.name, hit["time"], "Possible"))
        video_status(camera.source, "done")
    return events


def grouped_events(groups, sets, events, cluster):
    """A time outside matched audio is still a valid event on its own recording."""
    by_name = {c.source.name: (c, group) for group in sets for c in group}
    # Use elapsed chapter time only to combine detections at a file split. The
    # reviewer and CSV always see the actual file name and its local timestamp.
    chapters = {}
    for index, files in enumerate(groups):
        start = 0.0
        for path in files:
            if path.name in by_name:
                chapters[path] = (index, round(start, 3))
                start += by_name[path.name][0].part.duration
    clocks = {}
    hits = defaultdict(list)
    for name, local, status in events:
        if name not in by_name:
            raise ValueError(f"Unknown recording {name}")
        camera, group = by_name[name]
        try:
            local = gf.elapsed(local)
        except ValueError as exc:
            raise ValueError(f"Enter a time for {name} in seconds or HH:MM:SS format.") from exc
        if local >= camera.part.duration:
            raise ValueError(f"Time {gf.clock(local)} is outside {name}.")
        t = camera.to_reference(local)
        if t is None or not 0 <= t < group[0].part.duration or camera.locate(t)[1] is None:
            group, t = [local_view(camera)], local
        key = group[0].source
        clocks[key] = group
        index, start = chapters[key]
        hits[index].append((start + t, status))

    result = []
    for index in sorted(hits):
        for t, status in cluster(hits[index]):
            for key in reversed(groups[index]):
                if key in clocks and t >= chapters[key][1]:
                    result.append((clocks[key], t - chapters[key][1], status))
                    break
    return result
