#!/usr/bin/env python3
"""HK3DS: from your Hollow Knight PC install to standalone 3DS CIAs, in one go.

  1. Export: AssetRipper (downloaded once, run headless) reads the game's <game>_Data folder and exports it twice,
     as a Unity project and as primary content. The parts the converters read are laid out in the hkdata folder
     (README.md, "Export the game"), the way you'd do it by hand.
  2. Convert: tools/build.sh --no-compile [--hd] turns the export into the 3DS game data (romfs/, romfs_hd/). This
     is the part that takes hours; stopped or failed, the next run carries on where it stopped.
  3. CIA: cia_builder.py packs the data with the game's code into one CIA for each version you asked for.

There is only one Hollow Knight for PC: the Standard and HD versions are two 3DS builds of the same conversion
(HD = the New 3DS family's 800x240 wide mode, with art converted again at twice the detail).

Command line (the window is cia_builder_gui.py):
  python3 convert.py --game "~/.local/share/Steam/steamapps/common/Hollow Knight" --std --hd
  python3 convert.py --game ... --hd --out ~/3ds --jobs 4

Linux only for steps 1-2 (on Windows: inside WSL). Needs Python 3.8+ with numpy, Pillow, PyYAML and cryptography,
ffmpeg and bash; the code comes from the kit or your build (cia_builder.py).
"""

import argparse
import hashlib
import http.client
import json
import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

import cia_builder as builder

REPO = builder.TOOL_DIR.parent.parent

# AssetRipper: the version the converters were checked against (AssetRipper 2 exports, issues #6 and #9)
ASSETRIPPER_VERSION = "2.0.0"
ASSETRIPPER_DOWNLOADS = {
    # (system, machine): (file, sha256)
    ("Linux", "x86_64"): ("AssetRipper_linux_x64.tar.xz",
                          "6f5d4352d36795b944243eb3ec790ec37dbca6d6756e52605bc8616e042d384e"),
}
ASSETRIPPER_URL = "https://github.com/AssetRipper/AssetRipper/releases/download/{version}/{file}"
ASSETRIPPER_EXE = "AssetRipper.GUI.Free"

# what build.sh's check wants in the export (step_check)
EXPORT_DIRS = ["ex/Scenes", "ex/GameObject", "ex/MonoBehaviour", "ex/Texture2D", "ex/Sprite", "ex/AudioClip",
               "ex/Font", "ex/Resources/languages", "hs/Texture2D", "Assembly-CSharp"]
EXPORT_FILE = "hs/Texture2D/atlas0_325.png"
EXPORT_MARK = "hk3ds-export.json"

# build.sh's steps and roughly how much of the time each takes (the rooms are the slow part)
STEP_WEIGHTS = {"index": 3, "lookups": 1, "objects": 14, "rooms": 45, "install": 6, "pack": 14, "particles": 3,
                "gamedata": 4, "compile": 0, "hd_copy": 1, "hd_rooms": 22, "hd_objects": 7, "hd_gamedata": 2,
                "hd_compile": 0}
STD_STEPS = ["index", "lookups", "objects", "rooms", "install", "pack", "particles", "gamedata", "compile"]
HD_STEPS = ["hd_copy", "hd_rooms", "hd_objects", "hd_gamedata", "hd_compile"]
STEP_NAMES = {"index": "indexing the export", "lookups": "lookup tables", "objects": "rooms' objects and scripts",
              "rooms": "rooms' art and collision", "install": "installing the rooms", "pack": "packing objects",
              "particles": "particles", "gamedata": "sprites, HUD, map, text, music", "compile": "",
              "hd_copy": "HD: copying", "hd_rooms": "HD: rooms' art", "hd_objects": "HD: objects",
              "hd_gamedata": "HD: sprites and HUD", "hd_compile": ""}

Log = Callable[[str], None]
Progress = Callable[[str, str, float], None]     # stage ("export", "convert", "cia"), message, fraction (-1: unknown)


class Stopped(Exception):
    """The user pressed Stop."""


# ---- the game --------------------------------------------------------------------------------------------------

@dataclass
class Game:
    root: Path
    data: Path                       # <game>_Data: what AssetRipper reads
    platform: str
    size: int
    warnings: List[str]


