"""Identify the best opening camera independently of the clock used for timing."""

import re
from pathlib import Path

import av
import cv2

import synchronization as sync
from veo_shirts import veo_frame

ORDER = ("First", "Veo", "Halfway", "Wide", "Other", "Goal end")


def named(name):
    label = re.sub(r"[^a-z0-9]+", " ", name.casefold())
    if re.search(r"\bveo(?:cam(?:era)?)?\d*\b", label):
        return "Veo"
    if re.search(
        r"\b(?:half *(?:way(?: *line)?|line)|mid *(?:field|line)|cent(?:re|er) *line|middle)(?: *cam(?:era)?)?\d*\b",
        label,
    ):
        return "Halfway"
    if re.search(
        r"\b(?:behind *goal|goal *cam(?:era)?|net|(?:left|right) +(left|right|top|bottom))\b", label
    ):
        return "Goal end"
    if re.search(r"\b(?:wide|sideline)(?: *cam(?:era)?)?\d*\b", label):
        return "Wide"
    return "Other"


def identify(path, label=""):
    """Check a few distinct keyframes for unlabelled cameras, including dated Veo exports."""
    role = named(f"{Path(path).stem} {label}")
    if role != "Other":
        return role
    try:
        with av.open(str(path)) as movie:
            stream = movie.streams.video[0]
            stream.codec_context.skip_frame = "NONKEY"
            stream.thread_count = 2
            seen = set()
            midfield = 0
            for fraction in (0.18, 0.43, 0.75, 0.90):
                target = (stream.start_time or 0) + int((stream.duration or 0) * fraction)
                movie.seek(target, stream=stream)
                frame = next(movie.decode(stream), None)
                if frame is None or frame.pts in seen:
                    continue
                seen.add(frame.pts)
                if veo_frame(frame.to_ndarray(format="bgr24", width=576, height=324)):
                    return "Veo"
                line, _ = sync.halfway(frame.to_ndarray(format="gray", width=512, height=288))
                midfield += line >= 0.85
            if midfield >= 3:
                return "Halfway"
    except (OSError, ValueError, IndexError, av.error.FFmpegError, cv2.error):
        # A missing thumbnail must not prevent normal alignment or the visibility check.
        pass
    return role


def priority(role, slow=False):
    # Prefer real time among midfield cameras. Even a retimed midfield view
    # takes precedence over a goal camera if it covers the play.
    return role != "First", role not in ("Veo", "Halfway", "Wide"), slow, ORDER.index(role)
