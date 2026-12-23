"""Align independently started recordings to a reference camera using shared pitch sounds."""

from __future__ import annotations

import hashlib
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

import av
import cv2
import numpy as np
from scipy import fft, signal
from scipy.ndimage import uniform_filter1d

# One short spectrum every ~150 ms. Use the same time base for native 48 kHz
# camera packets and the 12 kHz mix produced by FFmpeg.
STEP = 7
DT = 256 * STEP / 12000
WINDOW = 132


def video_id(path):
    """Find remuxes even if the audio codec, name or container changed."""
    with av.open(str(path)) as movie, path.open("rb") as source:
        v = movie.streams.video[0]
        entries = getattr(v, "index_entries", ())
        if v.frames < 5 or len(entries) != v.frames or "mov" not in movie.format.name:
            return None
        samples = []
        for i in np.linspace(0, v.frames - 1, 9, dtype=int):
            entry = entries[int(i)]
            if not 0 < entry.size < 32 * 1024**2 or entry.pos < 0:
                return None
            data = os.pread(source.fileno(), entry.size, entry.pos)
            if len(data) != entry.size:
                return None
            samples.append(data)
        return v.frames, v.width, v.height, hashlib.sha256(b"".join(samples)).digest()


def spectrum(samples):
    win = np.hanning(samples.shape[1]).astype("f")
    return np.abs(fft.rfft(samples.astype("f") * win, axis=1)[:, :126])


