#!/usr/bin/python3
"""Native Nemo dialogs. Use system GTK, keeping Python video libraries in the worker."""

import json
import math
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gio, GLib, Gtk, Pango

from dialog_layout import layout
from scan_progress import ScanProgress
from score_dialog import review_score


def text(line, *, bold=False):
    label = Gtk.Label(xalign=0, selectable=True, wrap=True)
    label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    label.set_max_width_chars(78)
    if bold:
        label.set_markup("<b>" + GLib.markup_escape_text(line) + "</b>")
    else:
        label.set_text(line)
    return label


def conflict(parent, data):
    target = Path(data["target"])
    scope = "moving clips" if data["stage"] == "collection" else "exporting clips"
    if data["stage"] == "highlights":
        scope = "creating highlights"
    if data.get("all_matches"):
        scope = "exporting clips, reports and videos across all folders in this run"
    dialog = Gtk.Dialog(title="File already exists", transient_for=parent, modal=True)
    area = layout(dialog)
    area.add(text(f"Replace “{target.name}”?", bold=True))
    area.add(text(f"Destination\n{target}\n\nIncoming file\n{data['source']}"))
    area.add(text(f"Replace All and Skip All apply to the remaining conflicts while {scope}."))
    replies = ["cancel", "skip-all", "skip", "replace-all", "replace"]
    for i, title in enumerate(["Cancel run", "Skip All", "Skip", "Replace All", "Replace"], 1):
        button = dialog.add_button(title, i)
        if i in (4, 5):
            button.get_style_context().add_class("destructive-action")
    dialog.set_default_response(3)
    dialog.show_all()
    result = dialog.run()
    dialog.destroy()
    return replies[result - 1] if result > 0 else "cancel"


def collection(parent, data):
    dialog = Gtk.Dialog(title="Collect football clips", transient_for=parent, modal=True)
    area = layout(dialog)
    n = data["count"]
    area.add(text(f"Move {n} exported clip{'s' if n != 1 else ''} into {data['root']}?", bold=True))
    area.add(
        text(
            "Only clips written in this run will move. Original videos stay where they are. "
            "Double-click a club, season or game to edit it. Press Enter to save the edit."
        )
    )
    model = Gtk.ListStore(str, str, str, str, int)
    for group in data["groups"]:
        model.append(group)
    table = Gtk.TreeView(model=model)
    table.set_tooltip_column(0)
    for i, (name, width) in enumerate(
        zip(["Source folder", "Club", "Season", "Game", "Clips"], [260, 155, 95, 250, 55])
    ):
        editable = i in (1, 2, 3)
        renderer = Gtk.CellRendererText(
            editable=editable, ellipsize=Pango.EllipsizeMode.START if i == 0 else Pango.EllipsizeMode.END
        )
        if editable:

            def save(cell, path, value, col=i):
                if value.strip():
                    model[path][col] = value.strip()

            renderer.connect("edited", save)
        column = Gtk.TreeViewColumn(name, renderer, text=i)
        column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        column.set_fixed_width(width)
        column.set_resizable(True)
        table.append_column(column)
    scroll = Gtk.ScrolledWindow()
    scroll.set_size_request(700, 148)
    scroll.add(table)
    area.pack_start(scroll, True, True, 0)
    area.add(
        text(
            "Each game gets a folder for each clip type. File names include the club, season and game. "
            "The move history goes into origins.txt."
        )
    )
    dialog.set_default_size(920, min(650, 365 + 28 * len(model)))
    dialog.add_button("Keep in place", Gtk.ResponseType.CANCEL)
    dialog.add_button("Move clips", Gtk.ResponseType.OK).get_style_context().add_class(
        "suggested-action"
    )
    dialog.set_default_response(Gtk.ResponseType.CANCEL)
    dialog.show_all()
    result = dialog.run()
    response = [list(row)[1:4] for row in model] if result == Gtk.ResponseType.OK else None
    dialog.destroy()
    return response


