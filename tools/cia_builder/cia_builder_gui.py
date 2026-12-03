#!/usr/bin/env python3
"""The window of the HK3DS CIA Builder (the work is in cia_builder.py).

Windows: double-click "CIA Builder.bat" (Python 3 from python.org includes the window toolkit). Linux:
python3 cia_builder_gui.py, with Tk installed (CachyOS/Arch: pacman -S tk; Debian/Ubuntu: apt install python3-tk).
"""

import queue
import sys
import threading
import traceback
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import cia_builder as builder

TITLE = "HK3DS CIA Builder"


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(TITLE)
        self.minsize(720, 560)
        self.data = None
        self.kit = None
        self.events = queue.Queue()
        self.busy = False
        self.auto_output = ""         # the output path this window suggested (replaced when the data changes)

        self.data_path = tk.StringVar()
        self.edition = tk.StringVar(value="std")
        self.kit_path = tk.StringVar(value=str(builder.default_kit()))
        self.output = tk.StringVar()

        pad = {"padx": 8, "pady": 4}
        frame = ttk.Frame(self, padding=10)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)

        ttk.Label(frame, text="Game data:").grid(row=0, column=0, sticky="w", **pad)
        entry = ttk.Entry(frame, textvariable=self.data_path)
        entry.grid(row=0, column=1, sticky="ew", **pad)
        entry.bind("<Return>", lambda event: self.check_data(force=True))
        entry.bind("<FocusOut>", lambda event: self.check_data() if self.data_path.get() else None)
        buttons = ttk.Frame(frame)
        buttons.grid(row=0, column=2, sticky="e", **pad)
        ttk.Button(buttons, text="Data file...", command=self.pick_data_file).pack(side="left")
        ttk.Button(buttons, text="Folder...", command=self.pick_data_folder).pack(side="left", padx=(4, 0))

        self.data_status = ttk.Label(frame, justify="left", font="TkFixedFont",
                                     text="Pick hk3ds_std.romfs / hk3ds_hd.romfs (made by tools/build.sh), "
                                          "or the romfs/ folder it came from.")
        self.data_status.grid(row=1, column=0, columnspan=3, sticky="w", **pad)

        editions = ttk.LabelFrame(frame, text="Version", padding=6)
        editions.grid(row=2, column=0, columnspan=3, sticky="ew", **pad)
        for key, edition in builder.EDITIONS.items():
            ttk.Radiobutton(editions, text=edition.name, value=key, variable=self.edition,
                            command=self.edition_changed).pack(anchor="w")

        ttk.Label(frame, text="Code (kit):").grid(row=3, column=0, sticky="w", **pad)
        kit_entry = ttk.Entry(frame, textvariable=self.kit_path)
        kit_entry.grid(row=3, column=1, sticky="ew", **pad)
        kit_entry.bind("<Return>", lambda event: self.check_kit())
        kit_entry.bind("<FocusOut>", lambda event: self.check_kit())
        ttk.Button(frame, text="Browse...", command=self.pick_kit).grid(row=3, column=2, sticky="e", **pad)
        self.kit_status = ttk.Label(frame, justify="left", text="", font="TkFixedFont")
        self.kit_status.grid(row=4, column=0, columnspan=3, sticky="w", **pad)

        ttk.Label(frame, text="CIA file:").grid(row=5, column=0, sticky="w", **pad)
        ttk.Entry(frame, textvariable=self.output).grid(row=5, column=1, sticky="ew", **pad)
        ttk.Button(frame, text="Browse...", command=self.pick_output).grid(row=5, column=2, sticky="e", **pad)

        self.build_button = ttk.Button(frame, text="Build the CIA", command=self.build, state="disabled")
        self.build_button.grid(row=6, column=0, columnspan=3, **pad)
        self.bar = ttk.Progressbar(frame, mode="determinate", maximum=1.0)
        self.bar.grid(row=7, column=0, columnspan=3, sticky="ew", **pad)
        self.progress_label = ttk.Label(frame, text="")
        self.progress_label.grid(row=8, column=0, columnspan=3, sticky="w", **pad)
        self.log = tk.Text(frame, height=9, wrap="word", state="disabled")
        self.log.grid(row=9, column=0, columnspan=3, sticky="nsew", **pad)
        frame.rowconfigure(9, weight=1)

        self.output.trace_add("write", lambda *args: self.update_button())
        self.check_kit()
        self.after(100, self.poll)

    # ---- choices ----

    def pick_data_file(self):
        path = filedialog.askopenfilename(title="The game data file (tools/build.sh made it)",
                                          filetypes=[("HK3DS game data", "*.romfs"), ("All files", "*")])
        if path:
            self.data_path.set(path)
            self.check_data(force=True)

    def pick_data_folder(self):
        path = filedialog.askdirectory(title="The converted romfs/ (or romfs_hd/) folder")
        if path:
            self.data_path.set(path)
            self.check_data(force=True)

    def pick_kit(self):
        path = filedialog.askdirectory(title="The kit folder, or the HK3DS repository with your build")
        if path:
            self.kit_path.set(path)
            self.check_kit()

    def pick_output(self):
        current = Path(self.output.get()) if self.output.get() else None
        path = filedialog.asksaveasfilename(
            title="Save the CIA as", defaultextension=".cia", filetypes=[("CIA", "*.cia")],
            initialdir=str(current.parent) if current else None,
            initialfile=current.name if current else builder.EDITIONS[self.edition.get()].cia)
        if path:
            self.output.set(path)
            self.auto_output = ""

    def edition_changed(self):
        self.suggest_output()
        self.check_kit()

    def suggest_output(self):
        """Next to the data, named after the version, unless the user picked a file."""
        if self.output.get() and self.output.get() != self.auto_output:
            return
        folder = self.data.path.parent if self.data else Path.home()
        self.auto_output = str(folder / builder.EDITIONS[self.edition.get()].cia)
        self.output.set(self.auto_output)

    # ---- checks ----

    def check_data(self, force=False):
        if self.busy or not self.data_path.get().strip():
            return
        path = Path(self.data_path.get().strip())
        if not force and self.data and self.data.path == path.expanduser().resolve():
            return
        try:
            self.data = builder.inspect_data(path)
        except OSError as error:
            self.data = None
            self.data_status.config(text=f"Cannot read it: {error}")
        else:
            self.data_status.config(text=builder.describe_data(self.data))
            if self.data.edition and self.data.edition != self.edition.get():
                self.edition.set(self.data.edition)
            self.suggest_output()
        self.check_kit()

    def check_kit(self):
        if self.busy:
            return
        try:
            self.kit = builder.find_kit(Path(self.kit_path.get().strip() or "."), self.edition.get())
            text = builder.describe_kit(self.kit)
        except OSError as error:
            self.kit, text = None, f"Cannot read the kit: {error}"
        if self.data and self.data.ok and self.kit:
            errors, warnings = builder.compare(self.data, self.kit)
            text += "".join(f"\nWarning:    {w}" for w in warnings) + "".join(f"\nProblem:    {e}" for e in errors)
        self.kit_status.config(text=text)
        self.update_button()

    def ready(self):
        if self.busy or not (self.data and self.data.ok and self.kit and self.kit.ok and self.output.get().strip()):
            return False
        errors, _ = builder.compare(self.data, self.kit)
        return not errors

    def update_button(self):
        self.build_button.config(state="normal" if self.ready() else "disabled")

    # ---- work ----

    def build(self):
        self.check_data(force=True)      # converted again since it was picked?
        if not self.ready():
            return
        output = Path(self.output.get().strip())
        if output.exists() and not messagebox.askyesno(TITLE, f"{output} exists. Replace it?"):
            return
        self.busy = True
        self.update_button()
        self.write(f"--- {self.kit.edition.name.split(' (')[0]} CIA: {output}")
        threading.Thread(target=self.work, args=(self.data, self.kit, output), daemon=True).start()

    def work(self, data, kit, output):
        def progress(message, fraction):
            self.events.put(("progress", message, fraction))
        try:
            builder.build_cia(data, kit, output, progress)
            self.events.put(("done", None, None))
        except Exception as error:   # shown to the user, never lost in a thread
            details = traceback.format_exc()
            print(details, file=sys.stderr, flush=True)   # the debug .bat's console
            self.events.put(("error", str(error), details))

    def poll(self):
        try:
            while True:
                kind, message, fraction = self.events.get_nowait()
                if kind == "progress":
                    if fraction < 0:
                        self.bar.config(mode="indeterminate")
                        self.bar.start(15)
                    else:
                        self.bar.stop()
                        self.bar.config(mode="determinate", value=fraction)
                    if message.startswith(("Unpacking", "Preparing")):
                        self.progress_label.config(text=message)
                    else:
                        self.progress_label.config(text="")
                        self.write(message)
                else:
                    self.bar.stop()
                    self.bar.config(mode="determinate", value=1.0 if kind == "done" else 0.0)
                    self.progress_label.config(text="")
                    self.busy = False
                    self.update_button()
                    if kind == "error":
                        self.write("Error: " + message)
                        self.write(fraction)   # the traceback, to copy from the log
                        messagebox.showerror(TITLE, message)
                    else:
                        self.write("Done.")
        except queue.Empty:
            pass
        self.after(100, self.poll)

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
