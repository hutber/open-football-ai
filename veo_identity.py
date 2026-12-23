"""Name tracklets across a whole match.

Shirt numbers read during a tracklet anchor it. Every anchored tracklet then teaches what that
player looks like in this match, so tracklets without a readable number can be compared with
the whole squad, and two visible players are never given the same name.
"""

from __future__ import annotations

import numpy as np

from veo_tracks import frame_slices, to_frame, world

SHARP = 14.0  # how strongly appearance separates teammates; fitted on held-out tracklets
OWN, OTHER = 0.82, 0.18  # through a same-kit crossing, the tracker's own guess is usually right
CERTAIN = 0.6
PARTIAL = 0.15  # how far a one-digit reading counts against a two-digit number containing it
LEARN = 0.9  # belief needed before a tracklet is added to a player's examples
ROUNDS = 3
SQUAD_SAMPLE = 60  # tracklets needed before a team's own appearance model is fitted


def number_votes(data, owner, kits, team):
    """Attach each read number to the player whose upper back it sits on."""
    people, numbers, readings = data["people"], data["numbers"], data["readings"]
    lo, hi = frame_slices(people[:, 0], len(data["times"]))
    votes = {}
    for (f, u, v, kit, height, _), (number, score, margin) in zip(numbers, readings):
        if number < 0 or int(kit) != team:
            continue
        f = int(f)
        rows = people[lo[f] : hi[f]]
        x, y, w, h = rows[:, 1], rows[:, 2], rows[:, 3], rows[:, 4]
        inside = (
            (x + 0.06 * w <= u)
            & (u <= x + 0.94 * w)
            & (y + 0.11 * h <= v)
            & (v <= y + 0.49 * h)
            & (0.065 * h <= height)
            & (height <= 0.32 * h)
        )
        if not inside.any():
            continue
        j = np.flatnonzero(inside)
        j = j[np.argmin(np.abs(x[j] + w[j] / 2 - u) / w[j])]
        tracklet = owner[lo[f] + j]
        if kits[tracklet] != team:
            continue
        tally = votes.setdefault(int(tracklet), {})
        tally[int(number)] = tally.get(int(number), 0) + 0.5 + min(1.0, 4 * max(0.0, margin))
    return votes


def part_of(read, number):
    """Whether a one-digit reading could be half of this two-digit squad number."""
    return number is not None and 0 <= read <= 9 and number >= 10 and str(read) in str(number)


def anchored(tally):
    """A number read repeatedly on one tracklet, clearly ahead of any other reading."""
    ranked = sorted(tally.items(), key=lambda item: -item[1])
    if ranked[0][1] >= 3 and (len(ranked) == 1 or ranked[0][1] >= 3 * ranked[1][1]):
        return ranked[0][0]
    return None


def summaries(data, owner, count):
    """First and last frame, size and average appearance of each tracklet."""
    people = data["people"]
    frames = people[:, 0].astype(np.int64)
    first = np.full(count, np.iinfo(np.int64).max)
    last = np.full(count, -1)
    np.minimum.at(first, owner, frames)
    np.maximum.at(last, owner, frames)
    size = np.bincount(owner, minlength=count)
    looks = np.zeros((count, data["looks"].shape[1]), np.float32)
    seen = np.zeros(count)
    rows = data["look_rows"]
    # Weight clear, large views more than distant ones.
    weight = np.clip(people[rows, 4] / 120, 0.25, 1) * people[rows, 5]
    order = np.argsort(owner[rows], kind="stable")
    ids, starts = np.unique(owner[rows][order], return_index=True)
    step = 200_000  # keeps the float32 copy of a two-hour match out of memory
    for a in range(0, len(order), step):
        part = order[a : a + step]
        vectors = data["looks"][part].astype(np.float32) * weight[part, None]
        cut = starts[(starts >= a) & (starts < a + step)] - a
        cut = np.unique(np.concatenate(([0], cut)))
        sums = np.add.reduceat(vectors, cut, axis=0)
        np.add.at(looks, owner[rows][part[cut]], sums)
    np.add.at(seen, owner[rows], weight)
    del ids
    norm = np.linalg.norm(looks, axis=1, keepdims=True)
    looks = np.divide(looks, norm, out=np.zeros_like(looks), where=norm > 0)
    crowns = np.zeros((count, 3))
    np.add.at(crowns, (owner, data["crowns"].astype(int)), 1)
    return dict(first=first, last=last, size=size, looks=looks, seen=seen, crowns=crowns)


