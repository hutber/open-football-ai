"""One shared analysis per match, reused for every saved player.

The scan, the tracking and the football events do not depend on who is selected. Only the
final step, which names tracklets from the saved profiles, is repeated when profiles change.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

import veo_ball
import veo_events
import veo_identity
import veo_match
import veo_tracks
from veo_shirts import BOTH, KITS

VERSION = 7  # 6: the ball from the every-frame pass, headers by change of flight
RESULT = f"analysis-v{VERSION}.json"
NAMED = 0.6  # belief needed before an involvement is credited to a saved player
WINDOW = 4.0  # seconds of tracking kept around each involvement for the editor's overlay


def write_json(path, data):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as tmp:
        json.dump(data, tmp, allow_nan=False)
    os.replace(tmp.name, path)


def clean(value):
    """JSON cannot hold NaN, and NumPy scalars are not JSON numbers."""
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if isinstance(value, (np.floating, float)):
        return None if not np.isfinite(value) else round(float(value), 4)
    if isinstance(value, np.integer):
        return int(value)
    return value


def signature(profiles, team, clips=()):
    parts = [VERSION, veo_match.VERSION, team, profiles, list(clips)]
    if veo_ball.model_path():
        # A match analysed before the every-frame ball scan existed is analysed again with it.
        parts.append(f"ball {veo_ball.VERSION}")
    text = json.dumps(parts, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def playing(data, kits, owner):
    """Minutes with both teams on screen. Warm-ups and the interval are left out of the totals."""
    people, times = data["people"], data["times"]
    frames = people[:, 0].astype(int)
    known = kits[owner] >= 0
    per_frame = np.bincount(frames[known], minlength=len(times))
    both = np.zeros(len(times), bool)
    for kit in range(len(KITS)):
        both_kit = np.bincount(frames[kits[owner] == kit], minlength=len(times)) >= 2
        both = both_kit if kit == 0 else both & both_kit
    minute = (times // 60).astype(int)
    busy = np.bincount(minute, weights=(both & (per_frame >= 6)).astype(float))
    seen = np.maximum(1, np.bincount(minute))
    return busy / seen >= 0.35


def follow_ball(folder, duration, data, fit):
    """The ball from the every-frame scan when the match has one, else from the main scan."""
    store = veo_ball.storage(folder)
    if veo_ball.model_path() and not veo_ball.missing_blocks(store, duration):
        balls = veo_ball.load(store, duration)
        if balls is not None:
            return veo_ball.ball_path(balls, data, fit)
    return veo_tracks.ball_path(data, fit)


def analyse(folder, duration, team, profiles, progress=lambda text: None, clips=(), video=None):
    """Everything derived from a finished scan. Returns a JSON-ready result.

    "clips" holds (start, end, source) spans of the recording known to contain a goal.
    """
    started = time.monotonic()
    progress("Loading the match scan…")
    data = veo_match.load(folder, duration)
    times = data["times"]
    progress("Following every player…")
    fit = veo_tracks.heights(data)
    owner, uids, kits, parents = veo_tracks.tracklets(data)
    progress("Following the ball…")
    path = follow_ball(folder, duration, data, fit)
    progress("Finding touches…")
    found, full = veo_events.involvements(data, path, owner, uids, kits, fit)
    if video is not None and veo_ball.model_path():
        found = veo_ball.beside(video, found)
    summary = veo_identity.summaries(data, owner, len(kits))
    person = veo_identity.persons(data, owner, kits, parents, summary)
    for item in found:
        item["who"] = int(person[item["tracklet"]])
    teams = [k for k in range(len(KITS)) if team in (BOTH, KITS[k])]
    named, checks = {}, {}
    for kit in teams:
        # A team with nobody saved is still told apart by the shirt numbers read during the scan.
        squad = [p for p in profiles if p.get("kit") in (None, KITS[kit])]
        progress(f"Recognising {KITS[kit]} players…")
        labels, belief, _, report = veo_identity.identify(
            data, owner, kits, parents, kit, squad, summary
        )
        checks[KITS[kit]] = report
        for k, label in enumerate(labels):
            # Unsaved squad numbers still tell two teammates apart.
            key = label["profile"] or f"{KITS[kit]} {label['number']}"
            spans, chosen = veo_identity.appearances(labels, belief, summary, times, k)
            named[key] = dict(profile=label["profile"], spans=spans, chosen=chosen)
            for item in found:
                share = float(belief[item["tracklet"], k])
                if share >= NAMED:
                    item["who"], item["identity"] = key, round(share, 3)
    found = veo_events.outcomes(veo_events.merge(found), full, times)
    restarts = veo_events.kickoffs(data, owner, kits)
    # Both teams lining up in their own halves early in the recording is the first kick-off.
    opening = 0.0
    for t, _, _ in restarts:
        # Warm-up drills can line the teams up too. The last line-up of the opening cluster counts.
        if t < 0.4 * duration and (not opening or t - opening < 300):
            opening = t
    progress("Looking for goals…")
    live = playing(data, kits, owner)
    scored = goals(found, data, owner, kits, path, clips, opening, live)
    for item in found:
        item["live"] = bool(live[min(len(live) - 1, int(item["t"] // 60))]) and item["t"] >= opening - 5
    players = {}
    people = data["people"]
    for key, entry in named.items():
        if not entry["profile"]:
            continue
        events = [player_event(item, found) for item in found if item["who"] == key]
        rows = np.flatnonzero(np.isin(owner, list(entry["chosen"])))
        stamps = times[people[rows, 0].astype(int)]
        for event in events:
            near = rows[np.abs(stamps - event["t"]) <= WINDOW]
            event["rows"] = [
                [float(times[int(people[r, 0])]), *[round(float(v), 1) for v in people[r, 1:5]]]
                for r in near
            ]
        players[key] = dict(
            spans=[[round(a, 2), round(b, 2)] for a, b in entry["spans"]],
            seconds=round(float(sum(b - a for a, b in entry["spans"])), 1),
            events=events,
        )
    seen = np.isfinite(path[:, 0])
    minute = (times // 60).astype(int)
    in_play = live[np.minimum(len(live) - 1, minute)]
    summary = dict(
        frames=len(times),
        seconds=round(float(len(times) / veo_match.RATE), 1),
        playing_minutes=int(live.sum()),
        ball_seen=round(float(seen.mean()), 3),
        ball_seen_in_play=round(float(seen[in_play].mean()), 3) if in_play.any() else None,
        involvements=len(found),
        involvements_in_play=sum(e["live"] for e in found),
        by_team={KITS[k]: sum(e["kit"] == k and e["live"] for e in found) for k in range(len(KITS))},
        kickoffs=[round(t, 1) for t, _, _ in restarts],
        goals=scored,
        identity=checks,
        took=round(time.monotonic() - started, 1),
    )
    return clean(
        dict(
            version=VERSION,
            scan=veo_match.VERSION,
            signature=signature(profiles, team, clips),
            summary=summary,
            players=players,
            involvements=[compact(e) for e in found],
        )
    )


TOUCHES_SHOWN = 8


def after_break(live, start):
    """Whether a kick-off follows minutes with the teams off the pitch: the second half starting."""
    last = int(start // 60)
    before = [bool(live[m]) for m in range(max(0, last - 6), min(len(live), last))]
    return len(before) >= 3 and before.count(False) >= 3


def goals(found, data, owner, kits, path, clips, opening, live=()):
    """Goal moments from saved goal clips and from kick-offs that no clip explains.

    No goal or assist is put against a player or a team. On the test match the suggested
    scorer was right for one goal in four, because the finishing touch is often the one the
    tracking misses. The moments are listed for the match and a person names the scorer.
    """
    windows = [tuple(span) for span in clips]
    for start in veo_events.restarts(data, owner, kits, path):
        # A kick-off within two minutes of a saved clip is that goal's restart.
        if after_break(live, start):
            continue
        if start > opening + 120 and not any(0 <= start - a <= 120 for a, _, _ in clips):
            windows.append((start - 70, start - 10, "kick-off afterwards"))
    sides = veo_events.left_side(data, owner, kits)
    scored = veo_events.finishes(found, sorted(windows), data, sides)
    moments = []
    for goal in scored:
        moment = dict(
            t=goal["t"],
            # From a kick-off alone the goal is somewhere in the minute before it.
            about=goal["source"] == "kick-off afterwards",
            source=goal["source"],
        )
        inside = [(a, b) for a, b, source in clips if a <= goal["t"] <= b]
        if inside:
            # The touches cannot time the ball crossing the line: on the test match the guess
            # was up to nine seconds early. A saved clip does say the goal is in its later part.
            a, b = inside[0]
            moment["span"] = [min(a + 6, b), b]
            # The touches around then, for a person to pick the scorer from. They
            # are leads to look at, not a claim about who scored.
            # A clip span starts four seconds into the clip. On the test match the ball went in
            # 14 to 22 seconds into each clip, and the touches after that are the ball being
            # fetched and the kick-off.
            near = [e for e in found if a + 5 <= e["t"] <= min(b, a + 19) and e["kit"] >= 0]
            moment["touches"] = [
                dict(t=round(e["t"], 2), who=str(e["who"]), kit=int(e["kit"]), part=e["part"])
                for e in near[-TOUCHES_SHOWN:]
            ]
        moments.append(moment)
    return moments


def extend_to_goals(events, moments, duration, reach=30.0):
    """Let a touch that leads to a goal run to the end of the goal's clip. Set cuts are kept."""
    changed = 0
    for event in events:
        t = event["t"]
        ends = [m["span"][1] for m in moments if m.get("span") and m["span"][0] <= t < m["span"][1]]
        if ends and "cut" not in event and t + 3 < min(ends) <= t + reach:
            event["cut"] = [max(0.0, t - 4), min(duration, min(ends))]
            changed += 1
    return changed


