"""Conservative, reviewable possession changes around a tracked touch."""

from __future__ import annotations

import math

import cv2
import numpy as np

import veo_pitch
from veo_tracker import centre, frames, motion

VERSION = 1


def kit(crop):
    coverage = veo_pitch.kit_coverage(crop[None])
    colour = max(coverage, key=lambda k: coverage[k][0])
    return colour if coverage[colour][0] >= 0.30 else None


def observe(frame, box, team):
    """Compare the nearest boots to the ball. Ambiguous ownership stays unknown."""
    people, balls = veo_pitch.wide_detections(frame)
    nearby = []
    best = None
    h = box[3]
    foot = np.array([box[0] + box[2] / 2, box[1] + 0.94 * h])
    for person in people:
        x, y, w, height, q = person
        if q < 0.45 or height < 30:
            continue
        feet = np.array([x + w / 2, y + 0.94 * height])
        distance = float(np.linalg.norm(feet - foot) / h)
        if distance > 7:
            continue
        candidates = []
        for u, v, size, confidence in balls:
            if confidence < 0.26 or not 0.045 < size / height < 0.26:
                continue
            d = float(np.linalg.norm(feet - [u, v]) / height)
            if d <= 0.39 and abs(feet[1] - v) < 0.24 * height:
                candidates.append((confidence - d, u, v, d))
        if not candidates and distance > 1:
            continue
        shirt = kit(
            cv2.resize(veo_pitch.portrait(frame, person), veo_pitch.PATCH, interpolation=cv2.INTER_AREA)
        )
        if not shirt:
            continue
        if distance < 0.85 and shirt != team:
            nearby.append(shirt)
        if candidates:
            score, u, v, d = max(candidates)
            if any(
                other is not person
                and math.hypot(u - (other[0] + other[2] / 2), v - (other[1] + 0.94 * other[3]))
                / other[3]
                < d + 0.04
                for other in people
            ):
                continue
            if best is None or score > best[0]:
                best = (score, shirt, distance)
    return bool(nearby), best


def classify(samples, team):
    """Require consecutive observations of control. A distant receiver suggests a pass."""
    contested = any(s["opponent"] for s in samples if s["dt"] <= 0.5)
    result = dict(
        action="touch", duel="unknown", possession_lost=False, reason="No clear change of possession"
    )
    previous = None
    for sample in samples:
        if sample["dt"] < 0.24 or not sample.get("owner"):
            continue
        if not previous or sample["dt"] - previous["dt"] > 0.55 or previous["owner"] != sample["owner"]:
            previous = sample
            continue
        distance = min(sample["distance"], previous["distance"])
        other = sample["owner"] != team
        if distance > 1.45:
            result.update(
                action="pass_missed" if other else "pass_complete",
                possession_lost=other,
                reason="Ball next seen with a distant opponent"
                if other
                else "Ball next seen with a teammate",
            )
        elif other:
            result.update(possession_lost=True, reason="Opponent takes control nearby")
        if contested and sample["dt"] <= 1.8:
            result["duel"] = "lost" if other else "won"
            result["reason"] = "Opponent close at contact. " + result["reason"]
        if other or distance > 1.45 or contested:
            break
        previous = sample
    return result


def estimate(game, player, event, team):
    """Follow the original player and check up to three seconds for a receiver or challenge."""
    box = event.get("box")
    if not team or not box or not event.get("ball"):
        return {}
    track = next((r["rows"] for r in player["runs"] if r["seed"] == event.get("seed")), [])
    box = np.array(box, dtype=float)
    samples = []
    prev = None
    start = event["t"]
    last_seen = start
    for t, frame in frames(game.preview, start, min(game.duration, start + 3.05), rate=4):
        game.progress(game.message)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        known = min(track, key=lambda a: abs(a["t"] - t), default=None)
        if known and abs(known["t"] - t) < 0.095:
            box = np.array(known["box"], dtype=float)
            last_seen = t
        elif prev is not None:
            if t - last_seen > 1.0:
                break
            box[:2] += motion(prev, gray, box)
        if not (0 <= centre(box)[0] < frame.shape[1] and 0 <= centre(box)[1] < frame.shape[0]):
            break
        prev = gray
        nearby, best = observe(frame, box, team)
        sample = dict(dt=round(t - start, 3), opponent=nearby)
        if best:
            score, shirt, distance = best
            sample.update(owner=shirt, distance=round(distance, 3), score=round(float(score), 3))
        samples.append(sample)
    return dict(**classify(samples, team), samples=samples)
