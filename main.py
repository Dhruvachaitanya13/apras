"""Start Apras: `python main.py`, or `sh start.sh`, which also installs what it needs.

`python main.py setup` stores your free key and downloads the local speech and hand models.
`python main.py doctor` checks permissions and hardware.

This file has to run on old Pythons too, so that it can say what is wrong instead of crashing.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OWN_PACKAGE = "apras"

OLD_PYTHON = """\
Apras needs Python 3.11 or newer, and this is Python {version}.
({where})

The python3 that comes with macOS is too old. On a Mac or Linux, this gets a newer one
and starts Apras:

  sh start.sh
"""

NOT_INSTALLED = """\
Apras is not installed in this Python yet: {name} is missing.
({where})

On a Mac or Linux, this installs what is missing and starts Apras:

  sh start.sh

Or turn on your own environment and run: pip install -e .
"""


def start():
    if sys.version_info < (3, 11):
        version = ".".join(str(part) for part in sys.version_info[:3])
        sys.exit(OLD_PYTHON.format(version=version, where=sys.executable))
    sys.path.insert(0, str(ROOT / "src"))
    try:
        from apras.cli import main

        return main()
    except ModuleNotFoundError as problem:
        name = (problem.name or "a package").split(".")[0]
        if name == OWN_PACKAGE:
            raise
        sys.exit(NOT_INSTALLED.format(name=name, where=sys.executable))


if __name__ == "__main__":
    sys.exit(start())
