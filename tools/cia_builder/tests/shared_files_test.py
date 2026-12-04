#!/usr/bin/env python3
"""Shared files written by rooms converted side by side (--jobs): the sounds in romfs/sfx/ and the converters'
caches. On Windows, replacing a file that another process has open is refused ([WinError 5] Access is denied), which
stopped the pack step at 8 rooms at once. hkcommon.publish() keeps the copy already there instead.

  python tools/cia_builder/tests/shared_files_test.py
Runs on Windows and Linux (CI: both). Uses hkcommon from tools/ (needs PyYAML, as the converters do).
"""

import multiprocessing
import os
import pickle
import sys
import tempfile
import time
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(TOOLS))
WINDOWS = os.name == "nt"


def check(condition, message):
    print(("ok    " if condition else "FAIL  ") + message, flush=True)
    if not condition:
        sys.exit(1)


def make_sound(args):
    """What pack_objs.convert_audio does for one room: the sound doesn't exist yet, so convert it, then publish"""
    final, data = args
    import hkcommon
    tmp = f"{final}.{os.getpid()}.tmp"
    with open(tmp, "wb") as fp:
        fp.write(data)
    time.sleep(0.01)
    return hkcommon.publish(tmp, final)


def make_cache(path):
    import hkcommon
    hkcommon.save_cache({"rooms": list(range(5000))}, path)
    with open(path, "rb") as fp:
        return len(pickle.load(fp)["rooms"])


def main():
    import hkcommon
    folder = Path(tempfile.mkdtemp(prefix="shared files "))
    final = folder / "geo_small_collect_1.pcm"
    data = b"PCM" * 50000

    print("== a sound another room has open", flush=True)
    final.write_bytes(data)
    holder = open(final, "rb")                  # another room (or the antivirus) has it open
    tmp = folder / "geo_small_collect_1.pcm.1234.tmp"
    tmp.write_bytes(data)
    if WINDOWS:                                 # the failure itself: plain os.replace is refused
        try:
            os.replace(tmp, final)
            refused = False
        except PermissionError:
            refused = True
        check(refused, "plain os.replace onto an open file is refused on Windows (the bug's cause)")
    went = hkcommon.publish(str(tmp), str(final))
    holder.close()
    check(not tmp.exists(), "the temporary file is gone")
    check(final.read_bytes() == data, "the sound is whole")
    check(went is (not WINDOWS), "publish() kept the copy already there (Windows) / replaced it (Linux)")

    print("== 8 rooms making the same sound at once, while it's being read", flush=True)
    for attempt in range(5):
        final.unlink(missing_ok=True)
        with multiprocessing.Pool(8) as pool:
            pending = pool.map_async(make_sound, [(str(final), data)] * 8)
            while not pending.ready():          # keep opening the sound, as the other rooms' processes do
                try:
                    with open(final, "rb") as fp:
                        fp.read(16)
                except OSError:
                    pass
            results = pending.get()             # an exception in a room re-raises here
        check(final.read_bytes() == data and sum(results) >= 1, f"round {attempt + 1}: no error, one whole sound "
              f"({sum(results)} of 8 went into place)")
    check(not list(folder.glob("*.tmp")), "no temporary files left")

    print("== 8 converters building the same cache at once", flush=True)
    cache = folder / "meta_AudioMixer.pkl"
    with multiprocessing.Pool(8) as pool:
        sizes = pool.map(make_cache, [str(cache)] * 8)
    check(sizes == [5000] * 8, "every converter read a whole cache")
    check(not list(folder.glob("*.tmp")), "no temporary files left")
    print("All checks passed.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
