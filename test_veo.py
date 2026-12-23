"""Regression tests for Veo player tracking and review, without the match or a GPU."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import av
import numpy as np

from veo import byte_range
from veo_reel import cut_for, export, windows
from veo_session import Session, add_run, player
from veo_shirts import WATERMARK, matches, veo_frame
from veo_tracker import (
    associate,
    choose_player,
    colour_margin,
    kit,
    merged_boxes,
    near_ball,
    skin_sample,
    stable_sample,
    touches,
)


class VeoTest(unittest.TestCase):
    @staticmethod
    def pair():
        frame = np.zeros((160, 160, 3), dtype=np.uint8)
        a, b = (20, 20, 40, 100, 0.9), (70, 20, 40, 100, 0.9)
        for box, shade in ((a, (142, 150, 173)), (b, (54, 60, 85))):
            x = box[0]
            frame[25:34, x + 12 : x + 28] = shade
            frame[37:65, x : x + 40] = (120, 25, 70)
            frame[65:85, x : x + 40] = 200
        return frame, a, b

    def test_colour_needs_consensus_and_visible_samples(self):
        frame, a, b = self.pair()
        level = skin_sample(frame, a)
        self.assertIsNotNone(level)
        self.assertEqual(stable_sample([level, level + 2, None, level - 2, None]), level)
        self.assertIsNone(stable_sample([level, None, None, level, None]))
        self.assertIsNone(stable_sample([52, 57, 116, 147, 183]))
        self.assertIsNone(skin_sample(frame, (20, 20, 20, 50)))
        self.assertEqual(colour_margin(frame, None, a, b), 0)
        self.assertGreater(colour_margin(frame, level, a, b), 0)
        self.assertLess(colour_margin(frame, level, b, a), 0)
        for colour in ((0, 0, 0), (10, 15, 220), (100, 147, 92), (245, 249, 255), (108, 26, 62)):
            frame[25:34, 82:98] = colour
            self.assertIsNone(skin_sample(frame, b))
            self.assertEqual(colour_margin(frame, level, a, b), 0)
        frame[65:85] = 0
        self.assertIsNone(skin_sample(frame, a))

    def test_colour_only_changes_confidence_in_close_calls(self):
        frame, a, b = self.pair()
        level = skin_sample(frame, a)
        # Give both candidates the same kit score, isolating the extra cue.
        reference = (kit(frame, a) + kit(frame, b)) / 2

        def best(x, reading=None, gap=False):
            return associate(frame, [a, b], a, (x, 70), reference, after_gap=gap, level=reading)

        self.assertIsNone(best(65, level))
        self.assertIsNone(best(61))
        self.assertEqual(best(61, level), a)
        self.assertIsNone(best(61, level, gap=True))
        self.assertIsNone(best(69, level))
        self.assertEqual(best(90, level), b)

    def test_overlap_then_one_taller_box(self):
        a, b = (10, 10, 40, 100, 0.9), (31, 16, 40, 100, 0.9)
        fused = (18, 8, 42, 117, 0.8)
        self.assertTrue(merged_boxes(a, [a, b], fused, [fused]))
        self.assertFalse(merged_boxes(a, [a], fused, [fused]))
        self.assertFalse(merged_boxes(a, [a, b], a, [a]))

    def test_player_and_foot_proximity(self):
        box = (20, 20, 40, 100, 0.9)
        other = (46, 20, 40, 100, 0.9)
        self.assertEqual(choose_player([box, other], (30, 55)), box)
        with self.assertRaises(ValueError):
            choose_player([box], (250, 300))
        self.assertIsNone(near_ball(box, [box, other], [(65, 115, 12, 0.94)]))
        self.assertIsNotNone(near_ball(box, [box, other], [(36, 115, 12, 0.94)]))
        self.assertIsNone(near_ball(box, [box], [(36, 50, 12, 0.98)]))

    def test_ambiguous_crossing_and_change_after_gap(self):
        image = np.zeros((200, 200, 3), np.uint8)
        a = (40, 10, 40, 100, 0.9)
        b = (46, 10, 40, 100, 0.9)
        ref = np.zeros((4, 3))
        self.assertIsNone(associate(image, [a, b], a, (62, 60), ref))
        self.assertEqual(associate(image, [a], a, (62, 60), ref), a)
        ref[1] = 180
        self.assertIsNone(associate(image, [a], a, (62, 60), ref, after_gap=True))

    def test_merge_observations_and_preserve_decisions(self):
        rows = [dict(t=t, ball=[33, 65, 8, 0.9, 0.08]) for t in [1, 1.2, 3, 3.1]]
        self.assertEqual(len(touches(rows)), 2)
        p = player("18")
        self.assertEqual(add_run(p, dict(t=1), rows, True), 2)
        self.assertEqual([e["status"] for e in p["events"]], ["review", "review"])
        p["events"][0]["status"] = "skip"
        self.assertEqual(add_run(p, dict(t=1), rows, True), 0)
        self.assertEqual(p["events"][0]["status"], "skip")

    def test_matching_suppresses_wrong_team_and_nearby_frames(self):
        img = np.zeros((32, 36, 3), np.uint8)
        img[6:25, 9:12] = 255
        rows = [[t, 120, 60, team, 9, 8] for t, team in [(0, 0), (10, 1), (22, 0), (23, 0), (39, 0)]]
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "index.npz"
            np.savez(target, rows=rows, imgs=np.stack([img] * len(rows)))
            found = matches(target, (0, img), 0)
            self.assertEqual(len(found), 2)
            self.assertTrue(all(entry["t"] >= 22 for entry in found))

    def test_watermark_and_empty_pitch(self):
        img = np.zeros((324, 576, 3), np.uint8)
        self.assertFalse(veo_frame(img))
        img[-45:-27, -90:-42] = WATERMARK[:, :, None] * 180
        self.assertTrue(veo_frame(img))

    def test_byte_ranges(self):
        self.assertEqual(byte_range("bytes=15-18", 20), (15, 18))
        self.assertEqual(byte_range("bytes=17-", 20), (17, 19))
        self.assertEqual(byte_range("bytes=-5", 20), (15, 19))
        for spec in ["bytes=20-", "bytes=4-3", "bytes=0-3,7-8", "bytes=-0"]:
            with self.assertRaises(ValueError):
                byte_range(spec, 20)

    def test_time_windows(self):
        self.assertEqual(windows([15, 1, 16, 5], 18), [[0, 8], [11, 18]])
        for times in ([], [-1], [18], [float("nan")]):
            with self.assertRaises(ValueError):
                windows(times, 18)

    def test_custom_cuts_can_move_and_overlap_without_losing_footage(self):
        edits = {12: [18, 22.5], 15: [2.5, 10], 16: [4, 6]}
        self.assertEqual(windows([12, 15, 16, 24], 30, edits), [[2.5, 10], [18, 27]])
        self.assertEqual(cut_for(150, 300, [30, 270]), [30, 270])
        for cut in (
            [1],
            [3, 2],
            [25, 25.05],
            [30, 271],
            [29.9, 40],
            [20, float("nan")],
            [False, 18],
            ["16", 19],
        ):
            with self.subTest(cut=cut), self.assertRaises(ValueError):
                cut_for(150, 300, cut)
        for cut in ([-1, 2], [10, 21]):
            with self.assertRaises(ValueError):
                cut_for(10, 20, cut)

    @staticmethod
    def sample_match(tmp):
        source = Path(tmp) / "match.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=s=160x90:r=10:d=20",
                "-c:v",
                "libx264",
                "-g",
                "10",
                "-an",
                str(source),
            ],
            check=True,
        )
        return source

    def test_remove_and_restore_shirts(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict("os.environ", XDG_CACHE_HOME=tmp, XDG_STATE_HOME=tmp),
            patch("veo_shirts.is_veo", return_value=True),
        ):
            source = self.sample_match(tmp)
            session = Session(source)
            session.prepare()
            session.request("new", dict(key=session.key, id=None, name="18"))
            person = session.active
            del person["removed_shirts"]  # Existing players predate shirt removal.
            body = dict(key=session.key, id=person["id"])
            first, second = [dict(t=t, x=12, y=14, index=i) for i, t in enumerate([5, 15])]
            person["matches"] = [first, second]
            person["checked"] = [5]
            session.request("mark", dict(**body, t=5))
            session.request("trim", dict(**body, t=5, cut=[3, 7]))
            for shirt in (first, second, second):
                session.request("remove-shirt", dict(**body, **shirt))
            with self.assertRaises(ValueError):
                session.request("remove-shirt", dict(**body, index=1, t=5))
            session = Session(source)
            saved = session.snapshot()["active"]
            self.assertEqual(saved["matches"], [])
            self.assertEqual(saved["removed_shirts"], [first, second])
            self.assertEqual(saved["checked"], [5])
            self.assertEqual(saved["events"][0]["cut"], [3, 7])
            self.assertEqual(saved["events"][0]["status"], "keep")
            with patch("veo_session.track", return_value=[]) as track:
                session.scan(session.active)
                track.assert_not_called()
                session.request("restore-shirt", dict(**body, **second))
                session.scan(session.active)
                track.assert_called_once()
                self.assertEqual(track.call_args.args[1], second["t"])
            session.request("new", dict(**body, name="16"))
            session.active["matches"] = [first]
            self.assertEqual(session.snapshot()["active"]["matches"], [first])
            with self.assertRaises(ValueError):
                session.request("restore-shirt", dict(**body, **first))
            session.request("select", dict(key=session.key, id=session.active["id"], player=body["id"]))
            session.request("restore-shirt", dict(**body, **first))
            self.assertEqual(session.snapshot()["active"]["matches"], [first, second])

    def test_delete_touch_survives_rescan_and_allows_manual_mark(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict("os.environ", XDG_CACHE_HOME=tmp, XDG_STATE_HOME=tmp),
            patch("veo_shirts.is_veo", return_value=True),
        ):
            source = self.sample_match(tmp)
            session = Session(source)
            session.prepare()
            session.request("new", dict(key=session.key, id=None, name="18"))
            del session.active["deleted_touches"]  # Records from before touch deletion.
            body = dict(key=session.key, id=session.active["id"])
            rows = [dict(t=t, ball=[33, 65, 8, 0.9, 0.08]) for t in (5, 6.5)]
            self.assertEqual(add_run(session.active, dict(t=5), rows, True), 2)
            session.request("trim", dict(**body, t=5, cut=[2, 8]))
            for status in ("keep", "skip", "keep"):
                session.request("review", dict(**body, t=5, status=status))
                self.assertEqual(session.active["events"][0]["cut"], [2, 8])
            session.request("delete-touch", dict(**body, t=5))
            session.request("restore-touch", dict(**body, t=5))
            restored = session.active["events"][0]
            self.assertEqual((restored["t"], restored["cut"], restored["status"]), (5, [2, 8], "keep"))
            self.assertNotIn(5, session.active["deleted_touches"])
            with self.assertRaises(ValueError):
                session.request("restore-touch", dict(**body, t=5))
            session.request("delete-touch", dict(**body, t=5))
            session = Session(source)
            self.assertEqual([e["t"] for e in session.active["events"]], [6.5])
            with self.assertRaisesRegex(ValueError, "Unknown touch"):
                session.request("delete-touch", dict(**body, t=5))
            rows[0]["t"] = 5.05
            self.assertEqual(add_run(session.active, dict(t=5), rows, True), 0)
            self.assertEqual(add_run(player("16"), dict(t=5), rows, True), 2)
            session.request("mark", dict(**body, t=5))
            marked = session.active["events"][0]
            self.assertEqual((marked["t"], marked["status"]), (5, "keep"))
            self.assertNotIn("cut", marked)

    def test_local_review_export_and_reopen(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict("os.environ", XDG_CACHE_HOME=tmp, XDG_STATE_HOME=tmp),
        ):
            source = self.sample_match(tmp)
            with self.assertRaisesRegex(ValueError, "watermark"):
                Session(source)
            with patch("veo_shirts.is_veo", return_value=True):
                s = Session(source)
                s.prepare()
                s.request("new", dict(key=s.key, id=None, name="Purple 18"))
                body = dict(key=s.key, id=s.active["id"])
                for t in (1, 10, 18, 19):
                    s.request("mark", dict(**body, t=t))
                s.request("review", dict(**body, t=10, status="skip"))
                s.request("review", dict(**body, t=19, status="skip"))
                s.request("trim", dict(**body, t=18, cut=[16.4, 19.25]))
                with self.assertRaisesRegex(ValueError, "Unknown touch"):
                    s.request("trim", dict(**body, t=18.2, cut=[16, 19]))
                s = Session(source)
                selected, neighbour = s.active["events"][-2:]
                self.assertEqual(
                    (selected["t"], selected["status"], selected["cut"]), (18, "keep", [16.4, 19.25])
                )
                self.assertEqual(neighbour["status"], "skip")
                self.assertNotIn("cut", neighbour)
                s.render(s.active)
                restored = Session(source)
            dest = Path(restored.active["outputs"][0])
            meta = json.loads(dest.with_suffix(".json").read_text())
            self.assertEqual(meta["touches"], [1, 18])
            self.assertEqual(meta["cuts"], [[0, 4], [16.4, 19.25]])
            self.assertEqual(meta["clips"], [[0, 4], [16, 20]])
            restored.request("trim", dict(**body, t=18, cut=None))
            self.assertNotIn("cut", restored.active["events"][-2])
            with av.open(str(source)) as video:
                packets = {bytes(packet) for packet in video.demux(video=0)}
            with av.open(str(dest)) as video:
                self.assertTrue(all(bytes(packet) in packets for packet in video.demux(video=0)))
            subprocess.run(
                ["ffmpeg", "-v", "error", "-xerror", "-i", str(dest), "-f", "null", "-"], check=True
            )
            self.assertNotEqual(dest, export(source, s.preview, s.active["name"], [6], s.duration))


if __name__ == "__main__":
    unittest.main()
