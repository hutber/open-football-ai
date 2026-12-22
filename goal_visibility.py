"""Check play at the goal time independently of the scene and the suggested scorer."""

from functools import lru_cache

import av
import cv2
import numpy as np

import aerial
import footage
import goal_direction as gd
import slow_motion

OFF_CAMERA = "No play visible at goal time"
BEFORE, AFTER = 1.2, 0.8
CONFIRMED_BEFORE, CONFIRMED_AFTER = 2.2, 1.2


def _ball_moved(change, ball):
    if ball is None:
        return False
    x, y = (round(p * size) for p, size in zip(ball, change.shape[::-1]))
    return np.count_nonzero(change[max(0, y - 3) : y + 4, max(0, x - 3) : x + 4] > 24) >= 3


def _players_moved(first, second, drift):
    """Use player movement only in distant views where a ball may be too small to resolve."""
    if min(len(first.players), len(second.players)) < 3:
        return False
    if max(first.player_height, second.player_height) > 0.14:
        return False
    xs = np.array([x for x, _ in first.players]) + drift
    ys = np.array([x for x, _ in second.players])
    distance = np.abs(xs[:, None] - ys)
    return np.count_nonzero(distance.min(axis=0) > 0.012) >= 2


def _small_ball(before, after):
    """Look for a compact bright spot leaving one position and appearing at another."""

    def spots(a, b):
        mask = ((a > 160) & (cv2.subtract(a, b) > 45)).astype(np.uint8)
        _, _, stats, centres = cv2.connectedComponentsWithStats(mask)
        return [
            centre
            for (_, _, w, h, area), centre in zip(stats[1:], centres[1:])
            if 6 <= area <= 120
            and max(w, h) <= 14
            and 0.5 <= w / h <= 2
            and area >= 0.55 * w * h
            and 16 < centre[0] < 304
            and 45 < centre[1] < 166
        ]

    old, new = spots(before, after), spots(after, before)
    if len(old) != 1 or len(new) != 1:
        return False
    return 5 <= np.linalg.norm(old[0] - new[0]) <= 105


def visible(samples, *, before_time=BEFORE, after_time=AFTER):
    """A pass early in the clip, a static ball or a lone keeper cannot establish a finish."""
    previous = None
    players_seen = False
    net = False
    active = small = 0
    for sample, gray in samples:
        if not -before_time <= sample.time <= after_time:
            continue
        players_seen |= bool(sample.players)
        if previous is not None:
            first, before = previous
            change = cv2.absdiff(before, gray)
            if _ball_moved(change, first.ball) or _ball_moved(change, sample.ball):
                return True
            drift = gd.background_motion(before[:100].astype(np.float32), gray[:100].astype(np.float32))
            if _players_moved(first, sample, drift):
                active += 1
                if active >= 2:
                    return True
            if not players_seen:
                net |= aerial.net_moved(before, gray)
                small += _small_ball(before, gray)
        previous = sample, gray
    return not players_seen and (net or small >= 2)


def _samples(parts, before=BEFORE, after=AFTER, step=0.25):
    for path, marker, window, _ in parts:
        try:
            for t, rgb in gd.sample_frames(path, marker, window, before=before, after=after, step=step):
                gray = cv2.cvtColor(cv2.resize(rgb, (320, 180)), cv2.COLOR_RGB2GRAY)
                yield gd.observe(rgb, t), gray
        except (av.error.FFmpegError, IndexError, cv2.error) as exc:
            raise ValueError(f"Could not check play in {path}: {exc}") from exc


@lru_cache(maxsize=2048)
def _visible(parts, slow=False):
    if slow and any(
        slow_motion.visible(path, marker, window, BEFORE, AFTER) for path, marker, window, _ in parts
    ):
        return True
    return visible(_samples(parts))


def _part(path, marker, window):
    info = path.stat()
    return path, marker, window, (info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@lru_cache(maxsize=256)
def _action(parts, slow, confirmed):
    if _visible(parts, slow):
        return True
    if not confirmed or slow:
        return False
    # A reaction can lag a fast shot. Recheck the confirmed main view at 8 fps
    # without moving the cut or the score time.
    return visible(
        _samples(parts, CONFIRMED_BEFORE, CONFIRMED_AFTER, 0.125),
        before_time=CONFIRMED_BEFORE,
        after_time=CONFIRMED_AFTER,
    )


def view_reason(angle, *, short_replay=False, confirmed=False):
    if not footage.contains(angle.path, angle.marker, angle.window, short_replay=short_replay):
        return footage.SKIPPED
    if not _action((_part(angle.path, angle.marker, angle.window),), angle.slow_motion, confirmed):
        return OFF_CAMERA
    return None


def cut_reason(cuts, marker, *, goal=True, slow=False, confirmed=False):
    """Keep time relative to one marker even if recording restarts mid-shot."""
    if not footage.in_cuts(cuts, marker):
        return footage.SKIPPED
    if goal:
        parts = []
        before, after = (CONFIRMED_BEFORE, CONFIRMED_AFTER) if confirmed else (BEFORE, AFTER)
        for part, start, duration in cuts:
            if -after < marker < duration + before:
                parts.append(_part(part.source, start + marker, (start, start + duration)))
            marker -= duration
        if not _action(tuple(parts), slow or any(part.slow_motion for part, _, _ in cuts), confirmed):
            return OFF_CAMERA
    return None
