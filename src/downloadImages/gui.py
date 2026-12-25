"""Graphical front end for the existing command-line workflow."""

import codecs
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .gui_settings import load_settings, save_settings, settings_path

PROMPTS = (
    "One or more destination volumes may not have enough space. Do you want to continue anyway? (y/N): ",
    "Warnings were shown during download. Enter 'ok' to continue with Lightroom/Resolve ingest: ",
    "Would you like to retry (r) or abort (a)? ",
)


def build_command(tag, description, destinations, locked_only, delete, automate, post_only):
    command = [sys.executable, "-u", "-m", "downloadImages", f"--tag={tag}"]
    if description:
        command.append(f"--description={description}")
    if locked_only:
        command.append("--locked-only")
    if delete:
        command.append("--delete")
    if automate:
        command.append("--automate")
    if post_only:
        command.append("--post-only")
    return command + ["--", *destinations]


class DownloadWindow:
    def __init__(self, root, restore_state=True):
        self.root = root
        self.root.title("downloadImages")
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.events = queue.Queue()
        self.process = None
        self.settings_file = settings_path()
        self.tag = tk.StringVar(value="Downloaded Images")
        self.description = tk.StringVar()
        self.locked_only = tk.BooleanVar()
        self.delete = tk.BooleanVar()
        self.automate = tk.BooleanVar()
        self.post_only = tk.BooleanVar()
        self.response = tk.StringVar()

        frame = ttk.Frame(root, padding=12)
        frame.grid(sticky="nsew")
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        frame.columnconfigure(1, weight=1)
        frame.rowconfigure(5, weight=1)
        frame.rowconfigure(8, weight=2)

        ttk.Label(frame, text="Tag").grid(row=0, column=0, sticky="w")
        ttk.Entry(frame, textvariable=self.tag).grid(row=0, column=1, columnspan=2, sticky="ew")
        ttk.Label(frame, text="Description").grid(row=1, column=0, sticky="w")
        ttk.Entry(frame, textvariable=self.description).grid(row=1, column=1, columnspan=2, sticky="ew")
        ttk.Label(frame, text="Destinations").grid(row=2, column=0, sticky="nw")
        self.destinations = tk.Listbox(frame, height=3, exportselection=False)
        self.destinations.grid(row=2, column=1, rowspan=3, sticky="nsew")
        ttk.Button(frame, text="Add...", command=self.add_destination).grid(row=2, column=2, sticky="ew")
        ttk.Button(frame, text="Remove", command=self.remove_destination).grid(row=3, column=2, sticky="ew")

        options = ttk.Frame(frame)
        options.grid(row=5, column=0, columnspan=3, sticky="w")
        ttk.Checkbutton(options, text="Locked only", variable=self.locked_only).pack(side="left")
        ttk.Checkbutton(options, text="Delete from card", variable=self.delete).pack(side="left")
        ttk.Checkbutton(options, text="Automate ingest", variable=self.automate).pack(side="left")
        ttk.Checkbutton(options, text="Post-processing only", variable=self.post_only).pack(side="left")

        self.start_button = ttk.Button(frame, text="Start download", command=self.start)
        self.start_button.grid(row=6, column=0, columnspan=3, sticky="w")
        ttk.Label(frame, text="Output and prompts").grid(row=7, column=0, columnspan=3, sticky="w")
        self.output = tk.Text(frame, width=80, height=14, state="disabled", wrap="word")
        self.output.grid(row=8, column=0, columnspan=3, sticky="nsew")
        ttk.Label(frame, text="Response").grid(row=9, column=0, sticky="w")
        self.response_entry = ttk.Entry(frame, textvariable=self.response)
        self.response_entry.grid(row=9, column=1, sticky="ew")
        self.response_entry.bind("<Return>", self.send_response)
        self.send_button = ttk.Button(frame, text="Send", command=self.send_response, state="disabled")
        self.send_button.grid(row=9, column=2, sticky="ew")

        if restore_state:
            try:
                state = load_settings(self.settings_file)
                self.tag.set(state["tag"])
                self.description.set(state["description"])
                for destination in state["destinations"]:
                    self.destinations.insert("end", destination)
            except (OSError, ValueError) as error:
                messagebox.showwarning("Settings", f"Could not restore saved settings: {error}", parent=root)
        self.root.after(100, self.process_events)

    def add_destination(self):
        path = filedialog.askdirectory(parent=self.root, title="Select destination")
        if path and path not in self.destinations.get(0, "end"):
            self.destinations.insert("end", path)

    def remove_destination(self):
        for index in reversed(self.destinations.curselection()):
            self.destinations.delete(index)

    def append_output(self, text):
        self.output.configure(state="normal")
        self.output.insert("end", text)
        self.output.see("end")
        self.output.configure(state="disabled")

    def save_fields(self):
        try:
            save_settings(
                self.settings_file, self.tag.get(), self.description.get(),
                list(self.destinations.get(0, "end")),
            )
        except OSError as error:
            messagebox.showwarning("Settings", f"Could not save settings: {error}", parent=self.root)

    def start(self):
        destinations = list(self.destinations.get(0, "end"))
        if not destinations:
            messagebox.showerror("Destination required", "Add at least one destination.", parent=self.root)
            return
        if self.locked_only.get() and self.delete.get():
            messagebox.showerror("Invalid options", "Delete and locked-only options are mutually exclusive.", parent=self.root)
            return
        if self.delete.get() and not messagebox.askyesno(
            "Delete from card",
            "Delete the source images from the card after downloading?",
            parent=self.root,
        ):
            return

        tag = self.tag.get()
        description = self.description.get()
        self.save_fields()

        command = build_command(
            tag, description, destinations, self.locked_only.get(), self.delete.get(),
            self.automate.get(), self.post_only.get(),
        )
        environment = os.environ.copy()
        environment["PYTHONIOENCODING"] = "utf-8"
        try:
            self.process = subprocess.Popen(
                command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, env=environment,
            )
        except OSError as error:
            messagebox.showerror("Could not start download", str(error), parent=self.root)
            return
        self.start_button.configure(state="disabled")
        self.append_output("\nStarting download...\n")
        threading.Thread(target=self.read_output, args=(self.process,), daemon=True).start()

    def read_output(self, process):
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        recent_output = ""
        try:
            while True:
                data = os.read(process.stdout.fileno(), 4096)
                if not data:
                    break
                text = decoder.decode(data)
                self.events.put(("output", text))
                recent_output = (recent_output + text)[-max(map(len, PROMPTS)):]
                if any(prompt in recent_output for prompt in PROMPTS):
                    self.events.put(("prompt", None))
                    recent_output = ""
            self.events.put(("output", decoder.decode(b"", final=True)))
        except OSError as error:
            self.events.put(("output", f"\nError reading download output: {error}\n"))
        finally:
            process.stdout.close()
            return_code = process.wait()
            process.stdin.close()
            self.events.put(("finished", return_code))

    def process_events(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "output":
                    self.append_output(value)
                elif kind == "prompt":
                    self.send_button.configure(state="normal")
                    self.response_entry.focus_set()
                elif kind == "finished":
                    self.process = None
                    self.send_button.configure(state="disabled")
                    self.start_button.configure(state="normal")
                    self.append_output(f"\nProcess finished with exit code {value}.\n")
        except queue.Empty:
            pass
        self.root.after(100, self.process_events)

    def send_response(self, event=None):
        if (
            self.process is None or self.process.poll() is not None
            or str(self.send_button.cget("state")) == "disabled"
        ):
            return
        response = self.response.get()
        try:
            self.process.stdin.write((response + "\n").encode("utf-8"))
            self.process.stdin.flush()
        except OSError as error:
            messagebox.showerror("Could not send response", str(error), parent=self.root)
            return
        self.response.set("")
        self.send_button.configure(state="disabled")
        self.append_output(response + "\n")

    def close(self):
        if self.process is not None:
            messagebox.showwarning("Download in progress", "Wait for the download to finish before closing.", parent=self.root)
            return
        self.save_fields()
        self.root.destroy()


def main(restore_state=True):
    try:
        root = tk.Tk()
    except tk.TclError as error:
        print(f"Could not open graphical interface: {error}", file=sys.stderr)
        return 2
    DownloadWindow(root, restore_state)
    root.mainloop()
    return 0
