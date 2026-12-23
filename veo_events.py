"""Find who played the ball, from the ball's path and every tracked player.

Each involvement is an estimate until someone confirms it. Nothing here names a player.
"""

from __future__ import annotations

import numpy as np

from veo_tracks import UNKNOWN, frame_slices, to_frame, world

FOOT = 0.24  # ball within this many body heights of the feet
LOOSE = 0.42
BRIDGE = 8  # frames a ball may hide behind legs before the path is treated as broken
MERGE = 1.0  # seconds between contacts that still count as one involvement
GRAVITY = 5.4  # body heights per second squared, for a player about 1.8 m tall
HEADED = 0.8  # body heights a ball in the air must be knocked off its flight
TURNED = 1.5  # or body heights a second its velocity must change at the moment of contact
STILL = 0.3  # body heights the ball must travel around a spell for it to count as held


def bridged(path, chain, times):
    """Fill short gaps along a straight line, in the moving camera's own coordinates."""
    full = path.copy()
    seen = np.flatnonzero(np.isfinite(path[:, 0]))
    guessed = np.zeros(len(path), bool)
    for a, b in zip(seen[:-1], seen[1:]):
        if 1 < b - a <= BRIDGE and times[b] - times[a] < 0.11 * BRIDGE:
            for f in range(a + 1, b):
                start = to_frame(chain, a, f, path[a, :2])[0]
                end = to_frame(chain, b, f, path[b, :2])[0]
                share = (f - a) / (b - a)
                full[f, :2] = start + share * (end - start)
                full[f, 2] = path[a, 2]
                full[f, 3] = 0
                guessed[f] = True
    return full, guessed


def observed(path, chain, times, frames, target):
    """Real ball detections in the given frames, as (time, position in the target frame)."""
    seen = []
    for g in frames:
        if 0 <= g < len(path) and path[g, 3] > 0 and abs(times[g] - times[target]) < 1.2:
            seen.append((times[g], to_frame(chain, g, target, path[g, :2])[0]))
    return seen


def movement(seen, tall):
    """Average velocity in body heights per second, or None without two separate sightings."""
    if len(seen) < 2 or seen[-1][0] - seen[0][0] < 0.09:
        return None
    return (seen[-1][1] - seen[0][1]) / (seen[-1][0] - seen[0][0]) / tall


def deflection(before, after, tall, flying=False):
    """How far the ball ends up from where its earlier movement would have taken it.

    Position is steadier than speed when the ball is hidden at a player's feet for a moment.
    Returns the miss in body heights, less an allowance for the ball slowing down.

    A ball in the air slows along its path and drops under gravity without anybody touching
    it, so with `flying` only those two are allowed for: a ball knocked sideways, upwards or
    onwards faster than it came is a touch however far it was already travelling.
    """
    speed = movement(before, tall)
    if speed is None or not after:
        return None
    when, where = after[-1]
    start_time, start = before[-1]
    spell = when - start_time
    expected = start + speed * tall * spell
    travel = np.linalg.norm(speed) * spell
    miss = (where - expected) / tall
    if not flying:
        return float(np.linalg.norm(miss) - 0.3 * travel)
    # Falling: at most what gravity gives a free ball, about 5.4 body heights a second squared.
    miss = miss - np.array([0.0, float(np.clip(miss[1], 0, 0.5 * GRAVITY * spell**2))])
    pace = np.linalg.norm(speed)
    if pace > 0:
        heading = speed / pace
        along = float(miss @ heading)
        # Slowing down along its own path, by up to the whole of the expected travel.
        miss = miss - heading * float(np.clip(along, -travel, 0))
    return float(np.linalg.norm(miss))


def steady(seen, tall):
    """Velocity of a run of sightings in body heights a second, if they lie on one straight run."""
    if len(seen) < 2 or seen[-1][0] - seen[0][0] < 0.09:
        return None
    when = np.array([t for t, _ in seen])
    where = np.array([p for _, p in seen]) / tall
    if len(seen) == 2:
        return (where[1] - where[0]) / (when[1] - when[0])
    fit = np.polyfit(when - when[0], where, 1)
    off = where - (np.outer(when - when[0], fit[0]) + fit[1])
    # A stray detection elsewhere in the picture is not the ball changing course.
    return fit[0] if np.abs(off).max() <= 0.25 else None


