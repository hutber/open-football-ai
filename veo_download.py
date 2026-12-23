"""Temporary clip downloads, independent of the lifetime of a browser connection."""

import os
import re
import tempfile
import threading

from veo_clip import Clip

PART = 1024 * 1024


class Download:
    def __init__(self, session, uid, body):
        if not session.preview.is_file():
            raise ValueError("The local video is still being prepared.")
        self.clip = Clip(session, body, uid)
        self.output = None
        self.error = None
        self.size = 0
        self.expiry = threading.Timer(180, self.close, (session, (uid, body["download"])))
        self.expiry.daemon = True

    def close(self, session, key):
        with session.lock:
            if session.downloads.get(key) is self:
                del session.downloads[key]
                self.expiry.cancel()
                if self.output:
                    self.output.close()

    def render(self, session):
        try:
            self.output = tempfile.TemporaryFile(dir=session.cache)
            self.clip.write(self.output)
            size = self.output.seek(0, os.SEEK_END)
            if not size:
                raise ValueError("The clip contained no video.")
            with session.lock:
                self.size = size
        except Exception as exc:
            with session.lock:
                self.error = str(exc)[:300] or "Could not render this clip."
        finally:
            session.clip_lock.release()
            # Also clean up when the tab was closed before acknowledging the last part.
            self.expiry.start()


def download_part(session, uid, body):
    """The first POST starts a render. Repeating it or any offset is safe."""
    token = body["download"]
    if not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{32}", token):
        raise ValueError("Invalid download ID.")
    key = (uid, token)
    with session.lock:
        job = session.downloads.get(key)
        if job is None:
            if "offset" in body or "done" in body:
                return 410, {"error": "This download expired. Click Download MP4 to try again."}, {}
            if not session.clip_lock.acquire(blocking=False):
                return 409, {"error": "Another clip is being prepared."}, {}
            try:
                job = Download(session, uid, body)
                session.downloads[key] = job
                threading.Thread(target=job.render, args=(session,), daemon=True).start()
            except Exception:
                session.downloads.pop(key, None)
                session.clip_lock.release()
                raise
        if job.error:
            job.close(session, key)
            return 400, {"error": job.error}, {}
        if not job.size:
            return 202, {"progress": job.clip.progress}, {}
        if body.get("done") is True:
            job.close(session, key)
            return 200, {"done": True}, {}
        offset = body.get("offset", 0)
        if type(offset) is not int or not 0 <= offset < job.size:
            raise ValueError("Invalid clip offset.")
        data = os.pread(job.output.fileno(), PART, offset)
        return 200, data, {
            "X-Clip-Filename": job.clip.filename,
            "X-Clip-Offset": str(offset),
            "X-Clip-Size": str(job.size),
        }
