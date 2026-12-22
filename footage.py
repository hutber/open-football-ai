"""Check the actual cut for football before creating a clip or rendering a shot."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from threading import Lock

import av
import cv2
import numpy as np

MODELS = Path(__file__).with_name("models")
FOOTBALL = ("game", "wide", "goal", "player", "indoor")
SKIPPED = "No football detected"
_MODEL_LOCK = Lock()
MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)


@lru_cache(maxsize=1)
def _model():
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = 3
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    model = ort.InferenceSession(
        str(MODELS / "vision_model_quantized.onnx"), options, providers=["CPUExecutionProvider"]
    )
    with np.load(MODELS / "football_labels.npz", allow_pickle=False) as labels:
        others = [name for name in labels if name not in (*FOOTBALL, "empty")]
        vectors = np.stack([labels[name] for name in (*FOOTBALL, "empty", *others)])
    return model, vectors


def evidence(frame):
    """Compare CLIP similarity to football, an empty pitch and unrelated scenes."""
    # Keep both edges of wide shots. Goal cameras often see play at one side only.
    rgb = frame.to_ndarray(format="rgb24", width=448, height=448)
    rgb = cv2.resize(rgb, (224, 224), interpolation=cv2.INTER_AREA)
    if np.ptp(rgb, axis=(0, 1)).max() < 12:
        return 0
    pixels = (rgb.astype(np.float32) / 255 - MEAN) / STD
    # The standalone review tool can prepare previews on several worker threads.
    with _MODEL_LOCK:
        model, vectors = _model()
        feature = model.run(None, {"pixel_values": pixels.transpose(2, 0, 1)[None]})[0][0]
    scores = vectors @ (feature / np.linalg.norm(feature))
    game = scores[: len(FOOTBALL)].max()
    empty = scores[len(FOOTBALL)]
    other = scores[len(FOOTBALL) + 1 :].max()
    # Require either one clear match or repeated evidence. Distant players can
    # make a genuine wide view score almost as highly for an empty pitch.
    if game >= 0.24 and game - other >= 0.01 and game - empty >= 0.005:
        return 2
    if game >= 0.24 and game - other >= 0.002 and game - empty >= -0.005:
        return 1
    return 0


def shot_window(length, marker, window=None, short_replay=False):
    # Manual goal folders assume nine seconds. Very short clips use their midpoint.
    if marker >= length:
        marker = length / 2
    start, end = window or (0, length)
    if short_replay:
        return max(start, marker - 3.5), min(end, marker + 2.5), marker
    return start, end, marker


def _samples(movie, stream, start, end, marker):
    """Seek around the finish first. Never classify a keyframe preceding the cut."""
    origin = stream.start_time or 0
    duration = end - start
    seen = set()
    for target in (marker, *(start + duration * f for f in (0.22, 0.8, 0.05, 0.95))):
        target = max(start, min(target, end - 0.04))
        movie.seek(origin + int(target / stream.time_base), stream=stream)
        for frame in movie.decode(stream):
            if frame.pts is None:
                continue
            when = float((frame.pts - origin) * stream.time_base)
            if when < max(start, target - min(0.5, duration / 12)):
                continue
            if when < end and frame.pts not in seen:
                seen.add(frame.pts)
                yield frame
            break


@lru_cache(maxsize=2048)
def _check(path, revision, marker, window, short_replay):
    try:
        with av.open(str(path)) as movie:
            stream = movie.streams.video[0]
            stream.thread_count = 2
            if stream.duration:
                length = float(stream.duration * stream.time_base)
            elif movie.duration:
                length = movie.duration / av.time_base
            elif window:
                length = window[1]
            else:
                raise ValueError(f"Missing video duration in {path}")
            start, end, marker = shot_window(length, marker, window, short_replay)
            total = 0
            decoded = False
            for frame in _samples(movie, stream, start, end, marker):
                decoded = True
                total += evidence(frame)
                if total >= 2:
                    return True
            if not decoded:
                raise ValueError(f"No video frames in the requested section of {path}")
            return False
    except (av.error.FFmpegError, IndexError) as exc:
        raise ValueError(f"Could not check footage in {path}: {exc}") from exc


def contains(path, marker, window=None, *, short_replay=False):
    info = path.stat()
    return _check(path, (info.st_size, info.st_mtime_ns, info.st_ctime_ns), marker, window, short_replay)


def in_cuts(cuts, marker):
    """A goal can span successive files. Use each source's local timestamps."""
    for part, start, duration in cuts:
        if contains(part.source, start + marker, (start, start + duration)):
            return True
        marker -= duration
    return False