def video_button(path, title):
    button = Gtk.Button(label=title)
    button.connect("clicked", lambda _: Gio.AppInfo.launch_default_for_uri(path.as_uri(), None))
    return button


def match_controls(dialog, area, data):
    if data.get("batch_folder"):
        area.add(text(data["batch_folder"], bold=True))
        dialog.add_button("Cancel run", Gtk.ResponseType.CANCEL)
        dialog.add_button("Skip folder", Gtk.ResponseType.REJECT)
    else:
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)


def reuse_times(parent, data):
    dialog = Gtk.Dialog(title="Reuse saved moments?", transient_for=parent, modal=True)
    area = layout(dialog)
    n, goals, mode = data["count"], data["goals"], data["mode"]
    if mode in ("batch", "markers"):
        summary = f"{n} saved clip time{'s' if n != 1 else ''}"
    else:
        summary = f"{n} saved moment{'s' if n != 1 else ''} · {goals} confirmed goal{'s' if goals != 1 else ''}"
    area.add(text(summary, bold=True))
    area.add(text(data["source"]))
    explanation = {
        "grouped": "Use the existing camera clips and render just the highlights with your chosen settings.",
        "highlights": "Use these times to make highlights with your chosen settings.",
        "clips": "Check the saved times before exporting. Matching clips will be kept.",
        "batch": "Export the saved moments without another scan. Matching clips will be kept.",
        "markers": "Export just the saved goals and plays. Scan again to look for action, reactions and close-ups too.",
    }
    area.add(text(explanation[mode]))
    dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
    if data["can_scan"]:
        dialog.add_button("Scan again", 1)
        if mode in ("grouped", "highlights"):
            dialog.add_button("Review times…", 2)
    button = dialog.add_button("Reuse saved times", Gtk.ResponseType.OK)
    button.get_style_context().add_class("suggested-action")
    dialog.set_default_response(Gtk.ResponseType.OK)
    dialog.show_all()
    result = dialog.run()
    dialog.destroy()
    return {1: "scan", 2: "review", Gtk.ResponseType.OK: "reuse"}.get(result)


def highlight_summary(data):
    if data.get("edition") == "goals":
        return (
            "Only confirmed goals and their replays will appear. Other play times stay saved for later."
        )
    if data.get("edition") == "general":
        return "General highlights include confirmed goals and the other plays you keep."
    return "General highlights include all retained plays. The goals-only edit includes confirmed goals and their replays."


def highlights_style(parent, data):
    dialog = Gtk.Dialog(title="Create football highlights", transient_for=parent, modal=True)
    area = layout(dialog)
    area.add(text("How should each moment play?", bold=True))
    choice = Gtk.ComboBoxText()
    for key, label in [
        ("best", "Main play + up to two selected replays"),
        ("all", "Main play + a short replay from every other angle"),
        ("full", "Every camera clip in full"),
    ]:
        choice.append(key, label)
    choice.set_active(0)
    area.add(choice)
    area.add(text(highlight_summary(data)))
    area.add(
        text(
            "Finished videos are saved beside Clips in each match folder."
            if data["recursive"]
            else "Finished videos are saved beside the Clips folder."
        )
    )
    dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
    dialog.add_button("Continue", Gtk.ResponseType.OK).get_style_context().add_class("suggested-action")
    dialog.show_all()
    result = dialog.run()
    value = choice.get_active_id()
    dialog.destroy()
    return value if result == Gtk.ResponseType.OK else None


def clock_seconds(clock):
    seconds = 0
    for part in clock.split(":"):
        seconds = seconds * 60 + float(part)
    return seconds


