#!/usr/bin/env python3
"""Rename a speaker in one recording ("Speaker 1" -> "Walid"), from the viewer.

The viewer is a static page, so this small HTTP service does the writing. It runs inside
the sync container (started by loop.py); nginx forwards /api/ to it, and its port is not
published. For one recording it changes every segment labelled with the old name, then
rewrites the transcript files (the .js the viewer loads and the readable .md). The
manifest is not touched, so a sync run in progress cannot overwrite the change.

Renaming to a name that already exists in the recording merges the two speakers.

POST /api/rename   {"id": "...", "old": "Speaker 1", "new": "Walid"}
"""
from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import sync

PORT = 8766
MAX_LABEL = 40
MAX_BODY = 4096
_lock = threading.Lock()


class RenameError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def clean_label(text) -> str:
    """One short plain line: no control characters, nothing that is markup in the .md."""
    label = re.sub(r"[\x00-\x1f\x7f*_`<>\[\]\\]", " ", str(text or ""))
    label = re.sub(r"\s+", " ", label).strip()[:MAX_LABEL].strip()
    if not label:
        raise RenameError("The name is empty.")
    return label


def rename_speaker(entry_id: str, old: str, new: str) -> dict:
    """Relabel `old` as `new` in one recording. Returns {"changed": segments, "speakers": [...]}."""
    new = clean_label(new)
    with _lock:
        entry = sync.load_manifest().get(entry_id)
        if not entry:
            raise RenameError("Unknown recording.", 404)
        data = sync.read_transcript(entry)
        segments = data.get("segments") or []
        if not any(seg.get("sp") == old for seg in segments):
            raise RenameError("That speaker is not in this recording.", 404)
        changed = 0
        for seg in segments:
            if seg.get("sp") == old and new != old:
                seg["sp"] = new
                changed += 1
        if changed:
            sync.write_transcript(dict(entry), segments, data.get("summary") or "")
        order: list[str] = []
        for seg in segments:
            if seg.get("sp") and seg["sp"] not in order:
                order.append(seg["sp"])
        return {"changed": changed, "name": new, "speakers": order}


class Handler(BaseHTTPRequestHandler):
    server_version = "rename"

    def log_message(self, *args) -> None:  # no request log: ids and names are private
        pass

    def _send(self, status: int, body: dict) -> None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self) -> None:
        try:
            if self.path != "/api/rename":
                raise RenameError("Not found.", 404)
            # A web page on another site cannot send this: JSON content type forces a
            # CORS preflight (never answered), and a foreign Origin is refused outright.
            if not (self.headers.get("Content-Type") or "").lower().startswith("application/json"):
                raise RenameError("Send JSON.", 415)
            origin = self.headers.get("Origin")
            if origin and urlparse(origin).netloc != (self.headers.get("Host") or ""):
                raise RenameError("Wrong origin.", 403)
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if not 0 < length <= MAX_BODY:
                raise RenameError("Bad request size.", 413)
            try:
                body = json.loads(self.rfile.read(length).decode("utf-8"))
            except ValueError:
                raise RenameError("Bad JSON.") from None
            if not isinstance(body, dict):
                raise RenameError("Bad JSON.")
            result = rename_speaker(str(body.get("id") or ""), str(body.get("old") or ""), body.get("new"))
            self._send(200, result)
        except RenameError as err:
            self._send(err.status, {"error": str(err)})
        except Exception as err:  # never let a bug close the connection silently
            self._send(500, {"error": f"Rename failed: {err}"})


def serve(port: int = PORT) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    serve()
    threading.Event().wait()
