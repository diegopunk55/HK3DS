#!/usr/bin/env python3
"""HK3DS: build the game from your own copy of Hollow Knight, start to finish, with one command (Linux, Windows, macOS):

  python tools/build.py          the standard version: romfs/, then hk3ds_std.romfs (the game data for the SD card),
                                 hk3ds.3dsx and hk3ds.cia (the code)
  python tools/build.py --hd     the HD version as well: romfs_hd/, then hk3ds_hd.romfs and hk3ds_hd.cia

(tools/build.sh runs this.) It reads the game exports in $HKDATA (default: the hkdata folder next to this repository's
folder, or ./hkdata). Every step writes its own log in work/logs/. When a step fails, the build stops and names the
step and its log. Steps (and rooms) that finished are remembered in work/done/, so running the same command again
carries on from the step that failed. Run it from anywhere; paths are relative to the repository.

Options:
  --hd             also build the HD version
  --check          only check the requirements and the exports, then stop
  --rooms FILE     convert only the rooms listed in FILE, one per line (default: tools/data/all_rooms.txt)
  --from STEP      forget STEP and every step after it, and run them again (see --list)
  --only STEP      run just STEP (again, if it was done)
  --no-compile     convert the game data, but don't build the .3dsx / .cia
  --jobs N, -j N   convert N rooms at once (much faster on a PC with several cores; each needs 1-2 GB of memory)
  --verbose        also show every step's own output here, each line starting with "| " (it always goes to its log)
  --list           list the steps

On Windows the converters run with tools/winshim on their PYTHONPATH: UTF-8 text files with Linux line ends, and
paths with forward slashes, as on Linux (tools/winshim/sitecustomize.py).
"""

import glob
import os
import re
import shutil
import subprocess
import sys
import threading
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TOP = Path(__file__).resolve().parent.parent
T = TOP / "tools"
W = TOP / "work"
R = TOP / "romfs"
RH = TOP / "romfs_hd"
STEPS = "check index lookups objects rooms install pack particles gamedata compile".split()
HDSTEPS = "hd_copy hd_rooms hd_objects hd_gamedata hd_compile".split()
WINDOWS = os.name == "nt"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)     # no console window per converter (under pythonw)


class Config:
    hd = False
    check_only = False
    rooms = T / "data" / "all_rooms.txt"
    start_from = ""
    only = ""
    compile = True
    jobs = 1
    verbose = False
    py = sys.executable
    hkdata = Path()
    env: dict = {}


C = Config()
_term_lock = threading.Lock()
_mid_line = [False]          # the last thing on the terminal was a \r progress line, without its newline


class StepFailed(Exception):
    pass


# ---- output ----------------------------------------------------------------------------------------------------

def say(*parts, end="\n"):
    """The terminal (build.sh's fd 3): progress and messages. A step's own output goes to its log."""
    with _term_lock:
        sys.stdout.write(" ".join(str(p) for p in parts) + end)
        sys.stdout.flush()
        _mid_line[0] = end == ""


def say_tool(line):
    """--verbose: a converter's own output line, "| " first, on a line of its own"""
    with _term_lock:
        sys.stdout.write(("\n" if _mid_line[0] else "") + "| " + line + "\n")
        sys.stdout.flush()
        _mid_line[0] = False


def fail(message, log=None):
    say()
    say(f"FAILED: {message}")
    if log:
        say(f"  log: {log}")
        say("  its last lines:")
        try:
            lines = Path(log).read_text(encoding="utf-8", errors="replace").splitlines()[-15:]
        except OSError:
            lines = []
        for line in lines:
            say("    " + line)
    say()
    say("Fix that and run the same command again: it carries on from there.")
    sys.exit(1)


class Log:
    """A step's (or a room's) log file. write() takes text; run() appends a command's output."""

    def __init__(self, path, mode="ab", tag=""):
        self.path = Path(path)
        self.file = open(self.path, mode)
        self.tag = tag

    def write(self, text):
        data = text.encode("utf-8", "replace")
        self.file.write(data)
        self.file.flush()
        if C.verbose:
            for line in text.splitlines():
                say_tool(f"{self.tag}{line}")

    def close(self):
        self.file.close()


