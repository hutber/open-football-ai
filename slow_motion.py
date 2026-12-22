"""Find quick finishes in a fixed view, even when the slow-motion track is silent."""

from collections import deque
from itertools import product

import av
import cv2
import numpy as np

import aerial
import goal_direction


def goal_box(gray):
    """Look for a bright crossbar joining two posts. Prefer the nearest goal."""
    bright = cv2.threshold(gray, 154, 255, cv2.THRESH_BINARY)[1]
    mask = cv2.morphologyEx(bright, cv2.MORPH_CLOSE, np.ones((5, 9), np.uint8))
    boxes = []
    for contour in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(contour)
        if not max(48, gray.shape[1] * 0.09) < w < gray.shape[1] * 0.75 or not 0.25 < h / w < 0.55:
            continue
        crop = mask[y : y + h, x : x + w]
        if (crop[: h // 4].max(0) > 0).mean() < 0.8:
            continue
        posts = crop[:, : w // 6], crop[:, -w // 6 :]
        if all((post.max(1) > 0).mean() >= 0.6 for post in posts):
            boxes.append((x, y, w, h))
    return max(boxes, key=lambda box: box[2], default=None)


def spots(gray, previous, box):
    """Small newly bright objects near the net, excluding fragments of white shirts."""
    x, y, w, h = box
    left, top = max(0, x - w), max(0, y - h // 2)
    region = np.s_[top : y + h + h // 2, left : x + 2 * w]
    image = gray[region]
    mask = ((image > 155) & (cv2.subtract(image, previous[region]) > 40)).astype(np.uint8)
    _, _, stats, centres = cv2.connectedComponentsWithStats(mask)
    for (u, v, a, b, area), (cx, cy) in zip(stats[1:], centres[1:]):
        if not (max(4, 0.00025 * w * w) <= area <= 0.002 * w * w and max(a, b) <= w * 0.067):
            continue
        if not 0.58 < a / b < 1.75 or area < 0.58 * a * b:
            continue
        around = image[max(v - 3, 0) : v + b + 3, max(u - 3, 0) : u + a + 3]
        if np.count_nonzero(around > 164) < 1.5 * area + 12:
            yield (float(cx + left - x) / w, float(cy + top - y) / h, int(area))


def flights(samples):
    """Track similar-sized objects travelling into the goal in either direction."""
    (t0, first), (t1, middle), (t2, last) = samples
    if not (0.1 <= t1 - t0 <= 0.65 and 0.1 <= t2 - t1 <= 0.65):
        return
    for a, b, c in product(first, middle, last):
        if min(a[2], b[2], c[2]) < 0.6 * max(a[2], b[2], c[2]):
            continue
        # Coordinates are in goal widths and heights. Reject passes below the goal.
        if not (-0.1 < b[0] < 1.1 and 0 < b[1] < 1.02 and -0.12 < c[0] < 1.12 and 0 < c[1] < 1.08):
            continue
        speed = (b[0] - a[0]) / (t1 - t0)
        if not 0.45 <= abs(speed) <= 2.6:
            continue
        if (speed > 0 and a[0] > 0.2) or (speed < 0 and a[0] < 0.8):
            continue
        # Allow perspective and deceleration at the net, but no abrupt turn in mid-air.
        ratio = (t2 - t1) / (t1 - t0)
        if not 0.42 < (c[0] - b[0]) / (speed * (t2 - t1)) < 1.45:
            continue
        if -0.25 < c[1] - b[1] - ratio * (b[1] - a[1]) < 0.66:
            yield (t0, t1, t2), (a, b, c)


def finish(path, box, times, points):
    """Recheck the flight between sparse samples and time the ball inside the posts."""
    start, _, end = times
    xs, ys, areas = zip(*points)
    speed = (xs[2] - xs[1]) / (end - times[1])
    previous = None
    matched = total = continuing = 0
    marker = None
    for offset, rgb in goal_direction.sample_frames(
        path, end, None, before=end - start + 0.12, after=0.48, step=0.08
    ):
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        time = end + offset
        if previous is not None and offset >= 0.14:
            # A cross or a runner often carries straight on past the apparent finish.
            continuing += any(
                0.5 < (u - xs[-1]) / (speed * offset) < 1.5
                and abs(v - ys[-1]) < 0.45
                and 0.6 < area / areas[-1] < 1.6
                for u, v, area in spots(gray, previous, box)
            )
        elif previous is not None and start <= time <= end + 0.03:
            total += 1
            x, y = np.interp(time, times, xs), np.interp(time, times, ys)
            for u, v, _ in spots(gray, previous, box):
                if abs(u - x) < 0.08 and abs(v - y) < 0.16:
                    matched += 1
                    if 0 < u < 1 and 0 < v < 1:
                        marker = time
                    break
        previous = gray
    if marker is None or continuing >= 3 or matched < max(4, total * 0.55):
        return None
    score = round(8 + 8 * matched / total, 2)
    return dict(
        time=round(marker, 3),
        score=score,
        reason="Ball moving into the goal area",
        cues={"ball flight": score},
    )


def trajectories(frames):
    """Keep the last three samples in one stable goal view."""
    history = deque(maxlen=3)
    previous = box = check_at = None
    for time, gray in frames:
        if check_at is None or time >= check_at:
            new = goal_box(gray)
            check_at = time + 2
            if not new or not box or np.linalg.norm(np.subtract(new, box)) > new[2] * 0.12:
                history.clear()
                box = new
        if box and previous is not None and previous.shape == gray.shape:
            candidates = list(spots(gray, previous, box))
            # A busy frame or camera pan produces arbitrary combinations of spots.
            history.append((time, candidates if len(candidates) < 10 else []))
            if len(history) == 3:
                yield box, flights(history)
        previous = gray


def visible(path, marker, window, before, after):
    """Recheck the actual cut. A distant ball can be smaller than the object detector resolves."""
    frames = goal_direction.sample_frames(path, marker, window, before=before, after=after, step=0.16)
    gray = ((t, cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)) for t, rgb in frames)
    return any(any(paths) for _, paths in trajectories(gray))


def scan(path, duration, progress=None):
    """Use indexed samples to find short sections worth decoding at higher cadence."""

    def frames():
        last = None
        for time, frame in aerial.sample_frames(path, duration):
            # Some cameras store a keyframe for every frame. Separate the measurements
            # enough for the ball to move away from its previous position.
            if last is not None and time - last < 0.20:
                continue
            last = time
            if progress:
                progress(time)
            scale = min(1, 960 / max(frame.width, frame.height))
            yield (
                time,
                frame.to_ndarray(
                    format="gray", width=round(frame.width * scale), height=round(frame.height * scale)
                ),
            )
        if last is None:
            raise ValueError(f"No frames in {path}")

    hits = []
    try:
        for box, paths in trajectories(frames()):
            for times, points in paths:
                hit = finish(path, box, times, points)
                if hit:
                    hits.append(hit)
                    break
    except av.FFmpegError as exc:
        raise ValueError(f"Cannot decode slow-motion footage {path.name}: {exc}") from exc
    return hits