def kink(before, after, tall):
    """Change in the ball's velocity across a moment, in body heights a second.

    Uses only the sightings just before and just after, so a header that turns a cross a
    little is seen even though the ball carries on much the same way. Falling faster, as a
    free ball does, is not counted. Three sightings in a line are needed afterwards.
    """
    start = [item for item in before if before[-1][0] - item[0] <= 0.35]
    finish = [item for item in after if item[0] - after[0][0] <= 0.45] if after else []
    if len(finish) < 3:
        return None
    arriving, leaving = steady(start, tall), steady(finish, tall)
    if arriving is None or leaving is None:
        return None
    change = leaving - arriving
    between = (finish[0][0] + finish[-1][0] - start[0][0] - start[-1][0]) / 2
    change[1] -= float(np.clip(change[1], 0, GRAVITY * between))
    return float(np.linalg.norm(change))


STICKY = 0.12  # the player already on the ball keeps it unless someone is clearly nearer


def contacts(data, path, uids, progress=lambda _: None):
    """Frames where the ball is at a player's feet or body, before any football reasoning.

    Yields (frame, [(row, distance from the feet)] nearest first, row of a body contact or None).
    """
    people, times = data["people"], data["times"]
    n = len(times)
    lo, hi = frame_slices(people[:, 0], n)
    for f in np.flatnonzero(np.isfinite(path[:, 0])):
        if f % 6000 == 0:
            progress(times[f])
        boxes = people[lo[f] : hi[f], 1:5]
        if not len(boxes):
            continue
        bx, by = path[f, :2]
        x, y, w, h = boxes.T
        dx = np.maximum(0, np.abs(x + w / 2 - bx) - 0.3 * w)
        foot = np.hypot(dx, y + 0.95 * h - by) / h
        order = np.argsort(foot)
        near = [(int(lo[f] + j), float(foot[j])) for j in order[:4] if foot[j] <= LOOSE]
        body = None
        if not near:
            inside = (
                (bx >= x - 0.1 * w) & (bx <= x + 1.1 * w) & (by >= y - 0.12 * h) & (by <= y + 0.8 * h)
            )
            if inside.any():
                upper = np.flatnonzero(inside)
                body = int(lo[f] + upper[np.argmin(np.abs(x[upper] + w[upper] / 2 - bx) / w[upper])])
        if near or body is not None:
            yield int(f), near, body, float(foot[order[1]]) if len(order) > 1 else 9.0


def pressure(people, lo, hi, kits, owner, frame, index):
    """Distance to the nearest opponent, in the player's own body heights."""
    mine = people[index]
    kit = kits[owner[index]]
    best = 9.0
    for j in range(lo[frame], hi[frame]):
        other = kits[owner[j]]
        if j == index or other == UNKNOWN or kit == UNKNOWN or other == kit:
            continue
        gap = np.hypot(
            mine[1] + mine[3] / 2 - people[j, 1] - people[j, 3] / 2,
            mine[2] + mine[4] - people[j, 2] - people[j, 4],
        )
        best = min(best, gap / mine[4])
    return best


CAPTIVE = 6  # sightings of the ball that never leave one player's feet before they are doubted
CAPTIVE_GAP = 10  # frames unseen that still join two sightings into one run
CAPTIVE_SHARE = 0.8
CAPTIVE_JUMP = 250  # pixels a frame


