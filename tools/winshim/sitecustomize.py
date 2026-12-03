"""Makes the converters (tools/*.py) behave on Windows as they do on Linux, without changing them one by one.

tools/build.py puts this folder on the PYTHONPATH of every converter it runs on Windows (and sets PYTHONUTF8=1), so
Python loads this file at start-up. On other systems it does nothing.

  * Text files are read and written as UTF-8 (Windows' default is the system code page: the game's Spanish text and
    the export's YAML would come out wrong), and written with Linux line ends: the 3DS reads the converted text
    files, and Windows would write \\r\\n.
  * Paths use forward slashes. The converters build paths with '/' and compare and split them as strings; Windows
    accepts '/' everywhere, but os.path.join, os.walk, glob and friends would hand back '\\'. These now return '/',
    so a path from glob equals the same path written in a converter.
"""

import builtins
import functools
import glob
import io
import os
import sys
import threading

_depth = threading.local()


def _slashes(value):
    if isinstance(value, str):
        return value.replace("\\", "/")
    if isinstance(value, bytes):
        return value.replace(b"\\", b"/")
    return value


def _wrap_path_function(function):
    """Forward slashes for the caller. os.path's own functions call each other (relpath calls abspath and splits on
    '\\'): those inner calls get the original answer, so only the outermost call is changed."""
    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        depth = getattr(_depth, "n", 0)
        _depth.n = depth + 1
        try:
            result = function(*args, **kwargs)
        finally:
            _depth.n = depth
        return result if depth else _slashes(result)
    return wrapper


def _wrap_open(original):
    @functools.wraps(original)
    def open_(file, mode="r", buffering=-1, encoding=None, errors=None, newline=None, closefd=True, opener=None):
        if "b" not in mode:
            if encoding is None:
                encoding = "utf-8"
            if newline is None and any(c in mode for c in "wax+"):
                newline = "\n"          # write \n as \n (reading still accepts \r\n)
        return original(file, mode, buffering, encoding, errors, newline, closefd, opener)
    return open_


def install(path_module=os.path):
    """Patches os.path (or the given module, for tests), os.walk, os.getcwd, glob and open."""
    for name in ("join", "normpath", "abspath", "realpath", "relpath", "expanduser", "expandvars", "dirname"):
        if hasattr(path_module, name):
            setattr(path_module, name, _wrap_path_function(getattr(path_module, name)))
    original_walk = os.walk

    @functools.wraps(original_walk)
    def walk(top, *args, **kwargs):
        for dirpath, dirnames, filenames in original_walk(top, *args, **kwargs):
            yield _slashes(dirpath), dirnames, filenames
    os.walk = walk
    os.getcwd = _wrap_path_function(os.getcwd)
    original_glob, original_iglob = glob.glob, glob.iglob
    glob.glob = lambda *a, **k: [_slashes(p) for p in original_glob(*a, **k)]
    glob.iglob = lambda *a, **k: (_slashes(p) for p in original_iglob(*a, **k))
    patched = _wrap_open(io.open)
    builtins.open = patched
    io.open = patched
    # stdout / stderr in UTF-8 too (PYTHONUTF8=1 does it; this covers a Python started without it)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


if os.name == "nt" and not os.environ.get("HK3DS_NO_WINSHIM"):
    install()
