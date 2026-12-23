import unittest

import numpy as np

import veo_analysis
import veo_events
import veo_identity
import veo_tracks

H = 100.0  # player height in pixels


def match(spots, ball, numbers=(), frames=None, looks=None):
    """A synthetic scan. spots: name → (kit, x per frame or None). ball: (x, y) per frame."""
    n = frames or len(ball)
    people, kits, look_rows, vectors, order = [], [], [], [], []
    for f in range(n):
        for name, (kit, xs) in spots.items():
            if xs[f] is None:
                continue
            people.append((f, xs[f] - 20, 300, 40, H, 0.9))
            kits.append((0.6, 0.0) if kit == 0 else (0.0, 0.6) if kit == 1 else (0.0, 0.0))
            order.append(name)
            if looks and f % 2 == 0:
                look_rows.append(len(people) - 1)
                vectors.append(looks[name])
    balls = [(f, x, y, 9, 0.3) for f, (x, y) in enumerate(ball) if x is not None]
    rows = [(f, x, 300 + 0.3 * H, kit, 14, 10) for f, x, kit, _ in numbers]
    return dict(
        times=np.arange(n) / 10,
        camera=np.tile(np.array([1, 0, 0, 0, 1, 0], np.float32), (n, 1)),
        support=np.full(n, 100),
        balls=np.array(balls, float).reshape(-1, 5),
        people=np.array(people, float).reshape(-1, 6),
        features=np.zeros((len(people), 15), np.float32),
        kits=np.array(kits, np.float32).reshape(-1, 2),
        crowns=np.zeros(len(people), np.int8),
        numbers=np.array(rows, float).reshape(-1, 6),
        readings=np.array([(number, 0.8, 0.1) for *_, number in numbers], np.float32).reshape(-1, 3),
        digits=np.zeros((len(rows), 22, 26), np.uint8),
        look_rows=np.array(look_rows, np.int64),
        looks=np.array(vectors, np.float16).reshape(-1, 8),
    ), order


def passing_move():
    """Purple A passes to purple B, whose pass is cut out by red C."""
    a, b, c = 200.0, 700.0, 1200.0
    feet = 300 + 0.95 * H
    ball = [(a + 8, feet)] * 8
    ball += [(a + 8 + (b - a) * i / 10, feet) for i in range(1, 11)]
    ball += [(b + 8, feet)] * 8
    ball += [(b + 8 + (c - b) * i / 10, feet) for i in range(1, 11)]
    ball += [(c + 8, feet)] * 8
    n = len(ball)
    return {"a": (0, [a] * n), "b": (0, [b] * n), "c": (1, [c] * n)}, ball


def analyse(data):
    fit = veo_tracks.heights(data)
    owner, uids, kits, parents = veo_tracks.tracklets(data)
    path = veo_tracks.ball_path(data, fit)
    found, full = veo_events.involvements(data, path, owner, uids, kits, fit)
    return (
        owner,
        uids,
        kits,
        parents,
        path,
        veo_events.outcomes(veo_events.merge(found), full, data["times"]),
    )


class Tracking(unittest.TestCase):
    def test_each_player_keeps_one_tracklet_and_its_kit(self):
        spots, ball = passing_move()
        data, order = match(spots, ball)
        owner, _, kits, _, _, _ = analyse(data)
        for name, kit in (("a", 0), ("b", 0), ("c", 1)):
            ids = {owner[i] for i, who in enumerate(order) if who == name}
            self.assertEqual(len(ids), 1)
            self.assertEqual(kits[ids.pop()], kit)

    def test_ball_path_ignores_a_weak_stationary_spot(self):
        spots, ball = passing_move()
        data, _ = match(spots, ball)
        stray = np.array([(f, 1500, 120, 9, 0.07) for f in range(len(ball))], float)
        data["balls"] = np.concatenate((data["balls"], stray))
        data["balls"] = data["balls"][np.argsort(data["balls"][:, 0], kind="stable")]
        path = veo_tracks.ball_path(data, veo_tracks.heights(data))
        self.assertTrue(np.isfinite(path[:, 0]).all())
        self.assertTrue((path[:, 0] < 1400).all())

    def test_same_kit_crossing_cuts_the_tracklets(self):
        n = 40
        first = [200 + 10 * f for f in range(n)]
        second = [600 - 10 * f for f in range(n)]
        data, order = match({"a": (0, first), "b": (0, second)}, [(None, None)] * n)
        owner, uids, _, parents = veo_tracks.tracklets(data)
        a_ids = {owner[i] for i, who in enumerate(order) if who == "a"}
        self.assertGreater(len(a_ids), 1)
        later = max(a_ids)
        self.assertEqual(len(parents[later]), 2)


