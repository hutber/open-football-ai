"""Turn the shared match scan into player tracklets and one continuous ball path."""

from __future__ import annotations

import numpy as np
from scipy.optimize import linear_sum_assignment

from veo_shirts import KITS

UNKNOWN = -1
MAX_GAP = 5  # frames a player may go undetected before the tracklet ends
CLEAR = 0.08  # how much better one pairing must look than the other after a meeting
CLOSE = 0.55  # same-kit players nearer than this many body heights can be swapped


def frame_slices(column, count):
    """Row ranges for each frame of an array sorted by frame number."""
    edges = np.searchsorted(column, np.arange(count + 1))
    return edges[:-1], edges[1:]


def kit_labels(kits):
    """A clear shirt colour, or unknown for referees, keepers and occluded players."""
    best = kits.argmax(1) if len(kits) else np.zeros(0, int)
    top = kits.max(1) if len(kits) else np.zeros(0)
    other = kits.min(1) if len(kits) else np.zeros(0)
    return np.where((top >= 0.28) & (top > 2.2 * other), best, UNKNOWN)


def apply(matrix, points):
    m = matrix.reshape(2, 3)
    return points @ m[:, :2].T + m[:, 2]


def zoom(matrix):
    a = matrix.reshape(2, 3)
    return float(np.sqrt(abs(a[0, 0] * a[1, 1] - a[0, 1] * a[1, 0])))


def world(cameras, times):
    """Chain camera movement so nearby frames share coordinates. Returns a 3×3 matrix per frame."""
    chain = np.zeros((len(times), 3, 3))
    current = np.eye(3)
    for f in range(len(times)):
        if f and times[f] - times[f - 1] > 0.35:
            current = np.eye(3)
        step = np.eye(3)
        step[:2] = cameras[f].reshape(2, 3)
        current = step @ current
        # Keep numbers well conditioned over a long recording without changing local geometry.
        if f % 600 == 0:
            current = current / np.sqrt(abs(np.linalg.det(current[:2, :2])) or 1)
            current[2] = 0, 0, 1
        chain[f] = current
    return chain


def to_frame(chain, source, target, points):
    """Move image points from one frame's picture into another's."""
    matrix = chain[target] @ np.linalg.inv(chain[source])
    return apply(matrix[:2].ravel(), np.atleast_2d(points))


def heights(data):
    """Standing height in pixels as a line through each second's players: h = a + b·y(feet)."""
    people, times = data["people"], data["times"]
    n = len(times)
    lo, hi = frame_slices(people[:, 0], n)
    fit = np.zeros((n, 2))
    step = 10
    for start in range(0, n, step):
        a, b = lo[max(0, start - step)], hi[min(n - 1, start + 2 * step - 1)]
        rows = people[a:b]
        rows = rows[(rows[:, 5] > 0.5) & (rows[:, 4] > 1.6 * rows[:, 3])]
        if len(rows) >= 8 and np.ptp(rows[:, 2] + rows[:, 4]) > 60:
            feet, tall = rows[:, 2] + rows[:, 4], rows[:, 4]
            slope, base = np.polyfit(feet, tall, 1)
            # Crouching and half-hidden players pull the line down. Refit on the upper part.
            keep = tall > 0.85 * (base + slope * feet)
            if keep.sum() >= 6 and np.ptp(feet[keep]) > 60:
                slope, base = np.polyfit(feet[keep], tall[keep], 1)
            if slope > 0:
                fit[start : start + step] = base, slope
                continue
        if len(rows):
            fit[start : start + step] = np.median(rows[:, 4]), 0
        elif start:
            fit[start : start + step] = fit[start - 1]
        else:
            fit[start : start + step] = 80, 0
    return fit


def height_at(fit, frame, y):
    base, slope = fit[frame]
    return float(np.clip(base + slope * y, 18, 600))


