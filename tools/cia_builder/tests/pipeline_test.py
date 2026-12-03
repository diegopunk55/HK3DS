#!/usr/bin/env python3
"""End-to-end test of the CIA Builder without the game (Windows, Linux): what CI runs on both.

In a copy of this repository (or of the HK3DS-CIA-Builder download) every converter (tools/*.py but build.py) is
replaced by stub_converter.py, and AssetRipper by fake_assetripper.py. Then convert.py runs the whole way, from a
made-up game in a folder with spaces and accents to both CIAs, through tools/build.py:

  1. a converter fails halfway (the rooms step): the run fails, naming the step and its log, with a session log;
  2. the same run again carries on and builds both CIAs (checked against their data by cia_builder.py);
  3. text files the converters write are UTF-8 with Linux line ends, and paths they get are written with '/'
     (on Windows: tools/winshim).

  python tools/cia_builder/tests/pipeline_test.py [--keep]
Needs the code (tools/cia_builder/kit/ or your build) and makerom, and the requirements convert.py checks
(numpy, Pillow, PyYAML, cryptography, ffmpeg; on Windows long paths), as a real run does.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent.parent
ROOMS = ["Town", "Crossroads_01", "GG_Boss", "Tutorial_01", "Abyss_01", "Cliffs_01"]
SKIP = {".git", "work", "romfs", "romfs_hd", "build", "build_hd", "dist", "__pycache__"}


def copy_repo(target: Path) -> None:
    for item in REPO.iterdir():
        if item.name in SKIP or item.suffix in (".cia", ".romfs", ".3dsx", ".elf") and item.parent == REPO:
            continue
        if item.is_dir():
            shutil.copytree(item, target / item.name, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            shutil.copy2(item, target / item.name)
    for script in (target / "tools").glob("*.py"):
        if script.name != "build.py":
            shutil.copyfile(HERE / "stub_converter.py", script)
    (target / "tools" / "data" / "all_rooms.txt").write_text("\n".join(ROOMS) + "\n", encoding="utf-8")


def check(condition: bool, message: str) -> None:
    print(("ok    " if condition else "FAIL  ") + message, flush=True)
    if not condition:
        sys.exit(1)


def main() -> int:
    keep = "--keep" in sys.argv
    base = Path(tempfile.mkdtemp(prefix="hk3ds test "))
    try:
        repo = base / "repo"
        repo.mkdir()
        copy_repo(repo)
        game = base / "Diego Pérez" / "Hollow Knight"
        (game / "hollow_knight_Data" / "Managed").mkdir(parents=True)
        (game / "hollow_knight_Data" / "globalgamemanagers").write_bytes(b"x")
        (game / "hollow_knight_Data" / "Managed" / "Assembly-CSharp.dll").write_bytes(b"MZ..HeroController..")
        (game / "hollow_knight.exe").write_bytes(b"MZ")
        out, hkdata = base / "Diego Pérez" / "mis CIAs", base / "hk data"
        tool = repo / "tools" / "cia_builder" / "convert.py"
        command = [sys.executable, str(tool), "--game", str(game), "--std", "--hd", "--out", str(out),
                   "--hkdata", str(hkdata), "--jobs", "2", "--assetripper", str(HERE / "fake_assetripper.py")]
        (base / "calls").mkdir()
        env = dict(os.environ, STUB_LOG=str(base / "calls"), STUB_TOP=str(repo), PYTHONUTF8="1")

        print("== run 1: a converter fails in the rooms step", flush=True)
        first = subprocess.run(command, env=dict(env, STUB_FAIL="build_room.py:Tutorial_01"), capture_output=True,
                               text=True, encoding="utf-8", errors="replace")
        print(first.stdout[-1500:], first.stderr[-2500:], sep="\n")
        check(first.returncode == 1, "the run fails")
        check("FAILED: step 'rooms'" in first.stderr, "the error names the step")
        check("Session log:" in first.stderr, "the error names the session log")
        logs = sorted((repo / "work" / "logs").glob("cia-builder-*.log"))
        check(len(logs) == 1, "a session log was written")
        session = logs[0].read_text(encoding="utf-8")
        check(" tool " in session and "stub failure" in session, "the session log has the converters' own output")
        check("ERROR" in session and "python:" in session, "the session log has the system and the error")
        check((hkdata / "hk3ds-export.json").is_file(), "the export is laid out")

        print("== run 2: the same again carries on", flush=True)
        second = subprocess.run(command, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
        print(second.stdout[-2500:], second.stderr[-2500:], sep="\n")
        check(second.returncode == 0, "the run succeeds")
        check("Export: already in" in second.stdout, "the export is kept")
        check("rooms' objects and scripts: done before" in second.stdout, "finished steps are kept")
        for name in ("hk3ds-standalone.cia", "hk3ds_hd-standalone.cia"):
            cia = out / name
            check(cia.is_file() and cia.stat().st_size > 100000, f"{name} was built")
        calls = [json.loads(f.read_text(encoding="utf-8")) for f in sorted((base / "calls").iterdir())]
        rooms_built = [c["argv"][-1] for c in calls if c["s"] == "build_room.py" and c["kind"] == "run"]
        check(sorted(set(rooms_built)) == sorted(ROOMS), "every room was converted")
        check(rooms_built.count("Town") == 1, "a room converted before the failure isn't converted again")

        menu = (repo / "romfs" / "text" / "es" / "menu.txt").read_bytes()
        check(menu == "Menú\nOpciones\n".encode("utf-8"), f"text files are UTF-8 with \\n line ends ({menu!r})")
        probe = json.loads((hkdata / "winshim_probe.json").read_text(encoding="utf-8"))
        check("\\" not in json.dumps(probe, ensure_ascii=False), f"converters see paths with '/' ({probe})")
        check(probe["join"] == "a/b", "os.path.join gives a/b")
        check(probe["relpath"] == "ex/Scenes", "os.path.relpath gives ex/Scenes (index_export.py's paths)")
        print("All checks passed.", flush=True)
        return 0
    finally:
        if keep:
            print(f"(kept {base})")
        else:
            shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