class Events(unittest.TestCase):
    def test_a_lost_challenge_is_won_by_the_opponent(self):
        def touch(start, kit, who, pressure):
            return dict(
                start=start, end=start + 0.2, first=0, last=0, kit=kit, who=who, pressure=pressure,
                speed_out=0.5,
            )

        found = [touch(0, 0, "a", 0.4), touch(0.5, 1, "b", 0.4), touch(3, 1, "c", 2)]
        found = veo_events.outcomes(found, np.zeros((1, 4)), np.zeros(1))
        self.assertEqual([e["duel"] for e in found], ["lost", "won", "unknown"])
        self.assertEqual([e["possession_lost"] for e in found], [True, False, False])

    def test_pass_then_interception(self):
        spots, ball = passing_move()
        data, _ = match(spots, ball)
        *_, found = analyse(data)
        self.assertEqual([e["kit"] for e in found], [0, 0, 1])
        first, second, third = found
        self.assertEqual(first["action"], "pass_complete")
        self.assertFalse(first["possession_lost"])
        self.assertTrue(second["possession_lost"])
        self.assertEqual(second["action"], "pass_missed")
        self.assertEqual(third["gained"], "interception")

    def test_ball_rolling_past_a_player_is_not_a_touch(self):
        n = 40
        feet = 300 + 0.95 * H
        ball = [(100 + 30 * f, feet) for f in range(n)]
        data, _ = match({"a": (0, [700.0] * n)}, ball)
        *_, found = analyse(data)
        self.assertEqual(found, [])

    def test_hidden_ball_is_bridged_but_never_counts_alone(self):
        spots, ball = passing_move()
        hidden = [(None, None) if 3 <= f <= 6 else p for f, p in enumerate(ball)]
        data, _ = match(spots, hidden)
        *_, found = analyse(data)
        self.assertEqual(found[0]["action"], "pass_complete")


class Identity(unittest.TestCase):
    def looks(self):
        vectors = np.eye(8, dtype=np.float32)
        return {"a": vectors[0], "b": vectors[1], "c": vectors[2]}

    def test_number_anchor_then_appearance_names_a_later_tracklet(self):
        n = 120
        # A leaves the picture for three seconds and returns somewhere else.
        a = [200.0 if f < 40 else None if f < 70 else 1300.0 for f in range(n)]
        b = [700.0] * n
        numbers = [(f, 200.0, 0, 18) for f in range(5, 25, 2)] + [
            (f, 700.0, 0, 7) for f in range(5, 25, 2)
        ]
        data, order = match({"a": (0, a), "b": (0, b)}, [(None, None)] * n, numbers, looks=self.looks())
        owner, uids, kits, parents = veo_tracks.tracklets(data)
        profiles = [dict(id="jamie", number="18", views=[]), dict(id="kyle", number="7", views=[])]
        labels, belief, summary, report = veo_identity.identify(data, owner, kits, parents, 0, profiles)
        jamie = next(k for k, label in enumerate(labels) if label["profile"] == "jamie")
        later = {owner[i] for i, who in enumerate(order) if who == "a" and data["people"][i, 0] >= 70}
        self.assertEqual(len(later), 1)
        self.assertGreater(belief[later.pop(), jamie], 0.6)
        spans, _ = veo_identity.appearances(labels, belief, summary, data["times"], jamie)
        self.assertEqual(len(spans), 2)

    def test_unknown_teammate_is_not_forced_onto_a_saved_player(self):
        n = 60
        numbers = [(f, 200.0, 0, 18) for f in range(5, 25, 2)]
        looks = self.looks()
        data, order = match(
            {"a": (0, [200.0] * n), "b": (0, [700.0] * n)}, [(None, None)] * n, numbers, looks=looks
        )
        owner, uids, kits, parents = veo_tracks.tracklets(data)
        profiles = [dict(id="jamie", number="18", views=[])]
        labels, belief, _, _ = veo_identity.identify(data, owner, kits, parents, 0, profiles)
        other = {owner[i] for i, who in enumerate(order) if who == "b"}.pop()
        self.assertLess(belief[other, 0], 0.2)