def play_moment(path, clock, trim):
    try:
        time = clock_seconds(clock)
        before, after = trim
        start = max(0, time - before)
        subprocess.Popen(
            [
                "ffplay",
                "-loglevel",
                "error",
                "-autoexit",
                "-x",
                "960",
                "-ss",
                str(start),
                "-t",
                str(time + after - start),
                str(path),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, ValueError):
        Gio.AppInfo.launch_default_for_uri(path.as_uri(), None)


def recordings(parent, data):
    title = "Review goal times for highlights" if data["highlights"] else "Review goals"
    dialog = Gtk.Dialog(title=title, transient_for=parent, modal=True)
    area = layout(dialog)
    match_controls(dialog, area, data)
    folder = Path(data["folder"])
    files = data["files"]
    linked = data["linked"]
    label = f"{len(files)} recording{'s' if len(files) != 1 else ''} in this folder"
    if linked == len(files) - 1 and linked:
        label += "  ·  Cameras synced"
    elif linked:
        label += f"  ·  {len(files) - linked} separate timelines"
    if data.get("shared"):
        label = "Shared clock · " + files[0][0]
    header = text(label, bold=True)
    header.set_tooltip_text(f"Only recordings in this folder are compared by sound.\n{folder}")
    area.add(header)
    area.add(
        text(
            "Tick only goals. " + highlight_summary(data)
            if data["highlights"]
            else "Times are local to each recording. Tick confirmed goals and remove false alarms. "
            "Unchecked moments go to Goal candidates."
        )
    )
    events = Gtk.ListStore(str, str, bool)
    for row in data["events"]:
        events.append(row)
    table = Gtk.TreeView(model=events)
    table.set_tooltip_column(0)
    toggle = Gtk.CellRendererToggle()

    def confirm(_, index):
        events[index][2] = not events[index][2]

    toggle.connect("toggled", confirm)
    table.append_column(Gtk.TreeViewColumn("Goal", toggle, active=2))

    def edit(_, index, value):
        events[index][1] = value.strip()

    name = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.MIDDLE)
    column = Gtk.TreeViewColumn("Recording", name, text=0)
    column.set_expand(True)
    table.append_column(column)
    stamp = Gtk.CellRendererText(editable=True)
    stamp.connect("edited", edit)
    table.append_column(Gtk.TreeViewColumn("File time", stamp, text=1))
    scroll = Gtk.ScrolledWindow()
    scroll.set_size_request(650, min(310, max(125, 52 + 28 * len(events))))
    scroll.add(table)
    area.pack_start(scroll, True, True, 0)
    if not len(events):
        area.add(text("No suggestions yet. You can add a goal from any recording."))

    selection = table.get_selection()
    tools = Gtk.Box(spacing=8)
    preview = Gtk.Button(label="Preview moment")
    remove = Gtk.Button(label="Remove moment")
    tools.pack_start(preview, False, False, 0)
    tools.pack_start(remove, False, False, 0)
    if data["highlights"]:
        totals = text("", bold=True)

        def update_count(*_):
            n = sum(row[2] for row in events)
            totals.set_text(f"{n} goal{'s' if n != 1 else ''} · {len(events)} moments")

        for action in ("row-changed", "row-inserted", "row-deleted"):
            events.connect(action, update_count)
        update_count()
        tools.add(totals)
    if not data.get("shared"):
        shared = Gtk.Button(label="Use one shared clock…")
        shared.set_tooltip_text("Choose a reference recording and set kick-offs for the match clock.")
        shared.connect("clicked", lambda _: dialog.response(3))
        tools.pack_end(shared, False, False, 0)
    area.add(tools)

    area.add(text("Add a confirmed goal", bold=True))
    controls = Gtk.Box(spacing=8)
    files_box = Gtk.ComboBoxText()
    for file, duration in files:
        files_box.append(file, f"{file}  ·  {duration}")
    files_box.set_active(0)
    for cell in files_box.get_cells():
        cell.set_property("ellipsize", Pango.EllipsizeMode.MIDDLE)
    controls.pack_start(files_box, True, True, 0)
    open_file = Gtk.Button(label="Open")
    controls.pack_start(open_file, False, False, 0)
    extra = Gtk.Entry()
    extra.set_placeholder_text("00:12:30")
    extra.set_width_chars(12)
    controls.pack_start(extra, False, False, 0)
    add = Gtk.Button(label="Add goal")
    controls.pack_end(add, False, False, 0)
    area.add(controls)

    def selected(*_):
        _, it = selection.get_selected()
        for button in (preview, remove):
            button.set_sensitive(it is not None)
        if it is not None:
            files_box.set_active_id(events[it][0])

    def append(*_):
        if extra.get_text().strip():
            it = events.append([files_box.get_active_id(), extra.get_text().strip(), True])
            extra.set_text("")
            selection.select_iter(it)
            table.scroll_to_cell(events.get_path(it), None, True, 0.5, 0)

    def play(*_):
        _, it = selection.get_selected()
        file, clock, _ = events[it]
        play_moment(folder / file, clock, data["trims"][file])

    selection.connect("changed", selected)
    selected()
    if len(events):
        selection.select_path(0)
    preview.connect("clicked", play)
    remove.connect("clicked", lambda _: events.remove(selection.get_selected()[1]))
    open_file.connect(
        "clicked",
        lambda _: Gio.AppInfo.launch_default_for_uri(
            (folder / files_box.get_active_id()).as_uri(), None
        ),
    )
    extra.connect("activate", append)
    add.connect("clicked", append)
    if data.get("error"):
        area.add(text(data["error"], bold=True))
    if data.get("shared"):
        dialog.add_button("Apply times", 1).get_style_context().add_class("suggested-action")
    else:
        dialog.add_button("Save timings only", 1)
        dialog.add_button(
            "Group and create highlights" if data["highlights"] else "Export goal folders", 2
        ).get_style_context().add_class("suggested-action")
    dialog.show_all()
    result = dialog.run()
    if result in (1, 2):
        append()
    answer = dict(events=[list(row) for row in events], clips=result == 2)
    dialog.destroy()
    if result == Gtk.ResponseType.REJECT:
        return {"skip": True}
    if result == 3:
        return {"shared": True}
    return answer if result in (1, 2) else None


