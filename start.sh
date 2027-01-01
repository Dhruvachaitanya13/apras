#!/bin/sh
# Start Apras from whichever folder it was unpacked into:   sh start.sh
# Anything after it goes to Apras:                          sh start.sh doctor
#
# The first start makes an environment and installs what Apras needs. That environment is kept
# outside this folder, so replacing the folder with a newer version does not lose it.
set -eu
cd "$(dirname "$0")"

say() { printf '%s\n' "$*"; }

case "$(uname)" in
  Darwin) home="$HOME/Library/Application Support/Apras" ;;
  *) home="${XDG_DATA_HOME:-$HOME/.local/share}/apras" ;;
esac
env="${APRAS_ENV:-$home/environment}"
python="$env/bin/python"
# What was installed last time. It changes with the list of packages, and nothing else.
wanted="$(cksum < pyproject.toml)"
installed="$env/apras-installed"

find_uv() {
  for uv in "$(command -v uv || true)" "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv"; do
    if [ -n "$uv" ] && [ -x "$uv" ]; then return 0; fi
  done
  return 1
}

if ! "$python" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null ||
   [ "$(cat "$installed" 2>/dev/null)" != "$wanted" ]; then
  if ! find_uv; then
    say "Getting uv, which installs Python for Apras (https://docs.astral.sh/uv)."
    curl -LsSf https://astral.sh/uv/install.sh | sh
    find_uv || { say "uv could not be installed. Check your connection and try again."; exit 1; }
  fi
  if ! "$python" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
    say "Making an environment for Apras. This happens once."
    mkdir -p "$home"
    "$uv" venv --quiet --clear --python 3.13 "$env"
  fi
  say "Installing what Apras needs. This can take a minute or two."
  "$uv" pip install --quiet --python "$python" -r pyproject.toml
  printf '%s' "$wanted" > "$installed"
fi

APRAS_RUN="sh start.sh" exec "$python" main.py "$@"
