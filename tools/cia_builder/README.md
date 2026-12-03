# HK3DS CIA Builder

Builds **one standalone CIA** with the game's code and your converted game data inside. Install it with FBI and
play: no data file on the SD card, nothing else to copy.

Since v1.1 the game normally comes in two parts: a small CIA (the code) and the game data file on the SD card
(`SD:/3ds/hk3ds/hk3ds_std.romfs`, or `hk3ds_hd.romfs` for HD). This tool puts them back together, like
`make FULL=1 cia`, but without devkitPro, on Windows or Linux.

It doesn't convert the game: that's still `tools/build.sh` (README.md, "Building it"). The data it makes, the
`hk3ds_std.romfs` / `hk3ds_hd.romfs` file or the `romfs/` / `romfs_hd/` folder it came from, is what this tool takes.

The CIA holds your copy of Hollow Knight: it's for your console only. Don't share it.

## Use

1. Get the code, one of two ways:
   - **The kit**: download **HK3DS-CIA-Builder** from a build of this repository (Actions → *cia-builder* → a green
     run → Artifacts) and extract it. It has the code of both versions, makerom for Windows and Linux, and this tool.
   - **Your own build**: run the tool from the repository (`tools/cia_builder/`) after `tools/build.sh`, and it uses
     `hk3ds.elf` / `hk3ds_hd.elf` from there. The icon and banner come from `make cia` (`build/icon.icn`,
     `build/banner.bnr`); makerom from your PATH or devkitPro's `tools/bin`.
2. Start the window:
   - Windows: double-click `CIA Builder.bat` (needs Python 3 from [python.org](https://www.python.org/downloads/)).
     `CIA Builder (debug).bat` runs it in a console that stays open, with every message and error.
   - Linux: `python3 cia_builder_gui.py` (needs Tk: `pacman -S tk` on CachyOS/Arch, `apt install python3-tk` on
     Debian/Ubuntu).
3. **Game data**: pick the data file (**Data file...**) or the converted folder (**Folder...**). The window checks it
   (it must have the game's `gfx/ui.spr`) and shows its size and version. The version (Standard or HD) is set from its
   name; change it if you renamed the file.
4. **Code (kit)**: filled in for you (`kit/` next to the tool, or the repository it's in). The window says which
   version of the code it found and warns when it doesn't go with the data.
5. Pick where the CIA goes and press **Build the CIA**. It's checked against the data when it's done.

Then install the CIA with FBI. It has the same title as the small CIA, so it replaces it and your saves
(`SD:/3ds/hk3ds/`) stay. **Delete `SD:/3ds/hk3ds/hk3ds_std.romfs`** (or `hk3ds_hd.romfs`) from the SD card: when that
file is there the game reads it instead of the CIA's copy (`source/main.c`, `data_mount`). Sound still needs
`SD:/3ds/dspfirm.cdc`.

Without the window:
```
python3 cia_builder.py --data hk3ds_std.romfs --check
python3 cia_builder.py --data hk3ds_std.romfs --cia hk3ds-standalone.cia
python3 cia_builder.py --data ../../romfs_hd --cia hk3ds_hd-standalone.cia
python3 cia_builder.py --data hk3ds_std.romfs --kit ../HK3DS-CIA-Builder/kit --cia out.cia
```
`--edition std|hd` overrides the version taken from the data's name; `--work FOLDER` puts the temporary files
somewhere else.

## Space, memory and time

- The CIA is about as big as the data: around 1.4 GB for the standard version and 2.1 GB for HD. It fits on a FAT32
  SD card (under 4 GB).
- While building, the folder of the CIA needs about twice the data's size free (the data's files unpacked, then the
  CIA). From a `romfs/` folder on the same drive the files are hard-linked, so only the CIA's size is needed. The
  temporary files go next to the CIA, not in `/tmp` (often in memory on Linux).
- makerom builds the whole CIA in memory: have about as much free RAM as the data's size.
- A few minutes on a recent PC. FBI takes a few minutes more to install it.

## Updates

A new release's code with your old data works when the release's update files are in `SD:/3ds/hk3ds/patch/std|hd/`,
the same as with the small CIA (README.md, "Updating"): build a new CIA with the new kit and the same data, and copy
the update zip's `3ds` folder to the SD card. The window warns when the code and the data are different versions.
Or convert the data again with the new release.

## What's inside the download

```
cia_builder.py, cia_builder_gui.py      the tool (Python 3.8+, no packages)
CIA Builder.bat                         starts the window on Windows
CIA Builder (debug).bat                 the same, in a console that stays open
kit/std/hk3ds.elf, hk3ds.rsf, icon.icn, banner.bnr          the standard version's code, settings, icon, banner
kit/hd/hk3ds_hd.elf, hk3ds_hd.rsf, icon.icn, banner.bnr     the HD version's
kit/bin/linux-x86_64/makerom            makerom (Project_CTR), Linux
kit/bin/windows-x86_64/makerom.exe      makerom, Windows
kit/VERSION                             the commit it was built from
```

Errors show in a message box and, with the details to copy, in the window's log. If the window itself crashes while
starting, the details go to `cia_builder_error.log` next to the tool.