def reference(parent, data):
    dialog = Gtk.Dialog(title="Group goals across cameras", transient_for=parent, modal=True)
    area = layout(dialog)
    match_controls(dialog, area, data)
    area.add(text("Choose a shared clock", bold=True))
    area.add(
        text("Use a recording that covers the goals you want to group. Kick-off times are optional.")
    )
    combo = Gtk.ComboBoxText()
    for name in data["names"]:
        combo.append_text(name)
    combo.set_active(0)
    area.add(combo)
    dialog.add_button("Match cameras", Gtk.ResponseType.OK).get_style_context().add_class(
        "suggested-action"
    )
    dialog.show_all()
    result = dialog.run()
    value = combo.get_active_text()
    dialog.destroy()
    if result == Gtk.ResponseType.REJECT:
        return {"skip": True}
    return value if result == Gtk.ResponseType.OK else None


def match(parent, data):
    dialog = Gtk.Dialog(title="Review shared goal markers", transient_for=parent, modal=True)
    area = layout(dialog)
    match_controls(dialog, area, data)
    path = Path(data["reference"])
    row = Gtk.Box(spacing=10)
    row.pack_start(text(path.name, bold=True), True, True, 0)
    change_clock = Gtk.Button(label="Change clock…")
    change_clock.connect("clicked", lambda _: dialog.response(4))
    row.pack_end(change_clock, False, False, 0)
    row.pack_end(video_button(path, "Open recording"), False, False, 0)
    area.add(row)
    if data.get("unmapped"):
        area.add(
            text(
                f"{data['unmapped']} moments fall outside this clock. Choose Review by recording to check them."
            )
        )
    area.add(
        text(
            "Enter times from the reference recording. " + highlight_summary(data)
            if data["highlights"]
            else "Check the times against the reference recording. Separate times with commas. Move verified times from Possible to Goals and remove false alarms."
        )
    )
    grid = Gtk.Grid(column_spacing=12, row_spacing=6)
    fields = {}
    for i, (key, name) in enumerate(
        [("kickoffs", "Kick-offs"), ("goals", "Goals"), ("possible", "Possible")]
    ):
        if key == "possible" and data["highlights"]:
            name = "Other plays"
        entry = Gtk.Entry(hexpand=True)
        entry.set_text(data[key])
        entry.set_placeholder_text("00:12:30.0, 01:02:16.0")
        fields[key] = entry
        grid.attach(text(name), 0, i, 1, 1)
        grid.attach(entry, 1, i, 1, 1)
    area.add(grid)
    first = Gtk.ComboBoxText(hexpand=True)
    first.append_text("Automatic · " + data.get("automatic_view", "Veo or halfway camera"))
    options = ["", path.name, *(camera[0] for camera in data["cameras"])]
    for name in options[1:]:
        first.append_text(name)
    first.set_active(options.index(data.get("first_view")) if data.get("first_view") in options else 0)
    for cell in first.get_cells():
        cell.set_property("ellipsize", Pango.EllipsizeMode.MIDDLE)
    first.set_tooltip_text(
        "Start each highlight with this camera when it shows the play. The shared clock stays the same."
    )
    grid.attach(text("First view"), 0, 3, 1, 1)
    grid.attach(first, 1, 3, 1, 1)
    review = Gtk.Button(label="Review moments…")
    review.set_tooltip_text("Preview plays, tick goals and correct times on the shared clock.")

    def review_times(*_):
        events = [
            [path.name, t.strip(), key == "goals"]
            for key in ("goals", "possible")
            for t in fields[key].get_text().split(",")
            if t.strip()
        ]
        try:
            events.sort(key=lambda row: clock_seconds(row[1]))
        except ValueError:
            pass  # Let the user correct incomplete times in the table.
        answer = recordings(
            dialog,
            dict(
                shared=True,
                folder=str(path.parent),
                files=[[path.name, data["duration"]]],
                linked=0,
                events=events,
                highlights=data["highlights"],
                edition=data.get("edition"),
                trims={path.name: data["trim"]},
            ),
        )
        if answer:
            for key in ("goals", "possible"):
                fields[key].set_text(
                    ", ".join(t for _, t, goal in answer["events"] if goal == (key == "goals"))
                )

    review.connect("clicked", review_times)
    grid.attach(review, 2, 1, 1, 2)
    area.add(
        text(
            "Each included moment gets a folder with one clip per available view. Choose Save timings only to write the reports without video."
        )
    )
    model = Gtk.ListStore(str, str, str)
    for camera in data["cameras"]:
        model.append(camera)
    table = Gtk.TreeView(model=model)
    table.set_tooltip_column(0)

    def edit(_, index, value):
        model[index][2] = value.strip()

    for i, (col, width) in enumerate(
        [("Camera file", 270), ("Detected kick-offs", 200), ("Manual sync", 204)]
    ):
        cell = Gtk.CellRendererText(editable=i == 2, ellipsize=Pango.EllipsizeMode.MIDDLE)
        if i == 2:
            cell.connect("edited", edit)
        column = Gtk.TreeViewColumn(col, cell, text=i)
        column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        column.set_fixed_width(width)
        column.set_resizable(True)
        table.append_column(column)
    scroll = Gtk.ScrolledWindow()
    scroll.set_size_request(708, 150)
    scroll.add(table)
    area.pack_start(scroll, True, True, 0)
    area.add(
        text(
            "Double-click Manual sync and enter camera time = reference time. For a slow-motion "
            "camera, match two moments in order, e.g. 01:00=00:30, 05:00=02:30. "
            "Press Enter. Use this only for continuous recordings."
        )
    )
    if data.get("error"):
        area.add(text(data["error"], bold=True))
    separate = Gtk.Button(label="Review by recording…")
    separate.connect("clicked", lambda _: dialog.response(3))
    area.add(separate)
    dialog.add_button("Save timings only", 1)
    dialog.add_button(
        "Group and create highlights" if data.get("highlights") else "Export angle folders", 2
    ).get_style_context().add_class("suggested-action")
    dialog.show_all()
    result = dialog.run()
    answer = {key: entry.get_text() for key, entry in fields.items()}
    answer.update(
        cameras=[list(r) for r in model], clips=result == 2, first_view=options[first.get_active()]
    )
    dialog.destroy()
    if result == Gtk.ResponseType.REJECT:
        return {"skip": True}
    if result == 3:
        return {"recordings": True}
    if result == 4:
        return {"shared": True}
    return answer if result in (1, 2) else None