def captive(data, path, uids):
    """Frames of the path that are really a player's boots, not the ball.

    Bright boots look like a ball to the detector. A real ball arrives at a player or leaves
    them; a run of the path that is at one player's feet nearly throughout never does.
    Such runs are dropped. A dribble seen with no pass into it or out of it goes with them,
    which loses a little rather than counting touches that did not happen.
    """
    people, times = data["people"], data["times"]
    n = len(times)
    lo, hi = frame_slices(people[:, 0], n)
    drop = np.zeros(n, bool)
    seen = np.flatnonzero(np.isfinite(path[:, 0]))
    if not len(seen):
        return drop
    chain = world(data["camera"], times)
    # No ball covers this much ground between sightings: the path has jumped to something else.
    jumped = np.array(
        [
            np.hypot(*(to_frame(chain, a, b, path[a, :2])[0] - path[b, :2])) > CAPTIVE_JUMP * (b - a)
            for a, b in zip(seen[:-1], seen[1:])
        ],
        bool,
    )
    apart = (np.diff(seen) > CAPTIVE_GAP) | (np.diff(times[seen]) > 0.11 * CAPTIVE_GAP)
    breaks = np.flatnonzero(apart | jumped)
    for run in np.split(seen, breaks + 1):
        if len(run) < CAPTIVE:
            continue
        nearest, free = [], False
        for f in run:
            boxes = people[lo[f] : hi[f], 1:5]
            if not len(boxes):
                free = True
                break
            x, y, w, h = boxes.T
            dx = np.maximum(0, np.abs(x + w / 2 - path[f, 0]) - 0.3 * w)
            foot = np.hypot(dx, y + 0.95 * h - path[f, 1]) / h
            near = int(np.argmin(foot))
            if foot[near] > LOOSE:
                # Seen away from everybody: a ball, whatever else the run holds.
                free = True
                break
            nearest.append(int(uids[lo[f] + near]) if foot[near] <= FOOT else -1)
        if free:
            continue
        holders = [who for who in nearest if who >= 0]
        if holders and holders.count(max(set(holders), key=holders.count)) >= CAPTIVE_SHARE * len(run):
            drop[run] = True
    return drop


def involvements(data, path, owner, uids, kits, fit, progress=lambda _: None, rejected=None):
    """Group contact frames into one entry per time a player played the ball."""
    people, times = data["people"], data["times"]
    path = path.copy()
    path[captive(data, path, uids)] = np.nan
    n = len(times)
    lo, hi = frame_slices(people[:, 0], n)
    chain = world(data["camera"], times)
    full, guessed = bridged(path, chain, times)
    spells = []
    for f, near, body, second in contacts(data, full, uids, progress):
        last = spells[-1] if spells else None
        recent = last is not None and times[f] - times[last["frames"][-1]] <= 0.55
        index, foot, aerial, rival = (near[0][0], near[0][1], 0, second) if near else (body, 9.0, 1, 9.0)
        if recent and near:
            # Two players side by side: do not flip between them on every frame.
            for row, distance in near:
                if int(uids[row]) == last["uid"] and distance <= near[0][1] + STICKY:
                    index, foot = row, distance
                    rival = near[0][1] if row != near[0][0] else second
                    break
        uid = int(uids[index])
        if recent and last["uid"] == uid:
            last["frames"].append(f)
            last["rows"].append(index)
            last["foot"].append(foot)
            last["aerial"].append(aerial)
            last["rival"].append(rival)
        else:
            spells.append(
                dict(
                    uid=uid,
                    frames=[f],
                    rows=[index],
                    foot=[foot],
                    aerial=[aerial],
                    rival=[rival],
                    crowd=[],
                )
            )
        spells[-1]["crowd"].append(len(near))
    found = []
    for spell in spells:
        first, last = spell["frames"][0], spell["frames"][-1]
        foot = np.array(spell["foot"])
        aerial = np.array(spell["aerial"], bool)
        real = np.array([not guessed[f] for f in spell["frames"]])
        k = int(np.argmin(np.where(aerial, 9, foot))) if (~aerial).any() else len(foot) // 2
        frame, index = spell["frames"][k], spell["rows"][k]
        tall = people[index, 4]
        before = observed(full, chain, times, range(first - 6, first), frame)
        after = observed(full, chain, times, range(last + 1, last + 7), frame)
        speed_before, speed_after = movement(before, tall), movement(after, tall)
        speed_in = float(np.linalg.norm(speed_before)) if speed_before is not None else None
        speed_out = float(np.linalg.norm(speed_after)) if speed_after is not None else None
        change = deflection(before, after, tall)
        at_feet = int(((foot <= FOOT) & ~aerial).sum())
        # The ball stays with the player instead of rolling through.
        here = [to_frame(chain, f, frame, full[f, :2])[0] for f in spell["frames"]]
        boxes = [
            to_frame(chain, f, frame, people[r, 1:3] + people[r, 3:5] / 2)[0]
            for f, r in zip(spell["frames"], spell["rows"])
        ]
        drift = np.linalg.norm((here[-1] - boxes[-1]) - (here[0] - boxes[0])) / tall
        # A ball lying still beside a standing player is a dead ball, not somebody on the ball.
        around = [p for p in (*(p for _, p in before), *here, *(p for _, p in after)) if np.isfinite(p).all()]
        travelled = float(np.ptp(np.array(around), axis=0).max()) / tall if len(around) > 1 else 0.0
        held = (
            len(foot) >= 3
            and times[last] - times[first] >= 0.25
            and drift < 0.5
            and at_feet >= 1
            and travelled >= STILL
        )
        turned = change is not None and change > 0.55
        kicked = speed_in is None and speed_out is not None and speed_out > 1.6 and at_feet >= 1
        stopped = speed_out is None and speed_in is not None and speed_in > 1.6 and at_feet >= 2
        headed = False
        if aerial.all():
            # Away from the feet only a clear deflection counts.
            knocked, turn = deflection(before, after, tall, flying=True), kink(before, after, tall)
            clear = (knocked is not None and knocked > HEADED) or (turn is not None and turn > TURNED)
            if not (clear and real.any()):
                continue
            headed = turn is not None and turn > TURNED
            part = "upper" if full[frame, 1] < people[index, 2] + 0.3 * people[index, 4] else "body"
        elif turned or held or kicked or stopped:
            part = "foot"
        else:
            if rejected is not None:
                rejected.append(
                    dict(
                        t=float(times[frame]),
                        uid=spell["uid"],
                        frames=len(foot),
                        at_feet=at_feet,
                        change=change,
                        speed_in=speed_in,
                        speed_out=speed_out,
                        drift=float(drift),
                        foot=float(foot.min()),
                        aerial=bool(aerial.all()),
                    )
                )
            continue
        if not real.any():
            continue
        crowded = max(spell["crowd"]) >= 3
        # One frame is only convincing when the ball clearly changes course at the feet.
        sharp = change is not None and change > 1.0
        # A header is over in a frame: the ball's change of course is the evidence.
        if len(spell["frames"]) < 2 and not (sharp and at_feet and not crowded) and not headed:
            continue
        confidence = 0.35
        confidence += 0.25 * bool(turned) + 0.15 * bool(held) + 0.1 * min(1, at_feet / 4)
        confidence += 0.15 * (np.min(spell["rival"]) - foot.min() > 0.15)
        # In a scramble several players reach the ball within a frame or two.
        confidence -= 0.2 * crowded
        found.append(
            dict(
                t=float(times[frame]),
                start=float(times[first]),
                end=float(times[last]),
                frame=int(frame),
                first=int(first),
                last=int(last),
                row=int(index),
                uid=spell["uid"],
                who=spell["uid"],
                tracklet=int(owner[index]),
                kit=int(kits[owner[index]]),
                box=[round(float(v), 1) for v in people[index, 1:5]],
                ball=[round(float(v), 1) for v in full[frame, :3]],
                part=part,
                frames=len(spell["frames"]),
                at_feet=at_feet,
                speed_in=speed_in,
                speed_out=speed_out,
                change=change,
                pressure=round(float(pressure(people, lo, hi, kits, owner, frame, index)), 2),
                confidence=round(float(np.clip(confidence, 0.1, 0.95)), 2),
            )
        )
    return found, full


