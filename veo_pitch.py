"""Cache a wide search across the recording, independently of any player's profile."""

from __future__ import annotations

import base64
import os
import tempfile
from pathlib import Path

import av
import cv2
import numpy as np

from veo_shirts import BOTH, KITS, colour_mask
from veo_tracker import detect, frames, still, touches

BLOCK = 60
PATCH = (40, 80)
TEAM_PREVIEW = 5 * 60


def wide_detections(frame):
    """Overlapping squares avoid squeezing distant players into a single 640px image."""
    h, w = frame.shape[:2]
    side = min(h, w)
    starts = np.linspace(0, max(h, w) - side, 1 + int(np.ceil((max(h, w) - side) / (0.85 * side))))
    players, balls = [], []
    for start in starts:
        point = (start + side / 2, h / 2) if w >= h else (w / 2, start + side / 2)
        people, spots = detect(frame, point, full_height=True)
        players.extend(people)
        balls.extend(spots)
    if players:
        keep = cv2.dnn.NMSBoxes([p[:4] for p in players], [p[4] for p in players], 0.27, 0.48)
        players = [players[i] for i in keep]
    return players, balls


def portrait(frame, box):
    x, y, w, h = box[:4]
    return cv2.getRectSubPix(
        frame, (max(1, round(w)), max(1, round(1.08 * h))), (x + w / 2, y + h * 0.5)
    )


def kit_coverage(images):
    """Share the number reader's colour ranges, sampling just the centre of each shirt."""
    torsos = images[:, 17:33, 9:31].reshape(-1, 22, 3)
    hsv = cv2.cvtColor(torsos, cv2.COLOR_BGR2HSV)
    return {kit: colour_mask(hsv, kit).reshape(len(images), -1).mean(axis=1) / 255 for kit in KITS}


def team_examples(path, progress):
    """Sample the opening directly, before preparing a copy of the whole match."""
    best = {}
    with av.open(str(path)) as movie:
        video = movie.streams.video[0]
        video.thread_count = 3
        video.codec_context.skip_frame = "NONKEY"
        origin = video.start_time or 0
        next_time = 0
        for frame in movie.decode(video):
            if frame.pts is None:
                continue
            t = float((frame.pts - origin) * video.time_base)
            if t >= TEAM_PREVIEW:
                break
            if t < next_time:
                continue
            progress(t)
            next_time = t + 10
            image = frame.to_ndarray(format="bgr24")
            people, _ = wide_detections(image)
            if not people:
                continue
            crops = np.stack(
                [cv2.resize(portrait(image, box), PATCH, interpolation=cv2.INTER_AREA) for box in people]
            )
            for kit, coverage in kit_coverage(crops).items():
                for i in np.flatnonzero(coverage >= 0.4):
                    score = coverage[i] * people[i][4] * min(people[i][3], 140)
                    if kit not in best or score > best[kit][0]:
                        best[kit] = score, t, crops[i].copy()
    return {
        kit: dict(t=round(t, 3), image=base64.b64encode(cv2.imencode(".jpg", crop)[1]).decode())
        for kit, (_, t, crop) in best.items()
    }


def block_file(folder, start):
    return folder / f"{int(start):06d}.npz"


def write_block(folder, start, rows, images, balls, times):
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
        np.savez(
            tmp,
            rows=np.array(rows, dtype=np.float64).reshape(-1, 6),
            images=np.array(images, dtype=np.uint8).reshape(-1, PATCH[1], PATCH[0], 3),
            balls=np.array(balls, dtype=np.float64).reshape(-1, 5),
            times=np.array(times, dtype=np.float64),
        )
    os.replace(tmp.name, block_file(folder, start))


