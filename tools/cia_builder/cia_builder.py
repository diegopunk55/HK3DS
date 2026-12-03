#!/usr/bin/env python3
"""HK3DS CIA Builder: one standalone CIA with the game data inside.

Since v1.1 the game comes in two parts, a small CIA (the code) and the game data file on the SD card
(SD:/3ds/hk3ds/hk3ds_std.romfs, or hk3ds_hd.romfs for HD). This tool puts the two back together: it takes the game
data you converted with tools/build.sh, either

  * the data file (hk3ds_std.romfs / hk3ds_hd.romfs, made by `make data`), or
  * the romfs/ (romfs_hd/) folder it was made from,

and builds one CIA that holds the code and the data, like `make FULL=1 cia`, without devkitPro. Install it with FBI
and nothing else has to go on the SD card. The game opens SD:/3ds/hk3ds/<data file> first and its own RomFS second
(source/main.c, data_mount), so delete the data file from the SD card if you want the CIA's copy to be used.

Command line (the window, cia_builder_gui.py, starts from the PC game instead: convert.py, then this):
  python3 cia_builder.py --data hk3ds_std.romfs --check
  python3 cia_builder.py --data hk3ds_std.romfs --cia hk3ds-standalone.cia
  python3 cia_builder.py --data ../../romfs_hd --edition hd --cia hk3ds_hd-standalone.cia

The code, the CIA's settings, icon and banner come from a kit: the HK3DS-CIA-Builder download (kit/ next to this
file) or, inside the repository, your own build (hk3ds.elf, cia/hk3ds.rsf, build/icon.icn ... after `make cia`).

Python 3.8 or later, no other packages. The CIA holds your copy of Hollow Knight: it's for your console only.
"""

import argparse
import os
import platform
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

Progress = Callable[[str, float], None]   # message, fraction done (0..1, or -1: unknown)

TOOL_DIR = Path(__file__).resolve().parent
FAT32_MAX = (1 << 32) - 1                 # the SD card's largest file
NONE32 = 0xFFFFFFFF                       # an empty RomFS link
CHECK_FILE = "gfx/ui.spr"                 # the file the game looks for to accept its data (main.c)


@dataclass(frozen=True)
class Edition:
    key: str
    name: str
    elf: str           # in the repository and in the kit
    rsf: str           # cia/<rsf> in the repository
    build: str         # the repository's build folder: icon.icn and banner.bnr after `make cia`
    datafile: str      # the SD card's data file (version.h, HK3DS_DATAFILE)
    romfs: str         # the converted folder in the repository
    cia: str           # suggested output name


EDITIONS: Dict[str, Edition] = {
    "std": Edition("std", "Standard (every 3DS and 2DS)", "hk3ds.elf", "hk3ds.rsf", "build",
                   "hk3ds_std.romfs", "romfs", "hk3ds-standalone.cia"),
    "hd": Edition("hd", "HD (New 3DS, New 3DS XL, New 2DS XL)", "hk3ds_hd.elf", "hk3ds_hd.rsf", "build_hd",
                  "hk3ds_hd.romfs", "romfs_hd", "hk3ds_hd-standalone.cia"),
}


def mb(size: int) -> str:
    return f"{size / 2**30:.2f} GB" if size >= 2**30 else f"{size / 2**20:.1f} MB"


def version_key(text: str) -> Tuple:
    return tuple(int(part) if part.isdigit() else part for part in re.split(r"[.\-]", text.strip().lstrip("v")))


# ---- RomFS level 3 (what mkromfs3ds writes, and the inside of a CIA's RomFS) ---------------------------------------

@dataclass
class RomFile:
    path: str          # posix, relative to the RomFS root
    offset: int        # of its data, in the file being read
    size: int


