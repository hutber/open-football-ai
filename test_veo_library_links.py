import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import veo_angles
from veo_library import game_entry


class GameEntry(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.TemporaryDirectory()
        self.addCleanup(self.state.cleanup)
        patcher = patch.dict(os.environ, XDG_STATE_HOME=self.state.name)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.folder = Path("/library/week")

    def videos(self, *names, game=None):
        return [
            dict(path="week/" + n, name=n, size=1, game=game if n == names[0] else None) for n in names
        ]

    def entry(self, videos, lined_up=()):
        views = [SimpleNamespace(path=Path(name), label=name.upper()) for name in lined_up]
        with patch.object(veo_angles, "linked", lambda source: (1, (), views)):
            return game_entry(self.folder, videos)

    def kinds(self, videos):
        return {v["name"]: v["in_game"]["kind"] for v in videos if "in_game" in v}

    def test_before_anything_is_lined_up_the_whole_folder_is_one_game(self):
        videos = self.videos("Right_Bottom_merged.mov", "veo-match.mp4", "S42.mov")
        entry = self.entry(videos)
        self.assertEqual((entry["name"], entry["count"], entry["lined_up"]), ("veo-match.mp4", 3, False))
        self.assertEqual(self.kinds(videos)["veo-match.mp4"], "match")

    def test_only_recordings_that_line_up_belong_once_the_game_is_processed(self):
        videos = self.videos(
            "match.mp4",
            "goal.mov",
            "other-match.mp4",
            "match.mp4 - Highlights - Extended.mp4",
            game=dict(complete=True),
        )
        entry = self.entry(videos, ["goal.mov"])
        self.assertEqual(
            self.kinds(videos),
            {
                "match.mp4": "match",
                "goal.mov": "camera",
                "match.mp4 - Highlights - Extended.mp4": "export",
            },
        )
        self.assertEqual(entry["count"], 3)

    def test_a_person_can_move_a_video_out_and_another_in(self):
        veo_angles.choose(self.folder, "goal.mov", False)
        veo_angles.choose(self.folder, "other-match.mp4", True)
        videos = self.videos("match.mp4", "goal.mov", "other-match.mp4", game=dict(complete=True))
        self.entry(videos, ["goal.mov"])
        self.assertEqual(self.kinds(videos), {"match.mp4": "match", "other-match.mp4": "camera"})
        self.assertIn("not lined up", videos[2]["in_game"]["why"])
        # Changing your mind replaces the earlier choice.
        veo_angles.choose(self.folder, "goal.mov", True)
        self.assertEqual(veo_angles.choices(self.folder)["exclude"], [])

    def test_a_video_moved_out_is_no_longer_one_of_the_cameras(self):
        views = [
            SimpleNamespace(path=Path("goal.mov"), label="Goal"),
            SimpleNamespace(path=Path("b.mov"), label="B"),
        ]
        with patch.object(veo_angles, "linked", lambda source: (7, ("mine",), views)):
            self.assertEqual(len(veo_angles.cameras(self.folder / "match.mp4")[2]), 2)
            veo_angles.choose(self.folder, "goal.mov", False)
            stamp, mine, left = veo_angles.cameras(self.folder / "match.mp4")
        self.assertEqual([v.label for v in left], ["B"])
        self.assertNotEqual(stamp, 7)

    def test_a_single_video_needs_no_game_entry(self):
        self.assertIsNone(self.entry(self.videos("match.mp4")))


if __name__ == "__main__":
    unittest.main()