def compact(item):
    keys = ("t", "start", "end", "kit", "uid", "who", "tracklet", "box", "ball", "part", "contacts")
    keys += ("action", "duel", "possession_lost", "gained", "confidence", "pressure", "live")
    return {k: item[k] for k in keys}


def player_event(item, found):
    """An involvement in the shape the player editor and the stats tables already use."""
    receiver = None
    if item.get("next") is not None and item["action"] in ("pass_complete", "assist"):
        other = found[item["next"]]["who"]
        receiver = other if isinstance(other, str) else None
    x, y, w, h = item["box"]
    feet = np.hypot(max(0, abs(x + w / 2 - item["ball"][0]) - 0.33 * w), y + 0.95 * h - item["ball"][1])
    return dict(
        t=item["t"],
        uid=item["uid"],
        box=item["box"],
        # x, y, size, detector confidence, distance from the feet in body heights
        ball=[*item["ball"], item["confidence"], round(float(feet / h), 3)],
        start=item["start"],
        end=item["end"],
        estimate=dict(
            action=item["gained"]
            if item["gained"] and item["action"] == "touch" and not item["possession_lost"]
            else item["action"],
            duel=item["duel"],
            possession_lost=item["possession_lost"],
            gained=item["gained"],
            part=item["part"],
            contacts=item["contacts"],
            receiver=receiver,
            reason=item["reason"],
            confidence=item["confidence"],
            identity=item.get("identity"),
            live=item["live"],
        ),
    )