def build_pitch(path, folder, duration, progress, start=0, stop=None):
    """Index keyframes once. Atomically saved minutes also serve as resume points."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    end = min(stop or duration, duration)
    blocks = [
        n
        for n in range(int(start // BLOCK) * BLOCK, int(np.ceil(end)), BLOCK)
        if not block_file(folder, n).exists()
    ]
    if not blocks:
        return
    with av.open(str(path)) as movie:
        video = movie.streams.video[0]
        video.thread_count = 3
        video.codec_context.skip_frame = "NONKEY"
        origin = video.start_time or 0
        movie.seek(origin + int(blocks[0] / video.time_base), stream=video)
        rows, images, balls, times = [], [], [], []
        i = 0
        for frame in movie.decode(video):
            if frame.pts is None:
                continue
            t = round(float((frame.pts - origin) * video.time_base), 4)
            while t >= blocks[i] + BLOCK:
                write_block(folder, blocks[i], rows, images, balls, times)
                rows, images, balls, times = [], [], [], []
                i += 1
                if i == len(blocks):
                    return
            if t < blocks[i]:
                continue
            progress(t)
            image = frame.to_ndarray(format="bgr24")
            people, spots = wide_detections(image)
            times.append(t)
            balls.extend((t, *b) for b in spots)
            for person in people:
                rows.append((t, *person))
                images.append(cv2.resize(portrait(image, person), PATCH, interpolation=cv2.INTER_AREA))
        if not times and (blocks[i] + BLOCK < duration or i + 1 < len(blocks)):
            raise ValueError("No keyframes for this part of the recording.")
        if i + 1 < len(blocks):
            raise ValueError("The recording ended before the expected duration.")
        write_block(folder, blocks[i], rows, images, balls, times)


def features(images):
    """Use part colours and bright boot pixels, independent of the player's height."""
    pixels = images.astype(np.float32)

    def band(top, bottom, left=0, right=40, fraction=0.5):
        a = pixels[:, top:bottom, left:right].reshape(len(images), -1, 3)
        k = int(a.shape[1] * fraction)
        return np.partition(a, k, axis=1)[:, k]

    feet = pixels[:, 66:78].reshape(len(images), -1, 3)
    # A boot often occupies much less area than the grass under it.
    bright = feet.max(2) + feet.mean(2)
    idx = np.argpartition(bright, -14, axis=1)[:, -14:]
    boots = np.take_along_axis(feet, idx[:, :, None], axis=1).mean(1)
    return np.stack(
        [
            band(19, 34, 10, 30, 0.33),
            band(4, 10, 14, 26),
            boots,
            band(38, 51, 10, 30, 0.67),
            band(55, 69, 4, 36, 0.18),
        ],
        axis=1,
    )


def reference_features(patches):
    return features(
        np.stack([cv2.resize(patch, PATCH, interpolation=cv2.INTER_AREA) for patch in patches])
    )


def crown_types(images):
    """Distinguish high-contrast crowns in the padded 40×80 pitch crops. Leave weak views open."""
    # A leaning player's head can sit to either side of centre. Look for a small
    # consistent patch above the collar, ignoring isolated highlights and grass.
    strip = images[:, :14].reshape(-1, PATCH[0], 3)
    area = cv2.blur(strip, (5, 4)).reshape(len(images), 14, PATCH[0], 3)[:, 4:11, 10:30]
    bright = np.percentile(area.min(3), 92, axis=(1, 2))
    shadow = np.percentile(area.max(3), 10, axis=(1, 2))
    return np.where(bright >= 145, "light", np.where((bright <= 120) & (shadow < 76), "dark", ""))


def similarities(images, references):
    parts = features(images)
    delta = parts[:, None] - references
    # Preserve colour differences between similarly bright kits or boots.
    chroma = delta - delta.mean(3, keepdims=True)
    distance = np.sqrt((delta**2 + 2.5 * chroma**2).sum(3))
    penalties = np.minimum(1, distance / [120, 150, 170, 150, 130])
    score = 1 - penalties @ [0.26, 0.27, 0.25, 0.12, 0.10]
    # Distinctive boot colour is more useful than average brightness under changing light.
    boots = references[:, 2]
    tint = np.median(boots - boots.mean(1, keepdims=True), axis=0)
    strength = float(np.linalg.norm(tint))
    if strength > 14:
        agreement = parts[:, 2] @ tint / strength**2
        score += np.clip((agreement - 0.7) * 0.20, -0.16, 0.11)[:, None]
    # Compare with the typical crown colour across different angles.
    head = np.linalg.norm(parts[:, 1] - np.median(references[:, 1], axis=0), axis=1)
    score -= np.clip((head - 65) / 650, 0, 0.15)[:, None]
    score[distance[:, :, 0] > 87] = 0
    return score.max(1)


def supported_contact(path, rows, hit, references, variant):
    """Check the same continuous track when the contact frame hides the shirt or head."""
    index = rows.index(hit)
    nearby = [hit]
    for sequence in (rows[index + 1 :], reversed(rows[:index])):
        previous = hit
        for row in sequence:
            if abs(row["t"] - previous["t"]) > 0.36 or abs(row["t"] - hit["t"]) > 1.6:
                break
            previous = row
            nearby.append(row)
    if len(nearby) < 3:
        return False
    # Decode the short passage once. Match each detection to its own source frame.
    nearby.sort(key=lambda r: r["t"])
    patches, times = [], []
    for t, frame in frames(path, nearby[0]["t"], nearby[-1]["t"] + 0.02, rate=60):
        row = min(nearby, key=lambda r: abs(r["t"] - t))
        if abs(row["t"] - t) > 0.016 or (times and times[-1] == row["t"]):
            continue
        patches.append(cv2.resize(portrait(frame, row["box"]), PATCH, interpolation=cv2.INTER_AREA))
        times.append(row["t"])
    if len(patches) < 3:
        return False
    images = np.stack(patches)
    looks = crown_types(images)
    scores = similarities(images, references)
    support = (looks == variant) & (scores >= 0.30)
    # Allow one flickering reading only with overwhelming support on the same track.
    conflicts = np.count_nonzero((looks != "") & (looks != variant))
    if support.sum() < max(3, 4 * conflicts) or np.ptp(np.asarray(times)[support]) < 0.45:
        return False
    # A weaker ball detection needs a clearer kit match in the passage.
    return scores[support].max() >= (0.55 if hit["ball"][3] >= 0.55 else 0.75)


