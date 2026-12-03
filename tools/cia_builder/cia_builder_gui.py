#!/usr/bin/env python3
"""The window of the HK3DS CIA Builder: your Hollow Knight PC install in, standalone 3DS CIAs out.

The work is in convert.py (export and conversion) and cia_builder.py (the CIA). Windows: double-click
"CIA Builder.bat" (Python 3 from python.org has the window toolkit); "CIA Builder (debug).bat" does the same in a
console that shows everything. Linux: python3 tools/cia_builder/cia_builder_gui.py [--debug], with Tk installed
(CachyOS/Arch: pacman -S tk; Debian/Ubuntu: apt install python3-tk).

Console shows the session log live (work/logs/cia-builder-<date>.log): every line of AssetRipper and the converters.
"""

import os
import queue
import subprocess
import sys
import threading
import time
import traceback
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import cia_builder as builder
import convert

TITLE = "HK3DS CIA Builder"
STAGES = [("export", "1. Export the game (AssetRipper)"), ("convert", "2. Convert it for the 3DS (hours)"),
          ("cia", "3. Build the CIAs")]


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(TITLE)
        self.minsize(760, 640)
        self.game = None
        self.events = queue.Queue()
        self.worker = None
        self.stop = threading.Event()
        self.started = 0.0
        self.result = convert.Result()
        self.console = None
        self.debug = "--debug" in sys.argv or bool(os.environ.get("HK3DS_DEBUG"))

        self.game_path = tk.StringVar()
        self.want = {"std": tk.BooleanVar(value=True), "hd": tk.BooleanVar(value=True)}
        self.out = tk.StringVar(value=str(convert.REPO))
        self.hkdata = tk.StringVar(value=str(convert.default_hkdata()))
        self.jobs = tk.IntVar(value=convert.default_jobs())
        self.kit = tk.StringVar(value=str(builder.default_kit()))
        self.again = tk.BooleanVar(value=False)

        pad = {"padx": 8, "pady": 3}
        frame = ttk.Frame(self, padding=10)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)
        row = 0

        ttk.Label(frame, text="Hollow Knight (PC):").grid(row=row, column=0, sticky="w", **pad)
        entry = ttk.Entry(frame, textvariable=self.game_path)
        entry.grid(row=row, column=1, sticky="ew", **pad)
        entry.bind("<Return>", lambda event: self.check_game())
        entry.bind("<FocusOut>", lambda event: self.check_game() if self.game_path.get() else None)
        ttk.Button(frame, text="Browse...", command=self.pick_game).grid(row=row, column=2, sticky="e", **pad)
        row += 1
        self.game_status = ttk.Label(frame, justify="left", font="TkFixedFont",
                                     text="Pick the game's folder (the one with hollow_knight_Data in it).")
        self.game_status.grid(row=row, column=0, columnspan=3, sticky="w", **pad)
        row += 1

        targets = ttk.LabelFrame(frame, text="CIAs to build (both come from the same conversion)", padding=6)
        targets.grid(row=row, column=0, columnspan=3, sticky="ew", **pad)
        ttk.Checkbutton(targets, variable=self.want["std"], command=self.update_state,
                        text="Standard: every 3DS and 2DS (400x240)").pack(anchor="w")
        ttk.Checkbutton(targets, variable=self.want["hd"], command=self.update_state,
                        text="HD: New 3DS, New 3DS XL, New 2DS XL (800x240 wide mode, twice the detail)").pack(anchor="w")
        row += 1

        ttk.Label(frame, text="Save the CIAs in:").grid(row=row, column=0, sticky="w", **pad)
        ttk.Entry(frame, textvariable=self.out).grid(row=row, column=1, sticky="ew", **pad)
        ttk.Button(frame, text="Browse...", command=lambda: self.pick_folder(self.out, "Where the CIAs go")
                   ).grid(row=row, column=2, sticky="e", **pad)
        row += 1

        options = ttk.LabelFrame(frame, text="Options", padding=6)
        options.grid(row=row, column=0, columnspan=3, sticky="ew", **pad)
        options.columnconfigure(1, weight=1)
        ttk.Label(options, text="Export folder:").grid(row=0, column=0, sticky="w", padx=4, pady=2)
        hkdata_entry = ttk.Entry(options, textvariable=self.hkdata)
        hkdata_entry.grid(row=0, column=1, sticky="ew", padx=4, pady=2)
        hkdata_entry.bind("<FocusOut>", lambda event: self.update_state())
        ttk.Button(options, text="Browse...", command=lambda: self.pick_folder(self.hkdata, "The export folder (hkdata)")
                   ).grid(row=0, column=2, padx=4, pady=2)
        ttk.Label(options, text="Code (kit):").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        kit_entry = ttk.Entry(options, textvariable=self.kit)
        kit_entry.grid(row=1, column=1, sticky="ew", padx=4, pady=2)
        kit_entry.bind("<FocusOut>", lambda event: self.update_state())
        ttk.Button(options, text="Browse...", command=lambda: self.pick_folder(self.kit, "The kit, or the repository")
                   ).grid(row=1, column=2, padx=4, pady=2)
        small = ttk.Frame(options)
        small.grid(row=2, column=0, columnspan=3, sticky="w", padx=4, pady=2)
        ttk.Label(small, text="Rooms converted at once:").pack(side="left")
        ttk.Spinbox(small, from_=1, to=32, width=4, textvariable=self.jobs).pack(side="left", padx=(4, 4))
        ttk.Label(small, text="(1-2 GB of memory each)").pack(side="left", padx=(0, 16))
        ttk.Checkbutton(small, variable=self.again, command=self.update_state,
                        text="Export the game again").pack(side="left")
        row += 1

        self.ready_status = ttk.Label(frame, justify="left", font="TkFixedFont", text="")
        self.ready_status.grid(row=row, column=0, columnspan=3, sticky="w", **pad)
        row += 1
        self.install_button = ttk.Button(frame, text="Install the missing Python packages", command=self.install)
        self.install_row = row
        row += 1

        buttons = ttk.Frame(frame)
        buttons.grid(row=row, column=0, columnspan=3, **pad)
        self.start_button = ttk.Button(buttons, text="Start", command=self.start)
        self.start_button.pack(side="left", padx=4)
        self.stop_button = ttk.Button(buttons, text="Stop", command=self.request_stop, state="disabled")
        self.stop_button.pack(side="left", padx=4)
        ttk.Button(buttons, text="Console", command=self.show_console).pack(side="left", padx=(24, 4))
        ttk.Button(buttons, text="Open logs folder", command=self.open_logs).pack(side="left", padx=4)
        row += 1

        stages = ttk.Frame(frame)
        stages.grid(row=row, column=0, columnspan=3, sticky="ew", **pad)
        self.stage_labels = {}
        for key, text in STAGES:
            label = ttk.Label(stages, text="   " + text)
            label.pack(anchor="w")
            self.stage_labels[key] = (label, text)
        row += 1
        self.bar = ttk.Progressbar(frame, mode="determinate", maximum=1.0)
        self.bar.grid(row=row, column=0, columnspan=3, sticky="ew", **pad)
        row += 1
        self.progress_label = ttk.Label(frame, text="")
        self.progress_label.grid(row=row, column=0, columnspan=3, sticky="w", **pad)
        row += 1
        self.log = tk.Text(frame, height=10, wrap="word", state="disabled")
        self.log.grid(row=row, column=0, columnspan=3, sticky="nsew", **pad)
        frame.rowconfigure(row, weight=1)

        self.protocol("WM_DELETE_WINDOW", self.close)
        self.update_state()
        self.after(100, self.poll)

    # ---- choices ----

    def pick_game(self):
        path = filedialog.askdirectory(title="The Hollow Knight folder (with hollow_knight_Data in it)")
        if path:
            self.game_path.set(path)
            self.check_game()

    def pick_folder(self, variable, title):
        path = filedialog.askdirectory(title=title, initialdir=variable.get() or None)
        if path:
            variable.set(path)
            self.update_state()

    def check_game(self):
        if self.worker:
            return
        try:
            self.game = convert.find_game(Path(self.game_path.get().strip()))
            text = convert.describe_game(self.game)
        except (OSError, ValueError) as error:
            self.game, text = None, f"Not usable: {error}"
        self.game_status.config(text=text)
        self.update_state()

    def editions(self):
        return [e for e in ("std", "hd") if self.want[e].get()]

    def plan(self):
        return convert.Plan(game=Path(self.game_path.get().strip()), editions=self.editions(),
                            out=Path(self.out.get().strip()), hkdata=Path(self.hkdata.get().strip()),
                            jobs=max(1, int(self.jobs.get() or 1)), kit=Path(self.kit.get().strip()),
                            export_again=self.again.get(), debug=self.debug)

    def problems(self):
        """(what stops Start, notes)"""
        problems, notes = list(convert.missing_requirements()), []
        editions = self.editions()
        if not editions:
            problems.append("tick at least one CIA")
        for edition in editions:
            kit = builder.find_kit(Path(self.kit.get().strip() or "."), edition)
            name = builder.EDITIONS[edition].name.split(" (")[0]
            problems += [f"{name} code: {p}" for p in kit.problems]
            if kit.ok and edition == editions[0]:
                where = "the kit" if kit.layout == "kit" else "your build"
                notes.append(f"Code:       {where}, v{kit.elf_version or '?'}"
                             + (f" (commit {kit.commit})" if kit.commit else ""))
        if self.game is None:
            problems.append("pick the Hollow Knight folder")
        hkdata = Path(self.hkdata.get().strip()).expanduser()
        if convert.export_complete(hkdata) and not self.again.get():
            notes.append(f"Export:     already in {hkdata}: kept, AssetRipper is skipped")
        elif self.game:
            notes.append(f"Export:     into {hkdata} (about {builder.mb(self.game.size * 3)} free needed, "
                         f"then about 15 GB for the conversion)")
        return problems, notes

    def update_state(self):
        if self.worker:
            return
        problems, notes = self.problems()
        lines = [f"Missing:    {p}" for p in problems] + notes
        self.ready_status.config(text="\n".join(lines))
        self.start_button.config(state="disabled" if problems else "normal")
        # pip for this Python: on Windows and macOS (Linux distributions install them with their package manager)
        if convert.missing_packages() and sys.platform in ("win32", "darwin"):
            self.install_button.grid(row=self.install_row, column=0, columnspan=3, pady=2)
        else:
            self.install_button.grid_remove()

    def install(self):
        if self.worker:
            return
        self.install_button.config(state="disabled")
        self.start_button.config(state="disabled")

        def work():
            ok = convert.install_packages(lambda line: self.events.put(("log", line, None)))
            self.events.put(("installed", ok, None))
        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    # ---- the console: the session log, live ----

    def log_file(self):
        if self.result.session_log and Path(self.result.session_log).is_file():
            return Path(self.result.session_log)
        logs = sorted((convert.REPO / "work" / "logs").glob("cia-builder-*.log"))
        return logs[-1] if logs else None

    def show_console(self):
        if self.console and self.console.winfo_exists():
            self.console.lift()
            return
        self.console = tk.Toplevel(self)
        self.console.title(TITLE + ": console")
        self.console.geometry("1000x500")
        text = tk.Text(self.console, wrap="none", font="TkFixedFont", background="#111", foreground="#ddd",
                       insertbackground="#ddd")
        scroll_y = ttk.Scrollbar(self.console, orient="vertical", command=text.yview)
        scroll_x = ttk.Scrollbar(self.console, orient="horizontal", command=text.xview)
        text.configure(yscrollcommand=scroll_y.set, xscrollcommand=scroll_x.set)
        self.console_title = ttk.Label(self.console, text="")
        self.console_title.pack(side="top", anchor="w", padx=6, pady=2)
        scroll_y.pack(side="right", fill="y")
        scroll_x.pack(side="bottom", fill="x")
        text.pack(side="left", fill="both", expand=True)
        self.console_text, self.console_file, self.console_pos = text, None, 0
        self.follow_console()

    def follow_console(self):
        if not (self.console and self.console.winfo_exists()):
            return
        path = self.log_file()
        if path != self.console_file:
            self.console_file, self.console_pos = path, 0
            self.console_text.delete("1.0", "end")
            self.console_title.config(text=str(path) if path else "No session yet: press Start.")
        if path:
            try:
                with open(path, "rb") as f:
                    f.seek(self.console_pos)
                    new = f.read()
                    self.console_pos = f.tell()
            except OSError:
                new = b""
            if new:
                at_end = self.console_pos == len(new) or self.console_text.yview()[1] > 0.999
                self.console_text.insert("end", new.decode("utf-8", "replace"))
                if int(self.console_text.index("end-1c").split(".")[0]) > 20000:
                    self.console_text.delete("1.0", "5000.0")
                if at_end:
                    self.console_text.see("end")
        self.after(500, self.follow_console)

    def open_logs(self):
        folder = convert.REPO / "work" / "logs"
        folder.mkdir(parents=True, exist_ok=True)
        try:
            if sys.platform == "win32":
                os.startfile(str(folder))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(folder)])
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except OSError as error:
            messagebox.showinfo(TITLE, f"The logs are in {folder}\n({error})")

    # ---- work ----

    def start(self):
        self.check_game()
        problems, _ = self.problems()
        if problems:
            return
        self.stop.clear()
        self.started = time.time()
        for label, text in self.stage_labels.values():
            label.config(text="   " + text)
        self.start_button.config(state="disabled")
        self.stop_button.config(state="normal")
        plan = self.plan()
        self.write("--- Start: " + " and ".join(builder.EDITIONS[e].name.split(" (")[0] for e in plan.editions)
                   + f" CIA, into {plan.out}")
        self.worker = threading.Thread(target=self.work, args=(plan,), daemon=True)
        self.worker.start()

    def request_stop(self):
        if self.worker:
            self.stop.set()
            self.stop_button.config(state="disabled")
            self.write("Stopping... (the next Start carries on from here)")

    def close(self):
        if self.worker and not messagebox.askyesno(TITLE, "Stop the work and close? The next Start carries on "
                                                          "from where it stopped."):
            return
        self.stop.set()
        if self.worker:
            self.worker.join(15)
        self.destroy()

    def work(self, plan):
        def log(line):
            self.events.put(("log", line, None))

        def progress(stage, message, fraction):
            self.events.put(("progress", (stage, message), fraction))
        self.result = convert.Result()
        try:
            made = convert.run(plan, log, progress, self.stop, self.result)
            self.events.put(("done", made, None))
        except convert.Stopped:
            self.events.put(("stopped", None, None))
        except Exception as error:   # shown to the user, never lost in a thread
            details = traceback.format_exc()
            print(details, file=sys.stderr, flush=True)
            self.events.put(("error", str(error), details))

    def set_stage(self, current):
        order = [key for key, _ in STAGES]
        for key, (label, text) in self.stage_labels.items():
            mark = "✔" if order.index(key) < order.index(current) else "▶" if key == current else " "
            label.config(text=f" {mark} {text}")

    def poll(self):
        try:
            while True:
                kind, payload, extra = self.events.get_nowait()
                if kind == "log":
                    self.write(payload)
                elif kind == "progress":
                    stage, message = payload
                    self.set_stage(stage)
                    if extra < 0:
                        if str(self.bar["mode"]) != "indeterminate":
                            self.bar.config(mode="indeterminate")
                            self.bar.start(15)
                    else:
                        self.bar.stop()
                        self.bar.config(mode="determinate", value=extra)
                    elapsed = convert.format_time(time.time() - self.started)
                    self.progress_label.config(text=f"[{elapsed}] {message}"[:150])
                else:
                    self.finish(kind, payload, extra)
        except queue.Empty:
            pass
        self.after(100, self.poll)

    def finish(self, kind, payload, details):
        self.worker = None
        if kind == "installed":
            self.install_button.config(state="normal")
            self.write("Python packages installed." if payload else "pip couldn't install them: see the lines above.")
            self.update_state()
            return
        self.bar.stop()
        self.bar.config(mode="determinate", value=1.0 if kind == "done" else 0.0)
        self.stop_button.config(state="disabled")
        self.progress_label.config(text="")
        if kind == "done":
            for label, text in self.stage_labels.values():
                label.config(text=f" ✔ {text}")
            names = [str(path) for path in payload]
            self.write("Done:\n  " + "\n  ".join(names))
            messagebox.showinfo(TITLE, "Built:\n" + "\n".join(names) + "\n\nInstall with FBI. Delete "
                                "SD:/3ds/hk3ds/hk3ds_std.romfs and hk3ds_hd.romfs if they're there: the game "
                                "reads those instead of the CIA's copy.")
        elif kind == "stopped":
            self.write("Stopped. Press Start to carry on.")
        else:
            self.write("Error: " + payload)
            self.write(details)   # the traceback, to copy from the log
            messagebox.showerror(TITLE, payload[-1500:] + "\n\nConsole shows everything that happened.")
        self.update_state()

    def write(self, line):
        self.log.config(state="normal")
        self.log.insert("end", line + "\n")
        self.log.see("end")
        self.log.config(state="disabled")


def main():
    try:
        App().mainloop()
    except Exception:
        # Started without a console (pythonw), a crash would leave no trace.
        details = traceback.format_exc()
        print(details, file=sys.stderr, flush=True)
        log = Path(__file__).resolve().parent / "cia_builder_error.log"
        try:
            log.write_text(details, encoding="utf-8")
        except OSError:
            pass
        try:
            messagebox.showerror(TITLE, f"The CIA Builder stopped:\n\n{details}\nSaved to {log}")
        except Exception:
            pass
        sys.exit(1)


if __name__ == "__main__":
    main()
