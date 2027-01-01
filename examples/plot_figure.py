"""Render up to three short synthetic drift labels on a fixed 0–12 scale."""

import json
import sys
from decimal import Decimal
from pathlib import Path
from xml.sax.saxutils import escape

series = json.load(sys.stdin)
points = series["points"]
if not 1 <= len(points) <= 3:
    raise ValueError("unsupported_point_count")
svg = [
    '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="200">',
    f'<text x="10" y="20">{escape(series["y_axis"])} ({escape(series["unit"])})</text>',
    '<path d="M30 30V160H390" fill="none" stroke="black"/>',
]
for i, point in enumerate(points, 1):
    value = Decimal(point["value"])
    if not 0 <= value <= 12:
        raise ValueError("unsupported_range")
    x = i * 100
    y = 160 - value * 10
    svg.append(f'<circle cx="{x}" cy="{y.normalize():f}" r="4"/>')
    svg.append(f'<text x="{x}" y="176">{escape(point["window"])}</text>')
svg.append(f'<text x="320" y="194">{escape(series["x_axis"])}</text></svg>')
Path("figure.svg").write_text("".join(svg), encoding="utf-8")
Path("series.json").write_text(json.dumps(series), encoding="utf-8")
