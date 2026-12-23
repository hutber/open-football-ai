"""Read likely shirt numbers locally, keeping the visual evidence for review."""

from collections import defaultdict
from functools import lru_cache
from itertools import combinations

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from veo_pitch import BLOCK, block_file, crown_types
from veo_shirts import BOTH, KITS


def normalise(images):
    rows = images.astype(np.float32).reshape(len(images), -1)
    rows -= rows.mean(1, keepdims=True)
    return rows / np.maximum(1, np.linalg.norm(rows, axis=1, keepdims=True))


@lru_cache(maxsize=2)
def templates(double):
    """Render digit shapes at different slants, then compare at the camera's resolution."""
    labels = range(10, 100) if double else range(1, 10)
    images = []
    fonts = []
    for path in (
        "DejaVuSans.ttf",
        "DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/roboto/unhinted/RobotoCondensed-Bold.ttf",
    ):
        try:
            fonts.append(ImageFont.truetype(path, 54))
        except OSError:
            continue
    for n in labels:
        for font in [*fonts, None]:
            canvas = Image.new("L", (120, 80))
            if font:
                ImageDraw.Draw(canvas).text((1, 0), str(n), fill=255, font=font)
                mask = np.asarray(canvas)
            else:
                mask = cv2.putText(
                    np.zeros((80, 120), np.uint8), str(n), (3, 59), cv2.FONT_HERSHEY_SIMPLEX, 2, 255, 6
                )
            if double and n // 10 == 1 and font:
                # Football kits often print a narrow 1 without a horizontal base.
                right = np.array(mask[:, round(font.getlength("1")) :])
                rx, ry, rw, rh = cv2.boundingRect(right)
                right = cv2.resize(right[ry : ry + rh, rx : rx + rw], (25, 44))
                if n % 10 == 6:
                    right[:] = 0
                    cv2.ellipse(right, (12, 30), (9, 11), 0, 0, 360, 255, 6)
                    cv2.line(right, (3, 26), (17, 0), 255, 7)
                if n % 10 == 9:
                    right[22:] = 0
                    cv2.line(right, (21, 18), (8, 43), 255, 6)
                mask = np.zeros((44, 46), np.uint8)
                cv2.polylines(mask, [np.int32([[2, 7], [11, 2], [11, 43]])], False, 255, 7)
                mask[:, 21:] = right
                if n == 11:
                    mask[:, 21:] = 0
                    mask[:, 29:] = mask[:, :17]
            x, y, w, h = cv2.boundingRect(mask)
            for width in (12, 15, 17, 19, 22) if double else (9, 12):
                base = np.zeros((24, 26), np.uint8)
                left = (26 - width) // 2
                base[2:22, left : left + width] = cv2.resize(
                    mask[y : y + h, x : x + w], (width, 20), interpolation=cv2.INTER_AREA
                )
                for slant in (-0.14, 0, 0.14):
                    tilted = cv2.warpAffine(
                        base, np.float32([[1, slant, -12 * slant], [0, 1, 0]]), (26, 24)
                    )
                    images.append(cv2.GaussianBlur(tilted, (3, 3), 0.75))
    return normalise(np.stack(images)), len(labels)


def recognise(rows, images):
    """Compare central print on saturated shirts. Keep only strong, unambiguous readings."""
    if not len(rows):
        return []
    hsv = cv2.cvtColor(images.reshape(-1, 36, 3), cv2.COLOR_BGR2HSV).reshape(images.shape)
    colour = (hsv[:, :, :, 1] > 85) & (hsv[:, :, :, 2] > 62)
    eligible = (colour.mean((1, 2)) > 0.43) & (rows[:, 4] >= 9)
    print_area = images[:, 4:28, 5:31].min(3)
    found = []
    for double in (False, True):
        ids = np.flatnonzero(eligible & ((rows[:, 5] / rows[:, 4] >= 0.705) == double))
        if not len(ids):
            continue
        library, count = templates(double)
        for start in range(0, len(ids), 384):
            batch = ids[start : start + 384]
            scores = normalise(print_area[batch]) @ library.T
            scores = scores.reshape(len(batch), count, -1).max(2)
            ranks = np.argsort(scores, axis=1)
            for i, idx in enumerate(batch):
                best, second = ranks[i, -1], ranks[i, -2]
                score = float(scores[i, best])
                margin = score - float(scores[i, second])
                if score >= 0.64 and margin > 0.023:
                    found.append((int(idx), int(best) + (10 if double else 1), score, margin))
    return found