class SavedReviews(unittest.TestCase):
    def entry(self, *moments):
        return dict(
            seconds=30.0,
            spans=[[0, 30]],
            events=[
                dict(
                    t=t,
                    uid=1,
                    box=[10, 10, 40, 100],
                    ball=[30, 105, 9, 0.8, 0.05],
                    rows=[[t, 10, 10, 40, 100]],
                    estimate=dict(action="pass_complete", live=live, confidence=0.8),
                )
                for t, live in moments
            ],
        )

    def test_match_events_keep_reviews_and_deleted_touches(self):
        from veo_session import add_match_events, player

        person = player("Jamie")
        person["events"] = [dict(t=100.2, box=None, seed=None, status="keep", cut=[97, 103])]
        person["deleted_touches"] = [200.0]
        added = add_match_events(
            person, self.entry((100.0, True), (200.5, True), (300.0, True), (400.0, False)), "abc"
        )
        self.assertEqual(added, 1)
        kept = person["events"][0]
        self.assertEqual((kept["t"], kept["status"], kept["cut"]), (100.2, "keep", [97, 103]))
        self.assertEqual(kept["estimate"]["action"], "pass_complete")
        self.assertEqual([e["t"] for e in person["events"]], [100.2, 300.0])
        self.assertEqual(person["events"][1]["status"], "review")
        self.assertEqual(person["match_scan"], "abc")

    def test_processing_again_adds_nothing_twice(self):
        from veo_session import add_match_events, player

        person = player("Jamie")
        add_match_events(person, self.entry((300.0, True)), "abc")
        person["events"][0]["status"] = "skip"
        self.assertEqual(add_match_events(person, self.entry((300.0, True), (300.4, True)), "abd"), 0)
        self.assertEqual([e["status"] for e in person["events"]], ["skip"])
        self.assertEqual(len(person["runs"]), 1)

    def test_unsupported_estimates_go_unless_someone_reviewed_them(self):
        from veo_session import add_match_events, player

        person = player("Jamie")
        add_match_events(
            person, self.entry((100.0, True), (200.0, True), (300.0, True), (400.0, True)), "a"
        )
        person["events"][1]["status"] = "keep"
        person["events"][2]["cut"] = [297, 303]
        add_match_events(person, self.entry((500.0, True)), "b", reviewed=[400.0])
        self.assertEqual([e["t"] for e in person["events"]], [200.0, 300.0, 400.0, 500.0])
        self.assertEqual(len(person["runs"]), 4)


if __name__ == "__main__":
    unittest.main()


class GoalMoments(unittest.TestCase):
    def touch(self, t, kit, who):
        return dict(t=t, start=t, end=t, kit=kit, who=who, speed_out=1.0)

    def test_a_saved_clip_gives_one_moment_at_the_last_touch_before_play_stops(self):
        found = [self.touch(10, 0, "a"), self.touch(12, 0, "b"), self.touch(13, 0, "c")]
        found += [self.touch(20, 1, "d"), self.touch(21, 1, "e")]
        scored = veo_events.finishes(found, [(8, 25, "saved goal clip")])
        self.assertEqual([(g["t"], g["kit"], g["source"]) for g in scored], [(13, 0, "saved goal clip")])
        self.assertEqual(scored[0]["maker"]["who"], "b")
        # Suggesting a scorer never rewrites the involvement itself.
        self.assertNotIn("action", found[2])

    def test_a_touch_before_a_clipped_goal_runs_to_the_end_of_the_clip(self):
        moments = [dict(t=72.6, span=[69, 84]), dict(t=300, about=True)]
        events = [dict(t=60), dict(t=79), dict(t=75, cut=[74, 76]), dict(t=82), dict(t=299)]
        self.assertEqual(veo_analysis.extend_to_goals(events, moments, 83.5), 1)
        self.assertEqual(events[1]["cut"], [75, 83.5])
        # An edited cut, a touch outside the clip and one already reaching its end are left alone.
        self.assertEqual([e.get("cut") for e in events[:1] + events[2:]], [None, [74, 76], None, None])

    def test_a_window_with_nobody_on_the_ball_gives_no_goal(self):
        self.assertEqual(veo_events.finishes([self.touch(3, 0, "a")], [(8, 25, "saved goal clip")]), [])