def view_tracklets(data, owner, views):
    """Tracklets under the views a person confirmed by hand."""
    people, times = data["people"], data["times"]
    lo, hi = frame_slices(people[:, 0], len(times))
    found = []
    for view in views:
        f = int(np.argmin(np.abs(times - view["t"])))
        if abs(times[f] - view["t"]) > 0.12 or not view.get("box"):
            continue
        x, y, w, h = view["box"]
        rows = people[lo[f] : hi[f]]
        if not len(rows):
            continue
        left = np.maximum(rows[:, 1], x)
        top = np.maximum(rows[:, 2], y)
        right = np.minimum(rows[:, 1] + rows[:, 3], x + w)
        bottom = np.minimum(rows[:, 2] + rows[:, 4], y + h)
        overlap = np.clip(right - left, 0, None) * np.clip(bottom - top, 0, None)
        share = overlap / (rows[:, 3] * rows[:, 4] + w * h - overlap)
        j = int(share.argmax())
        if share[j] >= 0.45:
            found.append(int(owner[lo[f] + j]))
    return found


def split_shared(label_tracklets, summary, profiles, pinned):
    """Two players with one number: separate their tracklets by appearance, seeded by profiles."""
    looks = summary["looks"]
    seeds = []
    for profile in profiles:
        own = [t for t in pinned.get(profile["id"], []) if summary["seen"][t] > 0]
        crown = {"light": 1, "dark": 2}.get(profile.get("variant"))
        if crown:
            other = 3 - crown
            for t in label_tracklets:
                counts = summary["crowns"][t]
                if counts[crown] >= 4 and counts[crown] > 4 * counts[other] and summary["seen"][t] > 0:
                    own.append(t)
        seeds.append(sorted(set(own)))
    if any(not s for s in seeds):
        return {profile["id"]: seeds[i] for i, profile in enumerate(profiles)}
    centres = np.stack([looks[s].mean(0) for s in seeds])
    for _ in range(4):
        centres /= np.linalg.norm(centres, axis=1, keepdims=True)
        groups = [list(s) for s in seeds]
        taken = {t for s in seeds for t in s}
        for t in label_tracklets:
            if t in taken or summary["seen"][t] <= 0:
                continue
            score = centres @ looks[t]
            order = np.argsort(-score)
            if score[order[0]] - score[order[1]] > 0.04:
                groups[order[0]].append(t)
        centres = np.stack([looks[g].mean(0) for g in groups])
    return {profile["id"]: groups[i] for i, profile in enumerate(profiles)}


def appearance(looks, seen, gallery):
    """Similarity of each tracklet to every known player: nearest examples plus the average."""
    scores = np.zeros((len(looks), len(gallery)))
    for k, members in enumerate(gallery):
        centre = members.mean(0)
        centre /= np.linalg.norm(centre) or 1
        sims = looks @ members.T
        top = min(3, sims.shape[1])
        nearest = np.sort(sims, axis=1)[:, -top:].mean(1)
        scores[:, k] = 0.5 * (looks @ centre) + 0.5 * nearest
    scores[seen <= 0] = 0
    return scores


def held_out(looks, labels, groups):
    """How often appearance alone names an anchored tracklet when it is left out of the gallery."""
    right = total = 0
    for k in range(len(groups)):
        for t in groups[k]:
            gallery = [looks[[m for m in group if m != t]] for group in groups]
            if any(len(g) == 0 for g in gallery):
                continue
            guess = appearance(looks[t : t + 1], np.ones(1), gallery)[0].argmax()
            right += guess == k
            total += 1
    return right / total if total else None


def persons(data, owner, kits, parents, summary):
    """Join tracklets that are clearly one player picked up again, whatever their name."""
    root = np.arange(len(kits))

    def find(t):
        while root[t] != t:
            root[t] = root[root[t]]
            t = root[t]
        return t

    for kit in sorted(set(kits[kits >= 0].tolist())):
        members = np.flatnonzero((kits == kit) & (summary["size"] > 0))
        order = members[np.argsort(summary["first"][members])]
        for t, sources in rejoin(data, owner, summary, kits, kit, parents, order).items():
            for source, weight in sources:
                if weight >= 0.6:
                    root[find(t)] = find(source)
    return np.array([find(t) for t in range(len(kits))])