def read_romfs_level3(read: Callable[[int, int], bytes], base: int, limit: int) -> List[RomFile]:
    """Every file of a RomFS level 3 that starts at `base`; `limit` is where the readable data ends.
    Raises ValueError for anything that isn't a well-formed RomFS."""
    header = read(base, 0x28)
    if len(header) < 0x28:
        raise ValueError("too short to be a RomFS")
    values = struct.unpack_from("<10I", header, 0)
    header_size, _, _, dir_off, dir_size, _, _, file_off, file_size, data_off = values
    if header_size != 0x28:
        raise ValueError("not a RomFS image (its header size is not 0x28)")
    for offset, size in ((dir_off, dir_size), (file_off, file_size)):
        if offset + size > limit - base or size > 64 << 20:
            raise ValueError("not a RomFS image (its tables lie outside the file)")
    dirs = read(base + dir_off, dir_size)
    files = read(base + file_off, file_size)
    out: List[RomFile] = []
    seen = set()

    def name(table: bytes, entry: int, at: int) -> str:
        length = struct.unpack_from("<I", table, entry + at - 4)[0]
        return table[entry + at:entry + at + length].decode("utf-16-le")

    def walk(entry: int, prefix: str, depth: int) -> None:
        if depth > 64 or entry in seen:
            raise ValueError("RomFS directory table loops")
        seen.add(entry)
        _, _, child, first_file, _, _ = struct.unpack_from("<6I", dirs, entry)
        current = first_file
        while current != NONE32:
            if current + 0x20 > len(files):
                raise ValueError("RomFS file table is cut short")
            _, sibling, offset, size, _, _ = struct.unpack_from("<IIQQII", files, current)
            path = prefix + name(files, current, 0x20)
            start = base + data_off + offset
            if start + size > limit:
                raise ValueError(f"RomFS file {path} lies outside the image (cut short?)")
            out.append(RomFile(path, start, size))
            current = sibling
        current = child
        while current != NONE32:
            if current + 0x18 > len(dirs):
                raise ValueError("RomFS directory table is cut short")
            walk(current, prefix + name(dirs, current, 0x18) + "/", depth + 1)
            current = struct.unpack_from("<I", dirs, current + 4)[0]

    walk(0, "", 0)
    return out


# ---- the game data ---------------------------------------------------------------------------------------------

@dataclass
class Data:
    path: Path
    kind: str                         # "folder" or "image"
    files: List[RomFile] = field(default_factory=list)   # offset unused for a folder
    size: int = 0
    version: Optional[str] = None     # text/version.txt
    edition: Optional[str] = None     # a guess from the name: "std", "hd" or None
    problems: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems and bool(self.files)


def inspect_data(path: Path) -> Data:
    path = Path(path).expanduser()
    if not path.exists():
        raise FileNotFoundError(f"no file or folder {path}")
    path = path.resolve()
    if path.is_dir():
        data = Data(path=path, kind="folder")
        # the repository's folder instead of its romfs/: point at the converted data inside it
        if not (path / CHECK_FILE).is_file():
            for sub in ("romfs", "romfs_hd"):
                if (path / sub / CHECK_FILE).is_file():
                    data.problems.append(f"this is the repository: pick its {sub}/ folder, or the .romfs data file")
                    return data
        for dirpath, dirnames, filenames in os.walk(path):
            dirnames.sort()
            for filename in sorted(filenames):
                full = Path(dirpath, filename)
                size = full.stat().st_size
                data.files.append(RomFile(full.relative_to(path).as_posix(), 0, size))
                data.size += size
        lower = path.name.lower()
        data.edition = "hd" if lower.endswith("_hd") or lower == "romfs_hd" else "std" if lower == "romfs" else None
        version_file = path / "text" / "version.txt"
        if version_file.is_file():
            words = version_file.read_text(encoding="utf-8", errors="replace").split()
            data.version = words[0] if words else None
    else:
        data = Data(path=path, kind="image")
        total = path.stat().st_size
        with open(path, "rb") as image:
            def read(offset: int, count: int) -> bytes:
                image.seek(offset)
                return image.read(count)
            try:
                data.files = read_romfs_level3(read, 0, total)
            except (ValueError, struct.error, UnicodeDecodeError) as error:
                data.problems.append(f"not a game data file: {error}")
                return data
            data.size = sum(f.size for f in data.files)
            version = next((f for f in data.files if f.path == "text/version.txt"), None)
            if version and version.size < 64:
                words = read(version.offset, version.size).decode("utf-8", "replace").split()
                data.version = words[0] if words else None
        lower = path.name.lower()
        data.edition = "hd" if "_hd" in lower else "std" if "_std" in lower else None
    if not data.files:
        data.problems.append("it holds no files")
    elif not any(f.path == CHECK_FILE for f in data.files):
        data.problems.append(f"it has no {CHECK_FILE}: not converted Hollow Knight data (or the conversion didn't "
                             f"finish: tools/build.sh)")
    return data


