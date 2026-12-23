"""Scan a recording once for every player, the ball and the camera's movement.

Everything that depends on a single player is computed later from these blocks.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

import av
import cv2
import numpy as np

import veo_lineup
import veo_pitch
import veo_shirts

VERSION = 3
RATE = 10
BLOCK = 60
BALL_SIDE = 1280
BALL_MINIMUM = 0.05
BALLS_PER_FRAME = 8
# Trained on amateur sideline footage, where the ball is only a few pixels wide.
# The weights are AGPL-3.0 and stay outside the repository.
BALL_MODEL = "ball-yolov9-amateur-v1.onnx"
BALL_URL = "https://huggingface.co/acatorcini/yolov9-soccer-ball/resolve/main/v9b_best.onnx"
BALL_SHA256 = "9fd2031e5bced9dff47a48bae8c6809dd56493124ef8924ae28a3ce26a17a441"
CROWNS = ("", "light", "dark")
REID_MODEL = "person_reid_osnet_x0_25_msmt17.onnx"
REID_EVERY = 2  # appearance changes slowly, so every other sampled frame is enough
REID_SIZE = 512
REID_MEAN = np.array([0.485, 0.456, 0.406], np.float32)
REID_STD = np.array([0.229, 0.224, 0.225], np.float32)


def storage(key):
    """A match scan is large. A configured fast drive takes precedence over the home cache."""
    root = os.getenv("TOUCHLINE_MATCH_CACHE")
    if not root:
        config = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
        try:
            root = json.loads((config / "nemo-football-goals" / "touchline.json").read_text()).get(
                "match_cache"
            )
        except (OSError, ValueError, AttributeError):
            root = None
    if root and Path(root).is_dir():
        return Path(root) / key / f"match-v{VERSION}"
    base = Path(os.getenv("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "nemo-football-goals" / "veo" / key / f"match-v{VERSION}"


def model_folder():
    base = Path(os.getenv("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "nemo-football-goals" / "models"


def checksum(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ball_model_path(download=False, progress=lambda _: None):
    """Return the ball detector, fetching it once when asked. None keeps the generic detector."""
    for folder in (Path(__file__).parent / "models", model_folder()):
        path = folder / BALL_MODEL
        if path.is_file():
            return path
    if not download:
        return None
    folder = model_folder()
    folder.mkdir(parents=True, exist_ok=True)
    progress("Downloading the ball detector…")
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
        try:
            with urllib.request.urlopen(BALL_URL, timeout=30) as source:
                while chunk := source.read(1 << 20):
                    tmp.write(chunk)
            tmp.close()
            if checksum(tmp.name) != BALL_SHA256:
                raise ValueError("The downloaded ball detector failed its integrity check.")
            os.replace(tmp.name, folder / BALL_MODEL)
        except (OSError, ValueError):
            Path(tmp.name).unlink(missing_ok=True)
            return None
    return folder / BALL_MODEL


@lru_cache(maxsize=1)
def ball_session(path):
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = 3
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    providers = ["CPUExecutionProvider"]
    if "CUDAExecutionProvider" in ort.get_available_providers():
        providers.insert(0, ("CUDAExecutionProvider", {"cudnn_conv_algo_search": "HEURISTIC"}))
    return ort.InferenceSession(str(path), options, providers=providers)


def find_balls(frame, path):
    """The whole frame at once, stretched the way the detector was trained."""
    h, w = frame.shape[:2]
    image = cv2.resize(frame, (BALL_SIDE, BALL_SIDE), interpolation=cv2.INTER_LINEAR)
    tensor = np.ascontiguousarray(image[:, :, ::-1].transpose(2, 0, 1)[None], dtype=np.float32) / 255
    out = ball_session(path).run(None, {"images": tensor})[0][0]
    ids = np.flatnonzero(out[4] > BALL_MINIMUM)
    ids = ids[np.argsort(-out[4, ids])]
    found = []
    for i in ids:
        x, y = out[0, i] * w / BALL_SIDE, out[1, i] * h / BALL_SIDE
        size = max(out[2, i] * w / BALL_SIDE, out[3, i] * h / BALL_SIDE)
        if any(np.hypot(x - a[0], y - a[1]) < max(6, 0.7 * a[2]) for a in found):
            continue
        found.append((float(x), float(y), float(size), float(out[4, i])))
        if len(found) == BALLS_PER_FRAME:
            break
    return found


@lru_cache(maxsize=1)
def reid_session():
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = 3
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    providers = ["CPUExecutionProvider"]
    if "CUDAExecutionProvider" in ort.get_available_providers():
        providers.insert(0, ("CUDAExecutionProvider", {"cudnn_conv_algo_search": "HEURISTIC"}))
    path = Path(__file__).parent / "models" / REID_MODEL
    return ort.InferenceSession(str(path), options, providers=providers)


def embeddings(frame, boxes):
    """Appearance vectors that separate teammates better than kit colours alone."""
    if not len(boxes):
        return np.zeros((0, REID_SIZE), np.float16)
    session = reid_session()
    batch = session.get_inputs()[0].shape[0]
    batch = batch if isinstance(batch, int) else len(boxes)
    crops = np.stack(
        [
            cv2.resize(veo_pitch.portrait(frame, box), (128, 256), interpolation=cv2.INTER_LINEAR)
            for box in boxes
        ]
    )
    tensor = ((crops[:, :, :, ::-1].astype(np.float32) / 255 - REID_MEAN) / REID_STD).transpose(
        0, 3, 1, 2
    )
    out = []
    for start in range(0, len(tensor), batch):
        part = tensor[start : start + batch]
        if len(part) < batch:
            part = np.concatenate((part, np.zeros((batch - len(part), *part.shape[1:]), np.float32)))
        out.append(session.run(None, {session.get_inputs()[0].name: np.ascontiguousarray(part)})[0])
    vectors = np.concatenate(out)[: len(boxes)]
    vectors /= np.maximum(1e-6, np.linalg.norm(vectors, axis=1, keepdims=True))
    return vectors.astype(np.float16)


def generic_balls(spots):
    """Without the trained detector, reuse the general model's sparse ball detections."""
    return sorted(spots, key=lambda b: -b[3])[:BALLS_PER_FRAME]


