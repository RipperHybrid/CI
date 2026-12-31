#!/usr/bin/env python3
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

try:
    from script.cli import main
except ModuleNotFoundError as exc:
    if exc.name == "script" or (exc.name and exc.name.startswith("script.")):
        print(
            "error: release.py now depends on the script/ package. "
            "Copy or checkout release.py together with the script/ directory.",
            file=sys.stderr,
        )
        sys.exit(2)
    raise


if __name__ == "__main__":
    main()
