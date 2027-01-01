"""Disposable, single-browser demonstration. Anyone on this machine can participate."""

import json
from math import cos, pi, sin
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from blind_trials import RATERS, RUNS, protocol
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StaticError

from kinelab.assignments import assign_trials
from kinelab.ratings import rating_app
from kinelab.receipt import _reject_duplicate_fields


def pose(frame, delay, bend):
    progress = (1 - cos(pi * min(1, max(0, (frame - delay) / (59 - delay))))) / 2
    reach = sin(pi * progress) ** 2
    knee = 0.16 + bend * sin(pi * min(1, progress * 3)) ** 2
    y = 0.07 + 0.9 * cos(knee)
    points = [(0, y, 0), (0, y + 0.52, 0), (0, y + 0.74, 0)]
    for side in (-1, 1):
        x, z, h = side * 0.19, 0, y + 0.51
        points.append((x, h, z))
        for length, angle in ((0.30, 2.07 * reach), (0.26, 0.38 + 2.16 * reach)):
            h -= length * cos(angle)
            z += length * sin(angle)
            points.append((x, h, z))
    for x in (-0.16, 0.16):
        points.extend([(x, y, 0), (x, (y + 0.07) / 2, 0.45 * sin(knee)), (x, 0.07, 0)])
    return points


def demo(root, static):
    if not (static / "index.html").is_file():
        raise SystemExit("No trial started. Run npm --prefix studio run build and retry.")
    plan = protocol()
    assigned = assign_trials(root, plan, approved_sha256=plan.protocol_sha256, receipt_ids=RUNS)
    app = rating_app(root / "practice.sqlite", assigned)
    rater = RATERS[0]
    bearer = ("Bearer " + app.state.sessions[rater]).encode()
    pairs = {"practice": (0, "left")}
    for answer in assigned.answers_for(rater):
        pairs[answer.token] = (plan.examples.index(answer.example) + 1, answer.candidate_side)

    @app.middleware("http")
    async def local_browser(request: Request, call_next):
        host = "127.0.0.1:8000"
        if (
            not request.client
            or request.client.host != "127.0.0.1"
            or request.headers.getlist("host") != [host]
            or "authorization" in request.headers
        ):
            return JSONResponse({}, status_code=403)
        if request.method == "GET":
            try:
                response = await files.get_response(
                    files.get_path(request.scope), request.scope
                )
            except StaticError as error:
                return JSONResponse({}, status_code=error.status_code)
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"
            )
            return response
        if request.method != "POST" or request.headers.getlist("origin") != [f"http://{host}"]:
            return JSONResponse({}, status_code=403)
        request.scope["headers"].append((b"authorization", bearer))
        return await call_next(request)

    @app.post("/stimulus")
    async def stimulus(request: Request):
        try:
            data = json.loads(await request.body(), object_pairs_hook=_reject_duplicate_fields)
        except (ValueError, RecursionError):
            raise HTTPException(422) from None
        if (
            not isinstance(data, dict)
            or set(data) != {"token"}
            or not isinstance(data["token"], str)
        ):
            raise HTTPException(422)
        if data["token"] not in pairs:
            raise HTTPException(403)
        index, side = pairs[data["token"]]
        clips = {"fps": 30}
        for label in ("left", "right"):
            delay = 6 if label == side else 0
            bend = 0.25 + 0.04 * index + 0.12 * (label == side)
            clips[label] = [pose(i, delay, bend) for i in range(60)]
        return clips

    files = StaticFiles(directory=static, html=True)
    return app


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        site = Path(__file__).resolve().parents[1] / "studio" / "dist"
        uvicorn.run(demo(Path(folder), site), host="127.0.0.1", port=8000, proxy_headers=False)