def tracklets(data, progress=lambda _: None):
    """Follow every detection. Cut tracklets where two players in the same kit come together.

    Returns the tracklet of each detection, the tracker's own continuous guess for it and,
    per tracklet, its kit and the tracklets it may continue from. A cut records both
    possible predecessors, the tracker's own guess first.
    """
    people, cameras, times = data["people"], data["camera"], data["times"]
    n = len(times)
    lo, hi = frame_slices(people[:, 0], n)
    labels = kit_labels(data["kits"])
    owner = np.full(len(people), -1, np.int64)
    uids = np.full(len(people), -1, np.int64)
    info = []  # per tracklet: dict(kit votes, parents)
    active = []  # dict(id, box, velocity, last, kit, near)
    meetings = []  # (frame, parting, path, path) for same-kit players side by side

    def new(parents=(), votes=None):
        info.append(
            dict(votes=votes if votes is not None else np.zeros(len(KITS)), parents=list(parents))
        )
        return len(info) - 1

    for f in range(n):
        if f % 3000 == 0:
            progress(times[f])
        gap = f and times[f] - times[f - 1] > 0.35
        if gap:
            active = []
        matrix, scale = cameras[f], zoom(cameras[f])
        for track in active:
            x, y, w, h = track["box"]
            cx, cy = apply(matrix, np.array([[x + w / 2, y + h / 2]]))[0]
            w, h = w * scale, h * scale
            track["box"] = np.array([cx - w / 2, cy - h / 2, w, h])
        rows = people[lo[f] : hi[f]]
        boxes = rows[:, 1:5]
        centres = boxes[:, :2] + boxes[:, 2:] / 2
        if active and len(rows):
            cost = np.full((len(active), len(rows)), 1e6)
            for i, track in enumerate(active):
                x, y, w, h = track["box"]
                age = f - track["last"]
                predicted = np.array([x + w / 2, y + h / 2]) + track["velocity"] * age
                dist = np.linalg.norm(centres - predicted, axis=1) / h
                size = np.abs(np.log(boxes[:, 3] / h))
                ok = (dist < 0.55 + 0.2 * age) & (size < 0.42)
                kit = track["kit"]
                if kit != UNKNOWN:
                    ok &= (labels[lo[f] : hi[f]] == kit) | (labels[lo[f] : hi[f]] == UNKNOWN)
                cost[i, ok] = dist[ok] + 0.5 * size[ok]
            pairs = [(i, j) for i, j in zip(*linear_sum_assignment(cost)) if cost[i, j] < 1e5]
        else:
            pairs = []
        taken = set()
        for i, j in pairs:
            track = active[i]
            x, y, w, h = track["box"]
            age = f - track["last"]
            moved = (centres[j] - [x + w / 2, y + h / 2]) / age
            track["velocity"] = 0.6 * track["velocity"] + 0.4 * moved
            track["box"] = boxes[j].copy()
            track["last"] = f
            if labels[lo[f] + j] != UNKNOWN:
                info[track["id"]]["votes"][labels[lo[f] + j]] += 1
                votes = info[track["id"]]["votes"]
                if votes.max() >= 3 and votes.max() > 3 * votes.min():
                    track["kit"] = int(votes.argmax())
            owner[lo[f] + j] = track["id"]
            uids[lo[f] + j] = track["uid"]
            taken.add(j)
        active = [t for t in active if f - t["last"] <= MAX_GAP]
        for j in range(len(rows)):
            if j not in taken:
                label = labels[lo[f] + j]
                votes = np.zeros(len(KITS))
                if label != UNKNOWN:
                    votes[label] = 1
                uid = new(votes=votes)
                owner[lo[f] + j] = uid
                uids[lo[f] + j] = uid
                active.append(
                    dict(
                        id=uid,
                        uid=uid,
                        box=boxes[j].copy(),
                        velocity=np.zeros(2),
                        last=f,
                        kit=UNKNOWN,
                        near=set(),
                    )
                )
        # Two same-kit players side by side: either could leave under the other's name.
        current = [t for t in active if t["last"] == f or f - t["last"] <= 2]
        for a in range(len(current)):
            for b in range(a + 1, len(current)):
                first, second = current[a], current[b]
                if UNKNOWN in (first["kit"], second["kit"]) or first["kit"] != second["kit"]:
                    continue
                h = max(first["box"][3], second["box"][3])
                gapx = abs(
                    first["box"][0] + first["box"][2] / 2 - second["box"][0] - second["box"][2] / 2
                )
                gapy = abs(first["box"][1] + first["box"][3] - second["box"][1] - second["box"][3])
                together = second["uid"] in first["near"]
                if not together and gapx < CLOSE * h and gapy < 0.45 * h:
                    first["near"].add(second["uid"])
                    second["near"].add(first["uid"])
                elif together and (gapx > 1.3 * CLOSE * h or gapy > 0.6 * h):
                    first["near"].discard(second["uid"])
                    second["near"].discard(first["uid"])
                else:
                    continue
                meetings.append((f, together, first["uid"], second["uid"]))
    owner, parents, votes = cut_at_meetings(data, uids, [t["votes"] for t in info], meetings)
    kits = np.array(
        [
            int(t["votes"].argmax())
            if t["votes"].max() >= 2 and t["votes"].max() > 3 * t["votes"].min()
            else UNKNOWN
            for t in [dict(votes=v) for v in votes]
        ]
    )
    return owner, uids, kits, parents