class Camera:
    """Frame-to-frame movement of the virtual camera, measured on the background."""

    SCALE = 0.5

    def __init__(self):
        self.previous = None

    def step(self, frame, people):
        gray = cv2.cvtColor(
            cv2.resize(frame, None, fx=self.SCALE, fy=self.SCALE, interpolation=cv2.INTER_AREA),
            cv2.COLOR_BGR2GRAY,
        )
        identity = np.array([1, 0, 0, 0, 1, 0], np.float32)
        last, self.previous = self.previous, (gray, people)
        if last is None:
            return identity, 0
        before, earlier = last
        mask = np.full(before.shape, 255, np.uint8)
        # Players move on their own, and the watermark never moves.
        for x, y, w, h, *_ in earlier:
            a, b = int((x - 0.2 * w) * self.SCALE), int((y - 0.1 * h) * self.SCALE)
            c, d = int((x + 1.2 * w) * self.SCALE), int((y + 1.1 * h) * self.SCALE)
            mask[max(0, b) : max(0, d), max(0, a) : max(0, c)] = 0
        mask[int(0.82 * mask.shape[0]) :, int(0.84 * mask.shape[1]) :] = 0
        points = cv2.goodFeaturesToTrack(before, 260, 0.01, 12, mask=mask)
        if points is None or len(points) < 12:
            return identity, 0
        after, status, _ = cv2.calcOpticalFlowPyrLK(
            before, gray, points, None, winSize=(21, 21), maxLevel=3
        )
        ok = status.ravel() > 0
        if ok.sum() < 12:
            return identity, 0
        matrix, inliers = cv2.estimateAffinePartial2D(
            points[ok], after[ok], method=cv2.RANSAC, ransacReprojThreshold=1.5
        )
        if matrix is None or inliers is None or inliers.sum() < 10:
            return identity, 0
        matrix = matrix.astype(np.float32)
        matrix[:, 2] /= self.SCALE
        return matrix.ravel(), int(inliers.sum())


def read_numbers(frame, team):
    return list(veo_shirts.shirts(frame, team))


def sampled(path, start, rate=RATE):
    """Decode every frame once and keep an even sample on the recording's own clock."""
    with av.open(str(path)) as movie:
        stream = movie.streams.video[0]
        stream.thread_type = "AUTO"
        stream.thread_count = 6
        origin = stream.start_time or 0
        movie.seek(origin + int(max(0, start - 1) / stream.time_base), stream=stream)
        target = start
        for frame in movie.decode(stream):
            if frame.pts is None:
                continue
            t = float((frame.pts - origin) * stream.time_base)
            if t >= target - 0.5 / 30:
                yield round(t, 4), frame.to_ndarray(format="bgr24")
                target = max(target + 1 / rate, t + 0.5 / rate)


def block_file(folder, start):
    return Path(folder) / f"{int(start):06d}.npz"


