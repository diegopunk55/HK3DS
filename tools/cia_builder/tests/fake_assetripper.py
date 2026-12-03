#!/usr/bin/env python3
# Stand-in for AssetRipper (tests only): the same command line and HTTP commands as AssetRipper.GUI.Free 2.0.0,
# and a tiny export in the same layout. convert.py runs a .py given as --assetripper with Python.
import sys, os, time, urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
args = sys.argv[1:]; port = int(args[args.index("--port") + 1])
log = Path(args[args.index("--log-path") + 1]); log.write_text("fake log\n")
delay = float(os.environ.get("FAKE_AR_DELAY", "0.2"))
state = {}
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0)); form = urllib.parse.parse_qs(self.rfile.read(n).decode())
        path = Path(form["Path"][0])
        if self.path == "/LoadFolder":
            print("Import : Attempting to read files from", path, flush=True)
            if not (path / "globalgamemanagers").exists():
                print("Import : The game structure processor could not find any valid assets.", flush=True)
            state["game"] = path
        elif self.path == "/Export/UnityProject":
            a = path / "ExportedProject" / "Assets"
            for d in ("Scenes", "GameObject", "MonoBehaviour", "Texture2D", "Sprite", "AudioClip", "Font", "Resources/languages", "Scripts/Assembly-CSharp"):
                (a / d).mkdir(parents=True, exist_ok=True); (a / d / "x.asset").write_text("x")
            print("Export : Finished exporting assets", flush=True)
        elif self.path == "/Export/PrimaryContent":
            t = path / "Assets" / "Texture2D"; t.mkdir(parents=True)
            for name in ("atlas0_325.png", "a.png", "b.png"): (t / name).write_bytes(b"png")
            (path / "Assets" / "Sprite" / "Texture2D").mkdir(parents=True); (path / "Assets/Sprite/Texture2D/c.png").write_bytes(b"")
            print("Export : Finished exporting primary content.", flush=True)
        time.sleep(delay)
        self.send_response(302); self.send_header("Location", "/"); self.end_headers()
print("Now listening on: http://127.0.0.1:%d" % port, flush=True)
HTTPServer(("127.0.0.1", port), H).serve_forever()
