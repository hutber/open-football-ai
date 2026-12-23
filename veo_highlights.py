"""Fine-tune a finished highlights video in the browser, then render it again."""

from __future__ import annotations

import re
import subprocess
import threading
from functools import lru_cache
from pathlib import Path

import highlight_edit
from veo_session import directory

KEY = re.compile("[a-f0-9]{20}")


@lru_cache(maxsize=256)
def photo(path, when):
    import veo_angles

    return veo_angles.photo(Path(path), when)


def label(item):
    if item.get("label"):
        return item["label"]
    position = item["position"]
    return position if position and position != "Other" else Path(item["path"]).stem


class Edits:
    def __init__(self, root):
        self.root = root
        self.lock = threading.RLock()
        self.rendering = threading.Lock()
        self.jobs = {}
        self.proxies = {}

    def load(self, key):
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise ValueError("Choose a highlights video to edit.")
        plan = highlight_edit.load(key)
        if not all(Path(target).is_relative_to(self.root) for target in plan["targets"].values()):
            raise ValueError("These highlights belong to another library.")
        return plan

    def relative(self, path):
        path = Path(path)
        return str(path.relative_to(self.root)) if path.is_relative_to(self.root) else ""

    def link(self, plan):
        """Offer the other synchronized cameras as extra views of a single recording."""
        if not plan["single_recording"]:
            return False
        import goal_finder as gf
        import veo_angles

        source = Path(plan["source"])
        stamp, mine, cameras = veo_angles.cameras(source)
        if not stamp or plan.get("linked") == stamp:
            return False
        lengths = {}
        for segment in plan["segments"]:
            main = next((v for v in segment["views"] if v["path"] == plan["source"]), None)
            known = {v["path"] for v in segment["views"]}
            for camera in cameras if main else ():
                local = veo_angles.locate(mine, camera, main["marker"])
                if local is None or str(camera.path) in known:
                    continue
                try:
                    if camera.path not in lengths:
                        lengths[camera.path] = gf.probe(camera.path)[0]
                except (OSError, ValueError, subprocess.CalledProcessError):
                    continue
                length = lengths[camera.path]
                if local >= length - 0.2:
                    continue
                segment["views"].append(
                    highlight_edit.view(
                        camera.path,
                        local,
                        (max(0, local - 3.5), min(length, local + 2.5)),
                        length,
                        used=False,
                        slow_motion=gf.slow_name(camera.path),
                        position=camera.position,
                        label=camera.label,
                    )
                )
        plan["linked"] = stamp
        return True

    def describe(self, key):
        with self.lock:
            plan = self.load(key)
            if self.link(plan):
                highlight_edit.store(plan)
            job = self.jobs.get(key)
            source = Path(plan["source"])
            return dict(
                id=key,
                name=Path(plan["directory"]).name,
                folder=self.relative(plan["directory"]),
                recording=self.relative(source) if plan["single_recording"] else "",
                score_time=plan["score_time"],
                scored=plan["scored"],
                changed=plan["changed"],
                job=dict(job) if job else None,
                targets=[
                    dict(label=name or "Highlights", name=Path(path).name, exists=Path(path).is_file())
                    for name, path in plan["targets"].items()
                ],
                segments=[
                    dict(
                        name=segment["name"],
                        kind=segment["kind"],
                        enabled=segment["enabled"],
                        views=[
                            dict(
                                label=label(v),
                                file=Path(v["path"]).name,
                                slow_motion=v["slow_motion"],
                                **{k: v[k] for k in ("used", "window", "original", "range", "marker")},
                            )
                            for v in segment["views"]
                        ],
                    )
                    for segment in plan["segments"]
                ],
            )

    def view(self, key, segment, index):
        plan = self.load(key)
        if type(segment) is not int or type(index) is not int or segment < 0 or index < 0:
            raise ValueError("Choose a view of this highlight.")
        try:
            return plan, plan["segments"][segment]["views"][index]
        except IndexError:
            raise ValueError("Choose a view of this highlight.") from None

    def update(self, body):
        key, action = body["id"], body["action"]
        if action == "render":
            return self.render(key)
        with self.lock:
            if self.jobs.get(key, {}).get("running"):
                raise ValueError("Wait for the highlights video to finish rendering.")
            if action == "enable":
                plan = self.load(key)
                index = body["segment"]
                if (
                    type(index) is not int
                    or not 0 <= index < len(plan["segments"])
                    or type(body["enabled"]) is not bool
                ):
                    raise ValueError("Invalid input.")
                plan["segments"][index]["enabled"] = body["enabled"]
            else:
                plan, item = self.view(key, body["segment"], body["view"])
                views = plan["segments"][body["segment"]]["views"]
                lo, hi = item["range"]
                if action == "window":
                    a, b = (round(float(n), 3) for n in body["window"])
                    if not lo <= a < b <= hi or b - a < 0.1:
                        raise ValueError("Keep the cut inside the available footage.")
                    item["window"] = [a, b]
                elif action == "reset":
                    item["window"] = list(item["original"])
                elif action == "marker":
                    marker = round(float(body["marker"]), 3)
                    if not lo <= marker <= hi:
                        raise ValueError("Choose a moment inside the available footage.")
                    item["marker"] = marker
                elif action == "use":
                    if type(body["used"]) is not bool:
                        raise ValueError("Invalid input.")
                    if not body["used"] and sum(v["used"] for v in views) == item["used"]:
                        raise ValueError("Keep one view, or leave this highlight out of the video.")
                    item["used"] = body["used"]
                elif action == "move":
                    to = body["to"]
                    if type(to) is not int or not 0 <= to < len(views):
                        raise ValueError("Invalid input.")
                    views.insert(to, views.pop(body["view"]))
                else:
                    raise ValueError("Unknown edit.")
            plan["changed"] = True
            highlight_edit.store(plan)
            return self.describe(key)

    def proxy(self, key, segment, index):
        """A browser-playable copy of the footage around one cut."""
        import veo_angles

        _, item = self.view(key, segment, index)
        path = Path(item["path"])
        if path.is_symlink() or not path.is_file():
            raise ValueError("This camera file is unavailable. Check the NAS mount.")
        lo, hi = item["range"]
        with self.lock:
            lock = self.proxies.setdefault((item["path"], lo, hi), threading.Lock())
        # The player and the frame strip ask for the same copy at the same moment.
        with lock:
            return veo_angles.clip(path, lo, hi, directory("CACHE") / "highlights")

    def strip(self, key, segment, index):
        from veo_clip import filmstrip

        _, item = self.view(key, segment, index)
        lo, hi = item["range"]
        return filmstrip(self.proxy(key, segment, index), 0, hi - lo - 0.05)

    def thumbnail(self, key, segment, index):
        _, item = self.view(key, segment, index)
        lo, hi = item["window"]
        return photo(item["path"], min(max(lo, item["marker"]), hi))

    def target(self, key, index):
        return Path(list(self.load(key)["targets"].values())[index])

    def render(self, key):
        with self.lock:
            plan = self.load(key)
            if not self.rendering.acquire(blocking=False):
                raise ValueError("Another highlights video is rendering. Try again when it finishes.")
            job = self.jobs[key] = dict(running=True, message="Preparing the highlights…", error=False)
        threading.Thread(target=self.work, args=(plan, job), daemon=True).start()
        return self.describe(key)

    def work(self, plan, job):
        def progress(message):
            with self.lock:
                job["message"] = message

        result = dict(error=True, message="Rendering stopped.")
        try:
            done = highlight_edit.rebuild(plan, progress)
            with self.lock:
                # Cuts are locked while rendering, so the stored edit still matches the video.
                saved = self.load(plan["id"])
                saved["changed"] = False
                highlight_edit.store(saved)
            count = len(done)
            result = dict(message=f"{count} highlights video{'s' if count != 1 else ''} updated.")
        except subprocess.CalledProcessError as exc:
            result = dict(error=True, message=f"FFmpeg could not render the video ({exc.returncode}).")
        except (OSError, ValueError) as exc:
            result = dict(error=True, message=str(exc)[:300])
        except Exception as exc:
            result = dict(error=True, message=f"Rendering stopped unexpectedly ({type(exc).__name__}).")
            raise
        finally:
            self.rendering.release()
            with self.lock:
                job.update(result, running=False)