def describe_data(data: Data) -> str:
    what = "data file" if data.kind == "image" else "folder"
    lines = [f"Game data:  {data.path} ({what})"]
    if data.files:
        lines.append(f"            {len(data.files)} files, {mb(data.size)}"
                     + (f", version {data.version}" if data.version else ", no text/version.txt"))
    if data.edition:
        lines.append(f"            looks like the {EDITIONS[data.edition].name.split(' (')[0]} version (by its name)")
    for problem in data.problems:
        lines.append(f"Problem:    {problem}")
    return "\n".join(lines)


# ---- the kit: code, settings, icon, banner, makerom ------------------------------------------------------------

@dataclass
class Kit:
    root: Path
    layout: str                       # "kit" (the download) or "repository" (your own build)
    edition: Edition
    elf: Path
    rsf: Path
    icon: Path
    banner: Path
    makerom: Optional[Path]
    elf_edition: Optional[str] = None
    elf_version: Optional[str] = None
    commit: Optional[str] = None      # kit/VERSION
    problems: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def is_repository(path: Path) -> bool:
    return (path / "Makefile").is_file() and (path / "source" / "main.c").is_file()


def default_kit() -> Path:
    """kit/ next to this file (the download); else the repository this file is in (tools/cia_builder/)."""
    kit = TOOL_DIR / "kit"
    if kit.is_dir():
        return kit
    repository = TOOL_DIR.parent.parent
    return repository if is_repository(repository) else kit


def find_makerom(kit_root: Optional[Path]) -> Optional[Path]:
    system, machine = platform.system(), platform.machine().lower()
    names = []
    if kit_root is not None:
        if system == "Windows":
            names.append(kit_root / "bin" / "windows-x86_64" / "makerom.exe")
        elif system == "Linux" and machine in ("x86_64", "amd64"):
            names.append(kit_root / "bin" / "linux-x86_64" / "makerom")
    found = shutil.which("makerom")
    if found:
        names.append(Path(found))
    for devkitpro in filter(None, (os.environ.get("DEVKITPRO"), "/opt/devkitpro")):
        names.append(Path(devkitpro) / "tools" / "bin" / ("makerom.exe" if system == "Windows" else "makerom"))
    return next((name for name in names if name.is_file()), None)


def inspect_elf(path: Path) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """(edition, version, problem) of a game ELF, from the text the game prints (main.c) and its data file name."""
    blob = path.read_bytes()
    if blob[:4] != b"\x7fELF" or blob[4] != 1 or struct.unpack_from("<H", blob, 18)[0] != 40:
        return None, None, f"{path.name} is not a 3DS program (32-bit ARM ELF)"
    hd = b"hk3ds_hd.romfs" in blob
    std = b"hk3ds_std.romfs" in blob
    edition = "hd" if hd and not std else "std" if std and not hd else None
    match = re.search(rb"Hollow Knight 3DS(?: HD)? v([0-9][0-9A-Za-z.\-]*)", blob)
    version = match.group(1).decode() if match else None
    if edition is None:
        return None, version, f"{path.name} doesn't look like an HK3DS build (no data file name in it)"
    return edition, version, None