def collect(index, pitch, duration, progress, team=BOTH):
    """Require a detected player with the patch on the upper torso, excluding hoardings."""
    with np.load(index, allow_pickle=False) as data:
        rows, images = data["rows"], data["imgs"]
    eligible = rows[:, 4] >= 9
    if team != BOTH:
        eligible &= rows[:, 3] == KITS.index(team)
    found = []
    for start in range(0, int(np.ceil(duration)), BLOCK):
        progress(start)
        ids = np.flatnonzero((rows[:, 0] >= start) & (rows[:, 0] < start + BLOCK) & eligible)
        if not len(ids):
            continue
        with np.load(block_file(pitch, start), allow_pickle=False) as data:
            people = data["rows"]
        frames = {}
        for t, x, y, w, h, q in people:
            frames.setdefault(round(t, 3), []).append((x, y, w, h))
        for i, n, score, margin in recognise(rows[ids], images[ids]):
            idx = int(ids[i])
            t, u, v, k, height, _ = rows[idx]
            for x, y, w, h in frames.get(round(round(float(t), 4), 3), []):
                if (
                    x + 0.06 * w <= u <= x + 0.94 * w
                    and y + 0.11 * h <= v <= y + 0.49 * h
                    and 0.065 * h <= height <= 0.32 * h
                ):
                    found.append(
                        dict(
                            index=idx,
                            box=[round(float(z), 1) for z in (x, y, w, h)],
                            kit=KITS[int(k)],
                            number=str(n),
                            t=round(float(t), 4),
                            x=int(u),
                            y=int(v),
                            quality=round(score + 0.45 * margin + 0.002 * min(26, height), 4),
                        )
                    )
                    break
    return found


