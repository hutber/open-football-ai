"""The match ball, found on every frame of the recording.

The scan in veo_match looks at ten frames a second with a general ball detector. That detector
reads one picture at a time, so it loses a ball that is blurred by its own speed and is fooled
by anything round and pale: a spare ball beside the pitch, a boot, a bald head. The network
used here reads three consecutive frames, lined up on the background, and so sees what the eye
sees: the one small thing that moves like a ball. It was trained on this kind of footage from
labels made without a person: small bright objects flying fast and straight over grass.

The result is kept apart from the main scan, one file a minute, so either can be redone alone.
"""

from __future__ import annotations

import os
import tempfile
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

import veo_match

VERSION = 1
MODEL = "ball-heatmap-v1.onnx"
BLOCK = veo_match.BLOCK
RATE = 30
MINIMUM = 0.2  # weaker peaks were mostly pitch lines and the watermark on the test match
PEAKS = 8
LOOKBACK = 20  # frames the ball may be hidden and still be the same run of play
RESTART = 3.0
REACH = 0.62  # body heights a frame: about 32 m/s for a 1.75 m player
BALL = 0.13  # a ball's width in body heights


def model_path():
    path = Path(__file__).parent / "models" / MODEL
    return path if path.exists() else None


def storage(scan_folder):
    return Path(scan_folder).parent / f"ball-v{VERSION}"


def block_file(folder, start):
    return Path(folder) / f"{int(start):06d}.npz"


def missing_blocks(folder, duration):
    return [n for n in range(0, int(np.ceil(duration)), BLOCK) if not block_file(folder, n).exists()]


@lru_cache(maxsize=1)
def session(path):
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = 3
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    providers = ["CPUExecutionProvider"]
    if "CUDAExecutionProvider" in ort.get_available_providers():
        providers.insert(0, ("CUDAExecutionProvider", {"cudnn_conv_algo_search": "HEURISTIC"}))
    return ort.InferenceSession(str(path), options, providers=providers)


def matrix3(row):
    full = np.eye(3)
    full[:2] = np.asarray(row, float).reshape(2, 3)
    return full


def peaks(heat, minimum=MINIMUM, most=PEAKS):
    """Local maxima of the half-size probability map, as (x, y, score) in frame pixels."""
    heat = heat.copy()
    h, w = heat.shape
    # The watermark never moves in the picture, so it moves against the background.
    heat[int(0.8 * h) :, int(0.82 * w) :] = 0
    top = (heat >= minimum) & (heat == cv2.dilate(heat, np.ones((7, 7), np.uint8)))
    ys, xs = np.nonzero(top)
    order = np.argsort(-heat[ys, xs])[:most]
    return [(float(xs[i] * 2 + 1), float(ys[i] * 2 + 1), float(heat[ys[i], xs[i]])) for i in order]