def run(log, cmd, cwd=None, env=None):
    """Runs cmd (a list) with its output in the log; True when it succeeds (exit code 0)."""
    cmd = [str(c) for c in cmd]
    full_env = dict(C.env, **(env or {}))
    cwd = str(cwd or TOP)
    try:
        if not C.verbose:
            return subprocess.run(cmd, cwd=cwd, env=full_env, stdout=log.file, stderr=subprocess.STDOUT,
                                  stdin=subprocess.DEVNULL, creationflags=NO_WINDOW).returncode == 0
        process = subprocess.Popen(cmd, cwd=cwd, env=full_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        for raw in process.stdout:
            log.file.write(raw)
            log.file.flush()
            say_tool(log.tag + raw.decode("utf-8", "replace").rstrip())
        return process.wait() == 0
    except OSError as error:            # the program isn't there
        log.write(f"{cmd[0]}: {error}\n")
        return False


def py(log, script, *args, cwd=None, env=None):
    return run(log, [C.py, script, *args], cwd=cwd, env=env)


# ---- small helpers -----------------------------------------------------------------------------------------------

def done_mark(step):
    (W / "done" / step).touch()


def is_done(step):
    return (W / "done" / step).is_file()


def lookup(name):
    """make_lookups.py's table, else the repository's"""
    mine = C.hkdata / "lookups" / name
    return mine if mine.is_file() else T / "data" / name


def rooms():
    try:
        return [line.strip() for line in C.rooms.read_text(encoding="utf-8").splitlines() if line.strip()]
    except OSError:
        return []


def copy(source, destination):
    """cp: a fresh file (never written through a hard link into romfs/)"""
    destination = Path(destination)
    if destination.is_dir():
        destination = destination / Path(source).name
    if destination.exists():
        destination.unlink()
    shutil.copyfile(source, destination)


def remove(path):
    path = Path(path)
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    elif path.exists() or path.is_symlink():
        path.unlink()


def link_tree(source, destination):
    """cp -al: the same files, hard-linked (copied where the drive can't link)"""
    for folder, dirs, files in os.walk(source):
        target = Path(destination) / Path(folder).relative_to(source)
        target.mkdir(parents=True, exist_ok=True)
        for name in files:
            try:
                os.link(Path(folder) / name, target / name)
            except OSError:
                shutil.copy2(Path(folder) / name, target / name)


# ---- rooms -------------------------------------------------------------------------------------------------------

def run_rooms(step, log, room_job):
    """room_job(log, room) for every room not done yet in STEP (one marker per room, so a long step that stops
    halfway carries on from the room it stopped at). False when a room failed."""
    names = rooms()
    total = len(names)
    marks = W / "done" / f"{step}.rooms"
    marks.mkdir(parents=True, exist_ok=True)
    (W / "logs" / step).mkdir(parents=True, exist_ok=True)
    failed = []
    if C.jobs <= 1:
        for n, room in enumerate(names, 1):
            if (marks / room).is_file():
                continue
            say(f"\r  {n:4d}/{total}  {room:<50}", end="")
            log.write(f"== {room}\n")
            if not room_job(log, room):
                log.write(f"room {room} failed\n")
                say(f"\n  room {room} failed")
                return False
            (marks / room).touch()
    else:                       # --jobs: up to JOBS rooms at once, each with its own log (work/logs/<step>/<room>.log)
        slots = threading.Semaphore(C.jobs)

        def one(room):
            try:
                room_log = Log(W / "logs" / step / f"{room}.log", "wb", tag=f"[{room}] ")
                try:
                    ok = room_job(room_log, room)
                except Exception as error:
                    room_log.write(f"{type(error).__name__}: {error}\n")
                    ok = False
                finally:
                    room_log.close()
                if ok:
                    (marks / room).touch()
                else:
                    failed.append(room)
            finally:
                slots.release()
        with ThreadPoolExecutor(max_workers=C.jobs) as pool:
            for n, room in enumerate(names, 1):
                if (marks / room).is_file():
                    continue
                slots.acquire()                 # a room starts when one of the JOBS slots is free
                if failed:
                    slots.release()
                    break
                say(f"\r  {n:4d}/{total}  {room:<50}", end="")
                pool.submit(one, room)
        if failed:
            room = failed[0]
            log.write(f"== {room}\n")
            try:
                log.write((W / "logs" / step / f"{room}.log").read_text(encoding="utf-8", errors="replace"))
            except OSError:
                pass
            log.write(f"room {room} failed\n")
            say(f"\n  room {room} failed")
            return False
    say(f"\r  {total:4d}/{total}  {'rooms done':<50}")
    return True


def script_job(script, *before):
    """A room job that runs one converter: <python> <script> <before...> <room>"""
    return lambda log, room: py(log, script, *before, room)


# ---- the steps ---------------------------------------------------------------------------------------------------

def step_check():
    bad = False

    def ok(what):
        say(f"  {what:<34} ok")

    def no(what, how):
        nonlocal bad
        say(f"  {what:<34} MISSING: {how}")
        bad = True

    def runs(*code):
        try:
            return subprocess.run([C.py, *code], env=C.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  creationflags=NO_WINDOW).returncode == 0
        except OSError:
            return False

    say("Checking the requirements")
    if runs("-c", "import sys; sys.exit(sys.version_info < (3, 8))"):
        ok("Python 3.8+")
    else:
        no("Python 3.8+", "install Python 3 (python3)")
    for module, package in (("numpy", "numpy"), ("PIL", "Pillow"), ("yaml", "PyYAML"), ("cryptography", "cryptography")):
        if runs("-c", f"import {module}"):
            ok(f"Python package {package}")
        else:
            no(f"Python package {package}", f"{C.py} -m pip install {package}")
    # (the snap ffmpeg isn't on WSL's PATH and can't read Windows drives: the apt one, issue #9)
    if shutil.which("ffmpeg", path=C.env.get("PATH")):
        ok("ffmpeg")
    elif WINDOWS:
        no("ffmpeg", "winget install Gyan.FFmpeg (then open a new window), or put ffmpeg.exe on the PATH")
    else:
        no("ffmpeg", "sudo apt update && sudo apt install ffmpeg (sound and music; not the snap)")
    say(f"Checking the exports in {C.hkdata}")
    for d in ("ex/Scenes ex/GameObject ex/MonoBehaviour ex/Texture2D ex/Sprite ex/AudioClip ex/Font "
              "ex/Resources/languages hs/Texture2D Assembly-CSharp").split():
        folder = C.hkdata / d
        if folder.is_dir() and any(folder.iterdir()):
            ok(f"{d}/")
        else:
            no(f"{d}/", "see README.md, 'Export the game'")
    if (C.hkdata / "hs/Texture2D/atlas0_325.png").is_file():
        ok("hs/Texture2D/atlas0_325.png")
    else:
        no("hs/Texture2D/atlas0_325.png",
           "the Knight's atlas: the texture dump looks different from the one README.md describes")
    if C.compile:
        say("Checking devkitPro (to build the .3dsx / .cia; --no-compile skips this)")
        devkitpro, devkitarm = os.environ.get("DEVKITPRO", ""), os.environ.get("DEVKITARM", "")
        if devkitpro and devkitarm:
            ok("DEVKITPRO / DEVKITARM set")
        else:
            no("DEVKITPRO / DEVKITARM", "install devkitPro in this terminal (README, 'Install the tools'), then open a new one")
        gcc = Path(devkitarm) / "bin" / ("arm-none-eabi-gcc.exe" if WINDOWS else "arm-none-eabi-gcc")
        if devkitarm and gcc.is_file():
            ok("devkitARM compiler")
        else:
            no("devkitARM compiler", "dkp-pacman -S 3ds-dev")
        if shutil.which("mkromfs3ds", path=C.env.get("PATH")):
            ok("mkromfs3ds (the data file)")
        else:
            no("mkromfs3ds (the data file)", "dkp-pacman -S 3ds-dev")
        for lib in ("libctru", "citro2d", "citro3d"):
            name = lib[3:] if lib.startswith("lib") else lib
            if devkitpro and glob.glob(str(Path(devkitpro) / "libctru" / "lib" / f"lib{name}*.a")):
                ok(lib)
            else:
                no(lib, "dkp-pacman -S 3ds-dev")
        for tool in ("makerom", "bannertool"):
            if shutil.which(tool, path=C.env.get("PATH")):
                ok(f"{tool} (for the .cia)")
            else:
                say(f"  {tool + ' (for the .cia)':<34} not found: you get the .3dsx only (README.md says where to get it)")
    return not bad


def step_index(log):
    # indexes of the export the converters read (written into $HKDATA)
    if not (py(log, "index_export.py", cwd=T) and py(log, "alpha_cache.py", cwd=T)
            and py(log, "match_textures.py", "--all", cwd=T)):
        return False
    # the caches the converters would otherwise make on first use, made here once
    return py(log, "-c", "import hkcommon as H, uanim\n"
              "for f in ('AudioClip', 'AudioMixer', 'AudioMixerController', 'GameObject', 'Material', 'MonoBehaviour', "
              "'Shader', 'Sprite', 'Texture2D'): "
              "print(f, len(H.metamap(f)))\nuanim.index()", cwd=T)


def lookups_sum(folder):
    """cat folder/* | cksum: one checksum of every table's contents, or None without the folder"""
    if not folder.is_dir():
        return None
    total = 0
    for path in sorted(folder.iterdir()):
        if path.is_file():
            total = zlib.crc32(path.read_bytes(), total)
    return total


def step_lookups(log):
    # the tables that go by asset guids, made from this export (AssetRipper gives assets new guids every export,
    # issue #6): music and ambience cues, FSM templates, lit / additive materials, a few sprites -> $HKDATA/lookups/
    folder = C.hkdata / "lookups"
    old = lookups_sum(folder)
    if not py(log, "make_lookups.py", cwd=T):
        return False
    if old is not None and old != lookups_sum(folder) and is_done("objects"):
        say("  the lookup tables changed: run tools/build.py --from objects to convert the rooms with them")
    elif old is None and is_done("objects"):
        say("  rooms converted before this step existed: tools/build.py --from objects converts them with this "
            "export's tables")
    try:
        text = (W / "logs" / "lookups.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    if re.search(r"^WARNING", text, re.M):
        say("  some tables are incomplete: see the WARNING lines in work/logs/lookups.log")
    return True


def step_objects(log):
    # every room's live objects: enemies, NPCs, interactables, their state machines and the prefabs they spawn;
    # and the Knight's own (build_knight.py)
    if not py(log, "build_knight.py", W / "obj", cwd=T):
        return False
    return run_rooms("objects", log, script_job(T / "build_objs.py", W / "obj"))


def step_rooms(log):
    # collision, exits, entities and the baked parallax art of every room (the slowest step)
    return run_rooms("rooms", log, script_job(T / "build_room.py", W / "rooms"))


def install_one(log, room):
    """tools/install_rooms.sh for one room, without the exit linking (done once after)"""
    built, rooms_dir = W / "rooms", R / "rooms"
    if (built / f"{room}.room").is_file() and not py(log, T / "patch_room_audio.py", built, room):
        return False
    for ext in (".room", ".lyr", "_ents.spr", "_enemies.spr"):
        if (built / f"{room}{ext}").is_file():
            copy(built / f"{room}{ext}", rooms_dir)
    lyr = rooms_dir / f"{room}.lyr"
    if lyr.is_file() and not py(log, T / "lyr_v2.py", lyr):
        return False
    for name in (f"{room}.room", f"{room}.lyr", f"{room}_ents.spr", f"{room}_enemies.spr"):
        if (rooms_dir / name).is_file() and not py(log, T / "zwrap.py", rooms_dir / name):
            return False
    # invisible tiles dropped, one-colour tiles drawn as rectangles (the Old 3DS's tile cache holds a screen of them)
    if lyr.is_file() and not py(log, T / "lyr_solidify.py", lyr):
        return False
    if not (py(log, T / "camlocks.py", rooms_dir, room) and py(log, T / "masks.py", rooms_dir, room)):
        return False
    mask = rooms_dir / f"{room}_msk.spr"
    if mask.is_file() and not py(log, T / "zwrap.py", mask):
        return False
    return True


def step_install(log):
    # into romfs/rooms: HKL2 layers, zlib wrapping, camera locks, secret masks; then link every exit to its room
    (R / "rooms").mkdir(parents=True, exist_ok=True)
    if not run_rooms("install", log, install_one):
        return False
    return py(log, "fill_gate_targets.py", R / "rooms", W / "rooms", cwd=T) and \
        py(log, "patch_gate_conditions.py", R / "rooms", *rooms(), cwd=T)


def pack_one(log, room):
    """objects and sprites, then the particle systems and the per-frame collider tables"""
    if not py(log, T / "pack_objs.py", W / "obj", R, room):
        return False
    objs = R / "rooms" / f"{room}_objs.spr"
    if objs.is_file() and not py(log, T / "zwrap.py", objs):
        return False
    # pack_objs.py writes a fresh <Room>.obj: these two have to run again after it, every time
    if not py(log, T / "obj_particles.py", R, room):
        return False
    obj = R / "rooms" / f"{room}.obj"
    if obj.is_file() and not py(log, T / "tk_colliders.py", obj):
        return False
    return True


def step_pack(log):
    (R / "sfx").mkdir(parents=True, exist_ok=True)
    log.write("== _Knight\n")
    if not pack_one(log, "_Knight"):
        return False
    return run_rooms("pack", log, pack_one)


def step_particles(log):
    # the rooms' own particle systems (<Room>.ptc) and the area particles (_zones.ptc)
    run_rooms("particles", log, script_job(T / "particles.py", R / "rooms"))   # (build.sh went on after a room failed)
    return py(log, "particles.py", "--zones", R, cwd=T)


def step_gamedata(log):
    G, X = R / "gfx", R / "text"
    for folder in (G, X, R / "music"):
        folder.mkdir(parents=True, exist_ok=True)
    steps = [
        ("build_sprites.py", G, "knight", "enemies", "hud"),
        ("build_ui.py", G), ("build_ui.py", G, "dialog"),
        ("build_icons.py", G), ("build_areas.py", G), ("build_stagmenu.py", G),
        ("build_map.py", R), ("build_journal.py", R),
        ("build_vignette.py", R), ("build_herolight.py", R, C.rooms),
        ("text_sheets.py", C.hkdata / "ex/Resources/languages", X, "EN"),
        ("text_sheets.py", C.hkdata / "ex/Resources/languages", X, "ES"),
        ("port_text.py", X),
        ("darkness.py", R, C.rooms), ("nonslider.py", R, C.rooms),
        ("pantheons.py", R), ("gg_doors.py", R),
        ("additive.py", X / "additive.txt"), ("area_titles.py", X / "area_titles.txt"),
    ]
    for script, *args in steps:
        if not py(log, script, *args, cwd=T):
            return False
    copy(T / "data" / "gg_statues.txt", X)
    copy(lookup("music_cues.txt"), X / "music_cues.txt")
    if not (py(log, "build_music.py", R / "music", cwd=T) and py(log, "code_sfx.py", R, TOP / "source", cwd=T)):
        return False
    return py(log, "zwrap.py", *[G / f"{n}.spr" for n in ("knight", "enemies", "hud", "ui", "dialog", "font_text",
                                                         "font_menu", "font_big", "stagmenu")], cwd=T)


def make(log, *args):
    return run(log, ["make", *args], cwd=TOP)


def has_cia_tools():
    return all(shutil.which(t, path=C.env.get("PATH")) for t in ("makerom", "bannertool"))


def step_compile(log):
    if not C.compile:
        say("  (--no-compile: skipped)")
        return True
    if not (py(log, T / "make_icons.py", TOP, cwd=TOP) and make(log) and make(log, "data")):
        return False                                  # hk3ds.3dsx (the code) and hk3ds_std.romfs (the game data)
    return make(log, "cia") if has_cia_tools() else True


# HD: romfs_hd/ starts as a hard-linked copy of romfs/; these steps replace files in it with twice-the-detail ones
def step_hd_copy(log):
    remove(RH)
    link_tree(R, RH)
    return True


def hd_room(log, room):
    """the room's art again at twice the detail, in a copy of its standard build (collision and exits stay)"""
    built = W / "rooms_hd"
    built.mkdir(parents=True, exist_ok=True)
    if not (W / "rooms" / f"{room}.room").is_file():
        return True                                    # boss and other add-on scenes have no art of their own
    copy(W / "rooms" / f"{room}.room", built / f"{room}.room")
    if not py(log, T / "rebake_layers.py", built, room, env={"HK_XD": "2"}):
        return False
    lyr = built / f"{room}.lyr"
    if not lyr.is_file():
        return True
    if not (py(log, T / "lyr_v2.py", lyr) and py(log, T / "zwrap.py", lyr) and py(log, T / "lyr_solidify.py", lyr)):
        return False
    copy(lyr, RH / "rooms" / f"{room}.lyr")
    return True


def step_hd_rooms(log):
    return run_rooms("hd_rooms", log, hd_room)


def step_hd_objects(log):
    return run_rooms("hd_objects", log, script_job(T / "pack_objs_hd.py", R, RH))


def step_hd_gamedata(log):
    d = W / "hd_sprites"
    d.mkdir(parents=True, exist_ok=True)
    if not (py(log, "build_sprites.py", d, "knight", "enemies", cwd=T, env={"HK_XD": "2"})
            and py(log, "spr_to_rgba4.py", d / "knight.spr", d / "enemies.spr", cwd=T)
            and py(log, "zwrap.py", d / "knight.spr", d / "enemies.spr", cwd=T)):
        return False
    for name in ("knight", "enemies"):
        copy(d / f"{name}.spr", RH / "gfx" / f"{name}.spr")
    if not py(log, "build_ui_hd.py", R, RH, cwd=T):
        return False
    return py(log, "zwrap.py", *[RH / "gfx" / f"{n}.spr" for n in ("hud", "ui", "dialog", "font_text", "font_menu",
                                                                  "font_big")], cwd=T)


def step_hd_compile(log):
    if not C.compile:
        say("  (--no-compile: skipped)")
        return True
    if not (py(log, T / "make_icons.py", TOP, cwd=TOP) and make(log, "HD=1") and make(log, "HD=1", "data")):
        return False
    return make(log, "HD=1", "cia") if has_cia_tools() else True


# ---- main --------------------------------------------------------------------------------------------------------

def parse(argv):
    args = list(argv)
    while args:
        a = args.pop(0)
        if a == "--hd":
            C.hd = True
        elif a == "--check":
            C.check_only = True
        elif a == "--rooms":
            C.rooms = Path(args.pop(0)).resolve()
        elif a == "--from":
            C.start_from = args.pop(0)
        elif a == "--only":
            C.only = args.pop(0)
        elif a == "--no-compile":
            C.compile = False
        elif a == "--jobs":
            C.jobs = args.pop(0) if args else ""
        elif a.startswith("-j"):
            C.jobs = a[2:] or (args.pop(0) if args else "")
        elif a == "--verbose":
            C.verbose = True
        elif a == "--list":
            print("steps: " + " ".join(STEPS))
            print("HD steps (--hd): " + " ".join(HDSTEPS))
            sys.exit(0)
        elif a in ("-h", "--help"):
            print(__doc__)
            sys.exit(0)
        else:
            print(f"unknown option {a} (tools/build.py --help)")
            sys.exit(2)


def setup_env():
    # the exports: $HKDATA, else ../hkdata (next to the repository), else ./hkdata
    hkdata = os.environ.get("HKDATA") or (TOP.parent / "hkdata" if (TOP.parent / "hkdata").is_dir() else TOP / "hkdata")
    C.hkdata = Path(hkdata).resolve() if Path(hkdata).is_dir() else Path(hkdata)
    C.py = os.environ.get("PYTHON") or sys.executable
    env = dict(os.environ, HKDATA=str(C.hkdata), PYTHONUNBUFFERED="1")
    path = env.get("PATH", "")
    if env.get("DEVKITPRO"):        # makerom, bannertool, the compiler
        arm = env.get("DEVKITARM") or str(Path(env["DEVKITPRO"]) / "devkitARM")
        path = os.pathsep.join([str(Path(env["DEVKITPRO"]) / "tools" / "bin"), str(Path(arm) / "bin"), path])
    env["PATH"] = path
    if WINDOWS:                     # UTF-8 text with Linux line ends and forward slashes, as on Linux
        env["PYTHONUTF8"] = "1"
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(T / "winshim"), env.get("PYTHONPATH")]))
    C.env = env


