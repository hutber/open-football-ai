"""Shared shirt numbers in one kit, with no GPU or private footage required."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

import test_veo
import veo_lineup
import veo_pitch
from veo_library import Library


def portrait(brightness):
    image = np.full((80, 40, 3), [110, 42, 70], np.uint8)
    image[:14] = brightness
    return image


class SharedNumberTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.items = []
        rows, images = [], []
        for t in (1, 2, 14, 15, 18):
            for x, level in ((8, 45), (95, 178)):
                if t == 18 and x == 95:
                    continue
                box = [x, 4, 32, 80]
                self.items.append(
                    dict(
                        t=t,
                        x=x + 16,
                        y=27,
                        box=box,
                        kit="Purple",
                        number="6",
                        quality=1.02,
                        index=len(rows),
                    )
                )
                rows.append((t, *box, 0.9))
                images.append(portrait(level if t != 18 else 130))
        veo_pitch.write_block(self.root, 0, rows, images, [], sorted({r[0] for r in rows}))

    def test_shared_shirts_in_lineup_and_ambiguous_views(self):
        veo_lineup.separate_numbers(self.items, self.root)
        self.assertEqual(self.items[-1]["variant"], "unclear")
        for kickoff in (None, 0):
            results = veo_lineup.shortlist(self.items, "Purple", kickoff)
            self.assertEqual([r["variant"] for r in results], ["dark", "light"])
        cb, cf = results
        self.assertEqual([r["index"] for r in veo_lineup.shared_passages(self.items, cb)], [0, 4])
        self.assertEqual([r["index"] for r in veo_lineup.shared_passages(self.items, cf)], [1, 5])
        # A later player should not appear in the earlier starting XI.
        for row in self.items:
            if row["variant"] == "dark":
                row["t"] += 2100
        self.assertEqual(
            [r["variant"] for r in veo_lineup.shortlist(self.items, "Purple", 0)], ["light"]
        )

    def test_no_split_for_one_passage_one_overlap_or_opposite_kits(self):
        for items in (self.items[:4], self.items[:2] + [self.items[4], self.items[7]]):
            veo_lineup.separate_numbers(items, self.root)
            self.assertFalse(any("variant" in r for r in items))
        for row in self.items[1::2]:
            row["kit"] = "Red"
        veo_lineup.separate_numbers(self.items, self.root)
        self.assertFalse(any("variant" in r for r in self.items))
        self.assertEqual(len(veo_lineup.shortlist(self.items)), 2)

    def test_another_digit_fits_better(self):
        images = np.zeros((3, 32, 36, 3), np.uint8)
        images[0, 8:22, 8:14] = 255
        images[1:, 8:22, 19:24] = 255
        np.savez(self.root / "index.npz", imgs=images)
        rows = self.items[:3]
        rows[1]["quality"] = 0.91
        rows[2]["number"] = "8"
        self.assertEqual(veo_lineup.conflicting_prints(rows, rows[:2], self.root / "index.npz"), {1})

    def test_profile_persistence_and_independent_review(self):
        with (
            patch.dict("os.environ", XDG_CACHE_HOME=str(self.root), XDG_STATE_HOME=str(self.root)),
            patch("veo_shirts.number_at", return_value=None),
        ):
            movie = test_veo.VeoTest.sample_match(self.root)
            game = Library(self.root).game(movie.name)
            game.prepare()
            veo_lineup.separate_numbers(self.items, self.root)
            game.readings = self.items
            first = dict(name="Defender", number="6", position="cb", index=0)
            cb = game.add_player(first)
            cf = game.add_player(
                dict(name="Forward", number="6", position="CF", index=1, activate=False)
            )
            self.assertEqual(game.active["id"], cb)
            with self.assertRaisesRegex(ValueError, "already belongs"):
                game.add_player(dict(first, index=4))
            with self.assertRaisesRegex(ValueError, "clear view"):
                game.add_player(dict(first, index=8))
            with patch.object(game, "busy", True):
                game.request("rename", dict(key=game.key, id=cf, name="New forward"), cf)
                self.assertEqual(game.active["id"], cb)
                with self.assertRaisesRegex(ValueError, "out of date"):
                    game.request("rename", dict(key=game.key, id=cf, name="Wrong player"), cb)
            game = Library(self.root).game(movie.name)
            defender = game.snapshot(cb)["active"]
            forward = game.snapshot(cf)["active"]
            self.assertEqual(defender["name"], "Defender")
            self.assertEqual(forward["name"], "New forward")
            self.assertEqual(forward["profile"]["name"], "New forward")
            for person, position, expected in ((defender, "CB", 4), (forward, "CF", 5)):
                self.assertEqual(person["profile"]["position"], position)
                self.assertEqual([a["index"] for a in person["matches"]], [expected])
            game.request("remove-shirt", dict(key=game.key, id=cb, **defender["matches"][0]), cb)
            self.assertFalse(game.snapshot(cb)["active"]["matches"])
            self.assertEqual(game.snapshot(cf)["active"]["matches"], forward["matches"])
            # A saved view can lie between two cached pitch frames.
            saved = dict(defender["profile"]["views"][0], t=1.4)
            sighting = veo_pitch.shared_sightings([], [saved])[0]
            game.person(cb)["sightings"] = [sighting]
            with patch("veo_pitch.sighting_image", side_effect=AssertionError):
                self.assertTrue(game.thumbnail("sighting", sighting["index"], cb))

    def test_shirt_obscured_during_contact_needs_same_track_support(self):
        rows = [dict(t=t, box=[0, 0, 40, 80], ball=None) for t in (1, 1.25, 1.5, 1.75)]
        rows[0]["ball"] = [22, 75, 9, 0.85, 0.05]

        def check(levels):
            frames = [(r["t"], portrait(level)) for r, level in zip(rows, levels)]
            with (
                patch("veo_pitch.still", return_value=frames[0]),
                patch("veo_pitch.frames", return_value=frames),
                patch("veo_pitch.portrait", side_effect=lambda im, _: im),
                patch("veo_pitch.similarities", side_effect=lambda im, _: np.full(len(im), 0.65)),
            ):
                return list(veo_pitch.confirmed_contacts(None, rows, None, "light"))

        self.assertEqual(check([130, 178, 178, 178]), [rows[0]])
        self.assertEqual(check([130, 178, 45, 178]), [])
        self.assertEqual(check([45, 178, 178, 178]), [])
        rows[3]["t"] = 2.0
        self.assertEqual(check([130, 178, 178, 178]), [])

    def test_switch_to_teammate_and_unclear_contacts_are_rejected(self):
        rows = [dict(t=t, box=[0, 0, 40, 80], ball=[22, 75, 9, 0.95, 0.05]) for t in (1, 3, 5)]
        for variant, expected in (("dark", [1]), ("light", [3]), (None, [1, 3, 5])):
            with (
                patch("veo_pitch.still", return_value=(1, None)),
                patch("veo_pitch.portrait", side_effect=[portrait(b) for b in (45, 178, 130)]),
                patch("veo_pitch.similarities", return_value=[1.0]),
            ):
                contacts = veo_pitch.confirmed_contacts(None, rows, None, variant)
                self.assertEqual([item["t"] for item in contacts], expected)