def likeness(data, uids):
    """A function giving one path's average appearance over a range of frames, or None."""
    people = data["people"]
    frames = people[:, 0].astype(np.int64)
    rows = np.asarray(data["look_rows"], np.int64)
    looks = np.asarray(data["looks"], np.float64)
    looks = looks / np.maximum(1e-9, np.linalg.norm(looks, axis=1, keepdims=True))
    order = np.lexsort((frames[rows], uids[rows]))
    owner, when, looks = uids[rows][order], frames[rows][order], looks[order]

    def mean(uid, start, end):
        a = np.searchsorted(owner, uid)
        b = np.searchsorted(owner, uid, "right")
        a, b = a + np.searchsorted(when[a:b], [start, end])
        if b - a < 2:
            return None
        centre = looks[a:b].mean(0)
        return centre / max(1e-9, np.linalg.norm(centre))

    return mean


def cut_at_meetings(data, uids, votes, meetings, clear=CLEAR, reach=100):
    """Split paths only where two same-kit players met and it is unclear who walked away.

    Each path is compared before and after the meeting. If both still look like themselves
    the paths carry on uncut. If they clearly swapped, each continues from the other. Anything
    in between is cut on both sides, with both players recorded as possible predecessors.
    """
    people = data["people"]
    frames = people[:, 0].astype(np.int64)
    look = likeness(data, uids)
    last_seen = np.full(len(votes), -1, np.int64)
    np.maximum.at(last_seen, uids, frames)
    joined, cuts = {}, []  # cuts: (frame, first uid, second uid, swapped)
    for frame, parting, first, second in meetings:
        pair = (min(first, second), max(first, second))
        if not parting:
            joined[pair] = frame
            continue
        start = joined.pop(pair, frame)
        before = [look(u, start - reach, start) for u in pair]
        after = [look(u, frame + 1, frame + 1 + reach) for u in pair]
        if any(v is None for v in before + after):
            cuts += [(start, *pair, False), (frame, *pair, False)]
            continue
        straight = before[0] @ after[0] + before[1] @ after[1]
        crossed = before[0] @ after[1] + before[1] @ after[0]
        if straight - crossed >= clear:
            continue
        if crossed - straight >= clear:
            cuts.append((frame, *pair, True))
        else:
            cuts += [(start, *pair, False), (frame, *pair, False)]
    # A meeting that never ended: one of the two was hidden or left while they were together.
    for pair, start in joined.items():
        stayed = max(pair, key=lambda u: last_seen[u])
        gone = pair[0] if stayed == pair[1] else pair[1]
        before = [look(stayed, start - reach, start), look(gone, start - reach, start)]
        after = look(stayed, last_seen[gone] + 1, last_seen[gone] + 1 + reach)
        if all(v is not None for v in before + [after]) and (before[0] - before[1]) @ after >= clear / 2:
            continue
        cuts.append((start, *pair, False))
    cuts.sort()
    current = np.arange(len(votes))  # the tracklet each path is in at this point
    born = [0] * len(votes)
    parents = [[] for _ in votes]
    votes = [v.copy() for v in votes]
    pieces = {}  # path -> [(frame, tracklet)]
    for frame, first, second, swapped in cuts:
        if frame > last_seen[first] and frame > last_seen[second]:
            continue
        old = current[first], current[second]
        for uid, mine, other in ((first, old[0], old[1]), (second, old[1], old[0])):
            if born[uid] == frame and pieces.get(uid):
                # Cut twice in one frame by two neighbours: keep one tracklet, add the parent.
                for extra in (mine, other):
                    if extra != current[uid] and extra not in parents[current[uid]]:
                        parents[current[uid]].append(int(extra))
                continue
            parents.append([int(other), int(mine)] if swapped else [int(mine), int(other)])
            votes.append(votes[uid].copy())
            current[uid] = len(parents) - 1
            born[uid] = frame
            pieces.setdefault(uid, []).append((frame, current[uid]))
    owner = uids.copy()
    for uid, parts in pieces.items():
        rows = np.flatnonzero(uids == uid)
        marks = np.array([f for f, _ in parts])
        index = np.searchsorted(marks, frames[rows], "right") - 1
        ids = np.array([t for _, t in parts])
        owner[rows[index >= 0]] = ids[index[index >= 0]]
    return owner, parents, votes


