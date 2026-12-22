"""Suggest two kit colours from small regions surrounded by grass. No player identities."""

from __future__ import annotations

import av
import cv2
import numpy as np


def sample_frame(angle):
    """Read one nearby keyframe, also for goals inside long single recordings."""
    with av.open(str(angle.path)) as movie:
        stream = movie.streams.video[0]
        stream.thread_count = 2
        stream.codec_context.skip_frame = "NONKEY"
        when = max(0, angle.marker - 1.5)
        if stream.duration:
            when = min(when, max(0, float(stream.duration * stream.time_base) - 0.25))
        if when:
            movie.seek((stream.start_time or 0) + int(when / stream.time_base), stream=stream)
        frame = next(movie.decode(stream))
        scale = min(1, 960 / max(frame.width, frame.height))
        return frame.to_ndarray(
            format="rgb24", width=round(frame.width * scale), height=round(frame.height * scale)
        )


def swatches(rgb):
    """Take one torso sample per upright foreground patch inside the pitch."""
    h, w = rgb.shape[:2]
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    grass = cv2.inRange(hsv, (29, 40, 38), (94, 255, 255))
    if cv2.countNonZero(grass) < 0.18 * w * h:
        return []
    # The lower half of a player should be on a row dominated by pitch.
    on_pitch = np.count_nonzero(grass, axis=1) > w * 0.55
    mask = cv2.bitwise_not(grass)
    # Remove isolated pixels and thin pitch markings before looking for shirts.
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 2), np.uint8))
    _, _, boxes, _ = cv2.connectedComponentsWithStats(mask)
    result = []
    for x, y, width, height, area in boxes[1:]:
        if not (max(9, 0.025 * h) <= height <= 0.48 * h and 0.13 < width / height < 0.96):
            continue
        if area < 0.2 * width * height or not on_pitch[y + height * 2 // 3]:
            continue
        around = grass[y : y + height, max(0, x - width) : x + 2 * width]
        if cv2.countNonZero(around) < 0.42 * around.size:
            continue
        region = np.s_[y + height // 5 : y + height // 2, x + width // 4 : x + width - width // 4]
        pixels = rgb[region][grass[region] == 0]
        if len(pixels) >= 4:
            # Prefer the coloured panel of striped shirts over trim or a number.
            chroma = np.ptp(pixels, axis=1)
            bright = pixels[chroma >= np.quantile(chroma, 0.7)]
            result.append(np.median(bright if len(bright) >= 4 else pixels, axis=0))
    return result


def pair(samples, separation=62):
    """Prefer colours supported by multiple samples, independent of shirt area."""
    if len(samples) < 4:
        return None
    rgb = np.asarray(samples, dtype=np.uint8)
    lab = cv2.cvtColor(rgb[None], cv2.COLOR_RGB2LAB)[0].astype(float)
    colours = []
    for _ in range(2):
        if len(lab) < 2:
            return None
        distances = np.linalg.norm(lab[:, None] - lab[None, :], axis=2)
        # Prefer tight clusters with a small bonus for vivid kit colours.
        support = np.maximum(0, 1 - distances / 32).sum(axis=1)
        best = distances[np.argmax(support + np.ptp(rgb, axis=1) / 512)]
        close = rgb[best < 24]
        if len(close) < 2:
            return None
        colours.append(bytes(np.median(close, axis=0).astype(np.uint8)).hex().upper())
        # Do not offer two shades of the same kit.
        rgb, lab = rgb[best >= separation], lab[best >= separation]
    return tuple(colours)


def suggest(groups, work):
    """Bound the initial read even for a long match with many cameras."""
    frames = []
    samples = []
    for _, angles in groups[:3]:
        try:
            rgb = sample_frame(angles[0])
            found = swatches(rgb)
        except (OSError, ValueError, IndexError, StopIteration, av.error.FFmpegError, cv2.error):
            continue
        frames.append((len(found), rgb))
        samples.extend(found[:80])
    if not frames:
        return None, None
    _, best = max(frames, key=lambda item: item[0])
    return pair(samples), save_preview(best, work)


def save_preview(best, work):
    preview = work / "shirts.png"
    try:
        written = cv2.imwrite(str(preview), cv2.cvtColor(best, cv2.COLOR_RGB2BGR))
    except cv2.error:
        written = False
    return preview if written else None