def main(argv=None):
    parse(sys.argv[1:] if argv is None else argv)
    setup_env()
    for folder in (W / "logs", W / "done", W / "obj", W / "rooms", R / "rooms", R / "text" / "es", R / "gfx",
                   R / "music", R / "sfx"):
        folder.mkdir(parents=True, exist_ok=True)            # every tool can count on its output folder
    all_steps = STEPS + (HDSTEPS if C.hd else [])
    if C.start_from:
        if C.start_from not in STEPS + HDSTEPS:
            print(f"no step '{C.start_from}' (tools/build.py --list)")
            sys.exit(2)
        on = False
        for step in all_steps:
            on = on or step == C.start_from
            if on:
                remove(W / "done" / step)
                remove(W / "done" / f"{step}.rooms")
    if C.only:
        if C.only not in STEPS + HDSTEPS:
            print(f"no step '{C.only}' (tools/build.py --list)")
            sys.exit(2)
        remove(W / "done" / C.only)
        remove(W / "done" / f"{C.only}.rooms")
        all_steps = [C.only]
    if not (isinstance(C.jobs, int) or (C.jobs.isdigit() and int(C.jobs) > 0)):
        print("--jobs needs a number of rooms, like --jobs 4")
        sys.exit(2)
    C.jobs = int(C.jobs)
    say(f"HK3DS build: exports in {C.hkdata}, rooms from {C.rooms} ({len(rooms())}), {C.jobs} at a time")
    if not step_check():
        fail("requirements: install what's marked MISSING above")
    if C.check_only:
        say("All requirements found.")
        sys.exit(0)
    steps = sys.modules[__name__]
    for step in all_steps:
        if step == "check":
            continue
        if is_done(step):
            say(f"== {step} (done before)")
            continue
        say(f"== {step}")
        log_path = W / "logs" / f"{step}.log"
        log = Log(log_path, "wb")
        try:
            ok = getattr(steps, f"step_{step}")(log)
        except Exception as error:      # a bug here, or a file the step needed: in the log, like a tool's error
            import traceback
            log.write(traceback.format_exc())
            log.write(f"{type(error).__name__}: {error}\n")
            ok = False
        finally:
            log.close()
        if not ok:
            fail(f"step '{step}'", log_path)
        done_mark(step)
    say()
    say("Done.")
    if (TOP / "hk3ds_std.romfs").is_file():
        say("On your SD card (README.md, 'Installing'):")
        say(f"  SD:/3ds/hk3ds/hk3ds_std.romfs     <- {TOP / 'hk3ds_std.romfs'}  (the game data)")
        say(f"  SD:/3ds/hk3ds/hk3ds.3dsx          <- {TOP / 'hk3ds.3dsx'}       (for the Homebrew Launcher)")
        if (TOP / "hk3ds.cia").is_file():
            say(f"  install with FBI                    {TOP / 'hk3ds.cia'}")
    if C.hd and (TOP / "hk3ds_hd.romfs").is_file():
        say(f"  SD:/3ds/hk3ds/hk3ds_hd.romfs      <- {TOP / 'hk3ds_hd.romfs'}   (the HD game data)")
        if (TOP / "hk3ds_hd.cia").is_file():
            say(f"  install with FBI                    {TOP / 'hk3ds_hd.cia'}")
    sys.exit(0)


if __name__ == "__main__":
    main()
