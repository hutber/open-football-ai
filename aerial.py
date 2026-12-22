"""Look for changes in the outer edge of a football net seen from above."""

from __future__ import annotations

import os
import re

import av
import cv2
import numpy as np
from scipy.ndimage import maximum_filter1d, median_filter


def use_drone(part, mode):
    if mode != "auto":
        return mode == "drone"
    # Action cameras also use DJI filenames. Their audio is useful in ordinary mode.
    return any(
        re.search(r"\b(drone|aerial)\b", name.replace("_", " "), re.I) for name in part.source.parts
    ) or (not part.has_audio and part.source.stem.upper().startswith("DJI_"))


def _indexed_samples(stream, duration):
    """Only seek directly in simple indexed MOV/MP4 files without reordered frames."""
    codec = stream.codec_context
    if codec.name not in ("h264", "hevc") or codec.has_b_frames or not codec.extradata:
        return []
    entries = [e for e in getattr(stream, "index_entries", ()) if e.is_keyframe]
    if not entries or any(e.pos < 0 or not 0 < e.size < 32 * 1024**2 for e in entries):
        return []
    times = [(e.timestamp - (stream.start_time or 0)) * float(stream.time_base) for e in entries]
    if times[0] < 0 or times[0] > 0.1 or duration - times[-1] > 0.6 or times[-1] >= duration:
        return []
    if any(not 0 < b - a <= 0.6 for a, b in zip(times, times[1:])):
        return []
    return list(zip(times, entries))


def sample_frames(path, duration):
    """Sample by presentation time, using indexed keyframes when they are close enough."""
    with av.open(str(path)) as media:
        stream = media.streams.video[0]
        entries = _indexed_samples(stream, duration) if "mov" in media.format.name else []
        if entries:
            # Read just the indexed pictures across the NAS. Decoding every 4K frame
            # would transfer the entire recording for a few measurements a second.
            context = av.CodecContext.create(stream.codec_context.name, "r")
            context.extradata = stream.codec_context.extradata
            context.thread_count = 2
            context.thread_type = "FRAME"
            with path.open("rb") as source:
                count = 0
                for _, entry in entries:
                    data = os.pread(source.fileno(), entry.size, entry.pos)
                    if len(data) != entry.size:
                        raise ValueError(f"Incomplete video sample in {path}")
                    for frame in context.decode(av.Packet(data)):
                        yield entries[count][0], frame
                        count += 1
                for frame in context.decode(None):
                    yield entries[count][0], frame
                    count += 1
                if count != len(entries):
                    raise ValueError(f"Missing indexed pictures in {path}")
            return

        stream.thread_count = 4
        start = (stream.start_time or 0) * float(stream.time_base)
        last = None
        for frame in media.decode(stream):
            if frame.time is None:
                continue
            time = frame.time - start
            if time >= 0 and (last is None or time - last >= 0.24):
                yield time, frame
                last = time
        if last is None or duration - last > 1:
            raise ValueError(f"Incomplete video in {path}")


def _pitch_visible(frame):
    # Two pale structures can resemble goals during take-off or a street scene.
    # An explicit region lets the user analyse other surfaces and monochrome video.
    rgb = frame.to_ndarray(format="rgb24", width=64, height=36).astype(np.int16)
    red, green, blue = cv2.split(rgb)
    return np.mean((green > red + 3) & (green > blue + 5)) >= 0.25