def look(model, before, frame, after, forward, back):
    """Ball candidates in one frame, given its neighbours and the camera movement between them.

    forward maps the frame before onto this one. back maps this one onto the frame after.
    """
    h, w = frame.shape[:2]
    earlier = cv2.warpAffine(before, forward[:2], (w, h))
    later = cv2.warpAffine(after, np.linalg.inv(back)[:2], (w, h))
    stack = np.concatenate([earlier, frame, later], 2)
    low, right = (-h) % 8, (-w) % 8
    if low or right:
        stack = cv2.copyMakeBorder(stack, 0, low, 0, right, cv2.BORDER_CONSTANT)
    heat = session(model).run(None, {"frames": stack[None]})[0][0, 0]
    return peaks(heat[: h // 2, : w // 2])


def steps(path, start, camera):
    """Frames with the camera movement since the one before."""
    for t, frame in veo_match.sampled(path, start, RATE):
        move, _ = camera.step(frame, [])
        yield t, frame, matrix3(move)


def ahead(items, depth=8):
    """Read a few items ahead on another thread, so decoding does not wait for the network."""
    import queue
    import threading

    waiting, done = queue.Queue(depth), object()

    def fill():
        try:
            for item in items:
                waiting.put(item)
            waiting.put(done)
        except BaseException as error:  # handed to the reader, which raises it
            waiting.put(error)

    threading.Thread(target=fill, daemon=True).start()
    while True:
        item = waiting.get()
        if item is done:
            return
        if isinstance(item, BaseException):
            raise item
        yield item


def save(folder, start, times, camera, found):
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
        np.savez_compressed(
            tmp,
            version=VERSION,
            times=np.array(times, np.float64),
            camera=np.array(camera, np.float32).reshape(-1, 6),
            peaks=np.array(found, np.float32).reshape(-1, 4),
        )
    os.replace(tmp.name, block_file(folder, start))


def scan(path, folder, duration, progress=lambda t: None, model=None):
    """Write one file per minute. Finished minutes are also the resume points."""
    model = model or model_path()
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    todo = missing_blocks(folder, duration)
    if not todo or model is None:
        return
    runs = []
    for n in todo:
        # Short runs, so several can be read at once and a stop loses little.
        if runs and runs[-1][-1] + BLOCK == n and len(runs[-1]) < RUN:
            runs[-1].append(n)
        else:
            runs.append([n])

    def follow(run):
        camera = veo_match.Camera()
        held = []  # the last three frames as (time, picture, movement since the one before)
        index, times, moves, found = 0, [], [], []

        def close():
            nonlocal index, times, moves, found
            save(folder, run[index], times, moves, found)
            index, times, moves, found = index + 1, [], [], []

        # One frame of lead-in gives the first frame of the minute a neighbour on both sides.
        for t, frame, move in ahead(steps(path, max(0, run[0] - 1.5 / RATE), camera)):
            held.append((t, frame, move))
            if len(held) < 3:
                continue
            (_, before, _), (now, picture, forward), (_, after, back) = held
            held.pop(0)
            if now < run[0]:
                continue
            while index < len(run) and now >= run[index] + BLOCK:
                close()
            if index == len(run):
                break
            progress(now)
            found.extend((len(times), *p) for p in look(model, before, picture, after, forward, back))
            times.append(now)
            moves.append(forward[:2].ravel())
        else:
            if index < len(run) and times:
                close()

    from concurrent.futures import ThreadPoolExecutor

    # Decoding and the network both release the interpreter, so threads are enough.
    with ThreadPoolExecutor(min(WORKERS, len(runs))) as pool:
        for _ in pool.map(follow, runs):
            pass


def load(folder, duration):
    """Every scanned minute, with one frame index for the whole match."""
    parts = dict(times=[], camera=[], peaks=[])
    offset = 0
    for start in range(0, int(np.ceil(duration)), BLOCK):
        file = block_file(folder, start)
        if not file.exists():
            continue
        with np.load(file, allow_pickle=False) as data:
            block = {k: data[k] for k in parts}
        found = block["peaks"].astype(np.float64)
        found[:, 0] += offset
        offset += len(block["times"])
        parts["times"].append(block["times"])
        parts["camera"].append(block["camera"])
        parts["peaks"].append(found)
    if not parts["times"]:
        return None
    return {k: np.concatenate(v) for k, v in parts.items()}


RUN = 4  # minutes read in one go
WORKERS = 4

STILL_FOR = 75  # frames either side in which a thing that never moves is looked for
STILL_WITHIN = 6.0  # pixels
STILL_SHARE = 0.6


def lying_still(times, camera, found):
    """Which candidates sit in one place on the ground for seconds on end.

    A spare ball beside the pitch, a cone or a ball waiting for a free kick is found on most
    frames in the same spot once the camera's own movement is taken out. None of those is the
    ball in play, and left in they pull the path away from it. The ball being played reappears
    as soon as it moves.
    """
    still = np.zeros(len(found), bool)
    if not len(found):
        return still
    n = len(times)
    frames = found[:, 0].astype(int)
    lo = np.searchsorted(frames, np.arange(n))
    hi = np.searchsorted(frames, np.arange(n), "right")
    step = 2 * STILL_FOR
    for start in range(0, n, step):
        # Shared coordinates for this stretch and its margins, so drift never builds up.
        a, b = max(0, start - STILL_FOR), min(n, start + step + STILL_FOR)
        current, cells, where = np.eye(3), {}, {}
        for f in range(a, b):
            if f > a:
                current = matrix3(camera[f]) @ current
                if times[f] - times[f - 1] > 0.5:
                    current = np.eye(3)
                    cells = {}
            rows = np.arange(lo[f], hi[f])
            if not len(rows):
                continue
            spots = (np.c_[found[rows, 1:3], np.ones(len(rows))] @ np.linalg.inv(current).T)[:, :2]
            for row, spot in zip(rows, spots):
                where[row] = spot
                cells.setdefault((int(spot[0] // 8), int(spot[1] // 8)), []).append((f, spot))
        for row, spot in where.items():
            f = frames[row]
            if not start <= f < start + step:
                continue
            cx, cy = int(spot[0] // 8), int(spot[1] // 8)
            seen = {
                g
                for i in (cx - 1, cx, cx + 1)
                for j in (cy - 1, cy, cy + 1)
                for g, other in cells.get((i, j), ())
                if abs(g - f) <= STILL_FOR and np.hypot(*(other - spot)) <= STILL_WITHIN
            }
            window = min(b - 1, f + STILL_FOR) - max(a, f - STILL_FOR) + 1
            still[row] = len(seen) >= STILL_SHARE * window
    return still


def chain(times, camera, found, tall, lookback=LOOKBACK, restart=RESTART):
    """The best-supported run of candidates whose movement a ball could make.

    tall(time, y) gives a standing player's height in pixels at that row of the picture, which
    turns pixels into metres wherever the camera is looking. Returns per frame (x, y, score),
    NaN where the ball was not found.
    """
    n = len(times)
    path = np.full((n, 3), np.nan)
    if not len(found):
        return path
    frames = found[:, 0].astype(int)
    lo = np.searchsorted(frames, np.arange(n))
    hi = np.searchsorted(frames, np.arange(n), "right")
    total = np.zeros(len(found))
    previous = np.full(len(found), -1, np.int64)
    best_before, best_before_id = 0.0, -1
    best_frame, best_frame_id = -np.inf, -1
    recent = []  # (rows, positions in the current frame's coordinates, frame)
    for f in range(n):
        if f and times[f] - times[f - 1] > 0.5:
            recent = []
        move = matrix3(camera[f])
        recent = [
            (rows, (np.c_[pos, np.ones(len(pos))] @ move.T)[:, :2], g)
            for rows, pos, g in recent
            if f - g <= lookback
        ]
        if best_frame > best_before:
            best_before, best_before_id = best_frame, best_frame_id
        if lo[f] == hi[f]:
            continue
        rows = np.arange(lo[f], hi[f])
        here = found[rows, 1:3]
        height = np.array([tall(times[f], y) for y in here[:, 1]])
        score = np.full(len(rows), best_before - restart)
        origin = np.full(len(rows), best_before_id, np.int64)
        for old, pos, g in recent:
            gap = f - g
            reach = height[:, None] * REACH * gap + 5
            distance = np.linalg.norm(here[:, None] - pos[None], axis=2)
            value = np.where(
                distance <= reach, total[old][None] - 0.7 * (distance / reach) ** 2 - 0.08 * (gap - 1), -np.inf
            )
            pick = value.argmax(1)
            better = value[np.arange(len(rows)), pick] > score
            score = np.where(better, value[np.arange(len(rows)), pick], score)
            origin = np.where(better, old[pick], origin)
        total[rows] = score + (np.minimum(found[rows, 3], 0.6) - 0.1) / 0.2
        previous[rows] = origin
        recent.append((rows, here.copy(), f))
        k = int(total[rows].argmax())
        best_frame, best_frame_id = float(total[rows][k]), int(rows[k])
    node = int(total.argmax())
    while node >= 0:
        path[int(found[node, 0])] = found[node, 1:4]
        node = int(previous[node])
    return path


def ball_path(balls, data, fit):
    """The ball on the main scan's frames, in the shape veo_tracks.ball_path returns.

    Per frame (x, y, size, confidence), NaN where the ball was not seen. Both scans decode the
    same recording, so a scan frame has a ball frame at the same instant.
    """
    from veo_tracks import height_at

    times = data["times"]

    def tall(t, y):
        return height_at(fit, min(len(times) - 1, int(np.searchsorted(times, t))), y)

    peaks = balls["peaks"]
    peaks = peaks[~lying_still(balls["times"], balls["camera"], peaks)]
    found = chain(balls["times"], balls["camera"], peaks, tall)
    path = np.full((len(times), 4), np.nan)
    at = np.searchsorted(balls["times"], times)
    for f, i in enumerate(at):
        for j in (i, i - 1):
            if 0 <= j < len(found) and abs(balls["times"][j] - times[f]) < 0.6 / RATE:
                if np.isfinite(found[j, 0]):
                    x, y, score = found[j]
                    path[f] = x, y, BALL * height_at(fit, f, y), score
                break
    return path


NEARER = 1.7  # a ball this many times wider than it should be beside a player is in front of them
FURTHER = 0.5


def ball_width(before, frame, after, x, y, reach=36):
    """Width in pixels of the moving ball at (x, y), or None when it cannot be measured.

    The ball is what differs from both the frame before and the frame after. Blur stretches it
    along its flight, so the narrower side of the patch is taken.
    """
    tall, wide = frame.shape[:2]
    left, top = int(round(x)) - reach, int(round(y)) - reach
    if left < 0 or top < 0 or left + 2 * reach > wide or top + 2 * reach > tall:
        return None
    grey = [
        cv2.cvtColor(picture[top : top + 2 * reach, left : left + 2 * reach], cv2.COLOR_BGR2GRAY).astype(int)
        for picture in (before, frame, after)
    ]
    moving = (np.minimum(np.abs(grey[1] - grey[0]), np.abs(grey[1] - grey[2])) >= 24).astype(np.uint8)
    count, labels, stats, centres = cv2.connectedComponentsWithStats(moving, connectivity=8)
    best = None
    for k in range(1, count):
        away = float(np.hypot(*(centres[k] - reach)))
        if away <= 7 and stats[k, cv2.CC_STAT_AREA] >= 6 and (best is None or away < best[0]):
            best = away, min(stats[k, cv2.CC_STAT_WIDTH], stats[k, cv2.CC_STAT_HEIGHT])
    # A patch reaching the edge is a player or the background sliding, not the ball.
    # A sliver a few pixels wide is the edge of something, too small to size the ball by.
    return float(best[1]) if best and 5 <= best[1] < reach else None


def beside(video, found, keep=lambda e: e["part"] != "foot"):
    """Drop touches off the feet where the ball is plainly nearer the camera than the player.

    In the picture a ball bouncing in front of a distant player crosses their body. Its size
    gives it away: beside a player it is about BALL of their height. Touches whose ball cannot
    be measured are kept, since there is no evidence either way.
    """
    from veo_tracker import frames

    kept = []
    for e in found:
        if keep(e):
            near = list(frames(video, e["t"] - 0.045, e["t"] + 0.045, rate=RATE))
            if len(near) >= 3:
                middle = min(range(1, len(near) - 1), key=lambda k: abs(near[k][0] - e["t"]))
                width = ball_width(
                    near[middle - 1][1], near[middle][1], near[middle + 1][1], e["ball"][0], e["ball"][1]
                )
                e["ball_width"] = width
                expected = BALL * e["box"][3]
                if width is not None and not FURTHER * expected <= width <= NEARER * expected:
                    continue
        kept.append(e)
    return kept