class Block:
    def __init__(self):
        self.times, self.camera, self.support = [], [], []
        self.balls, self.people, self.patches = [], [], []
        self.numbers, self.prints = [], []
        self.looks, self.look_rows = [], []

    def save(self, folder, start, team):
        n = len(self.people)
        images = np.array(self.patches, np.uint8).reshape(n, veo_pitch.PATCH[1], veo_pitch.PATCH[0], 3)
        people = np.array(self.people, np.float32).reshape(n, 6)
        coverage = veo_pitch.kit_coverage(images) if n else {k: np.zeros(0) for k in veo_shirts.KITS}
        crowns = veo_pitch.crown_types(images) if n else np.zeros(0, str)
        rows = np.array(self.numbers, np.float64).reshape(-1, 6)
        prints = np.array(self.prints, np.uint8).reshape(-1, 32, 36, 3)
        read = np.full((len(rows), 3), -1, np.float32)
        times = np.array(self.times)
        if len(rows):
            # recognise() expects the time in the first column, as in the keyframe index.
            timed = np.column_stack((times[rows[:, 0].astype(int)], rows[:, 1:]))
            for i, number, score, margin in veo_lineup.recognise(timed, prints):
                read[i] = number, score, margin
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
            np.savez_compressed(
                tmp,
                version=VERSION,
                team=team,
                times=times,
                camera=np.array(self.camera, np.float32).reshape(-1, 6),
                support=np.array(self.support, np.int16),
                balls=np.array(self.balls, np.float32).reshape(-1, 5),
                people=people,
                features=veo_pitch.features(images).reshape(n, 15).astype(np.float32)
                if n
                else np.zeros((0, 15), np.float32),
                kits=np.column_stack([coverage[k] for k in veo_shirts.KITS]).astype(np.float32),
                crowns=np.array([CROWNS.index(c) for c in crowns], np.int8),
                numbers=rows.astype(np.float32),
                readings=read,
                digits=prints[:, 5:-5, 5:-5].min(3) if len(prints) else np.zeros((0, 22, 26), np.uint8),
                look_rows=np.array(self.look_rows, np.int32),
                looks=np.concatenate(self.looks) if self.looks else np.zeros((0, REID_SIZE), np.float16),
            )
        os.replace(tmp.name, block_file(folder, start))


def missing_blocks(folder, duration):
    return [n for n in range(0, int(np.ceil(duration)), BLOCK) if not block_file(folder, n).exists()]


def scan(path, folder, duration, progress, team=veo_shirts.BOTH, ball_model=None):
    """Write one block per minute. Finished minutes are also the resume points."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    todo = missing_blocks(folder, duration)
    if not todo:
        return
    with ThreadPoolExecutor(3) as pool:
        # Consecutive missing minutes share one decoder pass.
        runs = []
        for n in todo:
            if runs and runs[-1][-1] + BLOCK == n:
                runs[-1].append(n)
            else:
                runs.append([n])
        for run in runs:
            camera = Camera()
            block, index = Block(), 0
            for t, frame in sampled(path, run[0]):
                while index < len(run) and t >= run[index] + BLOCK:
                    block.save(folder, run[index], team)
                    block, index = Block(), index + 1
                if index == len(run):
                    break
                progress(t)
                people_job = pool.submit(veo_pitch.wide_detections, frame)
                ball_job = pool.submit(find_balls, frame, ball_model) if ball_model else None
                number_job = pool.submit(read_numbers, frame, team)
                people, spots = people_job.result()
                balls = ball_job.result() if ball_job else generic_balls(spots)
                i = len(block.times)
                matrix, support = camera.step(frame, people)
                block.times.append(t)
                block.camera.append(matrix)
                block.support.append(support)
                block.balls.extend((i, *b) for b in balls)
                if i % REID_EVERY == 0:
                    # Tiny figures carry no usable detail.
                    chosen = [k for k, person in enumerate(people) if person[3] >= 26]
                    if chosen:
                        block.look_rows.extend(len(block.people) + k for k in chosen)
                        block.looks.append(embeddings(frame, [people[k] for k in chosen]))
                for person in people:
                    block.people.append((i, *person))
                    block.patches.append(
                        cv2.resize(
                            veo_pitch.portrait(frame, person),
                            veo_pitch.PATCH,
                            interpolation=cv2.INTER_AREA,
                        )
                    )
                for (u, v, k, height, width), patch in number_job.result():
                    block.numbers.append((i, u, v, k, height, width))
                    block.prints.append(patch)
            else:
                if index < len(run) and block.times:
                    block.save(folder, run[index], team)


def load(folder, duration, progress=lambda _: None):
    """The whole match in memory, with one global frame index."""
    keys = ("times", "camera", "support", "balls", "people", "features", "kits", "crowns")
    keys += ("numbers", "readings", "digits", "look_rows", "looks")
    parts = {k: [] for k in keys}
    offset = rows = 0
    for start in range(0, int(np.ceil(duration)), BLOCK):
        file = block_file(folder, start)
        if not file.exists():
            continue
        progress(start)
        with np.load(file, allow_pickle=False) as data:
            block = {k: data[k] for k in keys}
        for k in ("balls", "people", "numbers"):
            block[k] = block[k].astype(np.float64)
            block[k][:, 0] += offset
        block["look_rows"] = block["look_rows"].astype(np.int64) + rows
        offset += len(block["times"])
        rows += len(block["people"])
        for k in keys:
            parts[k].append(block[k])
    if not parts["times"]:
        raise ValueError("Scan the match before analysing it.")
    return {k: np.concatenate(v) for k, v in parts.items()}