def merge(found):
    """Quick successive contacts by the same player are one involvement with several touches.

    "who" is the best available identity: a saved player, a re-joined track, or one tracklet.
    """
    found = list(found)
    changed = True
    while changed:
        changed = False
        for i in range(1, len(found) - 1):
            before, item, after = found[i - 1 : i + 2]
            # A flicker to a neighbour between two contacts by the same player is not a pass.
            if (
                before["who"] == after["who"] != item["who"]
                and after["start"] - before["end"] <= 0.8
                and item["frames"] <= 3
                and item["at_feet"] < 3
            ):
                del found[i]
                changed = True
                break
    result = []
    for item in found:
        last = result[-1] if result else None
        if last and last["who"] == item["who"] and item["start"] - last["end"] <= MERGE:
            last["end"], last["last"] = item["end"], item["last"]
            last["contacts"] += 1
            last["speed_out"] = item["speed_out"]
            last["confidence"] = max(last["confidence"], item["confidence"])
            last["pressure"] = min(last["pressure"], item["pressure"])
        else:
            result.append(dict(item, contacts=1))
    return result


def seen_between(path, a, b):
    if b <= a + 1:
        return 1.0
    return float(np.isfinite(path[a + 1 : b, 0]).mean())


def outcomes(found, path, times):
    """Label each involvement from who played the ball next. Unclear sequences stay plain touches."""
    # Reset everything first: a lost challenge also marks the next involvement as the one won.
    for item in found:
        item.update(action="touch", duel="unknown", possession_lost=False, gained=None, reason="")
    for i, item in enumerate(found):
        if item["kit"] == UNKNOWN:
            continue
        following = found[i + 1] if i + 1 < len(found) else None
        earlier = found[i - 1] if i else None
        if earlier and earlier["kit"] != UNKNOWN and item["start"] - earlier["end"] < 8:
            if seen_between(path, earlier["last"], item["first"]) >= 0.3:
                item["previous"] = i - 1
                if earlier["kit"] != item["kit"] and earlier["who"] != item["who"]:
                    close = item["start"] - earlier["end"] < 0.8 and earlier["pressure"] < 0.7
                    item["gained"] = "tackle" if close else "interception"
        if not following or following["kit"] == UNKNOWN or following["start"] - item["end"] > 8:
            continue
        if seen_between(path, item["last"], following["first"]) < 0.3:
            continue
        item["next"] = i + 1
        gap = following["start"] - item["end"]
        if following["who"] == item["who"]:
            item["reason"] = "Kept the ball"
        elif following["kit"] == item["kit"]:
            item.update(action="pass_complete", reason="Next played by a teammate")
        else:
            item["possession_lost"] = True
            # Only an opponent already at the player's feet makes it a challenge.
            if gap < 0.8 and item["pressure"] < 0.7:
                item.update(duel="lost", reason="Opponent took the ball at close range")
                following["duel"] = "won"
            elif (item["speed_out"] or 0) > 2.0:
                item.update(action="pass_missed", reason="Next played by an opponent")
            else:
                item["reason"] = "Next played by an opponent"
    return found


