#!/bin/bash
# HK3DS: build the game from your own copy of Hollow Knight, start to finish. The build is tools/build.py (it runs on
# Linux, Windows and macOS); this runs it, for the commands in README.md and older notes. tools/build.sh --help lists
# the options.
exec "${PYTHON:-python3}" "$(dirname "$0")/build.py" "$@"
