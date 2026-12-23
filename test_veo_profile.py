"""Offline checks for player views, wide search and recovery of previously missed touches."""

import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import numpy as np

import test_veo
import veo_pitch
from veo_profile import Profiles, shirt_number
from veo_session import Session, player


def view(t, angle="front"):
    return dict(id=uuid.uuid4().hex, angle=angle, x=29, y=28, t=t, box=[15, 10, 28, 65], numbered=False)


def sample():
    return np.full((80, 40, 3), (125, 35, 74), np.uint8)


class ProfileTest(unittest.TestCase):
    def test_recording_and_player_scoped_photos(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "match.mp4"
            source.touch()
            other = source.with_name("next game.mp4")
            other.touch()
            original = Profiles(source)
            one, two = player("Same name"), player("Same name")
            v = view(2)
            original.add(one, "18", v, sample())
            original.add(two, "8", view(2, "side"), sample())
            with self.assertRaises(ValueError):
                original.add(one, "18", view(2), sample())
            with self.assertRaises(ValueError):
                original.add(one, "18", view(7, "../back"), sample())
            self.assertFalse(Profiles(other).records)
            restored = Profiles(source)
            self.assertEqual(restored.get(one)["number"], "18")
            self.assertEqual(restored.get(two)["number"], "8")
            self.assertNotEqual(restored.paths[one["id"]], restored.paths[two["id"]])
            self.assertEqual(restored.paths[one["id"]].parent, source.parent / "Touchline" / source.name)
            np.testing.assert_array_equal(restored.samples(one, source)[0][0], sample())
            with self.assertRaises(ValueError):
                restored.image(two, v["id"])
            restored.remove(one, v["id"])
            self.assertEqual(Profiles(source).get(one)["views"], [])
            self.assertFalse(list(restored.paths[one["id"]].glob("*.png")))
            self.assertEqual(len(Profiles(source).get(two)["views"]), 1)
            source.write_bytes(b"changed")
            self.assertFalse(Profiles(source).records)

    def test_validate_number_and_imported_data(self):
        for value in [18, "12 3", "one", "1234", "../1"]:
            with self.assertRaises(ValueError):
                shirt_number(value)
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "match.mp4"
            source.touch()
            p = player("One")
            db = Profiles(source)
            db.add(p, "18", view(3), sample())
            manifest = db.paths[p["id"]] / "profile.json"
            data = json.loads(manifest.read_text())
            data["views"][0]["box"] = [1]
            manifest.write_text(json.dumps(data))
            self.assertFalse(Profiles(source).records)

    def test_resume_index_and_match_either_end_without_digits(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = test_veo.VeoTest.sample_match(tmp)
            directory = Path(tmp) / "pitch"
            with patch(
                "veo_pitch.wide_detections", return_value=([(15, 10, 28, 65, 0.95)], [])
            ) as detect:
                veo_pitch.build_pitch(source, directory, 20, lambda t: None)
                self.assertEqual(detect.call_count, 20)
                veo_pitch.build_pitch(source, directory, 20, lambda t: None)
                self.assertEqual(detect.call_count, 20)
            with np.load(veo_pitch.block_file(directory, 0)) as data:
                self.assertEqual(data["images"].shape, (20, 80, 40, 3))
                self.assertEqual(data["times"][-1], 19)

            def suggestion(t, score=0.91, near=5):
                return dict(t=t, x=29, y=28, box=[15, 10, 28, 65], score=score, near=near)

            chosen = veo_pitch.shortlist(
                [
                    suggestion(1),
                    suggestion(2),
                    suggestion(300),
                    suggestion(900, 0.86, 0.2),
                    suggestion(5398),
                    suggestion(5399),
                ]
            )
            self.assertEqual([s["t"] for s in chosen], [1, 900, 5398])

    def test_back_numbers_boost_only_the_matching_kit_and_player(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = Path(tmp) / "index.npz"
            digit = np.zeros((32, 36, 3), np.uint8)
            digit[8:25, 12:16] = 255
            np.savez(index, rows=[[1, 29, 28, 0, 10, 12], [2, 29, 28, 1, 10, 12]], imgs=[digit, digit])
            numbers = veo_pitch.digit_scores(index, [(0, digit)])
            self.assertEqual(list(numbers), [1])
            data = dict(
                rows=np.array(
                    [[1, 15, 10, 28, 65, 0.9], [1, 60, 10, 28, 65, 0.9], [2, 15, 10, 28, 65, 0.9]]
                ),
                images=np.stack([sample()] * 3),
                balls=np.empty((0, 5)),
            )
            with patch("veo_pitch.similarities", return_value=[0.61, 0.61, 0.61]):
                ranked = veo_pitch.rank_block(data, None, numbers, [])
                self.assertEqual(len(ranked), 1)
                self.assertEqual(ranked[0]["x"], 29)
                self.assertFalse(veo_pitch.rank_block(data, None, numbers, [view(1)]))
            # A large, different number on the back rules out a matching kit, hair and boots.
            other = np.zeros((32, 36, 3), np.uint8)
            other[8:12, 10:26] = other[21:25, 10:26] = 255
            for height, kept in ((12, 0), (8, 1)):
                np.savez(index, rows=[[1, 29, 28, 0, height, 12]], imgs=[other])
                numbers = veo_pitch.digit_scores(index, [(0, digit)])
                with patch("veo_pitch.similarities", return_value=[0.9, 0.9, 0.9]):
                    ranked = veo_pitch.rank_block(data, None, numbers, [])
                self.assertEqual([a["t"] for a in ranked if a["x"] == 29].count(1), kept)
                self.assertEqual(len(ranked), 2 + kept)

    def test_removed_sighting_rules_out_its_near_copies_only(self):
        other = np.full_like(sample(), (60, 120, 200))
        between = np.full_like(sample(), (118, 42, 85))
        data = dict(
            rows=np.array([[t, 15, 10, 28, 65, 0.9] for t in (1, 2, 3)], float),
            images=np.stack([sample(), other, between]),
            balls=np.empty((0, 5)),
        )
        refs = veo_pitch.reference_features([sample(), between])
        self.assertEqual([a["t"] for a in veo_pitch.rank_block(data, refs, {}, [])], [1, 3])
        rejected = veo_pitch.features(np.stack([between]))
        left = veo_pitch.rank_block(data, refs, {}, [], rejected=rejected)
        # A saved view that looks just as close keeps the sighting.
        self.assertEqual([a["t"] for a in left], [1, 3])
        refs = veo_pitch.reference_features([sample()])
        self.assertEqual(len(veo_pitch.rank_block(data, refs, {}, [])), 2)
        left = veo_pitch.rank_block(data, refs, {}, [], rejected=rejected)
        self.assertEqual([a["t"] for a in left], [1])

    def test_sightings_can_be_removed_while_a_scan_runs(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict("os.environ", XDG_CACHE_HOME=tmp, XDG_STATE_HOME=tmp),
            patch("veo_shirts.is_veo", return_value=True),
        ):
            session = Session(test_veo.VeoTest.sample_match(tmp))
            session.prepare()
            session.request("new", dict(key=session.key, id=None, name="Player"))
            p = session.active
            user = dict(key=session.key, id=p["id"])
            with patch("veo_session.capture", return_value=(view(3), sample())):
                session.save_view(p, dict(t=3, x=29, y=28), "front", "18")
            found = [
                dict(t=t, x=29, y=28, box=[15, 10, 28, 65], index=f"p{t}-29-28", profile=True)
                for t in (7, 15)
            ]
            tracked = []

            def tracking(path, cache, seed, duration, progress):
                # The user removes the later sighting while the first is being checked.
                session.busy = True
                session.message = "Checking"
                session.request("remove-shirt", dict(user, t=15, index="p15-29-28"))
                self.assertEqual(session.message, "Checking")
                with self.assertRaises(ValueError):
                    session.request("mark", dict(user, t=2))
                session.busy = False
                tracked.append(seed["t"])
                return []

            with (
                patch("veo_pitch.build_pitch"),
                patch("veo_pitch.search", side_effect=lambda *_: found),
                patch("veo_pitch.check_sighting", side_effect=tracking),
            ):
                session.scan_match(p)
            self.assertEqual(tracked, [7])
            self.assertEqual([a["t"] for a in session.snapshot()["active"]["sightings"]], [7])

    def test_a_print_with_more_loops_than_the_saved_back_is_another_number(self):
        import cv2

        import veo_shirts

        def digit(text):
            image = np.full((32, 36, 3), (125, 35, 74), np.uint8)
            cv2.putText(image, text, (9, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
            return image

        self.assertEqual([veo_shirts.holes(digit(n)) for n in "5368"], [0, 0, 1, 2])
        with tempfile.TemporaryDirectory() as tmp:
            index = Path(tmp) / "index.npz"
            np.savez(index, rows=[[1, 29, 28, 0, 12, 12], [2, 29, 28, 0, 12, 12]], imgs=[digit("5"), digit("8")])
            with patch("veo_pitch.MATCHING_NUMBER", 0.3):
                scores = veo_pitch.digit_scores(index, [(0, digit("5"))])
            self.assertGreater(scores[1][0][2], 0.9)
            self.assertEqual(scores[2][0][2], -1)

    def test_contact_check_rejects_a_player_switch_and_weak_detections(self):
        refs = veo_pitch.reference_features([sample()])

        def row(t, conf=0.9, size=10, distance=0.05):
            return dict(t=t, box=[0, 0, 40, 80], ball=[22, 75, size, conf, distance])

        rows = [row(1), row(4), row(7, size=4), row(10, 0.19), row(10.2, 0.2)]
        rows.extend([row(13, 0.39, distance=0.20), row(13.2, 0.35, distance=0.21)])
        other = np.full_like(sample(), (30, 170, 65))
        with patch("veo_pitch.still", side_effect=[(1, sample()), (4, other)]) as still:
            hits = list(veo_pitch.confirmed_contacts("match", rows, refs))
            self.assertEqual([hit["t"] for hit in hits], [1])
            self.assertEqual(still.call_count, 2)

    def test_scan_preserves_review_and_deleted_touches_and_imports_saved_views(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict("os.environ", XDG_CACHE_HOME=tmp, XDG_STATE_HOME=tmp),
            patch("veo_shirts.is_veo", return_value=True),
        ):
            source = test_veo.VeoTest.sample_match(tmp)
            session = Session(source)
            session.prepare()
            session.request("new", dict(key=session.key, id=None, name="Player"))
            p = session.active
            user = dict(key=session.key, id=p["id"])
            with patch("veo_session.capture", return_value=(view(3), sample())):
                session.save_view(p, dict(t=3, x=29, y=28), "front", "18")
            session.request("mark", dict(user, t=2))
            session.request("trim", dict(user, t=2, cut=[1, 5]))
            saved = p["events"][0].copy()

            def sighting(t):
                return dict(t=t, x=29, y=28, box=[15, 10, 28, 65], index=f"p{t}-29-28", profile=True)

            def tracking(path, cache, seed, duration, progress):
                t = seed["t"]
                return [dict(t=t, box=seed["box"], ball=[29, 70, 9, 0.95, 0.01] if t == 7 else None)]

            with (
                patch("veo_pitch.build_pitch"),
                patch("veo_pitch.search", side_effect=lambda *_: [sighting(7), sighting(15)]),
                patch("veo_pitch.check_sighting", side_effect=tracking),
                patch("veo_pitch.still", return_value=(7, sample())),
            ):
                session.scan_match(p)
                session.scan_match(p)
                self.assertEqual(len(p["runs"]), 2)
                self.assertEqual(len(p["events"]), 2)
                self.assertEqual(p["events"][1]["status"], "review")
                self.assertEqual(len(session.snapshot()["active"]["sightings"]), 2)
                session.request("remove-shirt", dict(user, t=15, index="p15-29-28"))
                session.request("delete-touch", dict(user, t=7))
                session.scan_match(p)
                self.assertEqual(len(session.snapshot()["active"]["sightings"]), 1)
                self.assertEqual(p["events"], [saved])
            with patch.dict("os.environ", XDG_STATE_HOME=str(Path(tmp) / "new-device")):
                reopened = Session(source)
                self.assertEqual(reopened.active["id"], p["id"])
                self.assertEqual(reopened.snapshot()["active"]["profile"]["number"], "18")
                self.assertEqual(reopened.active["events"], [])
            session.request("remove-view", dict(user, view=session.profiles.get(p)["views"][0]["id"]))
            self.assertEqual(session.snapshot()["active"]["sightings"], [])
            self.assertEqual(p["events"], [saved])


if __name__ == "__main__":
    unittest.main()