def lineups(data, owner, kits, share=0.8, span=3.0):
    """Spells when each team stands on its own side of the picture, as at a kick-off.

    In open play some players are always beyond an opponent. Returns (start, end) in seconds.
    """
    people, times = data["people"], data["times"]
    n = len(times)
    lo, hi = frame_slices(people[:, 0], n)
    apart = np.zeros(n)
    for f in range(n):
        teams = kits[owner[lo[f] : hi[f]]]
        centre = people[lo[f] : hi[f], 1] + people[lo[f] : hi[f], 3] / 2
        first, second = centre[teams == 0], centre[teams == 1]
        if len(first) >= 3 and len(second) >= 3:
            apart[f] = abs((first[:, None] < second[None]).mean() - 0.5) * 2 >= share
    rate = (len(times) - 1) / max(1e-6, float(times[-1] - times[0]))
    width = max(1, int(span * rate))
    steady = np.convolve(apart, np.ones(width) / width, "same") >= 0.7
    found, start, last = [], None, None
    for f in np.flatnonzero(steady):
        if last is not None and times[f] - times[last] > 20:
            found.append((float(times[start]), float(times[last])))
            start = None
        if start is None:
            start = f
        last = f
    if start is not None:
        found.append((float(times[start]), float(times[last])))
    return found


def kickoffs(data, owner, kits):
    """The stricter line-ups that mark the start of each half, as (time, frame, team)."""
    times = data["times"]
    found = []
    for start, end in lineups(data, owner, kits, share=0.92):
        if end - start >= 3:
            found.append((end, int(np.searchsorted(times, end)), UNKNOWN))
    return found


def restarts(data, owner, kits, path):
    """Kick-offs after a goal, as the time each line-up began.

    Teams also stand apart for a goal kick or a keeper's clearance, but then the ball is beyond
    all of them. At a kick-off it lies between the two teams.
    """
    people, times = data["people"], data["times"]
    lo, hi = frame_slices(people[:, 0], len(times))
    found = []
    for start, end in lineups(data, owner, kits):
        a, b = np.searchsorted(times, [start - 2, end + 2])
        shares = []
        for f in range(a, min(b, len(times))):
            if not np.isfinite(path[f, 0]):
                continue
            known = kits[owner[lo[f] : hi[f]]] != UNKNOWN
            centre = (people[lo[f] : hi[f], 1] + people[lo[f] : hi[f], 3] / 2)[known]
            if len(centre) >= 6:
                shares.append((centre < path[f, 0]).mean())
        if len(shares) >= 5 and 0.2 <= np.median(shares) <= 0.8:
            found.append(start)
    return found