def confirmed_contacts(path, rows, references, variant=None):
    """Reject weak ball detections and switches to another player during a passage."""
    for hit in touches(rows):
        # In the tighter crop a bright boot can generate several weak detections.
        _, _, size, confidence, distance = hit["ball"]
        if confidence < 0.25 or size < 0.065 * hit["box"][3]:
            continue
        # At the edge of the foot zone a distant ball can line up with a player.
        if distance > 0.15 and confidence < 0.45:
            continue
        _, frame = still(path, hit["t"])
        image = cv2.resize(portrait(frame, hit["box"]), PATCH, interpolation=cv2.INTER_AREA)
        look = crown_types(image[None])[0] if variant else None
        if look and look != variant:
            continue
        if look == variant and similarities(image[None], references)[0] >= 0.70:
            yield hit
        elif variant and supported_contact(path, rows, hit, references, variant):
            yield hit


def shared_sightings(passages, views):
    """Inspect the ball around unambiguous tracks and the user's explicitly saved angles."""
    result = []
    for a in [*views, *passages]:
        if any(abs(a["t"] - b["t"]) < 1 for b in result):
            continue
        t, x, y = a["t"], a["x"], a["y"]
        result.append(
            dict(
                t=t,
                x=x,
                y=y,
                box=a["box"],
                index=f"p{t}-{x}-{y}",
                profile=True,
                saved_view="angle" in a,
                number=a.get("quality", 0),
            )
        )
    return sorted(result, key=lambda a: a["t"])


# Correlation with the player's own print. On the pilot match a blurred 7 still scored
# 0.71 against a 7, and every clear 8 scored 0.61 or less. A 3 scores like a 7.
MATCHING_NUMBER = 0.72
OTHER_NUMBER = 0.65
CLEAR_DIGIT = 10  # Digit height in pixels on the full frame.


def digit_scores(index, samples):
    """Compare the print on confirmed backs, independently of another player's number."""
    from veo_shirts import holes, pattern

    if not samples or not index.exists():
        return {}
    with np.load(index, allow_pickle=False) as data:
        rows, patches = data["rows"], data["imgs"]
    keep = np.isin(rows[:, 3], [s[0] for s in samples])
    rows, patches = rows[keep], patches[keep]
    if not len(rows):
        return {}
    scores = pattern(patches) @ pattern(np.stack([sample[1] for sample in samples])).T
    scores[rows[:, 3, None] != np.array([s[0] for s in samples])] = -1
    scores = scores.max(1)
    # An 8 correlates up to 0.85 with a 5, as high as a blurred 5 does. Its two closed loops
    # tell them apart: a print with more loops than any saved back is another number.
    loops = max(holes(sample[1]) for sample in samples)
    for i in np.flatnonzero(scores >= MATCHING_NUMBER):
        if holes(patches[i]) > loops:
            scores[i] = -1
    by_time = {}
    for (t, x, y, _, h, _), score in zip(rows, scores):
        # Also keep a large print that reads as another number, to rule that player out.
        if h >= 6 and (score >= MATCHING_NUMBER or (h >= CLEAR_DIGIT and score < OTHER_NUMBER)):
            by_time.setdefault(round(float(t), 4), []).append((x, y, float(score)))
    return by_time


# A sighting the user removed rules out lookalikes only when they are near copies of it and
# clearly closer to it than to any saved view. On the pilot match a looser rule (0.06 clearer)
# would have dropped five other sightings for each one removed.
REJECTED = 0.88
CLEARER = 0.10


