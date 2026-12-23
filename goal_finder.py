#!/usr/bin/env python3
"""Local football review. Read footage with FFmpeg, rank possible goals, review against the originals."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import subprocess as sp
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from fractions import Fraction
from itertools import groupby
from pathlib import Path

import numpy as np
from scipy.ndimage import maximum_filter1d, median_filter, uniform_filter1d

import aerial
import footage
import goal_visibility
import slow_motion
from collision import Cancelled, Conflicts, check_destination, output_dir
from folders import VIDEO, clips_folder, excluded, is_highlight_export

FPS = 10
COLS, ROWS, CELL = 16, 9, 20
W, H = COLS * CELL, ROWS * CELL
AUDIO_HZ = 12000


def probe(path, *, info=None):
    raw = sp.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,start_time,duration,avg_frame_rate,r_frame_rate:format=duration:"
            "stream_tags=com.android.capture.fps,capture_fps:format_tags=com.android.capture.fps,capture_fps",
            "-of",
            "json",
            str(path),
        ]
    )
    meta = json.loads(raw)
    video = next((s for s in meta["streams"] if s["codec_type"] == "video"), None)
    if video is None:
        raise ValueError(f"No video stream in {path}")
    length = float(video.get("duration") or meta["format"]["duration"])
    if info is not None:
        tags = {**meta.get("format", {}).get("tags", {}), **video.get("tags", {})}
        info["fps"] = rate(video.get("avg_frame_rate")) or rate(video.get("r_frame_rate"))
        info["capture_fps"] = rate(tags.get("com.android.capture.fps") or tags.get("capture_fps"))
    return length, any(s["codec_type"] == "audio" for s in meta["streams"])


def rate(value):
    try:
        fps = float(Fraction(str(value)))
    except (ValueError, OverflowError, ZeroDivisionError):
        return None
    return fps if fps > 0 else None


def slow_name(path):
    """A merged file can lose the camera's capture metadata but keep its folder name."""
    return any(
        re.search(r"(?<![a-z0-9])slow?[ _-]*mo(?:tion)?(?![a-z])", name, re.I)
        for name in (path.stem, path.parent.name)
    )


NORMAL_GOAL = (9, 6)
SLOW_GOAL = (3.5, 1.5)


def chunks(path, args, size):
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-threads",
        "3",
        "-filter_threads",
        "1",
        "-i",
        str(path),
        *args,
        "pipe:1",
    ]
    with sp.Popen(cmd, stdout=sp.PIPE) as proc:
        while data := proc.stdout.read(size):
            yield data
        if proc.wait():
            raise RuntimeError(f"FFmpeg failed reading {path}")


def motion(path, observe=None, progress=None):
    """Per-tile foreground change, plus newly bright objects against darker backgrounds."""
    # Preserve face proportions in portrait and 4:3 recordings.
    scale = f"scale={W}:{H}:flags=fast_bilinear"
    if observe is not None:
        scale += f":force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2"
    args = [
        "-map",
        "0:v:0",
        "-vf",
        f"fps={FPS},{scale},format=gray",
        "-f",
        "rawvideo",
    ]
    previous = None
    series = []
    decoded = 0
    for buf in chunks(path, args, W * H * 40):
        frames = np.frombuffer(buf, np.uint8).reshape(-1, H, W)
        if observe is not None:
            observe(frames)
        if progress is not None:
            decoded += len(frames)
            progress(decoded / FPS)
        if previous is None:
            previous = frames[0]
        diff = np.diff(frames.astype(np.int16), axis=0, prepend=previous[None])
        previous = frames[-1].copy()

        def blocks(x):
            return x.reshape(len(x), ROWS, CELL, COLS, CELL).sum(axis=(2, 4), dtype=np.float32) / (
                CELL * CELL
            )

        bright = blocks((frames > 142) & (diff > 45))
        np.abs(diff, out=diff)
        diff -= 12
        np.clip(diff, 0, 90, out=diff)
        series.append(np.stack([blocks(diff), bright], axis=1))
    if not series:
        raise ValueError(f"No frames in {path}")
    return np.concatenate(series)


