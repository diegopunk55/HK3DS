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
2. **Convert**: `tools/build.sh --no-compile` (and `--hd` when HD is ticked). This is the part that takes hours: the
   480 rooms. **Stop** any time, or let it fail: the next **Start** carries on where it stopped, rooms already done
   stay done. The export is kept too.
3. **CIA**: packs the converted `romfs/` (`romfs_hd/`) with the game's code into one CIA per ticked version, then
   reads it back and checks every file.

The CIAs hold your copy of Hollow Knight: they're for your console only. Don't share them.

## Use

On Linux (on Windows: in WSL, which shows the window on Windows 11).

1. Get it, one of two ways:
   - **The download**: HK3DS-CIA-Builder from this repository's Actions (*cia-builder* → a green run → Artifacts).
     It's the repository with the game's code for both versions already built (`tools/cia_builder/kit/`) and
     makerom, so you need no devkitPro.
   - **The repository** with your own build: `make` and `make HD=1` (and `make cia` / `make HD=1 cia` for the
     icons and banners), makerom on your PATH or in devkitPro's `tools/bin`.
2. Install what the conversion needs. CachyOS / Arch:
   ```
   sudo pacman -S tk python-numpy python-pillow python-yaml python-cryptography ffmpeg
   ```
   Debian / Ubuntu: `sudo apt install python3-tk python3-numpy python3-pil python3-yaml python3-cryptography ffmpeg`.
   The window lists anything still missing, with the command for your system.
3. Start the window: `python3 tools/cia_builder/cia_builder_gui.py`
4. **Hollow Knight (PC)**: the game's folder, the one with `hollow_knight_Data` in it (Steam: Steam → Hollow
   Knight → Manage → Browse local files). The Linux and the Windows (Proton) installs both work. It must be
   unmodded: the window warns when the Modding API is installed.
5. Tick the CIAs, pick where they go, press **Start**.

Options: the **export folder** (default: `hkdata` next to the repository, as README.md has it), the **code** (the kit
or your build: the window says which version it found), **rooms converted at once** (set from your cores and memory;
each takes 1-2 GB), and **Export the game again** (after a game update: everything is converted again with it).

Then install the CIA with FBI. It has the same title as the small CIA, so it replaces it, and your saves
(`SD:/3ds/hk3ds/`) stay. Delete `SD:/3ds/hk3ds/hk3ds_std.romfs` and `hk3ds_hd.romfs` if they're there: the game reads
that file instead of the CIA's copy (`source/main.c`, `data_mount`). Sound needs `SD:/3ds/dspfirm.cdc`.

Without the window:
```
python3 tools/cia_builder/convert.py --game "~/.local/share/Steam/steamapps/common/Hollow Knight" --std --hd --out ~/3ds
python3 tools/cia_builder/cia_builder.py --data hk3ds_std.romfs --cia hk3ds-standalone.cia   # data converted already
```
`convert.py --help` lists the options (`--hkdata`, `--jobs`, `--assetripper` for your own copy, `--export-again`).
`cia_builder.py` alone packs data you already have, the `hk3ds_std.romfs` / `hk3ds_hd.romfs` from `make data` or the
`romfs/` folder, into a CIA.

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
then convert again with `tools/build.sh --from <step>`). The window warns when the code and the data are different
versions.

## What's here

```
cia_builder_gui.py     the window
convert.py             steps 1-2: AssetRipper, the hkdata layout, tools/build.sh, with progress and stop/resume
cia_builder.py         step 3: the CIA from converted data (also on its own, see above)
kit/                   in the download: std/ and hd/ (the ELF, CIA settings, icon, banner), bin/ (makerom), VERSION
```
Errors show in a message box and, with the details to copy, in the window's log. If the window itself crashes while
starting, the details go to `cia_builder_error.log` next to the tool. The export's AssetRipper log is
`hkdata/assetripper.log`; the conversion's logs are in `work/logs/`.
