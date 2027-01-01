"""Preview a redacted report locally."""

import argparse
import json

from kinelab.diagnostics import support_preview

if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = support_preview()
    if args.json:
        print(json.dumps(report))
    else:
        for key, value in report.items():
            print(key, value, sep="  ")
