"""Find similar white numbers on red or purple shirts in the Week 18 Veo pilot."""

import os
import tempfile

import av
import cv2
import numpy as np

from veo_tracker import still

KITS = ("Purple", "Red")
BOTH = "Both"

# Small binary mask of the Veo watermark in the lower right of the reference recording.
WATERMARK = np.unpackbits(
    np.frombuffer(
        bytes.fromhex(
            "0000000000000000000000000f03c3f007e03f07cffc1ff03f0f9ffc3ff81f0fbe3e7efc0f1f7c3ef87c"
            "0f1f7bfff07c0f3e7ffdf07c0f3cfff9f0780f3cfc01e0f80f78f801f0f80ff87c39fff007f07ff1ffe0"
            "07f03fe0ffc007e00fc03e00000000000000000000000000"
        ),
        dtype=np.uint8,
    )
).reshape(18, 48)


def veo_frame(im):
    patch = cv2.resize(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), (576, 324))[-90:, -145:]
    for w in (40, 48, 56):
        mask = cv2.resize(WATERMARK, (w, round(w * 18 / 48)), interpolation=cv2.INTER_NEAREST)
        if cv2.matchTemplate(patch, mask, cv2.TM_CCOEFF_NORMED).max() > 0.66:
            return True
    return False


def is_veo(path, duration):
    return any(
        veo_frame(still(path, t)[1]) for t in (min(30, duration * 0.25), duration * 0.5, duration * 0.75)
    )


def colour_mask(hsv, kit):
    if kit == "Purple":
        return cv2.inRange(hsv, (108, 72, 55), (154, 255, 215))
    return cv2.inRange(hsv, (0, 120, 115), (11, 255, 255)) | cv2.inRange(
        hsv, (166, 120, 115), (180, 255, 255)
    )


