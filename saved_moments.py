"""Recording-clock times shared by the Nemo clip and highlights actions."""

import csv
import json
import tempfile
from pathlib import Path

import footage
import goal_finder as gf
import goal_visibility
from collision import Cancelled
from folders import clips_folder


def offer(ui, source, statuses, mode, *, can_scan=True):
    statuses = list(statuses)
    if not statuses:
        return None
    choice = ui.ask(
        "reuse",
        source=str(source),
        count=len(statuses),
        goals=statuses.count("Goal"),
        mode=mode,
        can_scan=can_scan,
    )
    if choice == "reuse" or (can_scan and choice in ("review", "scan")):
        return choice
    raise Cancelled()


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    contents = json.dumps(data, indent=2, allow_nan=False)
    if path.is_file() and not path.is_symlink() and path.read_bytes() == contents.encode():
        return
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        f.write(contents)
    Path(f.name).replace(path)


def load(path, default):
    if path.is_file() and not path.is_symlink():
        try:
            parsed = json.loads(path.read_text())
            if isinstance(parsed, type(default)):
                return parsed
        except ValueError:
            pass
    return default


def single_times(state, duration=float("inf")):
    rows = load(state, [])
    events = []
    try:
        for t, status in rows:
            time = gf.elapsed(t)
            if status in ("Goal", "Possible") and time < duration:
                events.append((time, status))
    except (ValueError, TypeError):
        return []
    return events


def report_rows(folder, sources):
    """Only trust a report from this folder that postdates the selected originals."""
    directory = clips_folder(folder)
    report = directory / "Goal markers.csv"
    if directory.is_symlink() or report.is_symlink() or not report.is_file():
        return []
    modified = report.stat().st_mtime_ns
    if any(p.stat().st_mtime_ns > modified for p in sources):
        return []
    with report.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def file_times(rows, source, duration=float("inf")):
    events = []
    for row in rows:
        if row.get("Status") in (footage.SKIPPED, goal_visibility.OFF_CAMERA):
            continue
        if row.get("File") != source.name or not row.get("File time"):
            continue
        group = row.get("Group") or ""
        if not group.startswith("Goal "):
            continue
        try:
            time = gf.elapsed(row["File time"])
        except ValueError:
            continue
        if time < duration:
            play = group.startswith("Goal candidate ") or row.get("Event") == "Play"
            events.append((time, "Possible" if play else "Goal"))
    return events


def match_review(folder, rows, sources):
    """Recover one event per group on its original clock, even for marker-only exports."""
    timings = clips_folder(folder) / "Camera timings.csv"
    cameras = []
    if timings.is_file() and not timings.is_symlink():
        with timings.open(encoding="utf-8-sig", newline="") as stream:
            cameras = list(csv.DictReader(stream))
    names = {p.name for p in sources}
    covered = {row.get("File") for row in rows}
    covered.update(row.get("File") for row in cameras if row.get("Same view as") in covered)
    if names and covered != names:
        return {}
    events = {}
    first_view = ""
    for row in rows:
        group = row.get("Group") or ""
        if not group.startswith("Goal "):
            continue
        reference = row.get("Reference")
        if not reference or (names and reference not in names):
            return {}
        try:
            time = gf.elapsed(row.get("Reference time"))
        except ValueError:
            return {}
        status = (
            "Possible" if group.startswith("Goal candidate ") or row.get("Event") == "Play" else "Goal"
        )
        event = (reference, time, status)
        if events.setdefault(group, event) != event:
            return {}
        if row.get("Camera position") == "First":
            first_view = row["File"]
    if not events:
        return {}
    references = {name for name, _, _ in events.values()}
    if len(references) > 1 or any("Clock file" in row for row in cameras):
        return dict(recordings=list(events.values()), reviewed_goals="Event" in rows[0])
    reference = references.pop()
    result = dict(
        reference=reference, events=[(t, s) for _, t, s in events.values()], first_view=first_view
    )
    for row in cameras:
        if row.get("File") == reference and row.get("Alignment") == "Reference":
            result["kickoffs"] = [
                gf.elapsed(v) for k, v in row.items() if k and k.startswith("Kick-off ") and v
            ]
        if row.get("Manual sync") and row.get("File") in names and row["File"] != reference:
            result.setdefault("anchors", {})[row["File"]] = row["Manual sync"]
    return result