def single(parent, data):
    movie = Path(data["source"])
    reel = data["highlights"]
    dialog = Gtk.Dialog(
        title="Add goal times" if reel and not data["events"] else "Review goals",
        transient_for=parent,
        modal=True,
    )
    dialog.set_default_size(510, -1)
    area = layout(dialog)
    header = Gtk.Box(spacing=12)
    header.pack_start(text(movie.name, bold=True), True, True, 0)
    header.pack_end(video_button(movie, "Open recording"), False, False, 0)
    area.add(header)
    result_path = data["destination"]
    if data.get("trim"):
        before, after = data["trim"]
        area.add(text(f"Each clip includes up to {before:g}s before the goal and {after:g}s after."))
    if not reel:
        area.add(
            text(
                f"Select confirmed goals. Unchecked times will be saved separately as candidates in {result_path}."
            )
        )
    events = Gtk.ListStore(str, bool)
    for time, selected in data["events"]:
        events.append([time, selected])
    if len(events):
        if reel:
            area.add(text("Tick only goals. " + highlight_summary(data)))
        table = Gtk.TreeView(model=events)
        toggle = Gtk.CellRendererToggle()

        def change(_, index):
            events[index][1] = not events[index][1]
            validate()

        toggle.connect("toggled", change)
        table.append_column(Gtk.TreeViewColumn("Goal", toggle, active=1))
        stamp = Gtk.CellRendererText(editable=True)

        def edit(_, index, value):
            events[index][0] = value.strip()
            validate()

        stamp.connect("edited", edit)
        table.append_column(Gtk.TreeViewColumn("Recording time", stamp, text=0))
        scroll = Gtk.ScrolledWindow()
        scroll.set_size_request(-1, min(285, 48 + 29 * len(events)))
        scroll.add(table)
        area.pack_start(scroll, True, True, 0)
        selection = table.get_selection()
        selection.select_path(0)
        preview = Gtk.Button(label="Preview moment")

        def play(*_):
            _, it = selection.get_selected()
            if it is not None:
                play_moment(movie, events[it][0], data["trim"])

        preview.connect("clicked", play)
        tools = Gtk.Box(spacing=8)
        tools.add(preview)
        tools.add(text("Double-click a time to adjust the cut."))
        area.add(tools)
    elif data.get("breakdown"):
        area.add(text(data["breakdown"]))
    elif not len(events):
        area.add(text("No goal times were detected. You can enter them below."))
    area.add(text("Add confirmed times, separated by commas"))
    extra = Gtk.Entry()
    extra.set_placeholder_text("00:12:30, 01:02:16")
    extra.set_text(data.get("extra", ""))
    area.add(extra)
    hint = text(data.get("error", ""))
    area.add(hint)
    dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
    label = (
        "Continue to score" if data.get("breakdown") else "Create highlights" if reel else "Save clips"
    )
    submit = dialog.add_button(label, Gtk.ResponseType.OK)
    submit.get_style_context().add_class("suggested-action")

    def validate(*_):
        message = ""
        times = [v.strip() for v in extra.get_text().split(",") if v.strip()]
        if data.get("edition") == "goals" and not times and not any(row[1] for row in events):
            message = "Tick a goal or add a confirmed time to continue."
        times.extend(row[0] for row in events)
        try:
            for value in times:
                seconds = 0
                for part in value.split(":"):
                    seconds = seconds * 60 + float(part)
                if not math.isfinite(seconds) or not 0 <= seconds < data["duration"]:
                    message = "Enter a time within this recording."
                    break
        except ValueError:
            message = "Enter seconds or a time like 00:03:50.3."
        submit.set_sensitive(bool(times or len(events)) and not message)
        hint.set_text(message)
        hint.set_visible(bool(message))

    extra.connect("changed", validate)
    dialog.show_all()
    validate()
    result = dialog.run()
    answer = dict(events=[list(row) for row in events], extra=extra.get_text())
    dialog.destroy()
    return answer if result == Gtk.ResponseType.OK else None


