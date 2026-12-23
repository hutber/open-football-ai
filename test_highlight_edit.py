import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import highlight_edit
import highlights
import reel_score
import scoreline
from veo_highlights import Edits


def recording(path, colour):
    source = f"color=c={colour}:size=320x180:rate=30:duration=40"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source]
        + ["-f", "lavfi", "-i", "sine=frequency=440:duration=40", "-shortest"]
        + ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)],
        check=True,
    )


class HighlightEditTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "Football"
        self.match = self.root / "Match"
        self.match.mkdir(parents=True)
        self.enterContext(patch.dict(os.environ, XDG_STATE_HOME=temp.name, XDG_CACHE_HOME=temp.name))
        self.wide, self.net = self.match / "wide.mp4", self.match / "net.mp4"
        recording(self.wide, "green")
        recording(self.net, "blue")
        self.targets = {
            "Extended": self.match / "wide.mp4 - Highlights - Extended.mp4",
            "Goals only": self.match / "wide.mp4 - Highlights - Goals only.mp4",
        }

    def plan(self, score=None):
        wide = highlights.Angle(self.wide, 10, True, (6, 12))
        save = highlights.Angle(self.wide, 30, True, (28, 31))
        shots = [
            ("Goal 01 - Recording 0-00-10", [wide, highlights.Angle(self.net, 11)], [wide]),
            ("Play 01 - Recording 0-00-30", [save], [save]),
        ]
        suggestion = dict(
            reasons=["Left"],
            colours=scoreline.DEFAULT_COLOURS,
            start=(0, 0),
            scorers="H",
            origin="suggested",
        )
        plan = highlight_edit.create(
            self.match,
            self.wide,
            shots,
            "best",
            self.targets,
            score,
            suggestion,
            score_time=score is not None,
            single_recording=True,
        )
        highlight_edit.store(plan)
        return plan["id"]

    def test_plan_keeps_rendered_cuts_and_spare_views(self):
        key = self.plan()
        self.assertEqual(highlight_edit.existing(self.match, self.wide), key)
        goal, play = highlight_edit.load(key)["segments"]
        main, spare = goal["views"]
        self.assertEqual((main["window"], main["range"], main["used"]), ([6, 12], [0, 32], True))
        # A view that was left out is offered as a short replay around its own marker.
        self.assertEqual((spare["window"], spare["used"]), ([7.5, 13.5], False))
        self.assertEqual((goal["scorer"], goal["reason"], play["kind"]), ("H", "Left", "play"))

    def test_edits_are_validated_and_rendered(self):
        key = self.plan()
        edits = Edits(self.root)
        change = dict(id=key, segment=0, view=0)
        with self.assertRaisesRegex(ValueError, "inside the available footage"):
            edits.update(dict(change, action="window", window=[5, 40]))
        with self.assertRaisesRegex(ValueError, "Keep one view"):
            edits.update(dict(change, action="use", used=False))
        edits.update(dict(change, action="window", window=[4, 12]))
        edits.update(dict(change, action="use", view=1, used=True))
        edits.update(dict(change, action="move", view=1, to=0))
        state = edits.update(dict(id=key, action="enable", segment=1, enabled=False))
        self.assertTrue(state["changed"])
        self.assertEqual([v["file"] for v in state["segments"][0]["views"]], ["net.mp4", "wide.mp4"])
        self.assertEqual(edits.proxy(key, 0, 1).suffix, ".mp4")
        self.assertEqual(edits.strip(key, 0, 1)[:2], b"\xff\xd8")

        edits.update(dict(id=key, action="render"))
        for _ in range(600):
            state = edits.describe(key)
            if not state["job"]["running"]:
                break
            time.sleep(0.1)
        self.assertFalse(state["job"]["error"], state["job"]["message"])
        self.assertFalse(state["changed"])
        with self.assertRaisesRegex(ValueError, "another library"):
            Edits(self.root / "Elsewhere").load(key)
        for target in self.targets.values():
            # Six seconds from the net camera, then eight from the extended wide cut.
            frames, chapters, _ = reel_score.probe(target)
            self.assertEqual((frames, len(chapters)), (14 * 30, 1))
            breakdown = json.loads(reel_score.companion(target).read_text())
            self.assertEqual(breakdown["goals"][0]["replay_frames"], [180])
            self.assertEqual(breakdown["plays"], [])

    def test_score_follows_the_goals_that_remain(self):
        key = self.plan(scoreline.Scoreline("H"))
        plan = highlight_edit.load(key)
        plan["segments"][0]["enabled"] = False
        done = highlight_edit.rebuild(plan)
        # Without a goal there is no goals-only video to replace.
        self.assertEqual(done, [self.targets["Extended"]])
        self.assertFalse(self.targets["Goals only"].exists())
        self.assertEqual(reel_score.probe(done[0])[0], 90)


if __name__ == "__main__":
    unittest.main()