def sound(path):
    """Use frequency bands to distinguish voices from wind, isolated kicks and microphone knocks."""
    size = AUDIO_HZ // FPS
    groups = []
    args = ["-map", "0:a:0", "-ac", "1", "-ar", str(AUDIO_HZ), "-f", "s16le"]
    window = np.hanning(size).astype(np.float32)
    for buf in chunks(path, args, size * 2 * 200):
        raw = np.frombuffer(buf, dtype="<i2")
        frames = raw[: len(raw) // size * size].reshape(-1, size)
        power = np.abs(np.fft.rfft(frames * window)) ** 2
        bands = [(60, 350), (350, 800), (800, 1700), (1700, 3300), (3300, 5500)]
        groups.append(
            np.stack(
                [10 * np.log10(1 + power[:, lo // FPS : hi // FPS].mean(axis=1)) for lo, hi in bands],
                axis=1,
            )
        )
    return np.concatenate(groups) if groups else np.empty((0, 5))


def features(path, observe=None, progress=None):
    length, audio = probe(path)
    m = motion(path, observe, progress)
    a = sound(path) if audio else np.empty((0, 5))
    if len(a) < len(m):
        a = np.pad(a, ((0, len(m) - len(a)), (0, 0)))
    return m, a[: len(m)], length


@dataclass
class Part:
    source: Path
    scan: Path
    duration: float
    start: float = 0
    key: str = ""
    has_audio: bool = False
    net_coverage: float | None = None
    fps: float | None = None
    capture_fps: float | None = None

    @property
    def slow_motion(self):
        # High playback rates by themselves say nothing about elapsed match time.
        return slow_name(self.source) or bool(
            self.fps and self.capture_fps and self.capture_fps >= 1.5 * self.fps
        )


def sequence(path):
    """Group only recognised chapter sequences. Keep independent cameras apart."""
    name = path.stem.upper()
    match = re.fullmatch(r"(GOPR|GP\d\d|G[HX]\d\d|FILE|FI\d\d)(\d{4})", name)
    if match:
        tag, take = match.groups()
        family = "GP" if tag == "GOPR" else tag[:2]
        chapter = 0 if tag in ("GOPR", "FILE") else int(tag[2:])
        return (str(path.parent), family + take), chapter
    return (str(path.parent), path.name), 0


def natural(name):
    return tuple((0, int(x)) if x.isdigit() else (1, x.lower()) for x in re.split(r"(\d+)", str(name)))


def discover(root, output, join=False, *, recursive=True):
    if not root.exists():
        raise ValueError(f"No such input: {root}")
    entries = (root.rglob("*") if recursive else root.iterdir()) if root.is_dir() else [root]
    paths = []
    for path in entries:
        if (
            path.suffix.lower() not in VIDEO
            or not path.is_file()
            or path.is_symlink()
            or output in path.parents
        ):
            continue
        if root.is_dir() and (
            is_highlight_export(path.name)
            or any(excluded(name) for name in path.relative_to(root).parts)
            or (path.parent / ".goal-cache").is_dir()
            or (
                path.parent.name in {"clips", "previews"}
                and (path.parent.parent / ".goal-cache").is_dir()
            )
        ):
            continue
        paths.append(path)
    regular = [p for p in paths if p.suffix.lower() != ".lrv"]
    copies = {p.with_suffix("").as_posix().lower() for p in regular}

    def paired(p):
        name = p.with_suffix("").as_posix().lower()
        return name in copies or (
            p.stem.upper().startswith("GL")
            and any(str(p.with_name(tag + p.stem[2:])).lower() in copies for tag in ["GH", "GX"])
        )

    originals = regular + [p for p in paths if p.suffix.lower() == ".lrv" and not paired(p)]
    if not originals:
        raise ValueError(f"No videos found in {root}. Use a separate output directory.")
    ordered = sorted(originals, key=lambda p: (natural(sequence(p)[0]), sequence(p)[1]))
    if join:
        return [ordered]
    groups = []
    for key, group in groupby(ordered, lambda p: sequence(p)[0]):
        prev = None
        for p in group:
            number = sequence(p)[1]
            if prev is None or number != prev + 1:
                groups.append([])
            groups[-1].append(p)
            prev = number
    return groups


def fingerprint(path):
    s = path.stat()
    return (str(path), s.st_size, s.st_mtime_ns)


def digest(value):
    return hashlib.sha256(repr(value).encode()).hexdigest()[:20]


def describe(p, allow_proxy=True):
    info = {}
    duration, audio = probe(p, info=info)
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError(f"Invalid duration for {p}")
    scan = p
    if allow_proxy and p.suffix.lower() != ".lrv":
        names = {p.stem.lower() + ".lrv"}
        if p.stem[:2].upper() in ("GH", "GX"):
            names.add("gl" + p.stem[2:].lower() + ".lrv")
        for candidate in p.parent.iterdir():
            if candidate.name.lower() not in names:
                continue
            try:
                secs, has_audio = probe(candidate)
                if abs(secs - duration) <= 0.25 and (not audio or has_audio):
                    scan = candidate
                    break
            except (sp.CalledProcessError, KeyError, StopIteration, ValueError):
                print(f"Ignoring unusable proxy {candidate}", file=sys.stderr)
    return Part(
        p,
        scan,
        duration,
        key=digest((fingerprint(p), fingerprint(scan), FPS, W, H, 2)),
        has_audio=audio,
        **info,
    )


def box(text):
    x, y, w, h = map(float, text.split(","))
    if not (0 <= x < x + w <= 1 and 0 <= y < y + h <= 1):
        raise ValueError("Expected fractional x,y,width,height within the frame")
    return x, y, w, h


def scoreboard(path, region, n):
    """Measure persistent changes in a fixed score graphic, excluding its clock."""
    x, y, w, h = region
    vf = f"fps=2,crop=max(2\\,iw*{w}):max(2\\,ih*{h}):iw*{x}:ih*{y},scale=96:32,format=gray"
    raw = b"".join(chunks(path, ["-map", "0:v:0", "-vf", vf, "-f", "rawvideo"], 96 * 32 * 256))
    tiles = np.frombuffer(raw, np.uint8).reshape(-1, 32 * 96).astype(np.int16)
    signal = np.zeros(n)
    # Wait for a stable state on each side of an update. Camera cuts and
    # rapidly changing backgrounds should not resemble a digit changing.
    for i in range(4, len(tiles) - 5):
        before, after = tiles[i - 4 : i - 1], tiles[i + 2 : i + 5]
        changed = np.abs(before[1] - after[1]) > 38
        stable = (np.ptp(before, axis=0) < 20) & (np.ptp(after, axis=0) < 20)
        ratio = (changed & stable).mean()
        if 0.004 < ratio < 0.38 and stable.mean() > 0.60:
            signal[min(i * FPS // 2, n - 1)] = min(12, 3 + 150 * ratio)
    return signal


def local_rise(values, floor):
    background = median_filter(values, size=20 * FPS + 1, mode="nearest")
    delta = values - background
    scale = max(floor, float(np.median(np.abs(delta))) * 1.48)
    return np.clip(delta / scale, 0, 10)


def peak_scores(data, audio, mode="auto", regions=(), overlay=None):
    """Return ten scores per second. Scores only order the queue, never award a goal."""
    motion, bright = data[:, 0], data[:, 1]
    # Local motion that stands out from the rest of a moving or panning view.
    baseline = np.median(motion, axis=(1, 2))
    foreground = np.maximum(0, motion - baseline[:, None, None])
    if regions:

        def window(rect):
            x, y, w, h = rect
            return foreground[
                :, int(y * ROWS) : math.ceil((y + h) * ROWS), int(x * COLS) : math.ceil((x + w) * COLS)
            ]

        activity = np.maximum.reduce([window(r).mean((1, 2)) for r in regions])
    else:
        activity = np.percentile(foreground, 94, axis=(1, 2))
    local = local_rise(uniform_filter1d(activity, 5), 0.7)
    # A sudden jolt of a goal-mounted camera changes several borders at once.
    edges = np.stack(
        [
            motion[:, 0].mean(1),
            motion[:, -1].mean(1),
            motion[:, :, :2].mean((1, 2)),
            motion[:, :, -2:].mean((1, 2)),
        ]
    )
    shock = np.sort(edges, axis=0)[-2]
    net = local_rise(shock, 1.6)
    flashes = local_rise(bright.mean((1, 2)), 0.003)
    # Align a sustained mid-frequency rise with the action just before it.
    voices = uniform_filter1d(audio[:, 1:4].mean(1), size=13, mode="nearest")
    reaction = maximum_filter1d(local_rise(voices, 2.8), 21, origin=-10)
    impact = maximum_filter1d(local_rise(audio[:, 0], 6), 5)
    nearby = maximum_filter1d(local, 11)
    wide = 1.55 * reaction + 0.7 * nearby + 0.35 * local + 0.18 * impact
    behind = 1.5 * net + 0.35 * flashes + 0.35 * reaction + 0.4 * impact + 0.25 * nearby
    scores = {"net": behind, "wide": wide, "auto": np.maximum(behind, wide)}[mode]
    if overlay is not None:
        scores = scores + 2 * overlay
    cues = {"frame shake": net, "local movement": local, "audio rise": reaction, "impact sound": impact}
    if overlay is not None:
        cues["score graphic changed"] = overlay
    return scores, cues


def audio_offset(first, other):
    """Estimate the start of the other camera in the first camera's clock."""
    from scipy.signal import correlate, correlation_lags

    def onsets(a):
        # Mid-range transients carry whistles, claps and kicks even across microphones.
        energy = a[:, 1:4].mean(axis=1).astype(float)
        change = np.diff(energy, prepend=energy[0])
        return np.clip(change - 2, 0, 25)

    x, y = onsets(first), onsets(other)
    needed = max(30 * FPS, min(len(x), len(y)) // 3)
    error = "No reliable shared audio. Supply --offsets or scan the cameras separately."
    if min(len(x), len(y)) < needed or min(x.std(), y.std()) < 0.4:
        raise ValueError(error)
    # Use Pearson correlation over the actual overlap for each lag. A raw dot
    # product would bias the estimate towards equally long recordings.
    lags = correlation_lags(len(x), len(y))
    left, right = np.maximum(0, lags), np.maximum(0, -lags)
    n = np.minimum(len(x) - left, len(y) - right)
    usable = n >= needed
    dot = correlate(x, y, method="fft")[usable]
    lags, left, right, n = (v[usable] for v in (lags, left, right, n))

    def partial(a, start):
        prefix = np.concatenate(([0], np.cumsum(a)))
        return prefix[start + n] - prefix[start]

    sx, sy = partial(x, left), partial(y, right)
    xx = partial(x * x, left) - sx * sx / n
    yy = partial(y * y, right) - sy * sy / n
    corr = (dot - sx * sy / n) / np.sqrt(np.maximum(xx * yy, 1e-8))
    best = int(corr.argmax())
    rivals = corr[np.abs(lags - lags[best]) > FPS]
    if corr[best] < 0.32 or (rivals.size and corr[best] - rivals.max() < 0.09):
        raise ValueError(error)
    return int(lags[best]) / FPS


def align(tracks, out):
    def audio_for(parts):
        arrays = []
        for p in parts:
            with np.load(out / ".goal-cache" / f"{p.key}.npz") as data:
                arrays.append(data["a"])
        return np.concatenate(arrays)

    reference = audio_for(tracks[0])
    for i, parts in enumerate(tracks[1:], 2):
        offset = audio_offset(reference, audio_for(parts))
        print(f"Camera {i} starts at {offset:+.1f} seconds relative to camera 1")
        for p in parts:
            p.start += offset


def scan_aerial(part, args, faces, progress):
    # Flight footage needs enough resolution to distinguish the net from the posts.
    # Store only measurements and sample times. Changing the cutoff reuses the scan.
    key = digest(("aerial-2", part.key, args.roi, faces is not None))
    cache = args.out / ".goal-cache" / f"{key}.json"
    if cache.exists():
        result = json.loads(cache.read_text())
        if faces is not None:
            faces.hits.extend(result["faces"])
    else:
        print(f"Checking nets from above in {part.source.name}", flush=True)
        peaks, coverage = aerial.scan(part.source, part.duration, args.roi, faces, progress)
        result = dict(peaks=peaks, coverage=coverage, faces=faces.hits if faces is not None else [])
        with tempfile.NamedTemporaryFile("w", dir=cache.parent, delete=False) as tmp:
            json.dump(result, tmp)
        Path(tmp.name).replace(cache)
    part.net_coverage = result["coverage"]
    print(
        f"{part.source.name} · Stable net view in {part.net_coverage:.1%} of aerial samples", flush=True
    )
    return [p for p in result["peaks"] if p["score"] >= args.minimum]


def scan_slow_motion(part, args, progress):
    cache = args.out / ".goal-cache" / f"{part.key}-flight1.json"
    if cache.is_file():
        hits = json.loads(cache.read_text())
    else:
        print(f"Checking slow-motion goalmouth action in {part.source.name}", flush=True)
        hits = slow_motion.scan(part.source, part.duration, progress)
        with tempfile.NamedTemporaryFile("w", dir=cache.parent, delete=False) as tmp:
            json.dump(hits, tmp)
        Path(tmp.name).replace(cache)
    return [hit for hit in hits if hit["score"] >= args.minimum]


def scan_part(part, args, faces=None, *, progress=None):
    if not args.scoreboard and aerial.use_drone(part, args.mode):
        return scan_aerial(part, args, faces, progress)
    flights = []
    if part.slow_motion and args.mode == "auto" and not args.scoreboard and not args.roi:
        # Keep the second pass visible in the progress list for scans with faces.
        report = progress
        if report is not None and faces is not None:

            def progress(t):
                report((part.duration + t) / 2)

            flights = scan_slow_motion(part, args, lambda t: report(t / 2))
        else:
            flights = scan_slow_motion(part, args, progress)
        # Run here still needs the full motion/face pass. Audio sync needs its feature cache.
        if flights and faces is None and not getattr(args, "sync_audio", False):
            return flights
    suffix = "-faces-3" if faces is not None else ""
    cache = args.out / ".goal-cache" / f"{part.key}{suffix}.npz"
    if cache.exists():
        with np.load(cache) as f:
            m, a = f["m"], f["a"]
            if faces is not None:
                faces.hits.extend(f["faces"].tolist())
    else:
        print(f"Scanning {part.source.name} via {part.scan.name}", flush=True)
        m, a, _ = features(part.scan, faces, progress)
        if abs(len(m) / FPS - part.duration) > 1:
            raise ValueError(f"Decoded length differs from metadata for {part.scan}")
        with tempfile.NamedTemporaryFile(dir=cache.parent, suffix=".npz", delete=False) as tmp:
            np.savez_compressed(tmp, m=m, a=a, faces=faces.hits if faces is not None else [])
        Path(tmp.name).replace(cache)
    graphic = scoreboard(part.scan, args.scoreboard, len(m)) if args.scoreboard else None
    scores, cues = peak_scores(m, a, args.mode, args.roi, graphic)
    # The reflected boundary in maximum_filter1d retains peaks on the final frames.
    peaks = np.flatnonzero((scores >= args.minimum) & (scores == maximum_filter1d(scores, 11)))
    events = []
    for i in peaks:
        time = int(i) / FPS
        reasons = [label for label, v in cues.items() if v[i] >= 2.5]
        events.append(
            {
                "time": time,
                "score": round(float(scores[i]), 2),
                "reason": ", ".join(reasons) or "combined movement and sound",
                "cues": {key: round(float(values[i]), 2) for key, values in cues.items()},
            }
        )
    return flights + events


def select(events, limit, gap):
    def priority(event):
        # A reaction or camera shake can outscore the ball and shift a tight cut past the shot.
        return "ball flight" not in event.get("cues", {}), -event["score"]

    kept = []
    for event in sorted(events, key=priority):
        if all(abs(event["time"] - other["time"]) >= gap for other in kept):
            kept.append(event)
        if len(kept) >= limit:
            break
    return kept


def clock(seconds, *, precise=False):
    units = 1000 if precise else 10
    whole, fraction = divmod(round(abs(seconds) * units), units)
    decimals = (f"{fraction:03}".rstrip("0") or "0") if precise else str(fraction)
    return f"{'-' if seconds < 0 else ''}{whole // 3600:02}:{whole // 60 % 60:02}:{whole % 60:02}.{decimals}"


def elapsed(value):
    t = 0
    for item in str(value).split(":"):
        t = 60 * t + float(item)
    if not math.isfinite(t) or t < 0:
        raise ValueError(f"Invalid elapsed time {value}")
    return t


def interval(value):
    lo, hi = map(elapsed, value.split("-"))
    if lo >= hi:
        raise ValueError("Skip ranges must be start-end")
    return lo, hi


def at(parts, time):
    return next((p for p in parts if p.start <= time < p.start + p.duration), None)


def trim_lengths(part, args):
    before, after = SLOW_GOAL if part.slow_motion else NORMAL_GOAL
    return (
        before if args.before is None else args.before,
        after if args.after is None else args.after,
    )


def clip_window(parts, time, args):
    """Include the lead-in from the previous GoPro chapter when needed."""
    before, after = trim_lengths(at(parts, time) or parts[0], args)
    start = max(parts[0].start, time - before)
    end = min(parts[-1].start + parts[-1].duration, time + after)
    cuts = [
        (p, max(start - p.start, 0), min(end, p.start + p.duration) - max(start, p.start))
        for p in parts
        if p.start < end and p.start + p.duration > start
    ]
    return cuts, time - start


def make_preview(parts, time, hd, args, *, goal):
    cuts, mark = clip_window(parts, time, args)
    if goal_visibility.cut_reason(cuts, mark, goal=goal):
        return None
    uid = digest(([(p.key, round(s, 4), round(d, 4)) for p, s, d in cuts], hd, 1))
    name = f"previews/{clock(time, precise=True).replace(':', '-')}-{uid}.mp4"
    out = args.out / name
    if not out.is_file() or not out.stat().st_size:
        tmp = out.with_suffix(".partial.mp4")
        encode_clip(cuts, hd, tmp)
        tmp.replace(out)
    return name, mark


def encode_clip(cuts, hd, tmp, comment=""):
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-filter_complex_threads", "2"]
    chain = []
    width, height = (1280, 720) if hd else (854, 480)
    for i, (p, ss, duration) in enumerate(cuts):
        src = p.source if hd else p.scan
        cmd += ["-threads", "3", "-ss", f"{ss:.6f}", "-t", f"{duration:.6f}", "-i", str(src)]
        chain.append(
            f"[{i}:v:0]setpts=PTS-STARTPTS,fps=30,scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p[v{i}]"
        )
        if probe(src)[1]:
            chain.append(
                f"[{i}:a:0]asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo,apad,atrim=duration={duration:.6f}[a{i}]"
            )
        else:
            chain.append(f"anullsrc=r=48000:cl=stereo:d={duration:.6f}[a{i}]")
    streams = "".join(f"[v{i}][a{i}]" for i in range(len(cuts)))
    chain.append(f"{streams}concat=n={len(cuts)}:v=1:a=1[v][a]")
    cmd += [
        "-filter_complex",
        ";".join(chain),
        "-map",
        "[v]",
        "-map",
        "[a]",
        "-c:v",
        "libx264",
        "-threads",
        "3",
        "-crf",
        "20" if hd else "23",
        "-preset",
        "veryfast",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-metadata",
        f"comment={comment}",
        "-movflags",
        "+faststart",
        str(tmp),
    ]
    sp.run(cmd, check=True)


@dataclass
class ClipInfo:
    metadata: dict
    video: dict
    audio: dict
    copyable: bool


def clip_info(path, start=0):
    """Inspect the first video packet, including any hidden MP4 pre-roll."""
    interval = f"{start:.6f}" if start else ""
    info = json.loads(
        sp.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-read_intervals",
                interval + "%+#32",
                "-show_entries",
                "stream=index,codec_type,codec_name,pix_fmt:packet=stream_index,flags,pts_time:"
                "format=duration,start_time:format_tags=comment",
                "-of",
                "json",
                str(path),
            ]
        )
    )
    streams = info.get("streams", [])
    video = next((s for s in streams if s["codec_type"] == "video"), {})
    audio = next((s for s in streams if s["codec_type"] == "audio"), {})
    packet = next((p for p in info.get("packets", []) if p["stream_index"] == video.get("index")), {})
    flags = packet.get("flags", "")
    usable = "K" in flags and "D" not in flags
    meta = info["format"]
    if start and "pts_time" in packet:
        # Avoid writing a large stream copy to the NAS just to discard it.
        usable &= abs(float(packet["pts_time"]) - float(meta.get("start_time", 0)) - start) < 0.001
    return ClipInfo(meta, video, audio, usable)


def check_goal(path, comment, length):
    info = clip_info(path)
    return (
        info.copyable
        and info.metadata.get("tags", {}).get("comment") == comment
        and abs(float(info.metadata["duration"]) - length) < 0.15
    )


def single_clip(cut, tmp, comment, allow_copy):
    """Copy clean cuts. For cuts between keyframes, encode at native size and timing."""
    part, start, length = cut
    info = clip_info(part.source, start if allow_copy else 0)

    def render(inputs, codecs):
        cmd = [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-y",
            *inputs,
            "-noautorotate",
            "-ss",
            f"{start:.6f}",
            "-i",
            str(part.source),
            "-t",
            f"{length:.6f}",
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-map_metadata",
            "-1",
            "-map_chapters",
            "-1",
            *codecs,
            "-metadata",
            f"comment={comment}",
            "-movflags",
            "+faststart",
            str(tmp),
        ]
        return sp.run(cmd).returncode == 0 and check_goal(tmp, comment, length)

    if allow_copy and info.copyable and render([], ["-c", "copy"]):
        return True

    # Decode audio too so a seek cannot leave hidden packets across the splice.
    sound = (
        ["-c:a", "pcm_s16le"]
        if info.audio.get("codec_name") == "pcm_s16le"
        else ["-c:a", "aac", "-b:a", "192k"]
    )
    timing = ["-fps_mode:v", "passthrough", "-enc_time_base:v", "demux"]
    if (
        info.video.get("codec_name") == "hevc"
        and info.video.get("pix_fmt") in {"yuv420p", "yuvj420p"}
        and Path("/dev/nvidia0").exists()
    ):
        # High-frame-rate 4K cameras can keep their HEVC format on NVIDIA systems.
        if render(
            ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"],
            [
                "-c:v",
                "hevc_nvenc",
                "-preset",
                "p5",
                "-rc",
                "vbr",
                "-cq",
                "14",
                "-b:v",
                "0",
                "-g",
                "120",
                "-tag:v",
                "hvc1",
                *timing,
                *sound,
            ],
        ):
            return True
    return render(
        ["-threads", "4"],
        ["-c:v", "libx264", "-threads:v", "6", "-preset", "veryfast", "-crf", "18", *timing, *sound],
    )


def goal_comment(cuts):
    key = digest([(fingerprint(p.source), round(ss, 5), round(d, 5)) for p, ss, d in cuts])
    return f"Goal Finder {key}"


def matches_goal(cuts, target):
    """Only reuse a complete clip made from these exact source files and cut points."""
    if target.is_symlink() or not target.is_file():
        return False
    try:
        return check_goal(target, goal_comment(cuts), sum(d for _, _, d in cuts))
    except (OSError, KeyError, ValueError, sp.CalledProcessError):
        return False


def write_goal(cuts, target, conflicts=None, *, allow_copy=True):
    """Stage and verify a new clip before honouring a replacement decision."""
    folder = target.parent
    length = sum(duration for _, _, duration in cuts)
    comment = goal_comment(cuts)
    previous = None
    if conflicts is not None:
        allowed, previous = conflicts.allow(cuts[0][0].source, target)
        if not allowed:
            return False
    elif target.exists():
        if not target.is_symlink() and check_goal(target, comment, length):
            return False
        raise ValueError(f"An unrelated or changed file exists at {target}. Keeping it untouched.")
    # Stage on the destination filesystem so incomplete clips never appear in the list.
    with tempfile.TemporaryDirectory(dir=folder, prefix=".export-") as work:
        tmp = Path(work) / "goal.mp4"
        if len(cuts) != 1 or not single_clip(cuts[0], tmp, comment, allow_copy):
            encode_clip(cuts, True, tmp, comment)
            if not check_goal(tmp, comment, length):
                raise ValueError(f"Could not verify {target.name}")
        check_destination(target, previous)
        tmp.replace(target)
    return True


def ask_terminal(source, target):
    print(f"Existing clip {target}\nSource {source}")
    answers = {"r": "replace", "a": "replace-all", "s": "skip", "k": "skip-all", "c": "cancel"}
    while True:
        answer = input("[R]eplace / Replace [A]ll / [S]kip / S[k]ip all / [C]ancel? ").lower().strip()
        if answer in answers:
            return answers[answer]


def export_goals(events, timelines, folder, args):
    """Write one standalone MP4 per reviewed goal from the first available camera."""
    goals = [event for event in events if event["status"] == "Goal"]
    if not goals:
        return
    conflicts = Conflicts(ask_terminal) if sys.stdin.isatty() else None
    for i, event in enumerate(goals, 1):
        time = event["seconds"]
        cameras = timelines[event["timeline"] - 1]
        reason = footage.SKIPPED
        for parts in cameras:
            if at(parts, time):
                cuts, marker = clip_window(parts, time, args)
                reason = goal_visibility.cut_reason(cuts, marker)
                if not reason:
                    break
        else:
            print(f"{reason} · {clock(time)}", flush=True)
            continue
        folder.parent.mkdir(parents=True, exist_ok=True)
        output_dir(folder.parent, folder.name)
        stamp = clock(time, precise=at(parts, time).slow_motion).replace(":", "-")
        target = folder / f"Goal {i:02d} - {stamp}.mp4"
        written = write_goal(cuts, target, conflicts)
        print(f"{'Exported' if written else 'Skipped'} {target.name}", flush=True)
    print(folder)


def write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def reviewed(detected, labels, cameras, tolerance):
    """Attach user decisions to detections. Also accept goals the scan missed."""
    pending = list(detected)
    rows = []
    for label in labels:
        time = float(label["seconds"])
        if label["status"] not in ("Goal", "Possible", "Dismissed", "Unreviewed"):
            raise ValueError(f"Invalid review status {label['status']}")
        if not any(at(parts, time) for parts in cameras):
            raise ValueError(f"Label outside recording at {time} seconds")
        anchor = float(label.get("detected") or time)
        event = min(pending, key=lambda e: abs(e["time"] - anchor), default=None)
        if event and abs(event["time"] - anchor) <= tolerance:
            pending.remove(event)
        else:
            event = {"score": None, "reason": "Added during review"}
        rows.append(dict(**event, seconds=time, status=label["status"], note=label.get("note", "")))
    for event in pending:
        rows.append(dict(**event, seconds=event["time"], status="Unreviewed", note=""))
    return sorted(rows, key=lambda r: r["seconds"])


def render(row, cameras, args):
    time = row["seconds"]
    views = []
    for i, parts in enumerate(cameras, 1):
        part = at(parts, time)
        if not part:
            continue
        local = round(time - part.start, 3)
        filename = part.source
        url = filename.as_uri()
        start = max(0, local - trim_lengths(part, args)[0])
        view = {
            "angle": i,
            "source": str(filename),
            "file": filename.name,
            "local": clock(local, precise=True),
            "local_seconds": local,
            "original": f"{url}#t={start:.3f}",
            "src": url,
            "mark": local,
            "start": start,
        }
        if args.clips != "none":
            hd = args.clips == "hd" or (args.clips == "auto" and row["status"] in ("Goal", "Possible"))
            preview = make_preview(parts, time, hd, args, goal=row["status"] in ("Goal", "Possible"))
            if preview is not None:
                clip, mark = preview
                view.update(src=clip, mark=round(mark, 3), start=0)
        views.append(view)
    return dict(**row, elapsed=clock(time, precise=True), views=views)


def reel(out, rows):
    paths = []
    for row in rows:
        if row["status"] == "Goal":
            # Unrelated views keep original file URLs for review only.
            for view in row["views"]:
                if view["src"].startswith("previews/"):
                    paths.append(view["src"])
                    break
    if not paths:
        print("No football clips for the reel. Skipping reel export.")
        return None
    # All preview filenames are generated locally with a fixed safe alphabet.
    listing = "".join(f"file '{p}'\n" for p in paths)
    (out / "reel.txt").write_text(listing, encoding="utf-8")
    sp.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-y",
            "-f",
            "concat",
            "-safe",
            "1",
            "-i",
            "reel.txt",
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            "goals.partial.mp4",
        ],
        cwd=out,
        check=True,
    )
    (out / "goals.partial.mp4").replace(out / "goals.mp4")
    return "goals.mp4"


def run(args):
    if args.mode == "drone" and args.scoreboard:
        raise ValueError("Use --mode wide or auto for a scoreboard scan")
    base = args.out.expanduser().resolve() if args.out else Path.cwd()
    args.out = base if args.out else base / "Goal Review"
    roots = [p.expanduser().resolve() for p in args.inputs] or [Path.cwd()]
    if args.goals_only and (not args.labels or args.clips == "none" or args.reel):
        raise ValueError(
            "--goals-only requires --labels and cannot be combined with --reel or --clips none"
        )
    if (
        not args.goals_only
        and args.out.exists()
        and any(args.out.iterdir())
        and not (args.out / ".goal-cache").is_dir()
    ):
        raise ValueError("Use an empty folder or an existing Goal Finder review folder")
    if args.out in roots or any(args.out in root.parents for root in roots):
        raise ValueError("Use a dedicated output folder separate from the inputs")
    groups = [discover(root, args.out, args.join) for root in roots]
    offsets = None
    if args.sync_audio:
        if len(roots) < 2 or any(len(g) != 1 for g in groups):
            raise ValueError("--sync-audio needs two or more inputs with one recording each")
        offsets = [0] * len(roots)
    if args.offsets is not None:
        offsets = list(map(float, args.offsets.split(",")))
        if (
            len(offsets) != len(roots)
            or any(len(g) != 1 for g in groups)
            or not all(map(math.isfinite, offsets))
        ):
            raise ValueError(
                "Use one offset per input and one recording per angle. Use --join for split clips."
            )
    files = [g for group in groups for g in group]
    paths = [p for group in files for p in group]
    if len(paths) != len(set(paths)):
        raise ValueError("Inputs overlap. Supply each recording once.")
    if not args.goals_only or args.sync_audio:
        (args.out / ".goal-cache").mkdir(parents=True, exist_ok=True)
    if not args.goals_only:
        (args.out / "previews").mkdir(exist_ok=True)
    labels = []
    if args.labels:
        with args.labels.open(encoding="utf-8-sig", newline="") as handle:
            labels = list(csv.DictReader(handle))
    with ThreadPoolExecutor(args.jobs) as pool:
        sources = dict(zip(paths, pool.map(lambda p: describe(p, not args.originals), paths)))
        tracks = []
        for i, group in enumerate(files):
            parts = [sources[p] for p in group]
            start = offsets[i] if offsets else 0
            for part in parts:
                part.start = start
                start += part.duration
            tracks.append(parts)
        timelines = [tracks] if offsets else [[t] for t in tracks]
        if any(int(label["timeline"]) not in range(1, len(timelines) + 1) for label in labels):
            raise ValueError("A label references an unknown timeline")
        print(f"Video files {len(paths)} · Timelines {len(timelines)}", flush=True)
        if args.goals_only and not args.sync_audio:
            peaks = {p: [] for p in paths}
        else:
            peaks = dict(zip(paths, pool.map(lambda p: scan_part(p, args), sources.values())))
        if args.sync_audio:
            align(tracks, args.out)
        detected = []
        reviewed_rows = []
        inventory = []
        for no, cameras in enumerate(timelines, 1):
            candidates = []
            for angle, parts in enumerate(cameras, 1):
                for p in parts:
                    inventory.append(
                        {
                            "timeline": no,
                            "angle": angle,
                            "source": str(p.source),
                            "scan": str(p.source if p.net_coverage is not None else p.scan),
                            "net_coverage": p.net_coverage,
                            "url": p.source.as_uri(),
                            "file": p.source.name,
                            "start": round(p.start, 4),
                            "duration": p.duration,
                            "fps": p.fps,
                            "slow_motion": p.slow_motion,
                            "before": trim_lengths(p, args)[0],
                        }
                    )
                    for e in peaks[p.source]:
                        time = round(p.start + e["time"], 3)
                        if not any(lo <= time < hi for lo, hi in args.skip):
                            candidates.append(
                                {
                                    **e,
                                    "time": time,
                                    "angle": angle,
                                    "source": str(p.source),
                                    "local": clock(e["time"], precise=True),
                                }
                            )
            best = select(candidates, args.limit, args.gap)
            detected.extend(
                dict(**e, timeline=no, rank=i, elapsed=clock(e["time"], precise=True))
                for i, e in enumerate(best, 1)
            )
            decisions = [r for r in labels if int(r["timeline"]) == no]
            rows = reviewed(best, decisions, cameras, min(5, args.gap))
            reviewed_rows.extend(dict(**r, timeline=no) for r in rows)
        if args.clips != "none":
            export_goals(reviewed_rows, timelines, clips_folder(base), args)
        if args.goals_only:
            if not any(r["status"] == "Goal" for r in reviewed_rows):
                print("No entries marked Goal in the decisions file.")
            return
        write_csv(
            args.out / "sources.csv",
            [
                "timeline",
                "angle",
                "source",
                "scan",
                "start",
                "duration",
                "net_coverage",
                "fps",
                "slow_motion",
            ],
            inventory,
        )
        write_csv(
            args.out / "candidates.csv",
            ["timeline", "rank", "elapsed", "time", "score", "reason", "angle", "source", "local"],
            detected,
        )
        print(f"{len(detected)} candidates. Preparing {len(reviewed_rows)} review entries", flush=True)
        events = list(pool.map(lambda r: render(r, timelines[r["timeline"] - 1], args), reviewed_rows))
    write_csv(
        args.out / "review.csv",
        [
            "timeline",
            "seconds",
            "elapsed",
            "status",
            "note",
            "angle",
            "source",
            "local",
            "local_seconds",
            "src",
        ],
        (
            dict(**{k: r[k] for k in ["timeline", "seconds", "elapsed", "status", "note"]}, **v)
            for r in events
            for v in r["views"]
        ),
    )
    write_csv(
        args.out / "goals.csv",
        ["timeline", "elapsed", "file", "local", "angle", "note", "source", "src"],
        (
            dict(timeline=r["timeline"], elapsed=r["elapsed"], note=r["note"], **v)
            for r in events
            if r["status"] == "Goal"
            for v in r["views"]
        ),
    )
    movie = reel(args.out, events) if args.reel else None
    title = args.title or (roots[0].stem if len(roots) == 1 else "Football review")
    report = {
        "title": title,
        "events": events,
        "reel": movie,
        "files": len(paths),
        "timelines": len(timelines),
        "sources": inventory,
        "description": args.description,
    }
    template = Path(__file__).with_name("review.html").read_text(encoding="utf-8")
    data = json.dumps(report, ensure_ascii=True, allow_nan=False).replace("<", "\\u003c")
    (args.out / "index.html").write_text(template.replace("__REPORT__", data), encoding="utf-8")
    print(args.out / "index.html")


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "inputs", nargs="*", type=Path, help="Files or folders, defaulting to the current folder"
    )
    p.add_argument("-o", "--out", type=Path, help="Override the default output in the current folder")
    p.add_argument(
        "--goals-only",
        action="store_true",
        help="Use --labels to export just the reviewed goals to Clips/",
    )
    p.add_argument(
        "--mode",
        choices=["auto", "net", "wide", "drone"],
        default="auto",
        help="Select a goal-mounted, wide or overhead camera. Auto recognises drone paths and silent DJI files.",
    )
    p.add_argument(
        "--roi",
        action="append",
        default=[],
        type=box,
        help="Focus area x,y,width,height as fractions of the frame. Repeatable.",
    )
    p.add_argument("--scoreboard", type=box, help="Fixed score digits only, same format as --roi")
    p.add_argument(
        "--join", action="store_true", help="Join all files within each input in natural order"
    )
    sync = p.add_mutually_exclusive_group()
    sync.add_argument(
        "--sync-audio",
        action="store_true",
        help="Estimate offsets from at least 30 seconds of overlapping sound",
    )
    sync.add_argument(
        "--offsets",
        help="Synchronise cameras with comma-separated start times in seconds, one per input",
    )
    p.add_argument(
        "--skip",
        type=interval,
        action="append",
        default=[],
        help="Exclude elapsed range, e.g. 12:00-13:30. Repeatable.",
    )
    p.add_argument("--limit", type=int, default=36, help="Maximum candidates per timeline")
    p.add_argument("--minimum", type=float, default=5, help="Minimum ranking score")
    p.add_argument("--gap", type=float, default=7, help="Minimum seconds between hits")
    p.add_argument("--jobs", type=int, default=2, help="Parallel FFmpeg workers")
    p.add_argument("--originals", action="store_true", help="Ignore matching GoPro proxies")
    p.add_argument(
        "--clips",
        choices=["auto", "none", "proxy", "hd"],
        default="auto",
        help="Auto uses 720p originals for Goal and Possible, 480p otherwise",
    )
    p.add_argument("--before", type=float, help="Lead-in seconds (default 9, slow motion 3.5)")
    p.add_argument("--after", type=float, help="Follow-through seconds (default 6, slow motion 1.5)")
    p.add_argument("--labels", type=Path, help="Decisions CSV from the review page")
    p.add_argument("--reel", action="store_true", help="Combine clips labelled Goal in order")
    p.add_argument("--title")
    p.add_argument(
        "--description", default="Times include breaks. Check the video before counting a goal."
    )
    return p


if __name__ == "__main__":
    cli = parser()
    args = cli.parse_args()
    if (
        args.limit < 1
        or args.jobs < 1
        or not all(
            math.isfinite(v) and v > 0
            for v in (args.before, args.after, args.gap, args.minimum)
            if v is not None
        )
    ):
        cli.error("Limits, durations, job count and minimum score must be positive")
    if args.reel and args.clips == "none":
        cli.error("--reel requires preview clips")
    try:
        run(args)
    except (Cancelled, EOFError):
        cli.exit(1, "Export cancelled.\n")
    except (ValueError, KeyError, StopIteration, OSError, sp.CalledProcessError, RuntimeError) as err:
        cli.exit(1, f"Could not finish scan: {err}\n")