def shirts(im, team=BOTH):
    h, w = im.shape[:2]
    top = round(h * 0.28)
    crop = im[top : int(h * 0.86)]
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    for k, kit in enumerate(KITS):
        if team != BOTH and kit != team:
            continue
        mask = colour_mask(hsv, kit)
        for cnt in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
            x, y, b, a = cv2.boundingRect(cnt)
            if not 14 <= a <= 130 or not 11 <= b < 160 or not 0.38 < b / a < 2.1:
                continue
            if cv2.contourArea(cnt) < a * b * 0.23:
                continue
            piece = mask[y : y + a, x : x + b]
            outside = np.zeros((a, b), np.uint8)
            cv2.drawContours(outside, [cnt - (x, y)], 0, 255, -1)
            holes = ((outside != 0) & (piece == 0) & (hsv[y : y + a, x : x + b, 2] > 125)).astype(
                np.uint8
            ) * 255
            comps = []
            for c in cv2.findContours(holes, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
                left, u, ww, hh = cv2.boundingRect(c)
                if (
                    0.10 * a <= hh <= 0.68 * a
                    and hh >= 4
                    and 0.15 * b < left + ww * 0.5 < 0.85 * b
                    and u + hh * 0.5 < a * 0.72
                    and u > 0.025 * a
                ):
                    comps.append((left, u, ww, hh))
            if not comps:
                continue
            left, u, ww, hh = max(comps, key=lambda r: r[-1])
            comps = [c for c in comps if abs(u - c[1]) < hh * 0.5 and c[3] > 0.55 * hh]
            r = max(c[0] + c[2] for c in comps)
            left = min(c[0] for c in comps)
            if 0.12 < (r - left) / hh < 1.55:
                center = (x + (left + r) / 2, top + y + u + hh / 2)
                width = max((r - left) * 1.6, hh * 1.8)
                rect = cv2.getRectSubPix(im, (round(width), round(hh * 1.55)), center)
                yield (
                    (int(center[0]), int(center[1]), k, hh, r - left),
                    cv2.resize(rect, (36, 32), interpolation=cv2.INTER_LINEAR),
                )


def indexed_team(target):
    if not target.is_file():
        return None
    with np.load(target, allow_pickle=False) as data:
        # Original indexes always covered both kits.
        return str(data["team"]) if "team" in data else BOTH


def build_index(path, target, progress, team=BOTH):
    previous = indexed_team(target)
    if previous in (BOTH, team):
        return
    # Append a second team so indexes in saved shirts, removals and views stay valid.
    missing = next(k for k in KITS if k != previous) if previous else team
    rows, images = [], []
    with av.open(str(path)) as movie:
        video = movie.streams.video[0]
        video.thread_count = 3
        video.codec_context.skip_frame = "NONKEY"
        origin = video.start_time or 0
        for n, frame in enumerate(movie.decode(video)):
            t = float((frame.pts - origin) * video.time_base)
            for row, im in shirts(frame.to_ndarray(format="bgr24"), missing):
                images.append(im)
                rows.append((t, *row))
            if n % 24 == 0:
                progress(t)
    rows = np.asarray(rows).reshape(-1, 6)
    images = np.asarray(images, dtype=np.uint8).reshape(-1, 32, 36, 3)
    if previous:
        with np.load(target, allow_pickle=False) as data:
            rows = np.concatenate((data["rows"], rows))
            images = np.concatenate((data["imgs"], images))
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
        np.savez(tmp, rows=rows, imgs=images, team=BOTH if previous else team)
    os.replace(tmp.name, target)


def pattern(patches):
    """Correlate the light digit shapes, normalising for brightness and scale."""
    white = patches[:, 5:-5, 5:-5].min(axis=3).astype(np.float32).reshape(len(patches), 22 * 26)
    white -= white.mean(1, keepdims=True)
    return white / np.maximum(1, np.linalg.norm(white, axis=1, keepdims=True))


def holes(patch):
    """Count the enclosed gaps in a print: two in an 8, one in a 6 or 9, none in a 5 or 3."""
    grey = cv2.resize(patch.min(2), (108, 96), interpolation=cv2.INTER_CUBIC)
    grey = cv2.GaussianBlur(grey, (0, 0), 1.5)
    _, white = cv2.threshold(grey, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(white)
    digits = np.zeros_like(white)
    for k in range(1, count):
        x, _, w, h, _ = stats[k]
        if h >= 30 and 15 < x + w / 2 < 93:
            digits[labels == k] = 255
    count, _, stats, _ = cv2.connectedComponentsWithStats(cv2.bitwise_not(digits))
    return sum(
        x > 0 and y > 0 and x + w < 108 and y + h < 96 and area >= 25
        for x, y, w, h, area in stats[1:]
    )


def number_at(image, box):
    x, y, w, h = box
    candidates = []
    for (u, v, k, height, _), patch in shirts(image):
        if x + 0.08 * w <= u <= x + 0.92 * w and y + 0.10 * h <= v <= y + 0.50 * h and height >= 6:
            d = abs((u - x) / w - 0.5) + abs((v - y) / h - 0.26)
            candidates.append((d, k, patch))
    if not candidates:
        return None
    _, k, patch = min(candidates, key=lambda c: c[0])
    return k, patch


def matches(target, number, when, limit=100):
    kit, patch = number
    with np.load(target, allow_pickle=False) as index:
        rows = index["rows"]
        ids = np.flatnonzero((rows[:, 3] == kit) & (rows[:, 4] >= 7))
        scores = pattern(index["imgs"][ids]) @ pattern(patch[None])[0]
    found = []
    for rank in np.argsort(-scores):
        if scores[rank] < 0.859 or len(found) >= limit:
            break
        i = ids[rank]
        t, x, y = rows[i, :3]
        if abs(t - when) < 4 or any(abs(t - r["t"]) < 8 for r in found):
            continue
        found.append(dict(t=round(float(t), 4), x=int(x), y=int(y), index=int(i)))
    return found
