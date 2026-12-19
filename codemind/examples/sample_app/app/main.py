"""Cross-file imports and calls, dynamic calls, and a __main__ entry point."""

import json
import sys

from app.models import Circle
from app.utils import slugify


def build_report(radius: float) -> dict:
    circle = Circle(radius)
    return {"name": slugify("My Circle"), "text": circle.describe()}


def run_by_name(name: str, radius: float):
    handler = getattr(sys.modules[__name__], name)  # reflection: target unknown statically
    return handler(radius)


ACTIONS = {"report": build_report}


def dispatch(action: str, radius: float):
    return ACTIONS[action](radius)  # dispatch table: heuristic target


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    radius = float(args[0]) if args else 1.0
    print(json.dumps(build_report(radius)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
