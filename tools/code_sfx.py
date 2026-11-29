#!/usr/bin/env python3
"""The sounds the runtime plays by name from its own code (the menu's, the HUD's, the Knight's double jump, sword_tink...)
into romfs/sfx/<clip>.pcm. pack_objs.py converts only the sounds a room's objects use, so these were there only when
some room happened to use them too: a build of a few rooms had no menu sounds.
Usage: code_sfx.py <romfs> <source dir>"""
import sys, os, re, glob
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pack_objs import convert_audio

romfs, src = sys.argv[1], sys.argv[2]
names = set()
for p in glob.glob(f'{src}/*.c'):
    names |= set(re.findall(r'\bsfx_play(?:_pitch)?\("([A-Za-z0-9_ ]+)"', open(p, errors='replace').read()))
n = convert_audio(names, f'{romfs}/sfx')
have = sum(os.path.exists(f'{romfs}/sfx/{s}.pcm') for s in names)
print(f'code sounds: {len(names)} named in the code, {have} in the game data ({n} converted now)')
