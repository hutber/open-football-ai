#!/usr/bin/env python3
"""Install or remove this checkout's user-local Nemo actions."""

import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

project = Path(__file__).resolve().parent
actions = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share") / "nemo/actions"
layout = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config") / "nemo/actions-tree.json"
launcher = actions / "nemo-football-goals"
file_actions = {
    "file-goals": "Get goals from this file",
    "file-highlights": "Highlights",
}
menus = {
    "Current": {
        "here": "Run here",
        "match": "Group all goals",
        "highlights": "Highlights",
        "veo-player": "Player highlights (Veo)",
        "file-score": "Add score line",
    },
    "Subfolders": {
        "tree": "Run here",
        "match-tree": "Group all goals",
        "highlights-tree": "Highlights",
    },
}


def filename_for(mode):
    return f"football-clips-{mode}.nemo_action"


def action(mode, label):
    return {"type": "action", "uuid": filename_for(mode), "user-label": label}


def entries(group):
    items = []
    for mode, label in group.items():
        if mode in ("highlights", "highlights-tree", "file-highlights"):
            items.append(
                {
                    "type": "submenu",
                    "uuid": f"{launcher.name}-{mode}",
                    "user-label": label,
                    "children": [
                        action(mode, "With score/time"),
                        action(f"{mode}-plain", "Without score/time"),
                    ],
                }
            )
        else:
            items.append(action(mode, label))
    return items


commands = [file.name for file in sorted((project / "nemo").glob("football-clips-*.nemo_action"))]


def update_menu(*, remove=False):
    tree = json.loads(layout.read_text()) if layout.exists() else {"toplevel": []}
    items = tree["toplevel"]
    # Replace the former standalone entries or an earlier installation in place.
    owned = {launcher.name, *commands}
    position = next((i for i, item in enumerate(items) if item["uuid"] in owned), len(items))
    if remove and position == len(items):
        return
    items[:] = [item for item in items if item["uuid"] not in owned]
    if not remove:
        menu = {
            "type": "submenu",
            "uuid": launcher.name,
            "user-label": "Football Clips",
            "user-icon": "video-x-generic",
            "children": [
                {
                    "type": "submenu",
                    "uuid": f"{launcher.name}-{scope.lower()}",
                    "user-label": scope,
                    "children": entries(group),
                }
                for scope, group in menus.items()
            ]
            + entries(file_actions),
        }
        items.insert(position, menu)
    layout.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=layout.parent, delete=False, encoding="utf-8") as out:
        json.dump(tree, out, indent=2, ensure_ascii=False)
        out.write("\n")
    if layout.exists():
        shutil.copymode(layout, out.name)
    Path(out.name).replace(layout)


if sys.argv[1:] == ["--uninstall"]:
    update_menu(remove=True)
    for file in [launcher, *(actions / filename for filename in commands)]:
        file.unlink(missing_ok=True)
    print("Removed the Football Clips submenu and its actions.")
    sys.exit()
if sys.argv[1:]:
    sys.exit("Usage: python install.py [--uninstall]")
for program in ("ffmpeg", "ffprobe"):
    if not shutil.which(program):
        sys.exit(f"{program} must be installed first")
subprocess.run(
    [
        "/usr/bin/python3",
        "-c",
        'import gi; gi.require_version("Gtk","3.0"); from gi.repository import Gtk',
    ],
    check=True,
)
subprocess.run(
    [
        sys.executable,
        "-c",
        "import batch, footage, match_angles, highlights, single_video; batch.FaceSamples(10); footage._model()",
    ],
    cwd=project,
    check=True,
)
actions.mkdir(parents=True, exist_ok=True)
launcher.write_text(f"""#!/bin/sh
set -eu
project={shlex.quote(str(project))}
if [ "$1" = check ]; then
  shift
  exec /usr/bin/python3 -S "$project/folders.py" "$@"
fi
[ "$#" = 2 ] || exit 1
case "$1" in
  veo-player)
    /usr/bin/python3 -S "$project/folders.py" file "$2"
    exec {shlex.quote(sys.executable)} "$project/veo.py" --open "$2" ;;
  file-goals|file-highlights|file-highlights-plain|file-score) /usr/bin/python3 -S "$project/folders.py" file "$2" ;;
  *) [ -d "$2" ] || exit 1 ;;
esac
exec /usr/bin/python3 "$project/desktop.py" {shlex.quote(sys.executable)} "$@"
""")
launcher.chmod(0o755)
for filename in commands:
    shutil.copyfile(project / "nemo" / filename, actions / filename)
update_menu()
print(f"Installed the Football Clips submenu with {len(commands)} actions in {actions}")
