"""Read goals from a fixed camera: the ball's flight is found by what moves between frames.

A camera on a tripod sees the same picture until somebody turns it, so a fast small thing that
moves in a straight line is the ball. The match camera pans and cannot be read this way.
"""

import subprocess

import cv2
import numpy as np

RATE = 25.0
GAP = 2  # Frames between the pictures compared. The ball must clear its own width in that time.


def frames(path, start, seconds, width, band):
    """Grey pictures of one horizontal band, decoded once from the original."""
    top, tall = band
    command = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-i", str(path)]
    command += [
        "-frames:v",
        str(round(seconds * RATE)),
        "-vf",
        f"fps={RATE},crop={width}:{tall}:0:{top}",
    ]
    command += ["-f", "rawvideo", "-pix_fmt", "gray", "-"]
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        while True:
            data = process.stdout.read(width * tall)
            if len(data) < width * tall:
                break
            yield np.frombuffer(data, np.uint8).reshape(tall, width)


def moving_spots(pictures, top, scale=1.0):
    """Small compact things that are in one picture and in neither of its neighbours."""
    held = []
    for picture in pictures:
        held.append(picture)
        if len(held) < 2 * GAP + 1:
            continue
        before, now, after = held[0], held[GAP], held[-1]
        held.pop(0)
        moved = np.minimum(cv2.absdiff(now, before), cv2.absdiff(now, after)) > 22
        moved = cv2.morphologyEx(moved.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        count, _, stats, centres = cv2.connectedComponentsWithStats(moved)
        spots = []
        for j in range(1, count):
            _, _, w, h, area = stats[j]
            if (
                60 * scale**2 <= area <= 900 * scale**2
                and 8 * scale <= w <= 60 * scale
                and 8 * scale <= h <= 45 * scale
                and area > 0.45 * w * h
            ):
                spots.append((float(centres[j][0]), float(centres[j][1]) + top, float(area)))
        yield spots


def smooth(points):
    """How far the points stray from steady travel across the picture and a rise or fall."""
    steps = np.arange(len(points))
    across = points[:, 0] - np.polyval(np.polyfit(steps, points[:, 0], 1), steps)
    up = points[:, 1] - np.polyval(np.polyfit(steps, points[:, 1], 2), steps)
    return float(np.sqrt(np.mean(across**2 + up**2)))


def flights(spots, scale=1.0, slowest=18.0, shortest=6, far=260.0):
    """Runs of spots that keep one speed and direction: (first frame, points).

    A limb swings back and a player turns, so neither travels far in a straight line.
    """
    found = []
    open_runs = []
    for index, here in enumerate(spots):
        taken = set()
        carried = []
        for run in open_runs:
            (ax, ay), (bx, by) = run["points"][-2][:2], run["points"][-1][:2]
            missed = index - run["last"]
            px, py = bx + (bx - ax) * missed, by + (by - ay) * missed
            reach = max(14.0 * scale, 0.35 * np.hypot(bx - ax, by - ay)) * missed
            size = run["points"][-1][2]
            near = [
                (np.hypot(x - px, y - py), k)
                for k, (x, y, area) in enumerate(here)
                if k not in taken and 0.5 * size <= area <= 2.0 * size
            ]
            near = [item for item in near if item[0] <= reach]
            if near:
                k = min(near)[1]
                taken.add(k)
                x, y, area = here[k]
                # A missed frame is filled in so that every point is one frame apart.
                for step in range(1, missed):
                    run["points"].append(
                        (bx + (x - bx) * step / missed, by + (y - by) * step / missed, size)
                    )
                run["points"].append((x, y, area))
                run["last"] = index
                carried.append(run)
            elif missed < 3:
                carried.append(run)
            else:
                found.append(run)
        open_runs = carried
        if index:
            for k, (x, y, area) in enumerate(here):
                if k in taken:
                    continue
                for ax, ay, before in spots[index - 1]:
                    if (
                        slowest * scale <= np.hypot(x - ax, y - ay) <= 140 * scale
                        and 0.5 * before <= area <= 2.0 * before
                    ):
                        open_runs.append(
                            dict(first=index - 1, last=index, points=[(ax, ay, before), (x, y, area)])
                        )
    found += open_runs
    kept = []
    for run in found:
        points = np.array(run["points"])
        travelled = float(np.hypot(*(points[-1, :2] - points[0, :2])))
        if len(points) < shortest or travelled < far * scale or smooth(points) > 5.0 * scale:
            continue
        strides = np.hypot(*np.diff(points[:, :2], axis=0).T)
        # A ball in the air keeps its speed and its size from one frame to the next.
        if strides.std() <= 0.25 * strides.mean() and points[:, 2].std() <= 0.35 * points[:, 2].mean():
            kept.append((run["first"], points))
    # The same flight is often started from several first pairs. Keep the longest of each.
    kept.sort(key=lambda item: -len(item[1]))
    unique = []
    for first, points in kept:
        last = first + len(points) - 1
        if not any(
            a <= last
            and first <= a + len(p) - 1
            and np.hypot(*(p[-1, :2] - points[-1, :2])) < 60 * scale
            for a, p in unique
        ):
            unique.append((first, points))
    return sorted(unique, key=lambda item: item[0])


def goal_frame(picture):
    """The goal mouth in a colour picture: (left, top, right, bottom), or None.

    A goal is a long white bar with a white post dropping from each end. Rugby posts carry on
    above their bar and a pitch line has no posts, so neither is taken for one.
    """
    h, w = picture.shape[:2]
    scale = w / 3840
    hsv = cv2.cvtColor(picture, cv2.COLOR_BGR2HSV)
    white = ((hsv[:, :, 2] > 185) & (hsv[:, :, 1] < 60)).astype(np.uint8)
    long = max(9, round(70 * scale))
    bars = cv2.morphologyEx(white, cv2.MORPH_OPEN, np.ones((1, long), np.uint8))
    posts = cv2.morphologyEx(white, cv2.MORPH_OPEN, np.ones((long, 1), np.uint8))
    count, _, stats, _ = cv2.connectedComponentsWithStats(bars)
    _, _, uprights, _ = cv2.connectedComponentsWithStats(posts)
    uprights = [u for u in uprights[1:] if u[3] >= long and u[2] <= 40 * scale]
    best = None
    for x, y, bw, bh, _ in stats[1:]:
        if bw < 180 * scale or bh > 60 * scale:
            continue
        ends = []
        for side in (x, x + bw):
            near = [
                u
                for u in uprights
                if abs(u[0] + u[2] / 2 - side) <= 30 * scale and abs(u[1] - y) <= 0.25 * u[3] + bh
            ]
            if near:
                ends.append(max(near, key=lambda u: u[3]))
        if len(ends) < 2:
            continue
        # A player in front hides part of a post, so the taller one gives the height.
        tall = max(u[3] for u in ends)
        if not 0.2 * bw <= tall <= 1.3 * bw:
            continue
        found = (int(x), int(y), int(x + bw), int(y + max(u[3] for u in ends)))
        if best is None or bw > best[2] - best[0]:
            best = found
    return best


def steady_goal(pictures):
    """The goal frame most of these pictures agree on. Players crowd a goalmouth for a moment."""
    found = [frame for frame in map(goal_frame, pictures) if frame]
    if not found:
        return None
    middle = np.median(np.array(found), axis=0)
    width = middle[2] - middle[0]
    agreeing = [f for f in found if np.abs(np.array(f) - middle).max() <= 0.08 * width]
    if len(agreeing) < max(2, len(found) // 2):
        return None
    return tuple(int(v) for v in np.median(np.array(agreeing), axis=0))
