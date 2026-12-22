"""Find similar white numbers on red or purple shirts in the Week 18 Veo pilot."""

import os
import tempfile

import av
import cv2
import numpy as np

from veo_tracker import still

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


def shirts(im):
    h, w = im.shape[:2]
    top = round(h * 0.28)
    crop = im[top : int(h * 0.86)]
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    purple = cv2.inRange(hsv, (108, 72, 55), (154, 255, 215))
    red = cv2.inRange(hsv, (0, 120, 115), (11, 255, 255)) | cv2.inRange(
        hsv, (166, 120, 115), (180, 255, 255)
    )
    for k, mask in enumerate([purple, red]):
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


def build_index(path, target, progress):
    rows, images = [], []
    with av.open(str(path)) as movie:
        video = movie.streams.video[0]
        video.thread_count = 3
        video.codec_context.skip_frame = "NONKEY"
        origin = video.start_time or 0
        for n, frame in enumerate(movie.decode(video)):
            t = float((frame.pts - origin) * video.time_base)
            for row, im in shirts(frame.to_ndarray(format="bgr24")):
                images.append(im)
                rows.append((t, *row))
            if n % 24 == 0:
                progress(t)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
        np.savez(
            tmp,
            rows=np.asarray(rows).reshape(-1, 6),
            imgs=np.asarray(images, dtype=np.uint8).reshape(-1, 32, 36, 3),
        )
    os.replace(tmp.name, target)


def pattern(patches):
    """Correlate the light digit shapes, normalising for brightness and scale."""
    white = patches[:, 5:-5, 5:-5].min(axis=3).astype(np.float32).reshape(len(patches), 22 * 26)
    white -= white.mean(1, keepdims=True)
    return white / np.maximum(1, np.linalg.norm(white, axis=1, keepdims=True))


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
        scores = pattern(index["imgs"]) @ pattern(patch[None])[0]
    scores[(rows[:, 3] != kit) | (rows[:, 4] < 7)] = -1
    found = []
    for i in np.argsort(-scores):
        if scores[i] < 0.859 or len(found) >= limit:
            break
        t, x, y = rows[i, :3]
        if abs(t - when) < 4 or any(abs(t - r["t"]) < 8 for r in found):
            continue
        found.append(dict(t=round(float(t), 4), x=int(x), y=int(y), index=int(i)))
    return found
