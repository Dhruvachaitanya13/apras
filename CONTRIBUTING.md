# Contributing

Thanks for looking. Bug reports, fixes and new platforms are all welcome.

## Before you open an issue

Run `sh start.sh doctor` and include what it prints. It contains no personal data beyond the name of the
app in front, so remove that line if you prefer.

## Working on the code

```bash
pip install -e ".[dev]"
ruff check . && ruff format --check . && mypy
pytest
```

On Linux, `xvfb-run -a pytest` also runs the tests that use real windows. No key is needed.

## Ground rules

Apras makes promises about privacy and safety, and a change has to keep them:

- Only the active window is ever captured. There is no code that captures the whole screen.
- Audio and video never leave their process, and nothing the user says, sees or is told is written to disk.
  The one exception is a whiteboard, through the save dialog that its Save button opens.
- New actions go through `core/policy.py`. If one could send, buy, delete or share something, it asks.
- Nothing waits in silence. A new kind of failure gets a name in `core/net.py`, a decision in `core/router.py` and
  a place in `tests/test_stress.py`.
- Every sensor is off until the user turns it on.
- Text that is read from a window stays in memory and on this computer. Nothing looks at a window unless the user has
  asked about it, or something in it is lit.
- Anything new that leaves the computer is listed in `docs/PRIVACY.md`.

Add a test for what you change. For a fix, one that fails without it is ideal.