def find_game(path: Path) -> Game:
    """The Hollow Knight install (or its _Data folder, or its .exe / .x86_64)."""
    path = Path(path).expanduser()
    if not path.exists():
        raise FileNotFoundError(f"no file or folder {path}")
    path = path.resolve()
    if path.is_file():
        path = path.parent
    candidates = []
    if (path / "globalgamemanagers").is_file():
        candidates.append(path)
    candidates += sorted(p for p in path.glob("*_Data") if (p / "globalgamemanagers").is_file())
    candidates += sorted(p for p in path.glob("*.app/Contents/Resources/Data") if (p / "globalgamemanagers").is_file())
    if not candidates:
        raise FileNotFoundError(f"no Unity game in {path}: pick the Hollow Knight folder (the one with "
                                f"hollow_knight_Data in it)")
    data = candidates[0]
    root = data.parent if data.name.endswith("_Data") else data.parents[2]
    assembly = data / "Managed" / "Assembly-CSharp.dll"
    if not assembly.is_file():
        raise FileNotFoundError(f"{data} has no Managed/Assembly-CSharp.dll: not Hollow Knight for PC (Mono build)")
    code = assembly.read_bytes()
    if b"HeroController" not in code:
        raise ValueError(f"{data.name} is a Unity game, but not Hollow Knight")
    warnings = []
    if b"ModHooks" in code or (data / "Managed" / "Mods").is_dir():
        warnings.append("the game has the Modding API installed: the conversion expects an unmodded game "
                        "(Steam: verify the game's files to undo it)")
    if (root / "hollow_knight.x86_64").exists() or (root / "Hollow Knight.x86_64").exists():
        kind = "Linux"
    elif any(root.glob("*.exe")):
        kind = "Windows"
    elif ".app" in str(data):
        kind = "macOS"
    else:
        kind = "unknown"
    size = sum(f.stat().st_size for f in data.rglob("*") if f.is_file())
    return Game(root=root, data=data, platform=kind, size=size, warnings=warnings)


def describe_game(game: Game) -> str:
    lines = [f"Game:       {game.data} ({game.platform} version, {builder.mb(game.size)})"]
    lines += [f"Warning:    {w}" for w in game.warnings]
    return "\n".join(lines)


# ---- requirements ----------------------------------------------------------------------------------------------

def distro() -> str:
    try:
        text = Path("/etc/os-release").read_text()
    except OSError:
        return ""
    ids = " ".join(re.findall(r'^(?:ID|ID_LIKE)="?([^"\n]*)', text, re.M)).lower()
    return "arch" if "arch" in ids else "debian" if ("debian" in ids or "ubuntu" in ids) else "fedora" if "fedora" in ids else ""


def missing_requirements() -> List[str]:
    """What the conversion still needs, each with how to install it here."""
    if platform.system() != "Linux":
        return ["Linux: converting the game runs on Linux (on Windows: start this tool inside WSL, "
                "README.md 'Building it')"]
    import importlib.util
    kind = distro()
    packages = {"numpy": ("numpy", "python-numpy", "python3-numpy"), "PIL": ("Pillow", "python-pillow", "python3-pil"),
                "yaml": ("PyYAML", "python-yaml", "python3-yaml"),
                "cryptography": ("cryptography", "python-cryptography", "python3-cryptography")}
    missing = []
    for module, (pip, arch, deb) in packages.items():
        if importlib.util.find_spec(module) is None:
            how = {"arch": f"sudo pacman -S {arch}", "debian": f"sudo apt install {deb}"}.get(
                kind, f"{Path(sys.executable).name} -m pip install {pip}")
            missing.append(f"Python package {pip} for {sys.executable}: {how}")
    for program, arch, deb in (("ffmpeg", "ffmpeg", "ffmpeg"), ("bash", "bash", "bash")):
        if shutil.which(program) is None:
            how = {"arch": f"sudo pacman -S {arch}", "debian": f"sudo apt install {deb}"}.get(kind, f"install {program}")
            missing.append(f"{program}: {how}")
    if not (REPO / "tools" / "build.sh").is_file():
        missing.append(f"the converters: this tool must sit in the HK3DS repository (or the HK3DS-CIA-Builder "
                       f"download), tools/cia_builder/; {REPO / 'tools' / 'build.sh'} isn't there")
    return missing


