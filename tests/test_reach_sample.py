import json
import subprocess
import sys
from math import dist, isfinite
from pathlib import Path
from runpy import run_path

import pytest

SCRIPT = Path("examples/reach.py").resolve()


def test_standalone_practice_has_only_paired_coordinates_and_clock(tmp_path):
    raw = subprocess.check_output([sys.executable, "-I", "-S", SCRIPT], cwd=tmp_path)
    clips = json.loads(raw)
    assert set(clips) == {"left", "right", "fps"} and clips["fps"] == 30
    assert clips == json.loads(json.dumps(run_path(str(SCRIPT))["stimulus"](0, "left")))
    for side in ("left", "right"):
        assert len(clips[side]) == 60
        for pose in clips[side]:
            assert len(pose) == 15
            assert all(len(p) == 3 and all(isfinite(v) for v in p) for p in pose)
            assert pose[11] == [-0.16, 0.07, 0] and pose[14] == [0.16, 0.07, 0]
            for a, b, c in ((3, 4, 5), (6, 7, 8), (9, 10, 11), (12, 13, 14)):
                lengths = (dist(pose[a], pose[b]), dist(pose[b], pose[c]))
                assert lengths == pytest.approx((0.30, 0.26) if a < 9 else (0.45, 0.45))


def test_reversing_the_pair_moves_the_six_frame_delay_and_keeps_the_reach():
    stimulus = run_path(str(SCRIPT))["stimulus"]
    pair = stimulus(1, "left")
    swapped = stimulus(1, "right")
    late, early = pair["left"], pair["right"]
    assert swapped["right"] == late and swapped["left"] == early
    assert late[:7] == [late[0]] * 7 and late[7] != late[0]
    assert early[1] != early[0]
    for clip in (late, early):
        assert clip[30][5][1] > clip[30][2][1]
        for end, start in zip(clip[-1], clip[0], strict=True):
            assert end == pytest.approx(start, abs=1e-12)
    assert stimulus(2, "left")["right"][15][0][1] < early[15][0][1]