def identify(data, owner, kits, parents, team, profiles, summary=None):
    """Probability of every squad label for every tracklet of one team.

    profiles: dicts with id, number, optional variant and views (t and box) confirmed by hand.
    Returns labels, the probabilities per tracklet and a short report of how it went.
    """
    count = len(kits)
    summary = summary or summaries(data, owner, count)
    votes = number_votes(data, owner, kits, team)
    anchors = {}
    for tracklet, tally in votes.items():
        number = anchored(tally)
        if number is not None:
            anchors.setdefault(number, []).append(tracklet)
    pinned = {p["id"]: view_tracklets(data, owner, p.get("views", [])) for p in profiles}
    # Squad numbers need several independent sightings. One misread is not a new player.
    labels, groups = [], []
    by_number = {}
    for p in profiles:
        if str(p.get("number", "")).isdigit():
            by_number.setdefault(int(p["number"]), []).append(p)
    for number in sorted(set(anchors) | set(by_number)):
        tracklets = anchors.get(number, [])
        shared = [p for p in by_number.get(number, [])]
        if len(shared) > 1:
            split = split_shared(tracklets, summary, shared, pinned)
            for p in shared:
                labels.append(dict(number=number, profile=p["id"]))
                groups.append(split[p["id"]])
            continue
        own = list(tracklets)
        if shared:
            own += pinned.get(shared[0]["id"], [])
        frames = sum(summary["size"][t] for t in own)
        if shared or (len(tracklets) >= 4 and frames >= 150):
            labels.append(dict(number=number, profile=shared[0]["id"] if shared else None))
            groups.append(sorted(set(own)))
    for p in profiles:
        if not str(p.get("number", "")).isdigit() and pinned.get(p["id"]):
            labels.append(dict(number=None, profile=p["id"]))
            groups.append(pinned[p["id"]])
    usable = [[t for t in g if summary["seen"][t] > 0] for g in groups]
    keep = [i for i, g in enumerate(usable) if g]
    labels = [labels[i] for i in keep]
    groups = [usable[i] for i in keep]
    report = dict(labels=len(labels), anchored=sum(len(g) for g in groups))
    if not labels:
        return labels, np.zeros((count, 0)), summary, report
    looks = summary["looks"]
    report["appearance_check"] = held_out(looks, labels, groups)
    members = np.flatnonzero((kits == team) & (summary["size"] > 0))
    order = members[np.argsort(summary["first"][members])]
    links = rejoin(data, owner, summary, kits, team, parents, order)
    children = {}
    for t in order:
        for p, w in links[int(t)]:
            children.setdefault(p, []).append((int(t), w))
    pins = [(t, k) for k, label in enumerate(labels) for t in pinned.get(label["profile"], [])]
    belief = None
    for _ in range(ROUNDS):
        evidence = weigh(looks, summary, groups, labels, votes, pins, kits, team)
        belief = exclusive(spread(evidence, order, links, children), summary, order)
        # Confident tracklets show the same player from other sides. Learn from them too.
        grown = []
        for k, group in enumerate(groups):
            sure = np.flatnonzero(
                (belief[:, k] >= LEARN) & (summary["seen"] > 0) & (summary["size"] >= 8)
            )
            grown.append(sorted(set(group) | set(sure.tolist())))
        if grown == groups:
            break
        groups = grown
    report["team_tracklets"] = int(len(members))
    report["gallery"] = [len(g) for g in groups]
    return labels, belief, summary, report


def discriminant(looks, groups, team_rows, size=48, shrink=0.3):
    """Likelihood of each tracklet under every known player, and under "someone else".

    The squad's own footage decides which differences matter: appearance is projected onto the
    directions in which this team's players vary, and each player is a cluster in that space.
    """
    centred = looks - looks[team_rows].mean(0)
    _, _, axes = np.linalg.svd(centred[team_rows], full_matrices=False)
    size = min(size, len(axes))
    points = centred @ axes[:size].T
    spread_all = np.atleast_2d(np.cov(points[team_rows].T))
    centres = np.stack([points[g].mean(0) for g in groups])
    residual = np.concatenate([points[g] - points[g].mean(0) for g in groups])
    within = residual.T @ residual / max(1, len(residual) - len(groups))
    scale = np.trace(within) / max(1e-9, np.trace(spread_all))
    within = (1 - shrink) * within + shrink * np.diag(np.diag(spread_all)) * max(scale, 0.05)
    scores = np.column_stack(
        [gaussian(points, centre, within) for centre in centres]
        + [gaussian(points, np.zeros(size), spread_all)]
    )
    scores -= scores.max(1, keepdims=True)
    return np.exp(np.clip(scores, -14, 0))


def gaussian(points, centre, covariance):
    inverse = np.linalg.inv(covariance)
    delta = points - centre
    _, logdet = np.linalg.slogdet(covariance)
    return -0.5 * np.einsum("nd,de,ne->n", delta, inverse, delta) - 0.5 * logdet