def default_jobs() -> int:
    """Rooms converted at once: half the cores, and 2 GB of memory each (README: 1-2 GB)."""
    cores = os.cpu_count() or 2
    try:
        memory = int(re.search(r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text()).group(1)) * 1024
    except (OSError, AttributeError):
        memory = 8 << 30
    return max(1, min(cores // 2, memory // (2 << 30), 8))


def default_hkdata() -> Path:
    """README.md: hkdata next to the repository's folder."""
    return REPO.parent / "hkdata"


# ---- step 1: export ----------------------------------------------------------------------------------------------

def export_complete(hkdata: Path) -> bool:
    return all((hkdata / d).is_dir() and any((hkdata / d).iterdir()) for d in EXPORT_DIRS) and \
        (hkdata / EXPORT_FILE).is_file()


def cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache")
    return Path(base) / "hk3ds"


def find_assetripper(given: Optional[Path] = None) -> Optional[Path]:
    if given:
        given = Path(given).expanduser().resolve()
        return given / ASSETRIPPER_EXE if given.is_dir() else given
    exe = cache_dir() / f"AssetRipper-{ASSETRIPPER_VERSION}" / ASSETRIPPER_EXE
    return exe if exe.is_file() else None


def download_assetripper(log: Log, progress: Progress, stop: threading.Event) -> Path:
    key = (platform.system(), platform.machine().lower().replace("amd64", "x86_64"))
    if key not in ASSETRIPPER_DOWNLOADS:
        raise OSError(f"no AssetRipper download for {key[0]} {key[1]} here: download it yourself "
                      f"(github.com/AssetRipper/AssetRipper/releases) and point the tool at {ASSETRIPPER_EXE}")
    file, digest = ASSETRIPPER_DOWNLOADS[key]
    url = ASSETRIPPER_URL.format(version=ASSETRIPPER_VERSION, file=file)
    target = cache_dir() / f"AssetRipper-{ASSETRIPPER_VERSION}"
    archive = cache_dir() / file
    archive.parent.mkdir(parents=True, exist_ok=True)
    log(f"Downloading AssetRipper {ASSETRIPPER_VERSION} ({url})")
    sha = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=60) as response, open(archive, "wb") as out:
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        while True:
            if stop.is_set():
                raise Stopped()
            block = response.read(1 << 20)
            if not block:
                break
            out.write(block)
            sha.update(block)
            done += len(block)
            progress("export", f"Downloading AssetRipper: {builder.mb(done)}", done / total * 0.05 if total else -1)
    if sha.hexdigest() != digest:
        archive.unlink()
        raise OSError(f"the AssetRipper download doesn't match its checksum (sha256 {sha.hexdigest()})")
    if target.exists():
        shutil.rmtree(target)
    with tarfile.open(archive) as tar:
        if sys.version_info >= (3, 12):
            tar.extractall(target, filter="data")
        else:
            for member in tar.getmembers():
                if member.name.startswith(("/", "..")) or ".." in Path(member.name).parts:
                    raise OSError(f"unexpected path in the AssetRipper archive: {member.name}")
            tar.extractall(target)
    archive.unlink()
    exe = target / ASSETRIPPER_EXE
    exe.chmod(0o755)
    return exe


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def post(port: int, path: str, fields: dict) -> int:
    """One AssetRipper command: it answers when the work is done (minutes for a load or an export)."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=None)
    body = urllib.parse.urlencode(fields)
    connection.request("POST", path, body, {"Content-Type": "application/x-www-form-urlencoded"})
    status = connection.getresponse().status
    connection.close()
    return status


def find_texture_dir(primary: Path) -> Path:
    """The primary content export's Texture2D folder (the one with the most .png files, shallowest first)."""
    best, best_count = None, -1
    for folder in sorted(primary.rglob("Texture2D"), key=lambda p: len(p.parts)):
        if folder.is_dir():
            count = sum(1 for _ in folder.glob("*.png"))
            if count > best_count:
                best, best_count = folder, count
    if best is None or best_count <= 0:
        raise RuntimeError(f"the primary content export in {primary} has no Texture2D folder of .png files")
    return best


def export(game: Game, hkdata: Path, assetripper: Path, log: Log, progress: Progress, stop: threading.Event) -> None:
    hkdata.mkdir(parents=True, exist_ok=True)
    temp = hkdata / ".export"
    if temp.exists():
        shutil.rmtree(temp)
    temp.mkdir()
    need = game.size * 3
    free = shutil.disk_usage(hkdata).free
    if need > free:
        raise OSError(f"not enough space for the export in {hkdata}: about {builder.mb(need)} needed, "
                      f"{builder.mb(free)} free (the conversion needs about 15 GB more after it)")
    port = free_port()
    command = [str(assetripper), "--port", str(port), "--headless", "--log-path", str(temp / "assetripper.log")]
    log(f"Starting AssetRipper {ASSETRIPPER_VERSION} (headless, port {port})")
    process = subprocess.Popen(command, cwd=str(temp), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               start_new_session=True)
    lines: List[str] = []

    def read() -> None:
        for raw in process.stdout:
            line = raw.decode("utf-8", "replace").rstrip()
            if line:
                lines.append(line)
                del lines[:-400]
                if re.match(r"(Import|Export|General|Processing) :", line):
                    progress("export", line[:160], -1)

    threading.Thread(target=read, daemon=True).start()

    def watch() -> None:                 # Stop: end AssetRipper, which ends the waiting request
        while process.poll() is None:
            if stop.wait(0.5):
                kill(process)
                return
    threading.Thread(target=watch, daemon=True).start()
    try:
        deadline = time.time() + 120
        while True:
            if stop.is_set():
                raise Stopped()
            if process.poll() is not None:
                raise RuntimeError("AssetRipper stopped while starting:\n" + "\n".join(lines[-15:]))
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    break
            except OSError:
                if time.time() > deadline:
                    raise RuntimeError("AssetRipper didn't start within 2 minutes:\n" + "\n".join(lines[-15:]))
                time.sleep(0.5)
        steps = [("/LoadFolder", game.data, "Loading the game (a few minutes)", 0.05),
                 ("/Export/UnityProject", temp / "unity", "Exporting the Unity project (the longest part)", 0.35),
                 ("/Export/PrimaryContent", temp / "primary", "Exporting the textures (primary content)", 0.80)]
        for path, target, message, fraction in steps:
            log(message + "...")
            progress("export", message, fraction)
            started = time.time()
            try:
                status = post(port, path, {"Path": str(target)})
            except (OSError, http.client.HTTPException) as error:
                if stop.is_set():
                    raise Stopped()
                raise RuntimeError(f"AssetRipper {path} failed: {error}\n" + "\n".join(lines[-15:]))
            if stop.is_set():
                raise Stopped()
            if status >= 400:
                raise RuntimeError(f"AssetRipper {path} answered {status}:\n" + "\n".join(lines[-15:]))
            if path == "/LoadFolder" and any("could not find any valid assets" in line for line in lines):
                raise RuntimeError(f"AssetRipper found no assets in {game.data}")
            log(f"  done in {format_time(time.time() - started)}")
    finally:
        kill(process)

    log("Laying out the export in " + str(hkdata))
    progress("export", "Laying out the export", 0.97)
    assets = temp / "unity" / "ExportedProject" / "Assets"
    if not (assets / "Scenes").is_dir():
        raise RuntimeError(f"the Unity project export has no Assets/Scenes ({assets}): see {temp / 'assetripper.log'}")
    textures = find_texture_dir(temp / "primary")
    for old in ("ex", "Assembly-CSharp", "hs", "lookups", EXPORT_MARK):
        target = hkdata / old
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
    os.replace(assets, hkdata / "ex")
    scripts = hkdata / "ex" / "Scripts" / "Assembly-CSharp"
    if not scripts.is_dir():
        raise RuntimeError("the Unity project export has no Scripts/Assembly-CSharp (the game's scripts)")
    shutil.copytree(scripts, hkdata / "Assembly-CSharp")
    (hkdata / "hs").mkdir()
    os.replace(textures, hkdata / "hs" / "Texture2D")
    if (temp / "assetripper.log").exists():
        shutil.copy2(temp / "assetripper.log", hkdata / "assetripper.log")
    shutil.rmtree(temp)
    if not export_complete(hkdata):
        missing = [d for d in EXPORT_DIRS + [EXPORT_FILE] if not (hkdata / d).exists()]
        raise RuntimeError("the export lacks " + ", ".join(missing))
    (hkdata / EXPORT_MARK).write_text(json.dumps({
        "game": str(game.data), "platform": game.platform, "assetripper": ASSETRIPPER_VERSION,
        "date": time.strftime("%Y-%m-%d %H:%M")}, indent=1))
    progress("export", "Export done", 1.0)


def kill(process: subprocess.Popen) -> None:
    if process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(10)
        except (OSError, subprocess.TimeoutExpired):
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except OSError:
                pass


# ---- step 2: convert -----------------------------------------------------------------------------------------------

def format_time(seconds: float) -> str:
    seconds = int(seconds)
    if seconds >= 3600:
        return f"{seconds // 3600} h {seconds % 3600 // 60:02d} min"
    if seconds >= 60:
        return f"{seconds // 60} min {seconds % 60:02d} s"
    return f"{seconds} s"


class BuildProgress:
    """Follows tools/build.sh's output: '== step', '== step (done before)', '\\r  n/total  Room' and 'FAILED'."""

    def __init__(self, hd: bool):
        self.steps = STD_STEPS + (HD_STEPS if hd else [])
        self.total = sum(STEP_WEIGHTS[s] for s in self.steps)
        self.done = 0.0
        self.step: Optional[str] = None
        self.step_started = time.time()
        self.fraction_in_step = 0.0

    def line(self, text: str) -> Optional[str]:
        """Returns a message to show, or None."""
        match = re.match(r"== (\w+)( \(done before\))?$", text)
        if match and match.group(1) in STEP_WEIGHTS:
            self.finish_step()
            self.step, self.fraction_in_step, self.step_started = match.group(1), 0.0, time.time()
            name = STEP_NAMES[self.step]
            if match.group(2):
                self.finish_step()
                return f"{name}: done before" if name else ""
            return name
        match = re.match(r"\s*(\d+)/(\d+)\s+(.*?)\s*$", text)
        if match and self.step:
            n, total, room = int(match.group(1)), int(match.group(2)), match.group(3)
            self.fraction_in_step = n / max(total, 1)
            eta = ""
            if 0 < n < total and time.time() - self.step_started > 20:
                rate = (time.time() - self.step_started) / n
                eta = f", about {format_time(rate * (total - n))} left in this step"
            return f"{STEP_NAMES[self.step] or self.step}: room {n}/{total} {room}{eta}"
        return None

    def finish_step(self) -> None:
        if self.step:
            self.done += STEP_WEIGHTS[self.step]
            self.step, self.fraction_in_step = None, 0.0

    @property
    def fraction(self) -> float:
        current = STEP_WEIGHTS[self.step] * self.fraction_in_step if self.step else 0
        return min(1.0, (self.done + current) / max(self.total, 1))


def convert(hkdata: Path, hd: bool, jobs: int, again: bool, log: Log, progress: Progress,
            stop: threading.Event) -> None:
    command = ["bash", str(REPO / "tools" / "build.sh"), "--no-compile", "--jobs", str(jobs)]
    if hd:
        command.append("--hd")
    if again:
        command += ["--from", "index"]       # a new export: AssetRipper's ids changed, so everything is redone
    env = dict(os.environ, HKDATA=str(hkdata), PYTHON=sys.executable, PYTHONUNBUFFERED="1")
    log("Running " + " ".join(command[1:]))
    process = subprocess.Popen(command, cwd=str(REPO), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               start_new_session=True)
    tracker = BuildProgress(hd)
    tail: List[str] = []
    buffer = b""
    last_shown = 0.0
    try:
        while True:
            if stop.is_set():
                kill(process)
                raise Stopped()
            chunk = process.stdout.read1(4096) if hasattr(process.stdout, "read1") else process.stdout.read(1)
            if not chunk:
                break
            buffer += chunk
            parts = re.split(rb"[\r\n]", buffer)
            buffer = parts.pop()
            for raw in parts:
                text = raw.decode("utf-8", "replace").rstrip()
                if not text.strip():
                    continue
                tail.append(text)
                del tail[:-60]
                message = tracker.line(text)
                is_room = message is not None and ": room " in message
                if message is not None and not is_room:
                    if message:                 # (the compile steps: --no-compile skips them, not shown)
                        log(message)
                elif not is_room and not re.match(r"\s*\d+/\d+", text) and "--no-compile" not in text:
                    log("  " + text.strip())
                if message and (not is_room or time.time() - last_shown > 0.3):
                    progress("convert", message, tracker.fraction)
                    last_shown = time.time()
        code = process.wait()
    finally:
        kill(process)
    if code != 0:
        failed = next((t for t in reversed(tail) if t.startswith("FAILED")), None)
        lines = [t for t in tail if not re.match(r"\s*\d+/\d+\s", t)][-18:]
        raise RuntimeError((failed or f"tools/build.sh stopped (exit code {code})") + "\n" + "\n".join(lines)
                           + "\nFix that and press Start again: it carries on from there.")
    progress("convert", "Conversion done", 1.0)


# ---- everything ------------------------------------------------------------------------------------------------

@dataclass
class Plan:
    game: Path
    editions: List[str]               # "std", "hd"
    out: Path
    hkdata: Path
    jobs: int
    kit: Path
    assetripper: Optional[Path] = None
    export_again: bool = False


def run(plan: Plan, log: Log, progress: Progress, stop: threading.Event) -> List[Path]:
    started = time.time()
    if not plan.editions:
        raise ValueError("pick at least one CIA to build")
    missing = missing_requirements()
    if missing:
        raise RuntimeError("Missing for the conversion:\n  " + "\n  ".join(missing))
    kits = {}
    for edition in plan.editions:               # before hours of work: is the code there for each CIA?
        kits[edition] = builder.find_kit(plan.kit, edition)
        if not kits[edition].ok:
            raise RuntimeError(f"the code for the {builder.EDITIONS[edition].name.split(' (')[0]} CIA: "
                               + "; ".join(kits[edition].problems))
    game = find_game(plan.game)
    log(describe_game(game))
    hkdata = Path(plan.hkdata).expanduser().resolve()
    again = plan.export_again or not export_complete(hkdata)
    if again:
        exe = find_assetripper(plan.assetripper)
        if exe is None or not exe.is_file():
            exe = download_assetripper(log, progress, stop)
        export(game, hkdata, exe, log, progress, stop)
    else:
        mark = hkdata / EXPORT_MARK
        source = json.loads(mark.read_text()).get("game") if mark.is_file() else None
        log(f"Export: already in {hkdata}" + (f" (from {source})" if source else "") + ", kept")
        if source and Path(source) != game.data:
            log(f"  note: that export came from {source}, not {game.data}; tick 'Export again' to redo it")
        progress("export", "Export: done before", 1.0)
    convert(hkdata, "hd" in plan.editions, plan.jobs, again, log, progress, stop)
    made = []
    for index, edition in enumerate(plan.editions):
        if stop.is_set():
            raise Stopped()
        ed = builder.EDITIONS[edition]
        data = builder.inspect_data(REPO / ed.romfs)
        if not data.ok:
            raise RuntimeError(f"{ed.romfs}/ after the conversion: " + "; ".join(data.problems))
        kit = builder.find_kit(plan.kit, edition)
        for warning in builder.compare(data, kit)[1]:
            log("Warning: " + warning)
        log(f"Building the {ed.name.split(' (')[0]} CIA")

        def cia_progress(message: str, fraction: float, base=index, count=len(plan.editions)) -> None:
            overall = (base + max(fraction, 0)) / count if fraction >= 0 else -1
            progress("cia", message, overall)
            if fraction < 0 or fraction >= 1:
                log(message)
        made.append(builder.build_cia(data, kit, Path(plan.out) / ed.cia, cia_progress))
    progress("cia", "All done", 1.0)
    log(f"Finished in {format_time(time.time() - started)}.")
    return made


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--game", required=True, type=Path, help="the Hollow Knight install folder")
    parser.add_argument("--std", action="store_true", help="build the Standard CIA (every 3DS and 2DS)")
    parser.add_argument("--hd", action="store_true", help="build the HD CIA (New 3DS family)")
    parser.add_argument("--out", type=Path, default=Path.cwd(), help="where the CIAs go (default: here)")
    parser.add_argument("--hkdata", type=Path, default=default_hkdata(), help="the export folder (default: %(default)s)")
    parser.add_argument("--jobs", type=int, default=default_jobs(), help="rooms converted at once (default: %(default)s)")
    parser.add_argument("--kit", type=Path, default=builder.default_kit(), help="the code (default: %(default)s)")
    parser.add_argument("--assetripper", type=Path, help=f"your own {ASSETRIPPER_EXE} (default: downloaded)")
    parser.add_argument("--export-again", action="store_true", help="export the game again even if hkdata has it")
    args = parser.parse_args(argv)
    editions = [e for e, on in (("std", args.std), ("hd", args.hd)) if on] or ["std"]
    stop = threading.Event()
    last = [""]

    def progress(stage: str, message: str, fraction: float) -> None:
        if message != last[0] and ": room " in message:
            print(f"\r{fraction * 100:5.1f}% {message[:110]:<110}", end="", flush=True)
        last[0] = message

    def log(line: str) -> None:
        print("\r" + line, flush=True)

    plan = Plan(game=args.game, editions=editions, out=args.out, hkdata=args.hkdata, jobs=max(1, args.jobs),
                kit=args.kit, assetripper=args.assetripper, export_again=args.export_again)
    try:
        for path in run(plan, log, progress, stop):
            print(f"CIA: {path}")
        return 0
    except KeyboardInterrupt:
        print("\nStopped: run the same command again to carry on.")
        return 130
    except (OSError, RuntimeError, ValueError) as error:
        print(f"\nerror: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
