"""Manual folder tags, independent of recording analysis and files on the NAS."""

from contextlib import contextmanager

import psycopg


class ProgressUnavailable(Exception):
    pass


@contextmanager
def connection():
    try:
        # libpq reads the local account's credentials from ~/.pgpass.
        with psycopg.connect(
            host="127.0.0.1", dbname="touchline", connect_timeout=2, application_name="Touchline"
        ) as db:
            yield db
    except psycopg.Error as exc:
        raise ProgressUnavailable(
            "Folder progress is unavailable. Check local PostgreSQL and refresh."
        ) from exc


def load(root, paths):
    if not paths:
        return {}
    with connection() as db:
        rows = db.execute(
            "SELECT folder_path, status FROM folder_progress "
            "WHERE library_root = %s AND folder_path = ANY(%s)",
            (str(root), paths),
        )
        return dict(rows)


def save(root, path, status):
    if status not in ("not_started", "started", "finished"):
        raise ValueError("Invalid folder progress.")
    with connection() as db:
        if status == "not_started":
            db.execute(
                "DELETE FROM folder_progress WHERE library_root = %s AND folder_path = %s",
                (str(root), path),
            )
        else:
            db.execute(
                """
                INSERT INTO folder_progress (library_root, folder_path, status)
                VALUES (%s, %s, %s)
                ON CONFLICT (library_root, folder_path) DO UPDATE
                SET status = EXCLUDED.status, updated_at = CURRENT_TIMESTAMP
                """,
                (str(root), path, status),
            )
