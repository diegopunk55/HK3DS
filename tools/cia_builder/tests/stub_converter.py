# Recording stand-in for an HK3DS converter (tests only: pipeline_test.py puts it in place of tools/*.py in a copy of
# the repository). It logs how it was called and makes the files the real one would, so tools/build.py, convert.py and
# the CIA can be run end to end without the game.
import json, os, sys
NAME = os.path.basename(__file__)
TOP = os.environ.get("STUB_TOP", ""); HK = os.environ.get("HKDATA", "")
def rel(s):
    s = str(s).replace("\\", "/")
    for k, v in ((HK, "<HK>"), (TOP, "<TOP>")):
        if k: s = s.replace(k.replace("\\", "/"), v)
    return s
def record(kind):
    entry = json.dumps({"s": NAME, "kind": kind, "argv": [rel(a) for a in sys.argv[1:]], "cwd": rel(os.getcwd()),
                        "xd": os.environ.get("HK_XD")})
    target = os.environ["STUB_LOG"]
    if os.path.isdir(target):       # one file per call: appends from rooms converted at once can mix on Windows
        import time
        with open(os.path.join(target, f"{time.time_ns()}-{os.getpid()}.json"), "w", encoding="utf-8") as f:
            f.write(entry)
    else:
        with open(target, "a", encoding="utf-8") as f:
            f.write(entry + "\n")
def touch(path, data=b"x"):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if os.path.exists(path): os.remove(path)
    with open(path, "wb") as f: f.write(data)
def text(path, s):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as f: f.write(s)
if __name__ != "__main__":
    record("import")
    metamap = lambda folder: {}
    index = lambda: None
else:
    record("run")
    a = sys.argv[1:]; room = a[-1] if a else ""
    print(f"{NAME} says hello: {' '.join(a[-2:])}")
    if os.environ.get("STUB_FAIL") == f"{NAME}:{room}":
        print("stub failure"); sys.exit(3)
    has_art = room not in ("GG_Boss",)
    if NAME == "build_room.py" and has_art:
        touch(f"{a[0]}/{room}.room"); touch(f"{a[0]}/{room}.lyr")
        if room.startswith("Town"): touch(f"{a[0]}/{room}_ents.spr")
    elif NAME in ("zwrap.py", "lyr_v2.py", "lyr_solidify.py", "patch_room_audio.py"):
        for p in a:
            if os.path.isfile(p):
                d = open(p, "rb").read(); os.remove(p); open(p, "wb").write(d + NAME[:2].encode())
    elif NAME == "masks.py" and room.startswith("Cross"):
        touch(f"{a[0]}/{room}_msk.spr")
    elif NAME == "pack_objs.py":
        touch(f"{a[1]}/rooms/{room}_objs.spr"); touch(f"{a[1]}/rooms/{room}.obj")
        if room == "_Knight": touch(f"{a[1]}/sfx/knight.wav")
    elif NAME == "rebake_layers.py" and has_art:
        touch(f"{a[0]}/{room}.lyr", b"HD")
    elif NAME == "build_sprites.py":
        for n in a[1:]: touch(f"{a[0]}/{n}.spr", (b"HD" if os.environ.get("HK_XD") else b"SD") + n.encode())
    elif NAME == "build_ui.py":
        if a[1:] == ["dialog"]: touch(f"{a[0]}/dialog.spr")
        else:
            for n in ("ui", "font_text", "font_menu", "font_big"): touch(f"{a[0]}/{n}.spr")
    elif NAME == "build_stagmenu.py":
        touch(f"{a[0]}/stagmenu.spr")
    elif NAME == "build_ui_hd.py":
        for n in ("hud", "ui", "dialog", "font_text", "font_menu", "font_big"): touch(f"{a[1]}/gfx/{n}.spr", b"HDui")
    elif NAME == "make_lookups.py":
        text(f"{HK}/lookups/music_cues.txt", "cue line one\ncue line two\n")
        print("WARNING: a made-up warning")
    elif NAME == "text_sheets.py":
        text(f"{a[1]}/{'es/' if a[2] == 'ES' else ''}menu.txt", "Menú\nOpciones\n")
    elif NAME == "index_export.py":         # what the Windows shim makes of paths here (pipeline_test.py checks it)
        import glob
        probe = {"join": os.path.join("a", "b"), "cwd": os.getcwd(), "abspath": os.path.abspath("x"),
                 "glob": glob.glob(os.path.join(HK, "ex", "*"))[:1], "walk": next(os.walk(HK))[0],
                 "relpath": os.path.relpath(os.path.join(HK, "ex", "Scenes"), HK)}
        text(f"{HK}/winshim_probe.json", json.dumps(probe))
    elif NAME == "particles.py" and a[0] != "--zones" and room.startswith("Tut"):
        print("particles failed for this room"); sys.exit(1)