def find_kit(root: Path, edition: str) -> Kit:
    root = Path(root).expanduser().resolve()
    ed = EDITIONS[edition]
    if is_repository(root):
        build = root / ed.build
        kit = Kit(root=root, layout="repository", edition=ed, elf=root / ed.elf, rsf=root / "cia" / ed.rsf,
                  icon=build / "icon.icn", banner=build / "banner.bnr", makerom=find_makerom(None))
        make = "make" if edition == "std" else "make HD=1"
        if not kit.elf.is_file():
            kit.problems.append(f"no {ed.elf}: build the code first ({make}, or tools/build.sh)")
        if not kit.rsf.is_file():
            kit.problems.append(f"no cia/{ed.rsf}")
        if not kit.icon.is_file() or not kit.banner.is_file():
            kit.notes.append(f"no {ed.build}/icon.icn or banner.bnr ({make} cia makes them): "
                             "the CIA gets no HOME Menu icon or banner")
    else:
        folder = root / edition
        kit = Kit(root=root, layout="kit", edition=ed, elf=folder / ed.elf, rsf=folder / ed.rsf,
                  icon=folder / "icon.icn", banner=folder / "banner.bnr", makerom=find_makerom(root))
        if not root.is_dir():
            kit.problems.append(f"no kit folder {root}")
        else:
            missing = [p.relative_to(root).as_posix() for p in (kit.elf, kit.rsf, kit.icon, kit.banner) if not p.is_file()]
            if missing:
                kit.problems.append("the kit lacks " + ", ".join(missing))
        commit = root / "VERSION"
        if commit.is_file():
            kit.commit = commit.read_text(encoding="utf-8", errors="replace").strip()[:12] or None
    if kit.makerom is None:
        kit.problems.append("no makerom: the kit download has one; else put makerom on the PATH "
                            "(Project_CTR releases, or devkitPro's /opt/devkitpro/tools/bin)")
    if kit.elf.is_file():
        kit.elf_edition, kit.elf_version, problem = inspect_elf(kit.elf)
        if problem:
            kit.problems.append(problem)
        elif kit.elf_edition != edition:
            kit.problems.append(f"{kit.elf.name} is the {EDITIONS[kit.elf_edition].name.split(' (')[0]} build, "
                                f"not the {ed.name.split(' (')[0]} one")
    if kit.rsf.is_file() and "$(ROMFS_DIR)" not in kit.rsf.read_text(encoding="utf-8", errors="replace"):
        kit.problems.append(f"{kit.rsf.name} has no RomFs RootPath $(ROMFS_DIR)")
    return kit


def describe_kit(kit: Kit) -> str:
    where = "the CIA Builder kit" if kit.layout == "kit" else "your build in the repository"
    lines = [f"Code:       {where}, {kit.root}"]
    if kit.elf.is_file():
        version = f"v{kit.elf_version}" if kit.elf_version else "unknown version"
        lines.append(f"            {kit.elf.name}, {version}" + (f" (commit {kit.commit})" if kit.commit else ""))
    if kit.makerom:
        lines.append(f"makerom:    {kit.makerom}")
    for note in kit.notes:
        lines.append(f"Note:       {note}")
    for problem in kit.problems:
        lines.append(f"Problem:    {problem}")
    return "\n".join(lines)


def compare(data: Data, kit: Kit) -> Tuple[List[str], List[str]]:
    """(errors, warnings) for building this data with this code."""
    errors, warnings = [], []
    if data.edition and data.edition != kit.edition.key:
        warnings.append(f"the data looks like the {EDITIONS[data.edition].name.split(' (')[0]} version and the code "
                        f"is the {kit.edition.name.split(' (')[0]} one: check the edition")
    if data.version and kit.elf_version and data.version != kit.elf_version:
        try:
            newer = version_key(data.version) > version_key(kit.elf_version)
        except TypeError:
            newer = False
        if newer:
            warnings.append(f"the data is v{data.version} and the code the older v{kit.elf_version}: the game will "
                            f"say so on its title screen; use the code from the same release")
        else:
            warnings.append(f"the data is v{data.version} and the code v{kit.elf_version}: fine if you keep that "
                            f"update's files in SD:/3ds/hk3ds/patch/ (or convert the data again)")
    if data.size > FAT32_MAX - (16 << 20):
        warnings.append(f"the CIA will be over 4 GB ({mb(data.size)} of data): it can't be copied to the SD card, "
                        f"only installed over the network (FBI's remote install)")
    return errors, warnings


# ---- building --------------------------------------------------------------------------------------------------

def stage(data: Data, romfs: Path, progress: Progress) -> None:
    """The CIA's RomFS folder: hard links from a folder where the file system allows (copies otherwise), or the files
    of a data file written out."""
    done = 0
    if data.kind == "folder":
        for index, item in enumerate(data.files):
            source, destination = data.path / item.path, romfs / item.path
            destination.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(source, destination)
            except OSError:
                shutil.copyfile(source, destination)
            done += item.size
            if index % 200 == 0 or index == len(data.files) - 1:
                progress(f"Preparing {item.path}", 0.5 * done / max(data.size, 1))
        return
    with open(data.path, "rb") as image:
        for index, item in enumerate(data.files):
            destination = romfs / item.path
            destination.parent.mkdir(parents=True, exist_ok=True)
            image.seek(item.offset)
            left = item.size
            with open(destination, "wb") as out:
                while left:
                    block = image.read(min(left, 4 << 20))
                    if not block:
                        raise OSError(f"{data.path} ends inside {item.path}")
                    out.write(block)
                    left -= len(block)
            done += item.size
            if index % 200 == 0 or index == len(data.files) - 1:
                progress(f"Unpacking {item.path}", 0.5 * done / max(data.size, 1))


