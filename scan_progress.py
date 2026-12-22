"""Live file list for the Football Clips folder actions."""

from collections import Counter
from pathlib import Path

from gi.repository import GLib, Gtk, Pango

LABELS = {
    "waiting": "Waiting",
    "checking": "Checking",
    "scanning": "Scanning",
    "scanned": "Scanned",
    "matching": "Matching",
    "exporting": "Exporting",
    "rendering": "Rendering",
    "done": "Done",
    "failed": "Failed",
    "skipped": "Skipped",
    "cancelled": "Cancelled",
}
ACTIVE = {"checking", "scanning", "matching", "exporting", "rendering"}
FINISHED = {"done", "failed", "skipped", "cancelled"}

# Paths identify rows even when cameras reuse the same filename every week.
NAME, FOLDER, STATE, SYMBOL, LABEL, ACTIVE_ICON, PULSE, TOOLTIP, STATIC_ICON = range(9)


class ScanProgress(Gtk.ScrolledWindow):
    def __init__(self, recursive, bar):
        super().__init__()
        self.bar = bar
        self.summary = Gtk.Label(xalign=1)
        self.summary.get_style_context().add_class("dim-label")
        self.model = Gtk.ListStore(str, str, str, str, str, bool, int, str, bool)
        self.rows = {}
        self.active = set()
        self.processed = set()
        self.counts = Counter()
        self.table = Gtk.TreeView(model=self.model, enable_search=True, search_column=NAME)
        self.table.set_tooltip_column(TOOLTIP)
        self.table.set_grid_lines(Gtk.TreeViewGridLines.HORIZONTAL)
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.set_shadow_type(Gtk.ShadowType.IN)
        self.add(self.table)

        for index, title, ellipsize in (
            (NAME, "Video", Pango.EllipsizeMode.MIDDLE),
            (FOLDER, "Folder", Pango.EllipsizeMode.START),
        ):
            cell = Gtk.CellRendererText(ellipsize=ellipsize, xpad=10, ypad=7)
            column = Gtk.TreeViewColumn(title, cell, text=index)
            if index == FOLDER:
                self.folder_column = column
                column.set_visible(recursive)
            column.set_expand(True)
            column.set_resizable(True)
            column.set_min_width(120)
            self.table.append_column(column)

        status = Gtk.TreeViewColumn("Status")
        status.set_min_width(162)
        spinner = Gtk.CellRendererSpinner()
        spinner.set_fixed_size(20, -1)
        status.pack_start(spinner, False)
        for key, index in (("visible", ACTIVE_ICON), ("active", ACTIVE_ICON), ("pulse", PULSE)):
            status.add_attribute(spinner, key, index)
        icon = Gtk.CellRendererText(xalign=0.5, xpad=0, ypad=0)
        icon.set_fixed_size(20, -1)
        status.pack_start(icon, False)
        status.add_attribute(icon, "markup", SYMBOL)
        status.add_attribute(icon, "visible", STATIC_ICON)
        label = Gtk.CellRendererText(xpad=6)
        status.pack_start(label, True)
        status.add_attribute(label, "text", LABEL)
        self.table.append_column(status)
        self.set_no_show_all(True)

    def enqueue(self, root, paths):
        if not paths:
            return
        for path in paths:
            source = Path(path)
            folder = source.parent.relative_to(root)
            if folder.parts:
                self.folder_column.set_visible(True)
            self.rows[path] = self.model.append([
                source.name, str(folder) if folder.parts else "This folder", "waiting",
                "○", LABELS["waiting"], False, 0, GLib.markup_escape_text(path), True,
            ])
        self.counts["waiting"] += len(paths)
        self.set_min_content_height(38 + 35 * min(7, len(self.rows)))
        self.table.show()
        self.show()
        self.refresh()

    def refresh(self, percent=0):
        processed = len(self.processed)
        label = f"{processed} of {len(self.rows)} processed"
        if self.counts["failed"]:
            label += f"  ·  {self.counts['failed']} failed"
        self.summary.set_text(label)
        # Chapters wait for the rest of the timeline before they can be exported.
        position = processed + self.counts["scanned"] + percent / 100
        self.bar.set_fraction(max(self.bar.get_fraction(), position / len(self.rows)))

    def update_video(self, path, state, detail="", percent=None):
        row = self.model[self.rows[path]]
        previous = row[STATE]
        # A checked recording may be used again for sound matching or a replay.
        if previous in ("failed", "cancelled"):
            return
        if previous != state:
            self.counts[previous] -= 1
            self.counts[state] += 1
            if state in ("done", "failed", "skipped"):
                self.processed.add(path)
            if state in ACTIVE:
                self.active.add(path)
                self.table.scroll_to_cell(row.path, None, True, 0.5, 0)
            else:
                self.active.discard(path)
            symbol = {
                "waiting": "○",
                "done": '<span foreground="#26ad65" size="large" weight="bold">✓</span>',
                "failed": '<span foreground="#ed5157" size="large" weight="bold">✕</span>',
                "skipped": "–",
                "cancelled": "–",
                "scanned": "○",
            }.get(state, "")
            tooltip = GLib.markup_escape_text(path + ("\n" + detail if detail else ""))
            self.model.set(row.iter, STATE, state, SYMBOL, symbol, ACTIVE_ICON, state in ACTIVE,
                           STATIC_ICON, state not in ACTIVE, TOOLTIP, tooltip)
        self.refresh(0 if path in self.processed else percent or 0)
        row[LABEL] = LABELS[state] if percent is None else f"Scanning {percent}%"

    def pulse(self):
        # After all input scans, matching and joining have no known duration.
        if not self.rows or self.bar.get_fraction() >= 1:
            self.bar.pulse()
        for path in self.active:
            row = self.model[self.rows[path]]
            row[PULSE] = (row[PULSE] + 1) % 1000

    def finish(self, kind, message):
        for path, iterator in self.rows.items():
            if self.model[iterator][STATE] in FINISHED:
                continue
            if kind == "failure" and path in self.active:
                self.update_video(path, "failed", message)
            else:
                self.update_video(path, "cancelled" if kind == "cancelled" else "skipped")
