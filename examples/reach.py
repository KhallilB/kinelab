"""Print two synthetic reaches for offline practice at 30 frames per second."""

import json
from math import cos, pi, sin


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


def stimulus(index, side):
    clips = {"fps": 30}
    for label in ("left", "right"):
        delay = 6 if label == side else 0
        bend = 0.25 + 0.04 * index + 0.12 * (label == side)
        clips[label] = [pose(i, delay, bend) for i in range(60)]
    return clips


if __name__ == "__main__":
    print(json.dumps(stimulus(0, "left")))
