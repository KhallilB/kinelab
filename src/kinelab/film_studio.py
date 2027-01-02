"""Serve a reusable Studio App separately from each private selection."""

import json
import math
from base64 import b64encode
from collections.abc import Callable
from hashlib import sha256

from .films.review import Film

CHUNK = 3 * 256 * 1024
MARKER = '{"studio":true}'


class FilmStudio:
    def __init__(self, shell: str, source: Callable, tracks: Callable):
        if shell.count(MARKER) != 1:
            raise ValueError("invalid_studio")
        self.shell = shell
        self.uri = f"ui://kinelab/{sha256(shell.encode()).hexdigest()}.html"
        self.source = source
        self.tracks = tracks

    def media(self, film: Film) -> bytes:
        source = self.source(film)
        if not source or sha256(source).hexdigest() != film.source_sha256:
            raise ValueError("source_changed")
        return source

    def details(self, film: Film) -> dict:
        tracks = self.tracks(film)
        if len(tracks) != 2 or any(len(t) != film.frames // 2 + 1 for t in tracks):
            raise ValueError("incomplete_tracks")
        for track in tracks:
            for frame in track:
                if len(frame) != 17 or any(
                    len(p) != 3 or not all(math.isfinite(x) for x in p) for p in frame
                ):
                    raise ValueError("invalid_pose")
        return {
            "play_id": film.play_id,
            "review_ref": film.review_ref,
            "tracks": tracks,
            "fps": float(film.fps),
            "frames": film.frames,
            "title": film.title,
            "finding": film.finding,
            "first": film.prediction.first_frame if film.prediction else None,
        }

    def data(self, film: Film, index: int) -> dict:
        source = self.media(film)
        parts = math.ceil(len(source) / CHUNK)
        if type(index) is not int or not 0 <= index <= parts:
            raise ValueError("invalid_part")
        if index == 0:
            return {**self.details(film), "parts": parts}
        return {"part": b64encode(source[(index - 1) * CHUNK : index * CHUNK]).decode()}

    def page(self, film: Film, *, feedback: bool = False) -> str:
        data = {
            **self.details(film),
            "feedback": feedback,
            "movie": b64encode(self.media(film)).decode(),
        }
        config = json.dumps({"studio": True, "payload": data}).replace("<", "\\u003c")
        return self.shell.replace(MARKER, config)
