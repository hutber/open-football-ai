"""Check the actual Next.js development server against an isolated local recording."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

import test_veo
from veo_frontend import FRONTEND, node_binary
from veo_library import Library
from veo_reel import windows
from veo_session import directory


class FrontendTest(unittest.TestCase):
    def test_download_action_uses_review_badges_for_single_and_grouped_touches(self):
        script = """
            import { downloadAction, reviewClips } from "./lib/reviewClips.mjs";
            import assert from "node:assert/strict";
            const first = {t: 15, action: "shot", verdict: "pending"};
            const assist = {t: 17, action: "assist", verdict: "confirmed"};
            const [group] = reviewClips([first, assist], 60);
            assert.equal(downloadAction(null, 60), "Clip");
            assert.equal(downloadAction(first, 60), "Touch");
            assert.equal(downloadAction(assist, 60), "Assist");
            assert.equal(downloadAction(group, 60), "Assist");
            assert.equal(downloadAction(group, 60, [{span: [16, 25]}]), "Goal");
            assert.equal(downloadAction(first, 60, [{t: 16, about: true}]), "Touch");
            assert.equal(downloadAction(first, 60, [{t: 16, about: false}]), "Goal");
        """
        subprocess.run(
            [node_binary(), "--input-type=module", "-e", script],
            cwd=FRONTEND, check=True, timeout=10,
        )

    def test_lineup_snaps_swaps_and_follows_the_formation(self):
        script = """
            import { FORMATIONS, arrange, place, slots, snap } from "./lib/lineup.mjs";
            import assert from "node:assert/strict";
            for (const f of FORMATIONS) assert.equal(slots(f).length, 11);
            const keeper = slots("4-4-2")[0];
            assert.deepEqual(snap([0.08, 0.52], "4-4-2"), keeper);
            assert.deepEqual(snap([0.4, 0.05], "4-4-2"), [0.4, 0.05]);
            let spots = place({}, "a", [0.07, 0.5], "4-4-2");
            assert.deepEqual(spots, {a: keeper});
            spots = place(spots, "b", [0.6, 0.9], "4-4-2");
            // Dropping one player on another swaps them; a bench player sends the other off.
            assert.deepEqual(place(spots, "b", keeper, "4-4-2"), {a: [0.6, 0.9], b: keeper});
            assert.deepEqual(place(spots, "c", keeper, "4-4-2"), {b: [0.6, 0.9], c: keeper});
            assert.deepEqual(place(spots, "a", null, "4-4-2"), {b: [0.6, 0.9]});
            const moved = arrange(spots, "4-3-3");
            assert.deepEqual(moved.a, keeper);
            assert.ok(slots("4-3-3").some(s => s[0] === moved.b[0] && s[1] === moved.b[1]));
            const eleven = Object.fromEntries(slots("4-4-2").map((s, i) => ["p" + i, s]));
            assert.deepEqual(place(eleven, "extra", [0.5, 0.02], "4-4-2"), eleven);
        """
        subprocess.run(
            [node_binary(), "--input-type=module", "-e", script],
            cwd=FRONTEND, check=True, timeout=10,
        )

    def test_resume_clip_without_restarting_the_render(self):
        script = """
            import { requestClip } from "./lib/clipRequest.mjs";
            import assert from "node:assert/strict";
            globalThis.setTimeout = cb => queueMicrotask(cb);
            const sent = [], messages = [];
            const options = {report: message => messages.push(message)};
            globalThis.fetch = async (url, {body}) => {
                const request = JSON.parse(body);
                sent.push(request);
                switch (sent.length) {
                    case 1: throw new TypeError("Failed to fetch");
                    case 2: return Response.json({error: "Busy"}, {status: 409});
                    case 3: return Response.json({progress: 25}, {status: 202});
                    case 5: return new Response("d", {headers: {"Content-Length": "3"}});
                    case 6: return new Response(null, {status: 502});
                    case 8: return Response.json({done: true});
                }
                return new Response(request.offset ? "def" : "abc", {headers: {
                    "X-Clip-Offset": request.offset, "X-Clip-Size": 6,
                }});
            };
            const {blob} = await requestClip("/clip", {zoom: 145, colour: {warmth: 4}}, options);
            assert.equal(await blob.text(), "abcdef");
            assert.equal(blob.type, "video/mp4");
            assert.equal(new Set(sent.map(r => r.download)).size, 1);
            assert.deepEqual(sent[0], sent[2]);
            assert.deepEqual(sent.slice(3,7).map(r => r.offset), [0,3,3,3]);
            assert.ok(sent.slice(3).every(r => !r.colour));
            assert.equal(sent.at(-1).done, true);
            assert.ok(messages.some(m => m.includes("25%")));
            let attempts = 0;
            globalThis.fetch = async () => {
                attempts++;
                return Response.json({error: "Invalid LUT"}, {status: 400});
            };
            await assert.rejects(requestClip("/clip", {}, options), /Invalid LUT/);
            assert.equal(attempts, 1);
        """
        subprocess.run(
            [node_binary(), "--input-type=module", "-e", script],
            cwd=FRONTEND, check=True, timeout=10,
        )

    def test_cube_import_and_neutral_settings(self):
        script = r"""
            import { readCube, hasColour, looks, autoColour } from "./lib/clipColour.mjs";
            import assert from "node:assert/strict";
            // A dark, flat, blue-tinted picture is lifted, given contrast and warmed.
            const dull = new Uint8Array(4 * 300);
            for (let i = 0; i < dull.length; i += 4) dull.set([66 + (i % 3), 70, 75, 255], i);
            const auto = autoColour(dull);
            assert.ok(auto.brightness > 5 && auto.contrast > 5 && auto.warmth > 0);
            for (const [key, low, high] of [["brightness", -50, 50], ["contrast", -50, 50],
                ["saturation", -100, 100], ["warmth", -50, 50], ["sharpness", 0, 100]])
                assert.ok(Number.isInteger(auto[key]) && auto[key] >= low && auto[key] <= high, key);
            assert.equal(hasColour(auto), true);
            assert.deepEqual(autoColour(new Uint8Array(0)), {});
            const identity = ['TITLE "Example"', "LUT_3D_SIZE 2", "# samples",
                "0 0 0", "1 0 0", "0 1 0", "1 1 0", "0 0 1", "1 0 1", "0 1 1", "1 1 1"
            ].join("\r\n");
            const cube = readCube(identity);
            assert.equal(atob(cube).length, 24);
            assert.deepEqual([...Buffer.from(cube, "base64").slice(0, 9)], [0,0,0,255,0,0,0,255,0]);
            assert.equal(hasColour(looks.Original), false);
            assert.equal(hasColour(looks["Match day"]), true);
            assert.equal(hasColour({cube, strength: 0}), false);
            assert.equal(hasColour({cube}), true);
            assert.throws(() => readCube("LUT_3D_SIZE 2\n0 0 0"), /incomplete/);
            assert.throws(() => readCube("LUT_3D_SIZE 66"), /size/);
            assert.throws(() => readCube("DOMAIN_MAX 1 1 2\n" + identity), /input range/);
            assert.throws(() => readCube(identity.replace("1 1 1", "NaN 1 1")), /Invalid colour/);
        """
        subprocess.run(
            [node_binary(), "--input-type=module", "-e", script],
            cwd=FRONTEND, check=True, timeout=10,
        )

    @unittest.skipUnless((FRONTEND / "node_modules/next").is_dir(), "Run npm ci --prefix frontend")
    def test_inline_angles_use_each_touch_clock_and_keep_reel_choices(self):
        script = """
            import { cameraGrid, clipAngles, reviewClips, shownCameras, inChosenOrder } from "./lib/reviewClips.mjs";
            import assert from "node:assert/strict";
            const first = {t: 20};
            const second = {t: 23, angles: [
                {file: "a.mov", label: "Left", t: 1, reel: false},
                {file: "b.mov", label: "Right", t: 20, reel: true},
            ]};
            const [group] = reviewClips([first, second], 60);
            assert.deepEqual(group.cut, [16, 26]);
            assert.deepEqual(clipAngles(first, 60), []);
            const views = clipAngles(group, 60);
            assert.deepEqual(views, clipAngles(second, 60));
            assert.deepEqual(views.map(v => v.path), ["/angle/23/0", "/angle/23/1"]);
            // Cameras keep the order they were switched on, through a trim of the cut.
            const trimmed = views[1].key.split("|").slice(0, -2).concat([1, 2]).join("|");
            assert.deepEqual(inChosenOrder([trimmed, views[0].key], views), [views[1], views[0]]);
            assert.deepEqual(inChosenOrder(["gone|a|1|2"], views), []);
            assert.deepEqual(views.map(v => v.index), [0, 1]);
            assert.deepEqual(cameraGrid(), {columns: 1, rows: 1});
            assert.deepEqual(cameraGrid(2), {columns: 2, rows: 1});
            assert.deepEqual(cameraGrid(3), {columns: 3, rows: 1});
            assert.deepEqual(cameraGrid(4), {columns: 2, rows: 2});
            assert.deepEqual(cameraGrid(5), {columns: 3, rows: 2});
            // Download previews and drag coordinates use two columns, including three views.
            assert.deepEqual([1, 2, 3, 4].map(n => cameraGrid(n, 2)), [
                {columns: 1, rows: 1}, {columns: 2, rows: 1},
                {columns: 2, rows: 2}, {columns: 2, rows: 2},
            ]);
            assert.deepEqual(shownCameras(null), {keys: [], match: true});
            assert.deepEqual(shownCameras({keys: ["a"], match: false}), {keys: ["a"], match: false});
            // Cameras that were recording but not linked follow the linked ones, once per clip.
            const folder = [
                {index: 0, file: "b.mov", label: "Right", spans: [[0, 60, 0, 60]]},
                {index: 1, file: "c.mov", label: "Wide 02.10.2022 13.37", spans: [[10, 30, 100, 120]]},
                {index: 2, file: "d.mov", label: "Late", spans: [[40, 60, 0, 20]]},
            ];
            const all = clipAngles(second, 60, folder);
            assert.deepEqual(all.slice(0, 2), views);
            assert.deepEqual(all.slice(2).map(v => [v.path, v.label, v.extra, v.cut]),
                [["/camera/23/1", "Wide", true, [19, 26]]]);
            assert.deepEqual(clipAngles(first, 60, folder).map(v => v.cut), [[16, 23], [16, 23]]);
            assert.deepEqual(views.map(v => v.cut), [[22, 26], [19, 26]]);
            const edited = clipAngles({...second, cut: [21, 28]}, 60)[1];
            assert.deepEqual(edited.cut, [21, 28]);
            assert.notEqual(edited.key, views[1].key);
            assert.deepEqual(second.angles.map(a => a.reel), [false, true]);
        """
        subprocess.run(
            [node_binary(), "--input-type=module", "-e", script],
            cwd=FRONTEND,
            check=True,
            timeout=10,
        )

    @unittest.skipUnless((FRONTEND / "node_modules/next").is_dir(), "Run npm ci --prefix frontend")
    def test_review_groups_match_export_and_keep_touch_choices(self):
        cases = [
            [dict(t=1821.4196, status="keep"), dict(t=1823.7553, status="review")],
            [dict(t=t) for t in (10, 2, 4, 18, 25, 29.6, 1999)],
            [dict(t=12, cut=[18, 22.5]), dict(t=15, cut=[2.5, 10]), dict(t=16, cut=[4, 6]), dict(t=24)],
            [dict(t=6, cut=[2, 5]), dict(t=7, cut=[5.1, 8])],
        ]
        script = """
            import { reviewClips } from "./lib/reviewClips.mjs";
            import { readFileSync } from "node:fs";
            const cases = JSON.parse(readFileSync(0, "utf8"));
            console.log(JSON.stringify(cases.map(rows => reviewClips(rows, 2000))));
        """
        groups = json.loads(
            subprocess.check_output(
                [node_binary(), "--input-type=module", "-e", script],
                cwd=FRONTEND,
                input=json.dumps(cases),
                text=True,
                timeout=10,
            )
        )
        for rows, clips in zip(cases, groups, strict=True):
            expected = windows([e["t"] for e in rows], 2000, {e["t"]: e.get("cut") for e in rows})
            self.assertEqual([c["cut"] for c in clips], expected)
            self.assertCountEqual([e for c in clips for e in c["touches"]], rows)
        self.assertEqual(len(groups[0]), 1)
        self.assertEqual(groups[0][0]["cut"], [1817.4196, 1826.7553])

    def test_node_in_desktop_session(self):
        with tempfile.TemporaryDirectory() as name, patch.dict(os.environ, PATH="", NVM_DIR=name):
            nvm = Path(name)
            (nvm / "alias").mkdir()
            (nvm / "alias/default").write_text("22\n")
            for ver in ("22.5.0", "22.12.0", "24.1.0"):
                binary = nvm / f"versions/node/v{ver}/bin/node"
                binary.parent.mkdir(parents=True)
                binary.touch(mode=0o755)
            self.assertEqual(node_binary(), nvm / "versions/node/v22.12.0/bin/node")

    @unittest.skipUnless((FRONTEND / "node_modules/next").is_dir(), "Run npm ci --prefix frontend")
    def test_next_pages_and_proxy(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, XDG_CACHE_HOME=tmp, XDG_STATE_HOME=tmp),
        ):
            root = Path(tmp) / "Football"
            folder = root / "Week 2 & 3 #1"
            folder.mkdir(parents=True)
            path = str(test_veo.VeoTest.sample_match(folder).relative_to(root))
            game = Library(root).game(path)
            game.prepare()
            cmd = [sys.executable, str(FRONTEND.parent / "veo.py"), "--root", str(root), "--port", "0"]
            with (
                tempfile.TemporaryFile() as log,
                subprocess.Popen(cmd, stdout=log, stderr=log, start_new_session=True) as proc,
            ):
                try:
                    port = self.wait_for_port(proc, log)
                    self.check_routes(port, path, game.preview)
                    # A Nemo launch for the same library must reuse the public URL.
                    again = subprocess.check_output(cmd, timeout=10, text=True)
                    self.assertIn(f"http://127.0.0.1:{port}/", again)
                finally:
                    if proc.poll() is None:
                        proc.send_signal(signal.SIGINT)
                        try:
                            proc.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            os.killpg(proc.pid, signal.SIGKILL)
                            raise

    def wait_for_port(self, proc, log):
        for _ in range(300):
            if proc.poll() is not None:
                break
            for lock in directory("CACHE").glob("library-*.lock"):
                value = lock.read_text()
                if value.isdecimal():
                    return int(value)
            time.sleep(0.05)
        log.seek(0)
        self.fail(log.read().decode(errors="replace"))

    def check_routes(self, port, path, preview):
        def call(route, body=None, **headers):
            conn = HTTPConnection("127.0.0.1", port, timeout=15)
            try:
                if body is None:
                    conn.request("GET", route, headers=headers)
                else:
                    headers["Content-Type"] = "application/json"
                    conn.request("POST", route, json.dumps(body), headers)
                response = conn.getresponse()
                return response.status, response.read()
            finally:
                conn.close()

        for page in ("/", "/folder", "/game", "/player"):
            code, html = call(page)
            self.assertEqual(code, 200, page)
            self.assertIn(b"/_next/static/", html)
        code, payload = call("/api/game?" + urlencode({"path": path}))
        self.assertEqual(code, 200)
        base = "/g/" + json.loads(payload)["key"] + "/game"
        self.assertEqual(call(base + "/media", Range="bytes=7-31"), (206, preview.read_bytes()[7:32]))
        body = {"name": "First", "number": "18"}
        route = base + "/add-player"
        self.assertEqual(call(route, body, Origin="http://other")[0], 403)
        code, result = call(route, body, Origin=f"http://127.0.0.1:{port}")
        self.assertEqual(code, 200, result)
        self.assertEqual(json.loads(call(base + "/state")[1])["active"]["id"], json.loads(result)["id"])

        # A dropped POST reply or part never needs a second render or a second LUT upload.
        player = json.loads(result)["id"]
        clip = base.removesuffix("game") + player + "/clip"

        def post(data):
            return call(clip, data, Origin=f"http://127.0.0.1:{port}")

        ticket = {"download": "a" * 32}
        request = dict(ticket, key=base.split("/")[2], id=player, t=5, before=1, after=1,
                       box=False, zoom=0, colour={"contrast": 16})
        self.assertEqual(post(dict(request, colour={"cube": "AAAA"}))[0], 400)
        self.assertEqual(post(request)[0], 202)
        for _ in range(100):
            status, data = post(dict(ticket, offset=0))
            if status != 202:
                break
            self.assertTrue(0 <= json.loads(data)["progress"] < 100)
            time.sleep(0.05)
        self.assertEqual(status, 200, data[:80])
        self.assertEqual(data[4:8], b"ftyp")
        self.assertEqual(post(request), (200, data))
        self.assertEqual(post(dict(ticket, offset=16)), (200, data[16:]))
        self.assertEqual(post(dict(ticket, offset=-1))[0], 400)
        self.assertEqual(post(dict(ticket, done=True))[0], 200)
        self.assertEqual(post(dict(ticket, offset=0))[0], 410)