def run_makerom(kit: Kit, temp: Path) -> Path:
    """makerom in `temp`, which holds romfs/; every path it sees is relative to it (no spaces, no accents: a
    Windows user folder like C:/Users/Diego Pérez can't trip it). Returns temp/out.cia."""
    tool = kit.makerom
    if os.name != "nt":
        try:
            tool.chmod(tool.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        except OSError:
            pass
    shutil.copyfile(kit.elf, temp / "code.elf")
    shutil.copyfile(kit.rsf, temp / "settings.rsf")
    command = [str(tool), "-f", "cia", "-o", "out.cia", "-target", "t", "-exefslogo",
               "-elf", "code.elf", "-rsf", "settings.rsf", "-DROMFS_DIR=romfs"]
    if kit.icon.is_file() and kit.banner.is_file():
        shutil.copyfile(kit.icon, temp / "icon.icn")
        shutil.copyfile(kit.banner, temp / "banner.bnr")
        command += ["-icon", "icon.icn", "-banner", "banner.bnr"]
    output = temp / "out.cia"
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            errors="replace", cwd=str(temp))
    if result.returncode != 0 or not output.is_file():
        message = result.stdout.strip() or f"exit code {result.returncode}"
        if result.returncode < 0 or "alloc" in message.lower():
            message += "\n(makerom builds the whole CIA in memory: it needs about as much free RAM as the data's size)"
        raise RuntimeError("makerom failed:\n" + message)
    return output


def verify_cia(path: Path, staged: Path, data: Data) -> int:
    """Reads the RomFS back out of the CIA and checks every file against the staged folder (sizes; contents of the
    small files). Returns the number of files."""
    with open(path, "rb") as cia:
        def read(offset: int, count: int) -> bytes:
            cia.seek(offset)
            return cia.read(count)
        header = read(0, 0x20)
        header_size, _, _, cert, ticket, tmd = struct.unpack_from("<IHHIII", header, 0)
        if header_size != 0x2020:
            raise RuntimeError("the output is not a CIA")

        def align(value: int, to: int = 64) -> int:
            return (value + to - 1) // to * to
        ncch = align(header_size) + align(cert) + align(ticket) + align(tmd)
        head = read(ncch, 0x200)
        if head[0x100:0x104] != b"NCCH":
            raise RuntimeError("the CIA's content is not an NCCH")
        if not head[0x18F] & 4:
            raise RuntimeError("the CIA's content is encrypted")
        romfs_off, romfs_size = (v * 0x200 for v in struct.unpack_from("<II", head, 0x1B0))
        if not romfs_size:
            raise RuntimeError("the CIA has no RomFS: the game data didn't go in")
        ivfc = read(ncch + romfs_off, 0x60)
        if ivfc[:4] != b"IVFC":
            raise RuntimeError("the CIA's RomFS has no IVFC header")
        master = struct.unpack_from("<I", ivfc, 0x08)[0]
        block = 1 << struct.unpack_from("<I", ivfc, 0x4C)[0]
        level3 = ncch + romfs_off + align(0x60 + master, block)
        files = read_romfs_level3(read, level3, ncch + romfs_off + romfs_size)
        inside = {f.path: f for f in files}
        for item in data.files:
            got = inside.get(item.path)
            if got is None:
                raise RuntimeError(f"the CIA lacks {item.path}")
            if got.size != item.size:
                raise RuntimeError(f"{item.path} is {got.size} bytes in the CIA, {item.size} in the data")
            if item.size <= 1 << 20 or item.path == CHECK_FILE:
                if read(got.offset, got.size) != (staged / item.path).read_bytes():
                    raise RuntimeError(f"{item.path} differs in the CIA")
        return len(files)


