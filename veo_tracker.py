"""Track a clicked footballer in both directions. Stop when association is uncertain."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import av
import cv2
import numpy as np

cv2.setNumThreads(1)
RATE = 6
MIN_LEAD = 0.13
COLOUR_WEIGHT = 0.08  # Less than MIN_LEAD, so a dead heat still stops the track.


def frames(path, start, stop, rate=RATE):
    """Seek to the preceding keyframe and use the recording's actual timestamps."""
    with av.open(str(path)) as movie:
        stream = movie.streams.video[0]
        stream.thread_count = 3
        origin = stream.start_time or 0
        movie.seek(origin + int(max(0, start - 0.05) / stream.time_base), stream=stream)
        target = start
        for frame in movie.decode(stream):
            if frame.pts is None:
                continue
            t = float((frame.pts - origin) * stream.time_base)
            if t > stop + 0.02:
                return
            if t >= target - 0.016:
                yield round(t, 4), frame.to_ndarray(format="bgr24")
                target = max(target + 1 / rate, t + 0.5 / rate)


def still(path, when):
    try:
        return next(frames(path, when, when + 0.25))
    except StopIteration as exc:
        raise ValueError("No picture at that time. Move back a frame.") from exc


@lru_cache(maxsize=1)
def model():
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = 3
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    providers = ["CPUExecutionProvider"]
    if "CUDAExecutionProvider" in ort.get_available_providers():
        providers.insert(
            0,
            (
                "CUDAExecutionProvider",
                {"gpu_mem_limit": 1200 * 1024**2, "cudnn_conv_algo_search": "HEURISTIC"},
            ),
        )
    path = Path(__file__).parent / "models" / "object_detection_yolox_2022nov.onnx"
    net = ort.InferenceSession(str(path), options, providers=providers)
    grids = np.concatenate([np.indices((n, n))[::-1].reshape(2, -1).T for n in (80, 40, 20)])
    scales = np.repeat([8, 16, 32], [6400, 1600, 400])[:, None]
    return net, grids, scales