def weigh(looks, summary, groups, labels, votes, pins, kits, team):
    """What each tracklet says on its own: appearance, numbers read on it and confirmed views."""
    count = len(kits)
    team_rows = np.flatnonzero((kits == team) & (summary["seen"] > 0) & (summary["size"] >= 4))
    if len(team_rows) >= SQUAD_SAMPLE:
        evidence = discriminant(looks, groups, team_rows)
    else:
        # Too little footage to learn this squad. Fall back to plain similarity.
        scores = appearance(looks, summary["seen"], [looks[g] for g in groups])
        typical = float(np.median([scores[g, k].mean() for k, g in enumerate(groups)]))
        evidence = np.hstack(
            (np.exp(SHARP * (scores - typical)), np.full((count, 1), np.exp(-SHARP * 0.07)))
        )
    evidence[summary["seen"] <= 0] = 1
    for tracklet, tally in votes.items():
        for number, weight in tally.items():
            matches = [k for k, label in enumerate(labels) if label["number"] == number]
            # A read number rules the others out, and is split between players who share it.
            boost = np.full(len(labels) + 1, np.exp(-0.9 * weight))
            # One digit of a two-digit number is often all that is read: 18 seen as 8 or 1.
            for k, label in enumerate(labels):
                if part_of(number, label["number"]):
                    boost[k] = np.exp(-PARTIAL * weight)
            boost[matches if matches else -1] = 1
            evidence[tracklet] *= boost
    for tracklet, k in pins:
        evidence[tracklet] = 1e-6
        evidence[tracklet, k] = 1
    evidence[kits != team] = 0
    evidence[kits != team, -1] = 1
    return evidence / evidence.sum(1, keepdims=True)


def spread(evidence, order, links, children):
    """Carry identity along each player's path, forwards and backwards in time."""
    forward = evidence.copy()
    for t in order:
        if links[int(t)]:
            prior = sum(w * forward[p] for p, w in links[int(t)])
            share = sum(w for _, w in links[int(t)])
            prior = prior + (1 - share) / evidence.shape[1]
            forward[t] = evidence[t] * prior
            forward[t] /= forward[t].sum()
    backward = evidence.copy()
    for t in order[::-1]:
        if int(t) in children:
            message = np.ones(evidence.shape[1])
            for c, w in children[int(t)]:
                message *= w * backward[c] / np.maximum(1e-9, backward[c].max()) + (1 - w)
            backward[t] = evidence[t] * message
            backward[t] /= backward[t].sum()
    belief = forward * backward / np.maximum(1e-9, evidence)
    return belief / np.maximum(1e-12, belief.sum(1, keepdims=True))


def rejoin(data, owner, summary, kits, team, parents, order):
    """Where each tracklet may have come from: a crossing, or a player picked up again nearby."""
    people, times = data["people"], data["times"]
    chain = world(data["camera"], times)
    count = len(kits)
    first_row = np.full(count, -1)
    last_row = np.full(count, -1)
    rows = np.arange(len(people))
    last_row[owner] = rows
    first_row[owner[::-1]] = rows[::-1]
    ended = order[np.argsort(summary["last"][order], kind="stable")]
    ends = summary["last"][ended]
    links = {}
    for t in order:
        t = int(t)
        own = [p for p in parents[t] if kits[p] == team]
        if own:
            links[t] = [(own[0], OWN), (own[1], OTHER)] if len(own) == 2 else [(own[0], OWN)]
            continue
        start = summary["first"][t]
        box = people[first_row[t], 1:5]
        centre = box[:2] + box[2:] / 2
        found = []
        for e in ended[np.searchsorted(ends, start - 25) : np.searchsorted(ends, start)]:
            e = int(e)
            gap = start - summary["last"][e]
            if e == t or gap < 1 or times[start] - times[summary["last"][e]] > 2.6:
                continue
            old = people[last_row[e], 1:5]
            moved = to_frame(chain, summary["last"][e], start, old[:2] + old[2:] / 2)[0]
            dist = np.linalg.norm(moved - centre) / box[3]
            if dist < 0.5 + 0.12 * gap and abs(np.log(old[3] / box[3])) < 0.45:
                found.append((e, float(np.exp(-2.5 * dist / (1 + 0.1 * gap)))))
        total = sum(w for _, w in found)
        links[t] = [(e, 0.8 * w / max(total, 1)) for e, w in found]
    return links


def exclusive(belief, summary, order):
    """Two players on screen together cannot both be the same person."""
    belief = belief.copy()
    labels = belief.shape[1] - 1
    for k in range(labels):
        claimed = [t for t in order if belief[t, k] >= 0.5]
        claimed.sort(key=lambda t: summary["first"][t])
        for i, a in enumerate(claimed):
            for b in claimed[i + 1 :]:
                if summary["first"][b] > summary["last"][a]:
                    break
                weaker = (
                    a if belief[a, k] * summary["size"][a] < belief[b, k] * summary["size"][b] else b
                )
                belief[weaker, k] = 0
                belief[weaker] /= max(1e-12, belief[weaker].sum())
    return belief


def appearances(labels, belief, summary, times, index):
    """Stretches of the recording where one squad label is on screen, with its tracklets."""
    chosen = [t for t in np.flatnonzero((belief[:, index] >= CERTAIN) & (summary["size"] > 0))]
    spans = sorted((float(times[summary["first"][t]]), float(times[summary["last"][t]])) for t in chosen)
    merged = []
    for start, end in spans:
        if merged and start - merged[-1][1] <= 0.6:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged, {int(t) for t in chosen}