def left_side(data, owner, kits):
    """Which team stands on the left at each line-up, as (time, team). It changes at half-time."""
    people, times = data["people"], data["times"]
    lo, hi = frame_slices(people[:, 0], len(times))
    found = []
    for start, end in lineups(data, owner, kits):
        votes = []
        for f in range(*np.searchsorted(times, [start, end + 0.1])):
            teams = kits[owner[lo[f] : hi[f]]]
            centre = people[lo[f] : hi[f], 1] + people[lo[f] : hi[f], 3] / 2
            if (teams == 0).sum() >= 3 and (teams == 1).sum() >= 3:
                votes.append(np.median(centre[teams == 0]) < np.median(centre[teams == 1]))
        if votes and abs(np.mean(votes) - 0.5) >= 0.4:
            found.append((start, 0 if np.mean(votes) > 0.5 else 1))
    return found


def quiet_after(found, i):
    later = found[i + 1]["start"] if i + 1 < len(found) else found[i]["end"] + 30
    return later - found[i]["end"]


def finishes(found, windows, data=None, sides=()):
    """Suggest who scored in each window (start, end, source). Nothing is changed in place.

    The certainty says how far to trust the name. A goalmouth scramble, or a camera that did
    not sweep towards the goal, leaves it low and the goal is then not credited to anyone.
    """
    scored = []
    times = data["times"] if data else None
    pan = -np.cumsum(data["camera"][:, 2]) if data else None
    for start, end, source in windows:
        inside = [i for i, e in enumerate(found) if start <= e["t"] <= end and e["kit"] != UNKNOWN]
        if not inside:
            continue
        # Play stops when the ball goes in: the first touch followed by nobody on the ball.
        dead = next((i for i in inside if quiet_after(found, i) >= 2.5), None)
        last = dead if dead is not None else max(inside, key=lambda i: (quiet_after(found, i), -i))
        when = found[last]["end"]
        build = [e for e in found[max(0, last - 5) : last + 1] if e["kit"] != UNKNOWN]
        recent = [e["kit"] for e in build if when - e["t"] < 8]
        side = max(set(recent), key=lambda k: (recent.count(k), k == recent[-1]))
        share = recent.count(side) / len(recent)
        swept = None
        nearest = min(sides, key=lambda item: abs(item[0] - when), default=None)
        if pan is not None and nearest is not None and abs(nearest[0] - when) < 1500:
            a, b = np.searchsorted(times, [when - 8, when])
            move = pan[min(b, len(pan) - 1)] - pan[a]
            if abs(move) >= 1200:
                # The team lined up on the left attacks to the right.
                swept = nearest[1] if move > 0 else 1 - nearest[1]
        if swept is not None and (swept == side or share < 0.8):
            agreed, side = swept == side, swept
        else:
            agreed = swept is None and share >= 0.8
        scorer = next((e for e in reversed(build) if e["kit"] == side), None)
        if scorer is None or any(goal["scorer"] is scorer for goal in scored):
            continue
        certainty = 0.3 + 0.25 * (dead is not None) + 0.25 * agreed + 0.15 * (swept is not None)
        if pan is not None:
            # The camera stays on the goal once the ball is in. If it keeps swinging, the ball
            # was still travelling and this touch was a pass towards the finish.
            a, b = np.searchsorted(times, [scorer["end"], scorer["end"] + 4])
            travel = np.abs(pan[a : b + 1] - pan[min(a, len(pan) - 1)]).max() if b > a else 0.0
            if travel > 400:
                certainty = min(certainty, 0.5)
            elif travel <= 200:
                certainty += 0.2
        certainty = min(certainty, 0.95)
        at = found.index(scorer)
        earlier = [e for e in found[max(0, at - 3) : at] if scorer["start"] - e["end"] < 10]
        maker = next(
            (e for e in reversed(earlier) if e["kit"] == side and e["who"] != scorer["who"]), None
        )
        between = earlier[earlier.index(maker) + 1 :] if maker else []
        if maker is not None and not all(e["kit"] == side for e in between):
            maker = None
        scored.append(
            dict(
                t=scorer["t"],
                kit=side,
                source=source,
                certainty=round(certainty, 2),
                scorer=scorer,
                maker=maker,
            )
        )
    return scored