def crown_evidence(rows_to_check, pitch):
    """Use cached pitch detections without decoding the recording again."""
    by_block = defaultdict(list)
    for a in rows_to_check:
        if a["quality"] >= 0.82 and a["box"][3] >= 72:
            by_block[int(a["t"] // BLOCK) * BLOCK].append(a)
    looks = {}
    for start, batch in by_block.items():
        block = block_file(pitch, start)
        if not block.is_file():
            continue
        with np.load(block, allow_pickle=False) as data:
            # Match the exact detection used to read the shirt, including at crossings.
            times = {a["t"] for a in batch}
            indices = {
                (row[0], *[round(float(x), 1) for x in row[1:5]]): i
                for i, row in enumerate(data["rows"])
                if row[0] in times
            }
            present = [(a["index"], indices.get((a["t"], *a["box"]))) for a in batch]
            found = [(idx, i) for idx, i in present if i is not None]
            if found:
                ids, rows = zip(*found)
                looks.update(zip(ids, crown_types(data["images"][list(rows)]).tolist()))
    return looks


def conflicting_prints(readings, same, index):
    """Veto a partial or blurred digit when another shirt on this team fits much better."""
    from veo_shirts import pattern

    kit, number = same[0]["kit"], same[0]["number"]
    examples = defaultdict(list)
    for item in sorted(readings, key=lambda a: -a["quality"]):
        n = item["number"]
        if (
            item["kit"] == kit
            and len(n) == len(number)
            and item["quality"] >= 0.95
            and len(examples[n]) < 12
        ):
            examples[n].append(item["index"])
    own = examples.pop(number, [])
    others = [i for group in examples.values() for i in group]
    if not own or not others:
        return set()
    with np.load(index, allow_pickle=False) as data:
        images = data["imgs"]
    rows = pattern(images[[a["index"] for a in same]])
    agreement = (rows @ pattern(images[own]).T).max(1)
    alternative = (rows @ pattern(images[others]).T).max(1)
    return {a["index"] for a, difference in zip(same, alternative - agreement) if difference > 0.04}


def separate_numbers(readings, pitch, index=None):
    """Split repeated numbers only when both shirts are clearly visible together more than once."""
    frames = defaultdict(list)
    for a in readings:
        a.pop("variant", None)
        if a["quality"] >= 0.90 and a["box"][3] >= 72:
            frames[a["kit"], a["number"], a["t"]].append(a)
    pairs = defaultdict(list)
    for (kit, number, t), people in frames.items():
        for a, b in combinations(people, 2):
            if abs(a["x"] - b["x"]) > max(a["box"][2], b["box"][2]):
                pairs[kit, number].append((a, b))
    for key, sightings in pairs.items():
        if len({a["t"] for a, _ in sightings}) < 2:
            continue
        same = [a for a in readings if (a["kit"], a["number"]) == key]
        looks = crown_evidence(same, pitch)
        if not {"light", "dark"}.issubset(looks.values()):
            continue
        if index is not None:
            for idx in conflicting_prints(readings, same, index):
                looks.pop(idx, None)
        together = {
            a["t"]
            for a, b in sightings
            if {looks.get(a["index"]), looks.get(b["index"])} == {"light", "dark"}
        }
        if len(together) < 2:
            continue
        # Require supporting readings outside a single pose or occlusion.
        reliable = {}
        for variant in ("light", "dark"):
            times = [a["t"] for a in same if looks.get(a["index"]) == variant and a["quality"] >= 0.88]
            supported = [t for t in times if any(12 <= abs(t - other) <= 240 for other in times)]
            for a in same:
                if looks.get(a["index"]) == variant and (
                    a["t"] in together or any(abs(t - a["t"]) <= 3 for t in supported)
                ):
                    reliable[a["index"]] = variant
        if all(
            len({int(a["t"] // 10) for a in same if reliable.get(a["index"]) == kind}) >= 2
            for kind in ("light", "dark")
        ):
            for a in same:
                a["variant"] = reliable.get(a["index"], "unclear")


def shared_passages(readings, profile, excluded=(), when=None):
    """Start tracks at supported sightings of this player, never from the shared print alone."""
    hits = [
        a
        for a in readings
        if a["kit"] == profile["kit"]
        and a["number"] == profile["number"]
        and a.get("variant") == profile["variant"]
    ]
    chosen = []
    for a in sorted(hits, key=lambda a: -a["quality"]):
        if when is not None and abs(a["t"] - when) < 4:
            continue
        if any(abs(a["t"] - b["t"]) < 6 for b in chosen):
            continue
        if any(old.get("index") == a["index"] for old in excluded):
            continue
        chosen.append(a)
    return chosen


def shortlist(readings, kit=None, kickoff=None):
    """Conservative number groups. XI uses independent early passages from a single kit."""
    # A clear reading later on can disambiguate weaker early frames. Only early
    # evidence counts toward a place in the suggested starting line-up.
    known = (
        None
        if kickoff is None
        else {(a["kit"], a["number"], a.get("variant")) for a in shortlist(readings, kit)}
    )
    groups = {}
    for a in readings:
        if (kit and a["kit"] != kit) or a.get("variant") == "unclear":
            continue
        if kickoff is not None and not kickoff <= a["t"] < kickoff + 1800:
            continue
        groups.setdefault((a["kit"], a["number"], a.get("variant")), []).append(a)
    players = []
    for (colour, n, variant), hits in groups.items():
        hits.sort(key=lambda a: -a["quality"])
        best = hits[0]
        # Reject thin fragments, logos, and close calls between similarly shaped digits.
        threshold = 1.02 if n == "1" else 0.96 if len(n) == 2 else 0.99
        if variant:
            threshold = 0.90
        if known is not None:
            if (colour, n, variant) not in known:
                continue
            threshold = 0.88
        if best["quality"] < threshold:
            continue
        passages = {int(a["t"] // 10) for a in hits if a["quality"] >= 0.82}
        if len(passages) < 2:
            continue
        players.append(dict(**best, passages=len(passages), first=min(a["t"] for a in hits)))
    if kickoff is not None:
        players.sort(key=lambda a: (-a["passages"], a["first"]))
        players = players[:11]
    return sorted(players, key=lambda a: (a["kit"], int(a["number"]), a.get("variant", "")))


def opening_minute(readings, duration, team=BOTH):
    """Look for repeated numbers after a lead-in, using the kits in this scan."""
    counts = {}
    for row in readings:
        if row["quality"] > 0.85:
            counts.setdefault((int(row["t"] // 60), row["kit"]), set()).add(row["number"])
    kits = KITS if team == BOTH else (team,)
    minimum = 2 if team == BOTH else 4
    for minute in range(min(31, int(duration / 180))):
        if all(len(counts.get((m, k), ())) >= minimum for m in (minute, minute + 1) for k in kits):
            return minute
    return 0
