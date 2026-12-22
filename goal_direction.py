"""Estimate attacking direction from one primary view per play, before replays."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import av
import cv2
import numpy as np

import footage
import shirt_colours


@dataclass
class Sample:
    time: float  # relative to the goal marker
    players: list  # horizontal position in the frame and sampled shirt colour
    ball: tuple | None  # normalised x, y
    drift: float = 0.0  # cumulative horizontal background movement, in frame widths
    player_height: float = 0.0  # median fraction of the frame occupied vertically


@lru_cache(maxsize=1)
def detector():
    import onnxruntime as ort

    config = ort.SessionOptions()
    config.intra_op_num_threads = 4
    config.add_session_config_entry("session.intra_op.allow_spinning", "0")
    model = Path(__file__).with_name("models") / "object_detection_yolox_2022nov.onnx"
    session = ort.InferenceSession(str(model), config, providers=["CPUExecutionProvider"])
    # YOLOX predicts offsets on three grids in its 640x640 input.
    strides = (8, 16, 32)
    grids = np.concatenate([np.indices((640 // s, 640 // s))[::-1].reshape(2, -1).T for s in strides])
    scales = np.repeat(strides, [(640 // s) ** 2 for s in strides])[:, None]
    return session, grids, scales


def observe(rgb, seconds):
    session, grids, scales = detector()
    h, w = rgb.shape[:2]
    scale = 640 / max(h, w)
    width, height = round(w * scale), round(h * scale)
    padded = np.full((640, 640, 3), 114, np.float32)
    padded[:height, :width] = cv2.resize(rgb, (width, height))
    output = session.run(None, {"images": padded.transpose(2, 0, 1)[None]})[0][0]
    xy = (output[:, :2] + grids) * scales / scale
    wh = np.exp(output[:, 2:4]) * scales / scale
    boxes = np.column_stack((xy - wh / 2, wh))
    people = output[:, 4] * output[:, 5]
    ids = np.flatnonzero(people > 0.4)
    keep = cv2.dnn.NMSBoxes(boxes[ids].tolist(), people[ids].tolist(), 0.4, 0.5)
    players = []
    heights = []
    for i in keep:
        x, y, bw, bh = boxes[ids[i]]
        if bh < 14 or bh > h * 0.8 or bw > bh or x < 0 or x + bw > w or y < 0:
            continue
        # Sample inside the shirt, avoiding shorts, arms and the player's head.
        cloth = rgb[int(y + 0.20 * bh) : int(y + 0.46 * bh), int(x + 0.28 * bw) : int(x + 0.72 * bw)]
        if cloth.size:
            players.append(((x + bw / 2) / w, np.median(cloth.reshape(-1, 3), axis=0)))
            heights.append(bh / h)
    sports_ball = output[:, 4] * output[:, 5 + 32]
    ball = None
    for i in np.argsort(-sports_ball):
        if sports_ball[i] < 0.32:
            break
        x, y = xy[i] / (w, h)
        bw, bh = wh[i]
        if 0 < x < 1 and 0 < y < 1 and 0.45 < bw / bh < 2 and max(bw, bh) < 0.12 * w:
            ball = (float(x), float(y))
            break
    return Sample(seconds, players, ball, player_height=float(np.median(heights)) if heights else 0.0)


def frames(angle):
    """Keep a longer lead-in for shirt colours and which team started on the left."""
    return sample_frames(angle.path, angle.marker, angle.window, before=10, after=1, step=0.4)


def sample_frames(path, marker, window, *, before, after, step):
    """Decode a bounded interval. Explicit windows can straddle a file boundary."""
    with av.open(str(path)) as movie:
        stream = movie.streams.video[0]
        stream.thread_count = 4
        origin = stream.start_time or 0
        if stream.duration:
            length = float(stream.duration * stream.time_base)
        elif movie.duration:
            length = movie.duration / av.time_base
        else:
            length = window[1] if window else marker + after
        if window is None:
            start, end, marker = footage.shot_window(length, marker)
        else:
            start, end = window
        start = max(start, marker - before)
        if start >= end or start > marker + after:
            return
        movie.seek(origin + int(start / stream.time_base), stream=stream)
        next_time = start
        for frame in movie.decode(stream):
            if frame.pts is None:
                continue
            t = float((frame.pts - origin) * stream.time_base)
            if t >= end or t > marker + after:
                break
            if t < next_time - 0.001:
                continue
            scale = min(1, 960 / max(frame.width, frame.height))
            yield (
                t - marker,
                frame.to_ndarray(
                    format="rgb24", width=round(frame.width * scale), height=round(frame.height * scale)
                ),
            )
            next_time += step


def background_motion(before, after):
    """Subtract a camera pan only if the background has a clear matching shift."""
    if before is None or before.shape != after.shape:
        return 0
    (dx, dy), confidence = cv2.phaseCorrelate(before, after)
    if confidence < 0.24 or abs(dy) > after.shape[0] * 0.25 or abs(dx) > after.shape[1] * 0.35:
        return 0
    return dx / after.shape[1]


def direction(trace):
    """Right is +1. Prefer a visible ball heading towards an end over player flow."""
    balls = [s for s in trace if s.ball is not None and -3 <= s.time <= 0.6]
    runs = []
    for i, end in enumerate(balls):
        if end.time < -1.2:
            continue
        for first in balls[max(0, i - 4) : i]:
            elapsed = end.time - first.time
            dx = end.ball[0] - first.ball[0] - (end.drift - first.drift)
            if not 0 < elapsed <= 1.7 or abs(dx) < 0.065:
                continue
            if np.hypot(dx, end.ball[1] - first.ball[1]) > 1.3 * elapsed:
                continue
            side = 1 if dx > 0 else -1
            if (end.ball[0] - 0.5) * side < 0.10 and abs(dx) < 0.15:
                continue
            runs.append((end.time, abs(dx), side))
    if runs:
        return max(runs)[2], "Ball"
    # On a fixed wide camera the ball may be tiny or obscured. Require sustained
    # movement by several players so a lone keeper cannot determine the score.
    centres = [
        (s.time, float(np.median([x for x, _ in s.players])) - s.drift)
        for s in trace
        if len(s.players) >= 3 and s.time <= 0.4
    ]
    if len(centres) >= 4 and centres[-1][0] >= -1.2:
        last = centres[-1][0]
        xs = [x for t, x in centres if t >= last - 5]
        if len(xs) >= 4:
            delta = np.median(xs[-2:]) - np.median(xs[:2])
            if abs(delta) >= 0.15:
                return (1 if delta > 0 else -1), "Players"
    return 0, "Unclear"


def shirts(trace):
    # Limit repeated readings at one location. An isolated stationary keeper
    # can otherwise contribute more samples than a whole outfield team.
    counts = [0] * 25
    samples = []
    for sample in trace:
        if len(sample.players) < 3:
            continue
        for x, colour in sample.players:
            zone = round(x * 24)
            if counts[zone] < 2:
                counts[zone] += 1
                samples.append(colour)
    return samples


def left_kit(trace, colours):
    """Which shirt starts on the left? Compare the two teams in the same frames."""
    if not colours:
        return None
    kits = np.array([list(bytes.fromhex(c)) for c in colours], np.uint8)
    refs = cv2.cvtColor(kits[None], cv2.COLOR_RGB2LAB)[0].astype(float)
    offsets = []
    for s in trace:
        if len(s.players) < 4 or s.time > -1:
            continue
        swatches = np.array([p for _, p in s.players], np.uint8)
        lab = cv2.cvtColor(swatches[None], cv2.COLOR_RGB2LAB)[0].astype(float)
        seats = [[], []]
        for (x, _), distances in zip(s.players, np.linalg.norm(lab[:, None] - refs, axis=2)):
            if min(distances) < 37 and abs(distances[0] - distances[1]) > 10:
                seats[np.argmin(distances)].append(x)
        if min(map(len, seats)) >= 2:
            offsets.append(np.median(seats[1]) - np.median(seats[0]))
    if len(offsets) < 2 or abs(np.median(offsets)) < 0.055:
        return None
    return int(np.median(offsets) < 0)


def period(name):
    half = re.search(r"\b(\d+)H\b", name)
    return int(half[1]) if half else 1


def predictions(plays, colours):
    """Keep one team identity across ends and reverse it for labelled second halves."""
    left = [left_kit(trace, colours) for name, trace in plays]
    votes = [kit ^ ((period(name) - 1) % 2) for (name, _), kit in zip(plays, left) if kit is not None]
    home = int(bool(votes) and sum(votes) > len(votes) / 2)
    if colours and home:
        colours = colours[::-1]
    scorers, reasons = [], []
    for name, trace in plays:
        side, reason = direction(trace)
        if period(name) % 2 == 0:
            attacking_right = "A"
        else:
            attacking_right = "H"
        scorer = attacking_right if side == 1 else ("A" if attacking_right == "H" else "H")
        scorers.append(scorer if side else "?")
        reasons.append(reason + (" →" if side == 1 else " ←" if side else ""))
    return colours, "".join(scorers), reasons


def analyse(groups, work, ui):
    plays, samples = [], []
    best, preview = 0, None
    for i, (name, angles) in enumerate(groups, 1):
        ui.progress(f"Checking shirts and attack direction · Goal {i} of {len(groups)}")
        trace = []
        background = None
        shift = 0.0
        try:
            for seconds, rgb in frames(angles[0]):
                sample = observe(rgb, seconds)
                # Include the skyline and far touchline, where there are fewer players.
                gray = cv2.cvtColor(cv2.resize(rgb, (320, 180)), cv2.COLOR_RGB2GRAY)[:100].astype(
                    np.float32
                )
                shift += background_motion(background, gray)
                sample.drift = shift
                background = gray
                trace.append(sample)
                if len(sample.players) > best:
                    best, preview = len(sample.players), rgb
        except (av.error.FFmpegError, OSError, ValueError, IndexError, cv2.error):
            pass
        plays.append((name, trace))
        samples.extend(shirts(trace)[:64])
    colours = shirt_colours.pair(samples[:320], separation=44)
    if colours is None or preview is None:
        fallback, path = shirt_colours.suggest(groups, work)
        colours = colours or fallback
    else:
        path = None
    if preview is not None:
        path = shirt_colours.save_preview(preview, work)
    return (*predictions(plays, colours), path)
