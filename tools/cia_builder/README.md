# HK3DS CIA Builder

Turns **your Hollow Knight PC install** into **standalone 3DS CIAs**: pick the game's folder, tick the versions you
want, press Start. Each CIA holds the game's code and the converted data, so you install it with FBI and nothing else
goes on the SD card.

There is one Hollow Knight for PC. The two CIAs are two 3DS builds of the same conversion:

| CIA | For | Screen |
|---|---|---|
| Standard (`hk3ds-standalone.cia`) | every 3DS and 2DS | 400x240 |
| HD (`hk3ds_hd-standalone.cia`) | New 3DS, New 3DS XL, New 2DS XL | 800x240 wide mode, art at twice the detail |

What it does, in order (the window shows each step):
1. **Export**: downloads [AssetRipper](https://github.com/AssetRipper/AssetRipper) 2.0.0 once (to
   `~/.cache/hk3ds/`, checked against its SHA-256), runs it without its window, and exports the game twice (Unity
   project, primary content), laid out as `hkdata/` the way README.md's "Export the game" does by hand.
2. **Convert**: `tools/build.py --no-compile` (and `--hd` when HD is ticked). This is the part that takes hours: the
   480 rooms. **Stop** any time, or let it fail: the next **Start** carries on where it stopped, rooms already done
   stay done. The export is kept too.
3. **CIA**: packs the converted `romfs/` (`romfs_hd/`) with the game's code into one CIA per ticked version, then
   reads it back and checks every file.

The CIAs hold your copy of Hollow Knight: they're for your console only. Don't share them.

## Use

On Windows or Linux (macOS should work too, untested).

1. Get it, one of two ways:
   - **The download**: HK3DS-CIA-Builder from this repository's Actions (*cia-builder* → a green run → Artifacts).
     It's the repository with the game's code for both versions already built (`tools/cia_builder/kit/`) and
     makerom for Windows and Linux, so you need no devkitPro.
   - **The repository** with your own build: `make` and `make HD=1` (and `make cia` / `make HD=1 cia` for the
     icons and banners), makerom on your PATH or in devkitPro's `tools/bin`.
2. Install what the conversion needs.
   - **Windows**: [Python 3](https://www.python.org/downloads/) (tick "Add python.exe to PATH"; it includes the
     window toolkit); ffmpeg: `winget install Gyan.FFmpeg` in a terminal (or `ffmpeg.exe` in
     `tools/cia_builder/ffmpeg/`); and long paths, once, in PowerShell as administrator (the export's folders go past
     Windows' old 260-character limit):
     ```
     New-ItemProperty -Path HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem -Name LongPathsEnabled -Value 1 -PropertyType DWORD -Force
     ```
     The Python packages: the window has an **Install the missing Python packages** button (pip).
   - **CachyOS / Arch**: `sudo pacman -S tk python-numpy python-pillow python-yaml python-cryptography ffmpeg`
   - **Debian / Ubuntu**: `sudo apt install python3-tk python3-numpy python3-pil python3-yaml python3-cryptography ffmpeg`

   The window lists anything still missing, with the command for your system.
3. Start the window:
   - Windows: double-click `tools/cia_builder/CIA Builder.bat`.
   - Linux: `python3 tools/cia_builder/cia_builder_gui.py`
4. **Hollow Knight (PC)**: the game's folder, the one with `hollow_knight_Data` in it (Steam: Steam → Hollow
   Knight → Manage → Browse local files). The Windows and the Linux copies both work. It must be unmodded: the window
   warns when the Modding API is installed.
5. Tick the CIAs, pick where they go, press **Start**.

Options: the **export folder** (default: `hkdata` next to the repository, as README.md has it), the **code** (the kit
or your build: the window says which version it found), **rooms converted at once** (set from your cores and memory;
each takes 1-2 GB), and **Export the game again** (after a game update: everything is converted again with it).

Then install the CIA with FBI. It has the same title as the small CIA, so it replaces it, and your saves
(`SD:/3ds/hk3ds/`) stay. Delete `SD:/3ds/hk3ds/hk3ds_std.romfs` and `hk3ds_hd.romfs` if they're there: the game reads
that file instead of the CIA's copy (`source/main.c`, `data_mount`). Sound needs `SD:/3ds/dspfirm.cdc`.

Without the window:
```
python tools/cia_builder/convert.py --game "C:/Program Files (x86)/Steam/steamapps/common/Hollow Knight" --std --hd --out C:/3ds
python3 tools/cia_builder/convert.py --game "~/.local/share/Steam/steamapps/common/Hollow Knight" --hd --debug
python3 tools/cia_builder/cia_builder.py --data hk3ds_std.romfs --cia hk3ds-standalone.cia   # data converted already
```
`convert.py --help` lists the options (`--hkdata`, `--jobs`, `--assetripper` for your own copy, `--export-again`,
`--install-packages`). `cia_builder.py` alone packs data you already have, the `hk3ds_std.romfs` / `hk3ds_hd.romfs`
from `make data` or the `romfs/` folder, into a CIA.

## When something fails: the console and the logs

- **Every run writes a session log**, `work/logs/cia-builder-<date>.log`: the system (Windows version, Python and
  its packages, ffmpeg, long paths, free space), the plan, and every line of output with the time: AssetRipper's,
  the build's, and each converter's own (`tool` lines). The error message names it.
- **Console** (a button in the window) shows that log live, in a second window. **Open logs folder** opens
  `work/logs/`, where each step of the conversion also has its own log (`<step>.log`, and `<step>/<room>.log` with
  more rooms at once).
- **`CIA Builder (debug).bat`** (Windows) starts the window from a console that stays open and prints the session
  log as it's written, and anything Python says if the window itself can't start (`--debug` on Linux, from a
  terminal). If the window crashes while starting, the details also go to `cia_builder_error.log` next to the tool.
- To report a problem, send the session log, and the step's log the error names.

## Space, memory and time

- Disk: the export is a few times the game's size, the conversion about 15 GB more (README.md), and each CIA about
  as big as its data: around 1.4 GB for the Standard one and 2.1 GB for HD. Both fit on a FAT32 SD card.
  The CIA's temporary files go next to it, not in `/tmp` (often in memory on Linux).
- Memory: 1-2 GB per room converted at once; and makerom builds a CIA in memory, so about the CIA's size free.
- Time: the export takes minutes, the conversion hours (most of a day on a slow PC; more rooms at once is faster),
  the CIAs a few minutes each. FBI takes a few minutes to install one.

## Updates

A new release of the code: download the new HK3DS-CIA-Builder (or rebuild) and press Start again. Rooms already
converted are kept, so it goes straight to the CIAs unless the release changes the converters (its notes say so:
then convert again with `tools/build.py --from <step>`). The window warns when the code and the data are different
versions.

## What's here

```
CIA Builder.bat, CIA Builder (debug).bat   start the window on Windows (the debug one with a console)
cia_builder_gui.py     the window
convert.py             steps 1-2: AssetRipper, the hkdata layout, tools/build.py, with progress, stop/resume, logs
cia_builder.py         step 3: the CIA from converted data (also on its own, see above)
tests/                 pipeline_test.py: the whole way with stand-ins for the game and the converters (CI runs it)
kit/                   in the download: std/ and hd/ (the ELF, CIA settings, icon, banner), bin/ (makerom), VERSION
```
The conversion itself is `tools/build.py` (`tools/build.sh` runs it), the same on every system; on Windows the
converters run with `tools/winshim/` (UTF-8 text with Linux line ends, paths with '/', as on Linux). AssetRipper's
own log of the export is `hkdata/assetripper.log`.