class MatchAnalysis:
    """Scan state and cached results for one game."""

    def __init__(self, key, preview, duration):
        self.key, self.preview, self.duration = key, Path(preview), duration
        self.folder = veo_match.storage(key)
        self.lock = threading.Lock()
        self.result = None
        self.rate = None
        self.ball_rate = None
        self.note = ""

    def blocks(self):
        total = len(range(0, int(np.ceil(self.duration)), veo_match.BLOCK))
        return total - len(veo_match.missing_blocks(self.folder, self.duration)), total

    def ball_blocks(self):
        """Minutes of the every-frame ball scan that are done, and how many it needs."""
        if not veo_ball.model_path():
            return 0, 0
        total = len(range(0, int(np.ceil(self.duration)), veo_ball.BLOCK))
        return total - len(veo_ball.missing_blocks(veo_ball.storage(self.folder), self.duration)), total

    def scanned(self):
        done, total = self.blocks()
        ball_done, ball_total = self.ball_blocks()
        return done == total and ball_done == ball_total

    def remaining(self):
        """Seconds of work left in the scan, from the measured speed once it is known."""
        done, total = self.blocks()
        rate = self.rate or 1.3  # footage seconds per second on a mid-range GPU
        ball_done, ball_total = self.ball_blocks()
        ball_rate = self.ball_rate or 0.7
        return (total - done) * veo_match.BLOCK / rate + (ball_total - ball_done) * veo_ball.BLOCK / ball_rate

    def scan(self, team, progress):
        if self.scanned():
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        model = veo_match.ball_model_path(download=True, progress=progress)
        self.note = "" if model else "Ball detector unavailable. Using the general detector."
        started, first = time.monotonic(), None

        def report(t):
            nonlocal first
            if first is None:
                first = t
            elapsed = time.monotonic() - started
            if elapsed > 5 and t > first:
                self.rate = (t - first) / elapsed
            done, total = self.blocks()
            left = self.remaining()
            progress(
                f"Tracking players and the ball · {done} of {total} minutes · "
                + (f"about {max(1, round(left / 60))} min left" if self.rate else "starting")
            )

        veo_match.scan(self.preview, self.folder, self.duration, report, team, model)
        self.scan_ball(progress)

    def scan_ball(self, progress):
        """The second pass: the ball on every frame. Skipped when its network is not installed."""
        done, total = self.ball_blocks()
        if done == total:
            return
        started, before = time.monotonic(), done

        def report(_):
            # Several stretches are read at once, so the pace is counted in finished minutes.
            done, total = self.ball_blocks()
            elapsed = time.monotonic() - started
            if elapsed > 5 and done > before:
                self.ball_rate = (done - before) * veo_ball.BLOCK / elapsed
            left = self.remaining()
            progress(
                f"Following the ball on every frame · {done} of {total} minutes · "
                + (f"about {max(1, round(left / 60))} min left" if self.ball_rate else "starting")
            )

        veo_ball.scan(self.preview, veo_ball.storage(self.folder), self.duration, report)

    def load(self, profiles, team, clips=()):
        """A saved result for these exact profiles, or None."""
        wanted = signature(profiles, team, clips)
        with self.lock:
            if self.result and self.result["signature"] == wanted:
                return self.result
        try:
            saved = json.loads((self.folder / RESULT).read_text())
        except (OSError, ValueError):
            return None
        if saved.get("signature") != wanted or saved.get("version") != VERSION:
            return None
        with self.lock:
            self.result = saved
        return saved

    def run(self, profiles, team, progress, clips=()):
        saved = self.load(profiles, team, clips)
        if saved:
            return saved
        self.scan(team, progress)
        result = analyse(self.folder, self.duration, team, profiles, progress, clips, self.preview)
        write_json(self.folder / RESULT, result)
        with self.lock:
            self.result = result
        return result

    def summary(self):
        done, total = self.blocks()
        saved = self.result
        if saved is None:
            try:
                saved = json.loads((self.folder / RESULT).read_text())
            except (OSError, ValueError):
                saved = None
        return dict(
            scanned=done,
            minutes=total,
            ready=self.scanned(),
            eta=round(self.remaining()),
            note=self.note,
            summary=saved["summary"] if saved else None,
        )
