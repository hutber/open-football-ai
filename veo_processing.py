"""Batch work for saved players on a single game, using the existing analysis worker."""

import hashlib
import json
from pathlib import Path

import veo_angles
import veo_stats
from veo_analysis import extend_to_goals
from veo_progress import ProgressUnavailable
from veo_session import add_match_events, visible_sightings


def scanned(player):
    if player.get("match_scan"):
        return True
    # Older saved games didn't set touch_scan, but recorded every checked sighting.
    return (
        "sightings" in player
        and player.get("touch_scan") != "started"
        and all(s.get("checked") for s in visible_sightings(player))
    )


def reel_key(player):
    cuts = [
        (e["t"], e.get("cut"), [(a["file"], a["t"]) for a in e.get("angles", []) if a.get("reel", True)])
        for e in player["events"]
        if e["status"] == "keep"
    ]
    return hashlib.sha256(json.dumps([player["name"], cuts]).encode()).hexdigest()


class PlayerJobs:
    def __init__(self, game):
        self.game = game
        self.choices = {}
        self.error = ""
        self.waiting = None
        self.accepting = False
        self.results = {}
        self.reload()

    def reload(self):
        try:
            self.choices = veo_stats.settings(self.game.key)
            self.error = ""
        except ProgressUnavailable as exc:
            # Local playback, manual review and game analysis still work without SQL.
            self.error = str(exc)

    def snapshot(self):
        return dict(
            choices=self.choices,
            results=self.results,
            error=self.error,
            can_queue=self.accepting and self.waiting is None,
            queued=self.waiting is not None,
            cameras=[view.label for view in veo_angles.cameras(self.game.path)[2]],
        )

    def submit(self, items, export):
        game = self.game
        with game.lock:
            if game.team_required:
                raise ValueError("Choose a team before processing players.")
            if game.busy and (not self.accepting or self.waiting is not None or game.cancel.is_set()):
                raise ValueError("Another job is running. Wait for it to finish or stop it.")
            if not isinstance(items, list) or type(export) is not bool:
                raise ValueError("Check the player choices.")
            choices = {}
            for item in items:
                uid = item["id"]
                if (
                    not isinstance(uid, str)
                    or uid in choices
                    or any(type(item[k]) is not bool for k in ("stats", "highlights"))
                ):
                    raise ValueError("Check the player choices.")
                p = game.person(uid)
                if item["stats"] or item["highlights"]:
                    if warning := game.scan_warning(p):
                        raise ValueError(warning)
                    if not game.profiles.get(p)["views"] and not p["events"]:
                        raise ValueError(f"Save a player view for {p['name']} first.")
                choices[uid] = dict(stats=item["stats"], highlights=item["highlights"])
            if set(choices) != {p["id"] for p in game.data["players"]}:
                raise ValueError("The roster has changed. Reopen Process to see the current players.")
            veo_stats.store_choices(game, choices)
            self.reload()
            if self.error:
                raise ProgressUnavailable(self.error)
            selected = {uid: flags for uid, flags in choices.items() if any(flags.values())}
            self.results = {uid: dict(state="queued", note="Queued") for uid in selected}
            if not selected:
                return
            self.waiting = selected, export
            if not game.busy:
                # The same worker completes any missing video stages before the player work.
                game.start(game.analyse)

    def sync(self, p, *, analyse=False):
        flags = self.choices.get(p["id"], {})
        if flags.get("highlights"):
            veo_stats.store_clips(self.game.key, p)
        if flags.get("stats"):
            veo_stats.sync(self.game, p, analyse)
            flags["has_stats"] = True

    def finish(self):
        self.accepting = False
        self.waiting = None
        for row in self.results.values():
            if row["state"] in ("running", "queued"):
                row.update(state="stopped", note="Stopped")

    def run(self):
        game = self.game
        with game.lock:
            self.accepting = False
            if self.waiting is None:
                return
            selected, export = self.waiting
            self.waiting = None
            game.operation = "Processing players"
        failures = 0
        match = None
        if any(game.profiles.get(game.person(uid))["views"] for uid in selected):
            for row in self.results.values():
                row.update(note="Waiting for match tracking")
            try:
                match = game.match_result()
            except InterruptedError:
                raise
            except Exception as exc:
                # Each player can still be scanned alone when the shared pass cannot run.
                game.match.note = str(exc)[:200] or "Match tracking failed."
            if match:
                try:
                    veo_stats.store_match(game.key, game.path, match)
                except ProgressUnavailable as exc:
                    self.error = str(exc)
        if veo_angles.needs_sound(game.path):
            # Goal cameras beside the recording give close views once they share its clock.
            try:
                veo_angles.align_by_sound(game.path, game.progress)
            except (OSError, ValueError):
                pass
        for i, (uid, flags) in enumerate(selected.items(), 1):
            p = game.person(uid)
            game.owner = uid
            game.progress(f"{p['name']} · {i} of {len(selected)}")
            row = self.results[uid]
            row.update(state="running", note="Checking touches")
            try:
                entry = match["players"].get(uid) if match else None
                if entry is not None:
                    kept = veo_stats.reviewed_times(game.key, uid)
                    with game.lock:
                        add_match_events(p, entry, match["signature"], kept)
                        p["touch_scan"] = "complete"
                        game.thumbnail.cache_clear()
                        game.save()
                    game.link_angles(p, quiet=True)
                elif not scanned(p) and game.profiles.get(p)["views"]:
                    with game.lock:
                        p["touch_scan"] = "started"
                        game.save()
                    game.scan_match(p)
                else:
                    game.link_angles(p, quiet=True)
                if match:
                    with game.lock:
                        if extend_to_goals(p["events"], match["summary"]["goals"], game.duration):
                            game.save()
                self.sync(p, analyse=True)
                game.progress(f"Finishing {p['name']}…")
                notes = []
                if flags["stats"]:
                    notes.append(f"{len(p['events'])} events")
                if flags["highlights"]:
                    notes.append(self.highlights(p, export))
                row.update(state="done", note=" · ".join(notes))
            except InterruptedError:
                raise
            except Exception as exc:
                failures += 1
                row.update(state="error", note=str(exc)[:240] or "Processing failed")
        game.owner = None
        game.message = f"Processed {len(selected) - failures} of {len(selected)} players."

    def highlights(self, p, export):
        if not export:
            return "Clips ready" if p["events"] else "No touches found"
        if not any(e["status"] == "keep" for e in p["events"]):
            return "Review clips to include" if p["events"] else "No touches found"
        signature = reel_key(p)
        if p.get("batch_reel") == signature and p["outputs"] and Path(p["outputs"][-1]).is_file():
            return "Reel up to date"
        self.game.render(p)
        return "Reel saved"
