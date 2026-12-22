"""Run locally with python3 -m unittest -v."""

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

import goal_finder as gf
from football_fixture import pitch_source


class Tests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.out = self.root / "out"

    def make(self, path, seconds=5, filters="null", audio=False):
        cmd = [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            pitch_source(seconds=seconds) if filters == "null" else f"color=c=black:s=320x180:r=25:d={seconds}",
        ]
        if audio:
            cmd += ["-f", "lavfi", "-i", f"sine=frequency=800:duration={seconds}"]
        subprocess.run(
            cmd + ["-vf", filters, "-threads", "1", "-c:v", "libx264", "-c:a", "aac", str(path)],
            check=True,
        )
        return path

    def scan(self, *args):
        gf.run(gf.parser().parse_args([str(a) for a in args] + ["-o", str(self.out)]))
        with (self.out / "review.csv").open() as f:
            return list(csv.DictReader(f))

    def test_chapters(self):
        for name in [
            "GP010216.MP4",
            "GOPR0216.MP4",
            "GOPR0216.LRV",
            "GP030216.mp4",
            "GH020300.mp4",
            "GH010300.mp4",
            "GL010300.LRV",
            "clip10.mov",
            "clip2.mov",
        ]:
            (self.root / name).touch()
        groups = gf.discover(self.root, self.out)
        names = [[p.name for p in group] for group in groups]
        self.assertIn(["GOPR0216.MP4", "GP010216.MP4"], names)
        self.assertIn(["GP030216.mp4"], names)
        self.assertIn(["GH010300.mp4", "GH020300.mp4"], names)
        self.assertLess(names.index(["clip2.mov"]), names.index(["clip10.mov"]))
        self.assertEqual(len(groups), 5)

    def test_timing_and_dedup(self):
        self.assertEqual(gf.clock(3599.99), "01:00:00.0")
        self.assertEqual(gf.interval("02:03-1:00:00"), (123, 3600))
        hits = [{"time": t, "score": s} for t, s in [(1, 3), (2, 8), (16, 7), (22, 1)]]
        self.assertEqual([e["time"] for e in gf.select(hits, 10, 7)], [2, 16])

    def test_alignment(self):
        rng = np.random.default_rng(60)
        first = rng.normal(70, 6, (1200, 5))
        other = first[83:] + rng.normal(0, 0.75, (1117, 5))
        self.assertEqual(gf.audio_offset(first, other), 8.3)
        self.assertEqual(gf.audio_offset(other, first), -8.3)
        for bad in [np.zeros_like(first), rng.normal(70, 6, (1200, 5)), first[:200]]:
            with self.assertRaisesRegex(ValueError, "offsets"):
                gf.audio_offset(first, bad)

    def test_silent_change_in_score_graphic(self):
        path = self.make(
            self.root / "single.mp4", 10, "drawbox=x=12:y=5:w=7:h=9:color=white:t=fill:enable='gte(t,5)'"
        )
        rows = self.scan(path, "--mode", "wide", "--scoreboard", "0,0,.25,.20", "--clips", "none")
        self.assertEqual(len(rows), 1)
        self.assertLess(abs(float(rows[0]["seconds"]) - 5), 1.1)
        self.assertEqual(rows[0]["status"], "Unreviewed")
        self.assertFalse(self.scan(path, "--scoreboard", "0,0,.25,.20", "--skip", "3-7"))

    def test_clip_spans_chapters_and_synchronised_views(self):
        cam = self.root / "net"
        cam.mkdir()
        self.make(cam / "GOPR0001.MP4", 3, audio=True)
        self.make(cam / "GP010001.MP4", 3)
        side = self.make(self.root / "side.mov", 6)
        labels = self.root / "calls.csv"
        labels.write_text("timeline,seconds,status,note\n1,3.2,Goal,</script>\n")
        rows = self.scan(
            cam,
            side,
            "--offsets",
            "0,1.0",
            "--before",
            "2",
            "--after",
            "1.5",
            "--labels",
            labels,
            "--reel",
            "--clips",
            "proxy",
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual([float(r["local_seconds"]) for r in rows], [0.2, 2.2])
        self.assertTrue(rows[0]["source"].endswith("GP010001.MP4"))
        goal = self.out / "Clips" / "Goal 01 - 00-00-03.2.mp4"
        self.assertEqual(list(goal.parent.iterdir()), [goal])
        for file in [self.out / r["src"] for r in rows] + [self.out / "goals.mp4", goal]:
            length, audio = gf.probe(file)
            self.assertAlmostEqual(length, 3.5, delta=0.1)
            self.assertTrue(audio)
        payload = (self.out / "index.html").read_text().split("const report=")[1].splitlines()[0]
        self.assertNotIn("</script>", payload)
        self.assertEqual(json.loads(payload)["events"][0]["note"], "</script>")

    def test_in_place_export_and_repeat_run(self):
        original = self.make(self.root / "match.mp4", 6, audio=True)
        labels = self.root / "calls.csv"
        labels.write_text(
            "timeline,seconds,status,note\n"
            "1,1,Possible,hidden\n1,2,Goal,first\n1,3,Dismissed,save\n1,5,Goal,last\n"
        )
        command = [
            sys.executable,
            gf.__file__,
            "--labels",
            labels.name,
            "--goals-only",
            "--before",
            "1",
            "--after",
            "2",
        ]
        subprocess.run(command, cwd=self.root, check=True)
        folder = self.root / "Clips"
        clips = sorted(folder.iterdir())
        self.assertEqual(
            [c.name for c in clips], ["Goal 01 - 00-00-02.0.mp4", "Goal 02 - 00-00-05.0.mp4"]
        )
        self.assertFalse((self.root / "Goal Review").exists())
        self.assertEqual(gf.discover(self.root, self.out), [[original]])
        self.assertAlmostEqual(gf.probe(clips[-1])[0], 2, delta=0.1)
        before = [gf.fingerprint(c) for c in clips]
        subprocess.run(command, cwd=self.root, check=True)
        self.assertEqual([gf.fingerprint(c) for c in sorted(folder.iterdir())], before)
        # A different requested trim must not overwrite a previously exported file.
        result = subprocess.run(
            [*command, "--before", "2"], cwd=self.root, capture_output=True, check=False
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual([gf.fingerprint(c) for c in clips], before)
        subprocess.run([sys.executable, gf.__file__], cwd=self.root, check=True)
        self.assertTrue((self.root / "Goal Review" / "index.html").is_file())
        self.assertEqual(gf.discover(self.root, self.out), [[original]])

    def test_silent_static_and_independent_views(self):
        for name in ["first.mp4", "second.mov"]:
            self.make(self.root / name)
        self.assertFalse(self.scan(self.root, "--roi", "0,.5,1,.5"))
        with (self.out / "sources.csv").open() as f:
            self.assertEqual([e["timeline"] for e in csv.DictReader(f)], ["1", "2"])

    def test_last_frame(self):
        video = self.make(self.root / "final.mp4", 5, "drawbox=color=white:t=fill:enable='gte(t,4.84)'")
        rows = self.scan(video, "--mode", "net", "--clips", "none")
        self.assertEqual(len(rows), 1)
        self.assertGreater(float(rows[0]["seconds"]), 4.6)

    def test_mismatched_proxy(self):
        p = self.make(self.root / "file.MP4", 5)
        self.make(self.root / "file.lrv.mp4", 1).rename(self.root / "file.LRV")
        self.assertEqual(gf.describe(p).scan, p)


if __name__ == "__main__":
    unittest.main()
