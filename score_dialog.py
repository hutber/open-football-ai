"""GTK score review shared by the single-file and camera-group highlight actions."""

import shutil
import subprocess
from pathlib import Path

from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango

from dialog_layout import layout


def colour(value):
    rgba = Gdk.RGBA()
    rgba.parse("#" + value)
    return rgba


def hex_colour(button):
    c = button.get_rgba()
    return "".join(f"{round(channel * 255):02X}" for channel in (c.red, c.green, c.blue))


def shirt_controls(data, buttons):
    panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    title = {
        "saved": "Saved shirt colours",
        "suggested": "Suggested shirt colours",
        "default": "Choose shirt colours",
    }[data["origin"]]
    panel.add(Gtk.Label(label=f"<b>{title}</b>", use_markup=True, xalign=0))
    row = Gtk.Box(spacing=10)
    swap = Gtk.Button.new_from_icon_name("object-flip-horizontal-symbolic", Gtk.IconSize.BUTTON)
    swap.set_tooltip_text("Swap the shirt colours only")

    def switch(_):
        first, second = (button.get_rgba() for button in buttons)
        buttons[0].set_rgba(second)
        buttons[1].set_rgba(first)

    swap.connect("clicked", switch)
    for i, side in enumerate(("Home", "Away")):
        if i:
            row.add(swap)
        row.add(Gtk.Label(label=side))
        buttons[i].set_title(f"{side} shirt colour")
        row.pack_start(buttons[i], True, True, 0)
    panel.add(row)
    picture = None
    if data["preview"]:
        try:
            picture = GdkPixbuf.Pixbuf.new_from_file_at_scale(data["preview"], 448, 252, True)
        except GLib.Error:
            pass  # Colour buttons still work if the temporary image is unavailable.
    if picture is not None:
        frame = Gtk.EventBox(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        frame.add(Gtk.Image.new_from_pixbuf(picture))

        def pick(_, event):
            if event.button not in (1, 3):
                return
            x, y = int(event.x), int(event.y)
            if 0 <= x < picture.get_width() and 0 <= y < picture.get_height():
                pos = y * picture.get_rowstride() + x * picture.get_n_channels()
                rgb = picture.get_pixels()[pos : pos + 3]
                buttons[0 if event.button == 1 else 1].set_rgba(colour(rgb.hex()))

        frame.connect("button-press-event", pick)
        frame.connect(
            "realize",
            lambda widget: widget.get_window().set_cursor(
                Gdk.Cursor.new_from_name(widget.get_display(), "crosshair")
            ),
        )
        panel.add(frame)
        hint = "Click a home shirt or right-click an away shirt to sample its colour."
    else:
        hint = "Choose both shirt colours using the swatches above."
    panel.add(Gtk.Label(label=hint, xalign=0, wrap=True, max_width_chars=56))
    return panel


def review_score(parent, data):
    adding = data.get("adding", False)
    dialog = Gtk.Dialog(
        title="Add score line" if adding else "Highlights scoreline", transient_for=parent, modal=True
    )
    area = layout(dialog, spacing=14)
    match = Gtk.Label(label=data["match"], xalign=0, ellipsize=Pango.EllipsizeMode.START)
    match.set_tooltip_text(data["match"])
    area.add(match)
    panels = Gtk.Box(spacing=20)
    area.pack_start(panels, True, True, 0)
    buttons = [Gtk.ColorButton.new_with_rgba(colour(c)) for c in data["colours"]]
    panels.add(shirt_controls(data, buttons))

    right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    panels.pack_start(right, True, True, 0)
    heading = "Saved scoreline" if data["origin"] == "saved" else "Estimated scoreline"
    right.add(Gtk.Label(label=f"<b>{heading}</b>", use_markup=True, xalign=0))
    starting = Gtk.Box(spacing=8)
    starting.add(Gtk.Label(label="Starting score"))
    spins = []
    for side, value in zip(("Home", "Away"), data["start"]):
        starting.add(Gtk.Label(label=side))
        spin = Gtk.SpinButton.new_with_range(0, 99, 1)
        spin.set_value(value)
        spin.set_numeric(True)
        starting.add(spin)
        spins.append(spin)
    right.add(starting)

    model = Gtk.ListStore(str, str, str, str)
    teams = {"H": "Home", "A": "Away", "?": "Unknown"}
    for i, goal in enumerate(data["goals"]):
        side = data["scorers"][i]
        name = goal["name"]
        if " - Recording " in name:
            label, clock = name.split(" - Recording ", 1)
            name = label + "  ·  " + clock.replace("-", ":", 2)
        model.append([name, goal["reason"], teams[side], ""])
    table = Gtk.TreeView(model=model)
    name = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END, ypad=7, xpad=7)
    first = Gtk.TreeViewColumn("Goal and time", name, text=0)
    first.set_expand(True)
    first.set_min_width(155)
    table.append_column(first)
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.set_min_content_height(180)
    scroll.set_shadow_type(Gtk.ShadowType.IN)
    scroll.add(table)
    right.pack_start(scroll, True, True, 0)
    foot = Gtk.Box(spacing=10)
    watch = Gtk.Button(label="Watch goal")
    foot.add(watch)
    change = Gtk.Button(label="Change scorer")
    foot.add(change)
    swap = Gtk.Button(label="Swap teams")
    swap.set_tooltip_text("Swap Home and Away for every goal and both shirt colours")
    foot.add(swap)
    summary = Gtk.Label(xalign=1)
    foot.pack_end(summary, False, False, 0)
    right.add(foot)
    hint = Gtk.Label(xalign=0, wrap=True, max_width_chars=60)
    right.add(hint)
    dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
    without_score = dialog.add_button("Create without score", Gtk.ResponseType.NO)
    create = dialog.add_button("Create highlights", Gtk.ResponseType.OK)
    create.get_style_context().add_class("suggested-action")
    reversed_teams = False

    def refresh(*_):
        home, away = (s.get_value_as_int() for s in spins)
        missing = 0
        for row in model:
            home += row[2] == "Home"
            away += row[2] == "Away"
            missing += row[2] == "Unknown"
            row[3] = "—" if missing else f"{home} – {away}"
        summary.set_text(f"{missing} unclear" if missing else f"Final score   {home} – {away}")
        without_score.set_visible(not adding and not missing)
        create.set_sensitive(not adding or not missing)
        create.set_label(
            "Add score line" if adding else "Create without score" if missing else "Create highlights"
        )
        if adding and missing:
            hint.set_text("Select each unknown goal and use Change scorer to choose Home or Away.")
        elif missing:
            hint.set_text(
                "Direction unclear. Change the unknown scorer to show the score, or include all goals without a score."
            )
        elif data["origin"] == "saved":
            hint.set_text("All goals are included. Select a goal to change its scorer.")
        else:
            team = "Away" if reversed_teams else "Home"
            hint.set_text(
                f"{team} starts on the left and attacks right. Teams switch ends in marked second halves. Attack directions are estimates."
            )

    def flip(row):
        row[2] = "Away" if row[2] == "Home" else "Home"

    def change_scorer(*_):
        _, selected = table.get_selection().get_selected()
        if selected is not None:
            row = model[selected]
            flip(row)
            row[1] = "Edited"
            refresh()

    def swap_teams(*_):
        nonlocal reversed_teams
        reversed_teams = not reversed_teams
        home, away = (button.get_rgba() for button in buttons)
        buttons[0].set_rgba(away)
        buttons[1].set_rgba(home)
        left, right = (s.get_value() for s in spins)
        spins[0].set_value(right)
        spins[1].set_value(left)
        for row in model:
            if row[2] != "Unknown":
                flip(row)
        refresh()

    change.connect("clicked", change_scorer)
    swap.connect("clicked", swap_teams)
    for column, label in enumerate(("Direction", "Scorer"), 1):
        table.append_column(Gtk.TreeViewColumn(label, Gtk.CellRendererText(xpad=8), text=column))
    result_column = Gtk.TreeViewColumn("Score", Gtk.CellRendererText(xalign=0.5, xpad=8), text=3)
    result_column.set_min_width(66)
    result_column.set_alignment(0.5)
    table.append_column(result_column)
    for spin in spins:
        spin.connect("value-changed", refresh)

    def play(*_):
        _, selected = table.get_selection().get_selected()
        if selected is None:
            return
        goal = data["goals"][model.get_path(selected)[0]]
        player = shutil.which("ffplay")
        if player:
            # The default nine-second marker can fall beyond a short manual clip.
            start = 0 if goal["marker"] <= 9 else goal["marker"] - 5
            end = goal["marker"] + 3
            if goal.get("window"):
                start = max(start, goal["window"][0])
                end = min(end, goal["window"][1])
            subprocess.Popen(
                [
                    player,
                    "-loglevel",
                    "error",
                    "-autoexit",
                    "-ss",
                    str(start),
                    "-t",
                    str(end - start),
                    "-x",
                    "900",
                    goal["path"],
                ],
                stdin=subprocess.DEVNULL,
            )
        else:
            Gio.AppInfo.launch_default_for_uri(Path(goal["path"]).as_uri(), None)

    watch.connect("clicked", play)
    table.connect("row-activated", change_scorer)
    table.get_selection().select_path(0)
    dialog.set_default_size(990, -1)
    dialog.show_all()
    refresh()
    result = dialog.run()
    answer = None
    if result == Gtk.ResponseType.NO or (
        result == Gtk.ResponseType.OK and any(r[2] == "Unknown" for r in model)
    ):
        answer = {"enabled": False}
    elif result == Gtk.ResponseType.OK:
        answer = dict(
            enabled=True,
            colours=[hex_colour(b) for b in buttons],
            start=[s.get_value_as_int() for s in spins],
            scorers="".join(r[2][0] for r in model),
        )
    dialog.destroy()
    return answer