def detect(frame, point, *, full_height=False, detail=None):
    """Keep the ball at native size. A whole-pitch resize loses small balls."""
    h, w = frame.shape[:2]
    side = min(h, w) if full_height else min(h, w, max(320, round(h * 640 / 1080)))
    if detail is not None:
        side = min(side, max(300, int(3.6 * detail)))
    left, top = [int(np.clip(v - side // 2, 0, extent - side)) for v, extent in zip(point, (w, h))]
    crop = frame[top : top + side, left : left + side]
    rgb = cv2.cvtColor(cv2.resize(crop, (640, 640)), cv2.COLOR_BGR2RGB)
    net, grids, scales = model()
    out = net.run(None, {"images": rgb.transpose(2, 0, 1)[None].astype(np.float32)})[0][0]
    conf = out[:, 4, None] * out[:, [5, 37]]
    keep = (conf[:, 0] > 0.28) | (conf[:, 1] > 0.06)
    xy = (out[keep, :2] + grids[keep]) * scales[keep] * (side / 640) + [left, top]
    wh = np.exp(out[keep, 2:4]) * scales[keep] * (side / 640)
    boxes = np.column_stack((xy - wh / 2, wh))

    def pick(label, minimum):
        scores = conf[keep, label]
        ids = cv2.dnn.NMSBoxes(boxes.tolist(), scores.tolist(), minimum, 0.48)
        return [(*boxes[i], float(scores[i])) for i in ids]

    players = [b for b in pick(0, 0.28) if b[3] > 0.032 * h and b[2] < b[3] * 1.4]
    balls = [
        (x + a / 2, y + b / 2, max(a, b), q)
        for x, y, a, b, q in pick(1, 0.06)
        if 0.45 < a / b < 2 and 0.004 * h <= max(a, b) <= 0.06 * h
    ]
    return players, balls


def centre(box):
    return np.array([box[0] + box[2] / 2, box[1] + box[3] / 2])


def kit(frame, box):
    """Sample shirt, hair at the crown, shorts and boots. Exclude the face."""
    x, y, w, h = box[:4]

    def strip(left, t, r, b):
        region = frame[
            max(0, round(y + t * h)) : max(0, round(y + b * h)),
            max(0, round(x + left * w)) : max(0, round(x + r * w)),
        ]
        if not region.size:
            return np.zeros(3)
        pixels = region.reshape(-1, 3)
        return np.median(pixels, axis=0)

    return np.array(
        [
            strip(0.26, 0.19, 0.74, 0.43),
            strip(0.38, 0, 0.62, 0.063),
            strip(0.25, 0.49, 0.75, 0.63),
            strip(0.18, 0.92, 0.82, 1),
        ]
    )


def appearance(a, b):
    delta = np.linalg.norm(a - b, axis=1)
    return float(np.minimum(1, delta / 160) @ [0.7, 0.08, 0.12, 0.1])


def skin_sample(frame, box):
    """Approximate the visible skin above the collar in this view only."""
    x, y, w, h = box[:4]
    if h < 64 or not 0.17 * h <= w <= 0.8 * h:
        return None
    if x < 0 or y < 0 or x + w > frame.shape[1] or y + h > frame.shape[0]:
        return None

    # The two Week 18 kits both have white shorts. Use them as a local
    # exposure check, with only partial compensation for shadows and folds.
    shorts = frame[
        round(y + 0.45 * h) : round(y + 0.65 * h),
        round(x + 0.15 * w) : round(x + 0.85 * w),
    ].reshape(-1, 3)
    white = shorts[(shorts.min(axis=1) > 115) & (np.ptp(shorts, axis=1) < 60)]
    if len(white) < max(15, 0.15 * len(shorts)):
        return None

    mid = x + 0.5 * w
    radius = min(0.35 * w, 0.075 * h)
    patch = frame[
        round(y + 0.052 * h) : round(y + 0.135 * h),
        round(mid - radius) : round(mid + radius),
    ]
    b, g, r = patch.astype(np.float32).transpose(2, 0, 1)
    light = (r + 2 * g + b) / 4
    # Ignore grass, saturated kit colours, clipped highlights and deep shade.
    visible = (
        (r > g + 6)
        & (r > b + 3)
        & (g + 7 > b)
        & (r - g < 55)
        & (r - b < 80)
        & (r < 249)
        & (light > 38)
        & (g > 0.51 * r)
    )
    if visible.sum() < max(7, 0.13 * visible.size):
        return None
    exposure = np.median(white, axis=0).mean()
    return float(np.median(light[visible]) * 200 / (150 + 0.25 * exposure))


def stable_sample(samples):
    """Require several consistent readings before using a reference."""
    levels = np.array([v for v in samples if v is not None])
    if len(levels) < 3:
        return None
    middle = np.median(levels)
    if np.count_nonzero(np.abs(levels - middle) <= 16) >= 3:
        return float(middle)
    return None


def colour_margin(frame, level, first, second):
    """Only reinforce or question an existing lead. Never pick a player on colour alone."""
    if level is None:
        return 0.0
    a, b = skin_sample(frame, first), skin_sample(frame, second)
    if a is None or b is None or abs(a - b) < 60:
        return 0.0
    first_difference, second_difference = abs(a - level), abs(b - level)
    if min(first_difference, second_difference) > 24 or max(first_difference, second_difference) < 60:
        return 0.0
    return COLOUR_WEIGHT if first_difference < second_difference else -COLOUR_WEIGHT


def choose_player(players, point):
    x, y = point
    choices = [
        b
        for b in players
        if b[0] - b[3] * 0.08 <= x <= b[0] + b[2] + b[3] * 0.08
        and b[1] - b[3] * 0.06 <= y <= b[1] + 1.06 * b[3]
    ]
    if not choices:
        raise ValueError("Click closer to the middle of a visible player's shirt.")
    return min(choices, key=lambda b: np.linalg.norm(centre(b) - point) / b[3] - 0.12 * b[4])


def motion(prev, gray, box):
    """Local optical flow predicts movement including the Veo camera pan."""
    x, y, w, h = box[:4]
    pts = np.array(
        [(x + i * w, y + j * h) for i in (0.3, 0.5, 0.7) for j in (0.2, 0.3, 0.4, 0.5, 0.6)], np.float32
    )
    after, status, _ = cv2.calcOpticalFlowPyrLK(prev, gray, pts, None, winSize=(19, 19), maxLevel=3)
    ok = status.ravel() > 0
    if ok.sum() < 4:
        return np.zeros(2)
    return np.median((after - pts)[ok], axis=0)


def associate(frame, players, previous, predicted, reference, after_gap=False, level=None):
    ranked = []
    for item in players:
        dist = np.linalg.norm(centre(item) - predicted) / previous[3]
        size = abs(np.log(item[3] / previous[3]))
        if dist > 0.68 or size > 0.47:
            continue
        current = kit(frame, item)
        look = appearance(reference, current)
        if after_gap and (dist > 0.35 or look > 0.4 or np.linalg.norm(current[1] - reference[1]) > 130):
            continue
        shape = abs(item[2] / item[3] - previous[2] / previous[3])
        cost = dist + 0.55 * size + 0.65 * look + 0.08 * shape
        if look < 0.69 and cost < 0.77:
            ranked.append((cost, item))
    ranked.sort(key=lambda pair: pair[0])
    if not ranked:
        return None
    if len(ranked) > 1:
        lead = ranked[1][0] - ranked[0][0]
        if len(ranked) == 2 and not after_gap and lead < MIN_LEAD + COLOUR_WEIGHT:
            lead += colour_margin(frame, level, ranked[0][1], ranked[1][1])
        if lead < MIN_LEAD:
            return None
    return ranked[0][1]


def merged_boxes(previous, neighbours, found, players):
    """Stop if two overlapping players collapse into a single taller detection."""
    if found[3] < 1.12 * previous[3]:
        return False

    def overlapping(box, group):
        return any(
            other is not box
            and abs(other[3] - box[3]) < 0.22 * box[3]
            and np.linalg.norm(centre(other) - centre(box)) < 0.30 * box[3]
            for other in group
        )

    return overlapping(previous, neighbours) and not overlapping(found, players)


def near_ball(box, players, balls):
    """Look for a detected ball at foot height. Reject a closer opponent or teammate."""

    def distance(p, b):
        x, y, w, h = p[:4]
        dx = max(0, abs(x + w / 2 - b[0]) - w * 0.33)
        return np.hypot(dx, y + 0.95 * h - b[1]) / h

    candidates = []
    for b in balls:
        d = distance(box, b)
        if d > 0.30 or not 0.032 < b[2] / box[3] < 0.26:
            continue
        if any(distance(other, b) + 0.045 < d for other in players if other is not box):
            continue
        candidates.append((d - 0.18 * b[3], b, d))
    if candidates:
        _, ball, d = min(candidates)
        return [round(float(n), 3) for n in (*ball, d)]


def sample(t, box, people, balls):
    return dict(t=t, box=[round(float(x), 1) for x in box[:4]], ball=near_ball(box, people, balls))


def track(path, when, x, y, duration, progress=lambda *_: None, span=24, detail=None):
    """Follow one continuous sighting. Never jump between disconnected players."""
    t0, start = still(path, when)
    people, balls = detect(start, (x, y), detail=detail)
    seed = choose_player(people, (x, y))
    reference = kit(start, seed)
    seed_people = people
    initial = skin_sample(start, seed)
    rows = [sample(t0, seed, people, balls)]
    for sign in (1, -1):
        box = seed
        neighbours = seed_people
        # Discard colour measurements after each continuous sighting.
        samples = [initial]
        level = None
        prev = cv2.cvtColor(start, cv2.COLOR_BGR2GRAY)
        missed = 0
        for offset in range(0, span, 4):
            a, b = sorted((t0 + sign * offset, t0 + sign * (offset + 4)))
            if b <= 0 or a >= duration:
                break
            chunk = frames(path, max(0, a), min(b, duration))
            if sign < 0:
                chunk = reversed(list(chunk))
            for t, frame in chunk:
                if (t - t0) * sign < offset + 0.06:
                    continue
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                predicted = centre(box) + motion(prev, gray, box)
                people, balls = detect(frame, predicted, detail=box[3] if detail is not None else None)
                found = associate(frame, people, box, predicted, reference, missed > 0, level)
                if found is None:
                    missed += 1
                    if missed >= 3:
                        break
                    continue
                if merged_boxes(box, neighbours, found, people):
                    missed = 3
                    break
                if len(samples) < 5:
                    samples.append(skin_sample(frame, found))
                    if len(samples) == 5:
                        level = stable_sample(samples)
                missed = 0
                neighbours = people
                box, prev = found, gray
                rows.append(sample(t, box, people, balls))
                if len(rows) % 6 == 0:
                    progress(t, len(rows))
            if missed >= 3:
                break
    return sorted(rows, key=lambda item: item["t"])


def touches(rows):
    """Group ball observations into candidate involvements for human review."""
    bursts = []
    for r in rows:
        if not r["ball"]:
            continue
        if not bursts or r["t"] - bursts[-1][-1]["t"] > 1.1:
            bursts.append([])
        bursts[-1].append(r)
    results = []
    for burst in bursts:
        closest = max(burst, key=lambda r: r["ball"][3] - r["ball"][4] * 1.8)
        _, _, _, conf, dist = closest["ball"]
        if (
            (conf > 0.45 and dist < 0.20)
            or (len(burst) > 1 and dist < 0.24 and conf > 0.14)
            or sum(r["ball"][4] < 0.11 for r in burst) >= 2
        ):
            results.append(closest)
    return results