def build_cia(data: Data, kit: Kit, output: Path, progress: Progress, work: Optional[Path] = None) -> Path:
    if not data.ok:
        raise ValueError("the game data can't be used: " + "; ".join(data.problems))
    if not kit.ok:
        raise ValueError("the code can't be used: " + "; ".join(kit.problems))
    errors, _ = compare(data, kit)
    if errors:
        raise ValueError("; ".join(errors))
    output = Path(output).expanduser().resolve()
    if output.suffix.lower() != ".cia":
        output = output.with_suffix(".cia")
    output.parent.mkdir(parents=True, exist_ok=True)
    # Temporary files go next to the CIA by default: /tmp is often in memory (tmpfs), and the data is gigabytes.
    work = Path(work).expanduser().resolve() if work else output.parent
    work.mkdir(parents=True, exist_ok=True)
    same_drive = os.stat(work).st_dev == os.stat(output.parent).st_dev
    linked = data.kind == "folder" and os.stat(data.path).st_dev == os.stat(work).st_dev
    cia_size = data.size + (8 << 20)
    need = [(work, (0 if linked else data.size) + cia_size)]      # the staged files and the CIA, made there
    if not same_drive:
        need.append((output.parent, cia_size))                    # then moved here
    for folder, size in need:
        free = shutil.disk_usage(folder).free
        if size > free:
            raise OSError(f"not enough space in {folder}: about {mb(size)} needed, {mb(free)} free")

    with tempfile.TemporaryDirectory(prefix=".hk3ds-cia-", dir=str(work)) as temp:
        romfs = Path(temp) / "romfs"
        stage(data, romfs, progress)
        version = romfs / "text" / "version.txt"
        if not version.is_file() and kit.elf_version:
            # what `make cia` writes there: lets the game tell code and data versions apart (patch.c)
            version.parent.mkdir(parents=True, exist_ok=True)
            version.write_text(kit.elf_version + "\n", encoding="utf-8")
            data = Data(path=data.path, kind=data.kind, size=data.size, version=data.version, edition=data.edition,
                        files=data.files + [RomFile("text/version.txt", 0, version.stat().st_size)])
        progress(f"Making the CIA with makerom ({mb(data.size)} of game data; this takes a few minutes)...", -1)
        made = run_makerom(kit, Path(temp))
        progress("Checking the CIA against the game data...", -1)
        count = verify_cia(made, romfs, data)
        if output.exists():
            output.unlink()
        shutil.move(str(made), str(output))
    edition = kit.edition
    progress(f"{output} ({mb(output.stat().st_size)}, {count} files inside). Install it with FBI. The game uses "
             f"SD:/3ds/hk3ds/{edition.datafile} instead if that file is there: delete it to free the space.", 1.0)
    return output


# ---- command line ----------------------------------------------------------------------------------------------

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--data", required=True, type=Path,
                        help="the game data: hk3ds_std.romfs / hk3ds_hd.romfs, or the romfs/ (romfs_hd/) folder")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--cia", type=Path, help="build the standalone CIA at this path")
    action.add_argument("--check", action="store_true", help="only check the data and the code")
    parser.add_argument("--edition", choices=sorted(EDITIONS),
                        help="std or hd (default: from the data's name, else std)")
    parser.add_argument("--kit", type=Path, default=None,
                        help="the kit folder, or the repository with your build (default: %s)" % default_kit())
    parser.add_argument("--work", type=Path, help="folder for the temporary files (default: the CIA's folder)")
    args = parser.parse_args(argv)

    def progress(message: str, fraction: float) -> None:
        percent = f"{fraction * 100:5.1f}% " if fraction >= 0 else "       "
        print(f"{percent}{message}", flush=True)

    try:
        data = inspect_data(args.data)
        print(describe_data(data))
        edition = args.edition or data.edition or "std"
        kit = find_kit(args.kit or default_kit(), edition)
        print(f"Edition:    {EDITIONS[edition].name}")
        print(describe_kit(kit))
        errors, warnings = compare(data, kit)
        for warning in warnings:
            print(f"Warning:    {warning}")
        for error in errors:
            print(f"Problem:    {error}")
        if not data.ok or not kit.ok or errors:
            return 1
        if args.check:
            print("Ready to build.")
            return 0
        build_cia(data, kit, args.cia, progress, args.work)
        return 0
    except (OSError, RuntimeError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