def rank_block(data, references, numbers, excluded, team=BOTH, rejected=None):
    """Score each appearance. A nearby ball is a reason to inspect, never proof of a touch."""
    rows, balls = data["rows"], data["balls"]
    if not len(rows):
        return []
    images = data["images"]
    if team != BOTH:
        # Preserve occluded shirts, but skip clear opponents before feature comparison.
        coverage = kit_coverage(images)
        other = next(k for k in KITS if k != team)
        keep = (coverage[other] < 0.32) | (coverage[team] >= 0.16)
        if not keep.any():
            return []
        rows, images = rows[keep], images[keep]
    looks = similarities(images, references)
    maybe = [] if rejected is None else np.flatnonzero(looks >= 0.49)
    if len(maybe):
        wrong = np.max([similarities(images[maybe], r[None]) for r in rejected], axis=0)
        looks[maybe[(wrong >= REJECTED) & (wrong >= looks[maybe] + CLEARER)]] = 0
    by_time = {}
    for t, x, y, size, confidence in balls:
        by_time.setdefault(t, []).append((x, y, size, confidence))
    found = []
    for (t, x, y, w, h, q), look in zip(rows, looks):
        if look < 0.49 or any(
            abs(t - a["t"]) < 0.06 and x <= a["x"] <= x + w and y <= a["y"] <= y + h for a in excluded
        ):
            continue
        prints = [
            score
            for a, b, score in numbers.get(t, [])
            if x + 0.05 * w <= a <= x + 0.95 * w and y + 0.09 * h <= b <= y + 0.48 * h
        ]
        number = max((n for n in prints if n >= MATCHING_NUMBER), default=0)
        if prints and not number:
            # Kit, hair and boots look right, but the back clearly shows a different number.
            continue
        # A close number match can recover a distant or partly occluded sighting.
        score = float(look) + 0.20 * np.clip((number - 0.81) / 0.10, 0, 1)
        if score < 0.69:
            continue
        dist = min(
            (
                np.hypot(x + w / 2 - u, y + 0.94 * h - v) / h
                for u, v, size, c in by_time.get(t, [])
                if 0.026 * h < size < 0.29 * h
            ),
            default=5,
        )
        found.append(
            dict(
                t=float(t),
                x=round(x + w / 2),
                y=round(y + 0.30 * h),
                box=[round(float(k), 1) for k in (x, y, w, h)],
                score=round(float(score), 4),
                number=round(number, 4),
                near=round(float(dist), 3),
            )
        )
    return found


def shortlist(candidates):
    """Preserve opportunities throughout the match rather than keeping a global top N."""

    def priority(a):
        return a["score"] + max(0, 1 - a["near"]) * 0.19

    chosen = []
    # Seek supporting evidence on an adjacent frame before accepting a weak appearance.
    from bisect import bisect_left, bisect_right

    times = [a["t"] for a in candidates]
    for a in sorted(candidates, key=priority, reverse=True):
        at_ball = a["near"] < 0.55 and a["score"] >= 0.82
        if a["score"] < 0.96 and not at_ball:
            radius = 2.1
            start = bisect_left(times, a["t"] - radius)
            end = bisect_right(times, a["t"] + radius)
            height = a["box"][3]
            if not any(
                b["t"] != a["t"]
                and b["score"] >= 0.78
                and abs(b["x"] - a["x"]) < 2.25 * height
                and abs(b["y"] - a["y"]) < height
                and 0.60 < b["box"][3] / height < 1.60
                for b in candidates[start:end]
            ):
                continue
        if priority(a) < 0.86 or any(abs(a["t"] - b["t"]) < 6 for b in chosen):
            continue
        chosen.append(a)
    return sorted(chosen, key=lambda a: a["t"])


def search(folder, duration, references, numbers, excluded, progress, team=BOTH, rejected=None):
    candidates = []
    for start in range(0, int(np.ceil(duration)), BLOCK):
        progress(start)
        with np.load(block_file(folder, start), allow_pickle=False) as data:
            candidates.extend(rank_block(data, references, numbers, excluded, team, rejected))
    result = shortlist(candidates)
    for a in result:
        a.update(profile=True, index=f"p{a['t']}-{a['x']}-{a['y']}")
    return result


def sighting_image(folder, item):
    start = int(item["t"] // BLOCK) * BLOCK
    with np.load(block_file(folder, start), allow_pickle=False) as data:
        rows = data["rows"]
        ids = np.flatnonzero(rows[:, 0] == item["t"])
        if not len(ids):
            raise FileNotFoundError("This frame is missing from the pitch cache.")
        i = min(ids, key=lambda i: abs(rows[i, 1] - item["box"][0]) + abs(rows[i, 2] - item["box"][1]))
        return data["images"][i]


def check_sighting(path, cache, seed, duration, progress):
    """Look for contact at 6 fps, using a tighter crop for small/distant players."""
    import json

    from veo_tracker import track

    folder = cache / "touch-checks-v1"
    folder.mkdir(exist_ok=True)
    file = folder / f"{seed['t']:.4f}-{seed['x']}-{seed['y']}.json"
    if file.is_file():
        return json.loads(file.read_text())
    try:
        rows = track(
            path, seed["t"], seed["x"], seed["y"], duration, progress, span=4, detail=seed["box"][3]
        )
    except ValueError:
        rows = []
    with tempfile.NamedTemporaryFile("w", dir=folder, delete=False) as tmp:
        json.dump(rows, tmp, allow_nan=False)
    os.replace(tmp.name, file)
    return rows