def ball_path(data, fit, progress=lambda _: None):
    """One ball through the match: the best-supported chain of detections with plausible movement.

    Returns per frame (x, y, size, confidence), with NaN where the ball was not seen.
    """
    balls, cameras, times = data["balls"], data["camera"], data["times"]
    n = len(times)
    lo, hi = frame_slices(balls[:, 0], n)
    lookback = 12
    restart = 2.2
    total = np.zeros(len(balls))
    previous = np.full(len(balls), -1, np.int64)
    best_before, best_before_id = 0.0, -1
    recent = []  # (ids, positions in the current frame's coordinates, frame)
    best_frame = np.full(n, -np.inf)
    best_frame_id = np.full(n, -1, np.int64)
    for f in range(n):
        if f % 6000 == 0:
            progress(times[f])
        if f and times[f] - times[f - 1] > 0.35:
            recent = []
        matrix = cameras[f]
        recent = [(ids, apply(matrix, pos), g) for ids, pos, g in recent if f - g <= lookback]
        rows = balls[lo[f] : hi[f]]
        if f:
            if best_frame[f - 1] > best_before:
                best_before, best_before_id = best_frame[f - 1], best_frame_id[f - 1]
        if not len(rows):
            continue
        ids = np.arange(lo[f], hi[f])
        reward = np.minimum(rows[:, 4], 0.5) / 0.15 - 0.45
        score = np.full(len(rows), best_before - restart)
        origin = np.full(len(rows), best_before_id, np.int64)
        tall = np.array([height_at(fit, f, y) for y in rows[:, 2]])
        for old, pos, g in recent:
            dt = f - g
            # About 32 m/s for a 1.75 m player, plus the detector's own jitter.
            reach = tall[:, None] * 1.85 * dt + 0.5 * rows[:, 3, None] + 4
            dist = np.linalg.norm(rows[:, None, 1:3] - pos[None], axis=2)
            cost = 0.7 * (dist / reach) ** 2 + 0.22 * (dt - 1)
            value = np.where(dist <= reach, total[old][None] - cost, -np.inf)
            pick = value.argmax(1)
            better = value[np.arange(len(rows)), pick] > score
            score = np.where(better, value[np.arange(len(rows)), pick], score)
            origin = np.where(better, old[pick], origin)
        total[ids] = score + reward
        previous[ids] = origin
        recent.append((ids, rows[:, 1:3].copy(), f))
        k = total[ids].argmax()
        best_frame[f], best_frame_id[f] = total[ids][k], ids[k]
    path = np.full((n, 4), np.nan)
    if not len(balls):
        return path
    node = int(total.argmax())
    while node >= 0:
        f = int(balls[node, 0])
        path[f] = balls[node, 1:5]
        node = int(previous[node])
    return path