PROMPTS = {
    "reuse": reuse_times,
    "scoreline": review_score,
    "single": single,
    "style": highlights_style,
    "conflict": conflict,
    "collect": collection,
    "match": match,
    "reference": reference,
    "recordings": recordings,
}


class App:
    def __init__(self, python, mode, root, edition="both"):
        self.edition = edition
        selected_mode = mode
        mode = mode.removesuffix("-plain").removeprefix("clips-")
        self.finished = False
        self.stopping = False
        self.single_file = mode in ("file-goals", "file-highlights", "file-score")
        self.add_score = mode == "file-score"
        self.directory = root
        self.window = Gtk.Window(title="Football clips")
        self.window.set_icon_name("video-x-generic")
        self.scanning = not self.single_file
        self.window.set_default_size(740 if self.scanning else 540, -1)
        self.window.connect("delete-event", self.close)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, border_width=20)
        self.window.add(box)
        title, file, action = {
            "highlights": ("Creating match highlights", "match_angles.py", "--desktop"),
            "highlights-tree": (
                "Creating highlights for each match",
                "match_angles.py",
                "--desktop-tree",
            ),
            "file-goals": ("Finding goals in this recording", "single_video.py", mode),
            "file-score": ("Adding a score line to highlights", "single_video.py", mode),
            "file-highlights": (
                "Creating highlights from this recording",
                "single_video.py",
                selected_mode,
            ),
            "here": ("Scanning this folder", "batch.py", "here"),
            "tree": ("Scanning this folder and all children", "batch.py", "tree"),
            "match": ("Finding goals in this folder", "match_angles.py", "--desktop"),
            "match-tree": ("Grouping goals here and in subfolders", "match_angles.py", "--desktop-tree"),
        }[mode]
        self.title = text(title, bold=True)
        self.location = text(root)
        self.status = text("Reading the goal breakdown…" if self.add_score else "Starting scanner…")
        self.bar = Gtk.ProgressBar()
        if self.scanning:
            self.videos = ScanProgress(mode.endswith("tree"), self.bar)
            heading = Gtk.Box(spacing=10)
            heading.pack_start(self.title, True, True, 0)
            heading.pack_end(self.videos.summary, False, False, 0)
            box.add(heading)
        else:
            box.add(self.title)
        box.add(self.location)
        box.add(self.bar)
        if self.scanning:
            box.pack_start(self.videos, True, True, 0)
        box.add(self.status)
        tools = Gtk.Box(spacing=8)
        self.show_button = Gtk.Button(label="Open folder")
        self.show_button.connect("clicked", self.show_files)
        tools.pack_start(self.show_button, False, False, 0)
        self.cancel = Gtk.Button(label="Cancel")
        self.cancel.connect("clicked", self.close)
        tools.pack_end(self.cancel, False, False, 0)
        box.add(tools)
        self.window.show_all()
        self.show_button.hide()
        GLib.timeout_add(140, self.pulse)
        command = [python, "-u", str(Path(__file__).with_name(file)), action]
        if mode in ("highlights", "highlights-tree"):
            command.append("--highlights")
            if selected_mode.startswith("clips-"):
                command.append("--clips-only")
            if selected_mode.endswith("-plain"):
                command.append("--no-score-time")
        if edition != "both":
            command.extend(["--edition", edition])
        self.proc = subprocess.Popen(
            [*command, root],
            cwd=Path(root).parent if self.single_file else root,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            encoding="utf-8",
            errors="replace",
        )
        threading.Thread(target=self.read, daemon=True).start()

    def show_files(self, *_):
        Gio.AppInfo.launch_default_for_uri(Path(self.directory).as_uri(), None)

    def pulse(self):
        if self.finished:
            return False
        if self.scanning:
            self.videos.pulse()
        else:
            self.bar.pulse()
        return True

    def close(self, *_):
        if self.finished:
            Gtk.main_quit()
        elif not self.stopping:
            self.stopping = True
            self.status.set_text("Stopping…")
            self.cancel.set_sensitive(False)
            if self.proc.poll() is None:
                try:
                    os.killpg(self.proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
        return True

    def read(self):
        lines = []
        for line in self.proc.stdout:
            try:
                data = json.loads(line)
                if not isinstance(data, dict) or "kind" not in data:
                    continue
            except ValueError:
                lines = (lines + [line.strip()])[-6:]
                continue
            GLib.idle_add(self.message, data)
        self.proc.wait()
        GLib.idle_add(self.exited, "\n".join(lines))

    def exited(self, reason):
        if not self.finished:
            self.message(
                dict(
                    kind="cancelled" if self.stopping else "failure", message=reason or "Worker stopped."
                )
            )

    def message(self, data):
        kind = data["kind"]
        if self.finished:
            return
        if os.environ.get("TOUCHLINE_EVENTS") == "1":
            # Report progress to the browser. All review decisions stay in the native dialogs.
            try:
                if kind in ("progress", "edit", "done", "cancelled", "failure"):
                    print(json.dumps(data), flush=True)
                elif kind in PROMPTS:
                    print(json.dumps(dict(kind="review")), flush=True)
            except BrokenPipeError:
                # A Touchline restart must not interrupt a desktop export.
                os.environ.pop("TOUCHLINE_EVENTS", None)
        if kind == "scan_queue":
            self.videos.enqueue(data["root"], data["paths"])
        elif kind == "scan_status":
            self.videos.update_video(data["path"], data["state"], data["detail"], data["percent"])
        elif kind == "folder":
            self.title.set_text(f"Folder {data['current']} of {data['total']}")
            self.location.set_text(data["path"])
        elif kind == "progress":
            self.status.set_text(data["message"])
        elif kind == "edit":
            pass  # Touchline opens its highlights editor. Nothing to show here.
        elif kind in PROMPTS:
            if not self.stopping:
                data["edition"] = self.edition
                response = PROMPTS[kind](self.window, data)
                try:
                    self.proc.stdin.write(json.dumps(response) + "\n")
                    self.proc.stdin.flush()
                except BrokenPipeError:
                    pass
        else:
            self.finished = True
            if self.scanning:
                self.videos.finish(kind, data.get("message", ""))
            self.bar.hide()
            self.cancel.set_sensitive(True)
            self.cancel.set_label("Close")
            self.cancel.grab_focus()
            if kind == "cancelled":
                self.title.set_text("Run cancelled")
                self.status.set_text("Completed exports and moves have been kept.")
            elif kind == "failure":
                self.title.set_text(
                    "Could not add the score line" if self.add_score else "Could not finish scanning"
                )
                self.status.set_text(data["message"])
            else:
                self.directory = data["location"]
                self.location.set_text(self.directory)
                self.show_button.show()
                if self.single_file:
                    self.title.set_text(f"{data['exported']} exported  ·  1 recording")
                else:
                    folders = "folder" if data["folders"] == 1 else "folders"
                    self.title.set_text(
                        f"{data['exported']} exported  ·  {data['moved']} moved  ·  {data['folders']} {folders} scanned"
                    )
                lines = [f"{k}   {v}" for k, v in sorted(data["counts"].items())]
                if not lines:
                    lines = ["No clips found." if data["folders"] else "No videos found."]
                if data.get("no_view"):
                    lines += [
                        "",
                        f"No stable overhead net view ({len(data['no_view'])})",
                        *data["no_view"][:4],
                    ]
                if data["errors"]:
                    lines += ["", f"Errors ({len(data['errors'])})", *data["errors"][:4]]
                self.status.set_text("\n".join(lines))
            if not self.scanning:
                self.window.resize(540, 1)


if __name__ == "__main__":
    try:
        app = App(*sys.argv[1:])
    except Exception as exc:
        error = Gtk.MessageDialog(
            message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.CLOSE, text=str(exc)
        )
        error.run()
        error.destroy()
        raise
    Gtk.main()
