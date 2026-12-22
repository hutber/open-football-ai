"""Per-run conflict policy and safe installation of a newly rendered clip."""

from pathlib import Path


class Cancelled(Exception):
    pass


def revision(path):
    s = path.lstat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def output_dir(parent: Path, *names: str):
    """Never follow an output symlink into some other directory."""
    for name in names:
        if name in ("", ".", "..") or Path(name).name != name:
            raise ValueError(f"Invalid folder name {name!r}")
        parent /= name
        if parent.is_symlink():
            raise ValueError(f"Refusing to follow output link {parent}")
        parent.mkdir(exist_ok=True)
    return parent


class Conflicts:
    """Remember Replace All or Skip All only for this stage of this run."""

    def __init__(self, ask):
        self.ask = ask
        self.remaining = None

    def allow(self, source, target):
        if target.is_symlink():
            raise ValueError(f"Refusing to overwrite a link at {target}")
        if not target.exists():
            return True, None
        if not target.is_file():
            raise ValueError(f"Expected a file at {target}")
        previous = revision(target)
        decision = self.remaining or self.ask(str(source), str(target))
        if decision in ("replace-all", "skip-all"):
            decision = self.remaining = decision.split("-")[0]
        if decision not in ("replace", "skip"):
            raise Cancelled()
        return decision == "replace", previous


def check_destination(target, previous):
    try:
        current = revision(target)
    except FileNotFoundError:
        current = None
    if previous != current:
        raise FileExistsError(f"Destination changed while working. Kept both files: {target}")