def _nets(gray, regions):
    """Find bright elongated nets, returning their profiles in units of goal width."""
    h, w = gray.shape
    threshold = np.clip(np.median(gray[::20, ::20]) + 55, 150, 210)
    bright = cv2.threshold(cv2.blur(gray, (3, 3)), threshold, 255, cv2.THRESH_BINARY)[1]
    contours, _ = cv2.findContours(bright, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    ends = {}
    for contour in contours:
        x, y, width, height = cv2.boundingRect(contour)
        length = max(width, height)
        if length < max(32, 0.055 * min(h, w)) or not 0.07 < min(width, height) / length < 0.55:
            continue
        if cv2.contourArea(contour) < width * height * 0.08:
            continue
        cx, cy = x + width / 2, y + height / 2
        if regions and not any(u <= cx / w <= u + a and v <= cy / h <= v + b for u, v, a, b in regions):
            continue
        horizontal = width > height
        end = ("top" if cy < h / 2 else "bottom") if horizontal else ("left" if cx < w / 2 else "right")
        if end in ends and ends[end][2] >= length:
            continue
        mask = np.zeros((height, width), np.uint8)
        cv2.drawContours(mask, [contour], 0, 255, cv2.FILLED, offset=(-x, -y))
        if horizontal:
            mask = mask.T
        if end in ("bottom", "right"):
            mask = mask[:, ::-1]
        # Measure from the back of the net towards the field. Binning smooths mesh holes.
        edge = mask.argmax(axis=1).astype(np.float32)
        profile = cv2.resize(edge[:, None], (1, 28), interpolation=cv2.INTER_AREA).ravel()
        ends[end] = (cx, cy, length, *(-100 * profile / length))

    if regions:
        return ends
    # Without a supplied goal region, require two similarly sized nets across the pitch.
    for first, second, axis, extent in [("left", "right", 0, w), ("top", "bottom", 1, h)]:
        if first not in ends or second not in ends:
            continue
        a, b = ends[first], ends[second]
        if (
            b[axis] - a[axis] > extent * 0.4
            and abs(b[1 - axis] - a[1 - axis]) < 2 * a[2]
            and 0.65 < a[2] / b[2] < 1.55
        ):
            return {first: a, second: b}
    return {}


def net_moved(before, after):
    """Compare net profiles in two overhead frames, allowing a small camera drift."""
    a, b = _nets(before, []), _nets(after, [])
    for side in a.keys() & b.keys():
        x, y, length, *profile = a[side]
        u, v, width, *other = b[side]
        if np.hypot(x - u, y - v) > length * 0.15 or abs(length - width) > length * 0.08:
            continue
        change = np.subtract(profile, other)
        if np.max(np.abs(change - np.median(change))) > 5:
            return True
    return False


def _peaks(side, rows):
    if len(rows) < 7:
        return [], []
    times, x, y, length, *edge = np.asarray(rows).T
    # Ignore sudden turns, cuts and periods when either post leaves the shot.
    breaks = (np.diff(times) > 0.8) | (np.hypot(np.diff(x), np.diff(y)) > length[:-1] * 0.15)
    breaks |= np.abs(np.diff(length)) > length[:-1] * 0.08
    stable = np.zeros(len(times), dtype=bool)
    stable[3:-3] = ~np.lib.stride_tricks.sliding_window_view(breaks, 6).any(axis=1)
    curve = np.array(edge)
    delta = curve - median_filter(curve, size=(1, 19), mode="nearest")
    # Registration removes translation, including a changing bounding box as the net bends.
    delta -= np.median(delta, axis=0)
    flex = ((delta[1:] + delta[:-1]) / 2).max(axis=0)
    flex[~stable] = 0
    neighbour = np.maximum(np.r_[0, flex[:-1]], np.r_[flex[1:], 0])
    scores = 2 * flex + np.minimum(flex, neighbour)
    peaks = [
        {
            "time": round(float(times[i]), 3),
            "score": round(float(scores[i]), 2),
            "reason": f"Overhead view, {side} net moved",
            "cues": {"net deflection": round(float(flex[i]), 2)},
        }
        for i in np.flatnonzero((scores > 0) & (scores == maximum_filter1d(scores, 9)))
    ]
    return peaks, times[stable]


def scan(path, duration, regions, faces=None, progress=None):
    tracks = {}
    samples = 0
    cv2.setNumThreads(1)
    try:
        for time, frame in sample_frames(path, duration):
            samples += 1
            if progress is not None:
                progress(time)
            scale = min(1, 1920 / max(frame.width, frame.height))
            gray = frame.to_ndarray(
                format="gray", width=round(frame.width * scale), height=round(frame.height * scale)
            )
            if faces is not None:
                ratio = 320 / max(gray.shape)
                faces.sample(cv2.resize(gray, None, fx=ratio, fy=ratio), time)
            nets = _nets(gray, regions)
            if nets and not regions and not _pitch_visible(frame):
                continue
            for end, values in nets.items():
                tracks.setdefault(end, []).append((time, *values))
    except av.FFmpegError as exc:
        raise ValueError(f"Cannot decode aerial footage {path.name}: {exc}") from exc
    if not samples:
        raise ValueError(f"No frames in {path}")
    events = []
    covered = set()
    for side, rows in tracks.items():
        peaks, times = _peaks(side, rows)
        events.extend(peaks)
        covered.update(times)
    return events, len(covered) / samples