def audio(path, start=0, duration=None):
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", str(start), "-i", str(path)]
    if duration is not None:
        cmd += ["-t", str(duration)]
    cmd += ["-map", "0:a:0", "-ac", "1", "-ar", "12000", "-f", "s16le", "-"]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        blocks = []
        while data := proc.stdout.read(512 * 4096):
            frames = np.frombuffer(data[: len(data) // 512 * 512], "<i2").reshape(-1, 256)
            if len(frames):
                blocks.append(spectrum(frames))
        if proc.wait() or not blocks:
            raise ValueError(f"Unable to read sound from {path.name}")
    return np.vstack(blocks)


def fingerprint(powers, dense=False):
    # Suppress steady wind, broad volume changes, and microphone equalisation.
    x = 20 * np.log10(powers[:, 6:114] + 1)
    x -= np.median(x[::10], axis=0)
    x -= np.median(x, axis=1, keepdims=True) * 0.82
    x = np.clip(x.reshape(len(x), 36, 3).max(axis=2) - 10, 0, 35)
    if dense:
        x = uniform_filter1d(x, STEP * 2, axis=0)[::STEP]
    x -= uniform_filter1d(x, 13, axis=0)
    return x / np.maximum(np.std(x, axis=0), 0.2)


class Reference:
    def __init__(self, features):
        self.features = features
        self.transforms = {}

    def match(self, other, *, labelled_clip=False):
        """Reject ambiguous offsets and unrelated audio, including silence."""
        x, y = self.features, other
        # Short, deliberately labelled excerpts need a stronger, unique match.
        minimum, strength, ratio = (8, 12, 1.8) if labelled_clip else (25, 8, 1.35)
        if min(len(x), len(y)) * DT < minimum or min(x.std(), y.std()) < 0.15:
            return None
        size = len(x) + len(y) - 1
        n = fft.next_fast_len(size)
        transform = self.transforms.get(n)
        if transform is None:
            # Bound memory when many different recording lengths are supplied.
            if len(self.transforms) >= 2:
                self.transforms.clear()
            transform = fft.rfft(x, n, axis=0)
            self.transforms[n] = transform
        corr = fft.irfft((transform * fft.rfft(y[::-1], n, axis=0)).sum(axis=1), n)[:size]
        lag = signal.correlation_lags(len(x), len(y))
        ok = (lag > -len(y) * 0.55) & (lag < len(x) - len(y) * 0.45)
        corr, lag = corr[ok], lag[ok]
        if len(corr) < 2:
            return None
        best = int(corr.argmax())
        rivals = corr[np.abs(lag - lag[best]) * DT > 2]
        spread = max(float(corr.std()), 1e-6)
        if corr[best] < strength * spread or not len(rivals) or corr[best] < ratio * rivals.max():
            return None
        # Interpolate the peak between sample times.
        shift = 0
        if 0 < best < len(corr) - 1:
            a, b, c = corr[best - 1 : best + 2]
            if 2 * b > a + c:
                shift = float((c - a) / (2 * (2 * b - a - c)))
        return float(lag[best] + shift) * DT


def _sample(source, stream, start, length):
    # Read sparse PCM packets directly from GoPro MOV files. This avoids
    # transferring gigabytes of interleaved 4K video for a few audio samples.
    entries = getattr(stream, "index_entries", ())
    codec = stream.codec_context
    if (
        codec.name == "pcm_s16le"
        and codec.sample_rate == 48000
        and codec.channels == 2
        and stream.time_base
        and stream.start_time == 0
        and len(entries) > 0
        and len(entries) * 1024 == stream.frames
    ):
        i = round(start * 48000 / 1024)
        indices = range(i, min(i + round(length * 48000 / 1024), len(entries)), STEP)
        samples = np.empty((len(indices), 1024), np.float32)
        for j, index in enumerate(indices):
            entry = entries[index]
            if (
                entry.size != 4096
                or entry.pos < 0
                or abs(float(entry.timestamp * stream.time_base) - index * 1024 / 48000) > 0.001
            ):
                break
            data = os.pread(source.fileno(), 4096, entry.pos)
            if len(data) != 4096:
                raise ValueError("Incomplete audio packet")
            samples[j] = np.frombuffer(data, "<i2").reshape(-1, 2).mean(axis=1)
        else:
            return i * 1024 / 48000, fingerprint(spectrum(samples))
    return start, fingerprint(audio(Path(source.name), start, length), dense=True)


@dataclass
class Span:
    """A continuous range of source seconds and its matching reference seconds."""

    start: float
    end: float
    first: float
    last: float

    def local(self, time):
        if self.first <= time < self.last:
            return self.start + (time - self.first) * (self.end - self.start) / (self.last - self.first)

    def reference(self, time):
        if self.start <= time < self.end:
            return self.first + (time - self.start) * (self.last - self.first) / (self.end - self.start)


def spans(points, duration, window):
    """Separate cuts instead of interpolating through missing chapters."""
    runs = []
    for t, offset in sorted(points):
        if offset is None:
            continue
        if (
            not runs
            or abs(runs[-1][-1][1] - offset) > 1.25
            or t - runs[-1][-1][0] > max(3 * window, 360)
        ):
            runs.append([])
        runs[-1].append((t, offset))
    result = []
    for run in runs:
        t, delta = np.array(run).T
        margin = window * 0.5
        left = max(0.0, float(t[0] - margin))
        right = min(duration, float(t[-1] + margin))
        # Robust drift estimate. A jump in offset requires its own segment.
        drift = 0
        if len(run) >= 2 and t[-1] - t[0] > 300:
            drift = float(np.clip(np.polyfit(t, delta, 1)[0], -0.00025, 0.00025))
        offset = float(np.median(delta - drift * t))
        result.append(Span(left, right, left * (1 + drift) + offset, right * (1 + drift) + offset))
    return result


# Half-time can leave a camera with nothing to match for ten minutes while it keeps recording.
BRIDGE = 900


def continuous_sections(sections):
    """Bridge quiet spells only when two sustained matches agree on the clock."""
    kept = []
    for current in sections:
        if kept:
            previous = kept[-1]
            gap = current.start - previous.end
            error = (current.first - previous.last) - gap
            established = previous.end - previous.start > 2 * WINDOW
            if (
                established
                and current.end - current.start <= WINDOW + 0.01
                and current.first < previous.last
            ):
                # A lone correlation reversing the clock can be a repeated noise.
                continue
            if (
                established
                and current.end - current.start > 2 * WINDOW
                and 0 <= gap <= BRIDGE
                and abs(error) < 0.4
            ):
                kept[-1] = Span(previous.start, current.end, previous.first, current.last)
                continue
        kept.append(current)
    return kept


def align(path, duration, reference, progress=lambda _: None):
    """Sample across the whole match. Take closer readings around time jumps."""
    window = min(WINDOW, duration)
    if window < 25:
        return []
    points = {}
    with av.open(str(path)) as movie, path.open("rb") as source:
        if not movie.streams.audio:
            return []
        stream = movie.streams.audio[0]
        if hasattr(os, "posix_fadvise"):
            os.posix_fadvise(source.fileno(), 0, 0, os.POSIX_FADV_RANDOM)

        def measure(start):
            start = round(float(start), 4)
            if start not in points:
                progress(f"Matching {path.name} at {int(start // 60)}m {int(start % 60):02}s")
                local, features = _sample(source, stream, start, window)
                target = reference.match(features)
                points[start] = None if target is None else target - local

        return sample_offsets(duration, window, points, measure)


def align_features(features, duration, reference):
    """Compare cached spectra when there may be several independent sets of cameras."""
    window = min(WINDOW, duration)
    if window < 25:
        return []
    points = {}

    def measure(start):
        i = round(start / DT)
        target = reference.match(features[i : i + round(window / DT)])
        points[start] = None if target is None else target - i * DT

    return sample_offsets(duration, window, points, measure)


def sample_offsets(duration, window, points, measure):
    count = 1 + int(np.ceil((duration - window) / 300))
    for start in np.linspace(0, duration - window, count):
        measure(start)
    for (a, x), (b, y) in zip(list(points.items()), list(points.items())[1:]):
        if b - a > window and (x is None or y is None or abs(x - y) > 1.25):
            measure((a + b) / 2)
    return spans([(t + window / 2, offset) for t, offset in points.items()], duration, window)


def spot_contrast(gray, x, y, slope):
    """Look for a bright compact spot near the middle of a detected chalk line."""
    h, w = gray.shape
    yy = np.arange(int(h * 0.43), int(h * 0.61))
    xx = (x + (yy - y) * slope).astype(int)
    # Only a narrow strip is needed. Compare the spot with the chalk above and below.
    strip = gray[yy[:, None], np.clip(xx[:, None] + np.arange(-4, 6), 0, w - 1)]
    peak = strip.max(axis=1).astype(float)
    bright = np.minimum(peak[:-1], peak[1:])
    surroundings = np.maximum(peak[:-8], peak[8:])
    white = max(189, np.median(peak) + 20)
    return np.minimum(bright[4:-3] - white, peak[4:-4] - surroundings - 12).max() > 4


def halfway(gray):
    """Look for a near-vertical halfway line running from midfield to the near touchline."""
    h, w = gray.shape
    diff = cv2.subtract(gray, cv2.blur(gray, (15, 3)))
    diff[: int(h * 0.44)] = 0
    lines = cv2.HoughLinesP(
        (diff > 24).astype("uint8"), 1, np.pi / 180, 35, minLineLength=int(h * 0.20), maxLineGap=12
    )
    if lines is None:
        return 0.0, False
    strength = 0.0
    spot = False
    for x, y, u, v in lines[:, 0]:
        if abs(y - v) < h * 0.19 or max(y, v) < h * 0.73:
            continue
        slope = (u - x) / (v - y)
        center = (x + (h * 0.54 - y) * slope) / w
        if abs(slope) < 0.5 and 0.28 < center < 0.72:
            spot = spot or spot_contrast(gray, x, y, slope)
            strength = max(strength, min(1.0, abs(y - v) / (h * 0.32)))
    return strength, spot


def picture_signals(path):
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-threads",
        "4",
        "-skip_frame",
        "nokey",
        "-i",
        str(path),
        "-map",
        "0:v:0",
        "-filter_threads",
        "1",
        "-vf",
        "fps=1,scale=512:288,format=gray",
        "-f",
        "rawvideo",
        "-",
    ]
    values = []
    prev = None
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        while data := proc.stdout.read(512 * 288):
            gray = np.frombuffer(data, "uint8").reshape(288, 512)
            small = cv2.resize(gray, (160, 90), interpolation=cv2.INTER_AREA)
            motion = 0 if prev is None else (cv2.absdiff(small, prev)[22:62] > 19).mean()
            line, spot = halfway(gray)
            values.append((line, motion, spot))
            prev = small
        if proc.wait() or not values:
            raise ValueError("Could not inspect the midfield camera")
    return np.asarray(values)


def starts(powers, pictures):
    """Rank whistle-like sounds near a sustained midfield view followed by play."""
    if len(pictures) < 20:
        return [], []
    # Spectral contrast rejects wind or general crowd noise.
    db = 20 * np.log10(powers[:, 20:106] + 1)
    db -= np.median(db[::50], axis=0)
    db -= np.median(db, axis=1, keepdims=True) * 0.88
    tones = uniform_filter1d(db[:, 18:77], 10, axis=0)
    whistle = uniform_filter1d(tones, 4, axis=1).max(axis=1)
    line, motion = pictures[:, :2].T

    def mean(x, a, b):
        p = np.r_[0, np.cumsum(x)]
        t = np.arange(len(x))
        return (p[np.clip(t + b, 0, len(x))] - p[np.clip(t + a, 0, len(x))]) / (b - a)

    midfield = (mean(line, -34, 0) + mean(line, -13, 0)) * 0.5
    leave = mean(line, 3, 17)
    change = mean(motion, 1, 6) - mean(motion, -7, 0)
    evidence = (
        midfield
        + 0.32 * mean(line, -120, 0)
        + 0.46 * (midfield - leave)
        + np.clip(change * 1.4, -0.18, 0.18)
    )
    options = []
    for i in signal.find_peaks(whistle, distance=round(3 * 12000 / 256), height=15)[0]:
        second = i * 256 / 12000
        j = int(second)
        if j >= len(midfield) or midfield[j] < 0.5:
            continue
        score = evidence[j] + min(0.50, (whistle[i] - 14) / 30)
        if score > 1:
            # Allow a short reaction time between whistle and first touch.
            options.append((float(score), round(float(second + 0.45), 1)))
    duration = len(pictures)
    groups = [(0, duration * 0.24)]
    if duration >= 12 * 60:
        groups.append((duration * 0.39, duration * 0.61))
    kickoffs = []
    for lo, hi in groups:
        best = max(((score, t) for score, t in options if lo <= t <= hi), default=None)
        if best and best[0] >= 1.15:
            kickoffs.append(best[1])
    return kickoffs, sorted(options, reverse=True)


def suggestions(powers, pictures, kickoffs):
    """Shortlist crowd reactions when play comes back to midfield. Never confirm a goal."""
    step = 256 / 12000
    level = 20 * np.log10(1 + powers[:, 7:65]).mean(axis=1)
    voice = uniform_filter1d(level, round(1.3 / step))
    rise = voice - uniform_filter1d(voice, round(60 / step))
    # Look for a return to midfield with a possible ball on the line. Multiple
    # samples help reject passing boots, kit or a one-frame reflection. On wider
    # or darker views we can still fall back to the line alone.
    line, _, spot = pictures.T
    sustained = uniform_filter1d(spot, 7)
    reliable = sustained.max() > 0.5
    restart = sustained if reliable else uniform_filter1d(line, 12)
    peaks = signal.find_peaks(rise, distance=round(10 / step), height=5)[0]
    ranked = []
    for i in peaks:
        sec = int(i * step)
        if kickoffs and (sec < kickoffs[0] or any(0 <= k - sec < 110 for k in kickoffs)):
            continue
        if sec + 25 >= len(line):
            continue
        later = restart[sec + 16 : sec + 70]
        if later.max() < 0.5:
            continue
        # A quick reset after an attack is a stronger cue than play wandering
        # back to the centre a minute later. Prefer reactions away from midfield.
        delay = 16 + np.arange(len(later))
        weight = later * np.exp(-np.abs(delay - 35) / 45)
        reset = sec + int(delay[weight.argmax()])
        near = line[max(0, sec - 4) : sec + 7].mean()
        after = line[sec + 1 : sec + 13].mean()
        score = float(rise[i] + 18 * weight.max() - 7 * near - 5 * after)
        if score > 12:
            ranked.append((score, round(max(0.0, float(i * step - 1.3)), 1), reset))
    selected = []
    for _, time, reset in sorted(ranked, reverse=True):
        if all(abs(time - t) > 25 and abs(reset - r) > 12 for t, r in selected):
            selected.append((time, reset))
        if len(selected) >= 8:
            break
    return sorted(t for t, _ in selected)
