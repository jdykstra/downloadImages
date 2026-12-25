import importlib
import os
import queue
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from downloadImages.gui_settings import load_settings, save_settings, settings_path


try:
    import tkinter
except ModuleNotFoundError:
    tkinter = types.ModuleType("tkinter")
    tkinter.filedialog = types.ModuleType("tkinter.filedialog")
    tkinter.messagebox = types.ModuleType("tkinter.messagebox")
    tkinter.ttk = types.ModuleType("tkinter.ttk")
    with patch.dict(sys.modules, {
        "tkinter": tkinter,
        "tkinter.filedialog": tkinter.filedialog,
        "tkinter.messagebox": tkinter.messagebox,
        "tkinter.ttk": tkinter.ttk,
    }):
        gui = importlib.import_module("downloadImages.gui")
else:
    gui = importlib.import_module("downloadImages.gui")


class GuiSettingsTests(unittest.TestCase):
    def test_round_trip_and_missing_file_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings" / "settings.json"
            self.assertEqual(load_settings(path)["destinations"], [])
            save_settings(path, "Tag", "Café", ["/one", "/two"])
            self.assertEqual(
                load_settings(path),
                {"tag": "Tag", "description": "Café", "destinations": ["/one", "/two"]},
            )

    def test_invalid_settings_are_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            path.write_text('{"tag": "tag", "description": "", "destinations": [1]}')
            with self.assertRaises(ValueError):
                load_settings(path)
            path.write_text("{bad json")
            with self.assertRaises(ValueError):
                load_settings(path)

    def test_settings_location_uses_platform_conventions(self):
        with patch("downloadImages.gui_settings.sys.platform", "win32"), patch.dict(
            os.environ, {"APPDATA": "/roaming"}
        ):
            self.assertEqual(settings_path(), Path("/roaming/downloadImages/settings.json"))
        with patch("downloadImages.gui_settings.sys.platform", "darwin"), patch.object(
            Path, "home", return_value=Path("/home/user")
        ):
            self.assertEqual(settings_path(), Path("/home/user/Library/Application Support/downloadImages/settings.json"))

    def test_failed_save_preserves_previous_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            save_settings(path, "before", "", ["/one"])
            with patch("downloadImages.gui_settings.os.replace", side_effect=OSError("failure")):
                with self.assertRaises(OSError):
                    save_settings(path, "after", "", ["/two"])
            self.assertEqual(load_settings(path)["tag"], "before")
            self.assertEqual(list(path.parent.iterdir()), [path])


class GuiWorkflowTests(unittest.TestCase):
    def test_close_saves_fields_even_without_starting_download(self):
        window = gui.DownloadWindow.__new__(gui.DownloadWindow)
        window.process = None
        window.root = Mock()
        window.tag = Mock()
        window.tag.get.return_value = "Trip"
        window.description = Mock()
        window.description.get.return_value = "Photos"
        window.destinations = Mock()
        window.destinations.get.return_value = ("/one", "/two")
        window.settings_file = Path("/settings.json")
        with patch.object(gui, "save_settings") as save:
            window.close()
        save.assert_called_once_with(Path("/settings.json"), "Trip", "Photos", ["/one", "/two"])
        window.root.destroy.assert_called_once()

    def test_command_preserves_arguments_and_does_not_use_gui_state(self):
        command = gui.build_command("-tag", "-description", ["/one space", "/two"], True, False, True, False)
        self.assertEqual(command, [
            sys.executable, "-u", "-m", "downloadImages", "--tag=-tag",
            "--description=-description", "--locked-only", "--automate",
            "--", "/one space", "/two",
        ])

    def test_output_reader_reports_split_prompts_and_exit_status(self):
        script = (
            "import sys, time\n"
            f"prompts = {gui.PROMPTS!r}\n"
            "for p in prompts:\n"
            "    sys.stdout.write(p[:20]); sys.stdout.flush(); time.sleep(0.1)\n"
            "    sys.stdout.write(p[20:]); sys.stdout.flush()\n"
            "    answer = input(); print('answer=' + answer)\n"
            "sys.exit(7)\n"
        )
        process = subprocess.Popen(
            [sys.executable, "-u", "-c", script],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        window = gui.DownloadWindow.__new__(gui.DownloadWindow)
        window.events = queue.Queue()
        reader = threading.Thread(target=window.read_output, args=(process,))
        reader.start()
        output = ""
        prompts_seen = 0
        try:
            while True:
                kind, value = window.events.get(timeout=5)
                if kind == "output":
                    output += value
                elif kind == "prompt":
                    prompts_seen += 1
                    process.stdin.write(b"n\n")
                    process.stdin.flush()
                elif kind == "finished":
                    self.assertEqual(value, 7)
                    break
            self.assertEqual(prompts_seen, len(gui.PROMPTS))
            for prompt in gui.PROMPTS:
                self.assertIn(prompt, output)
            self.assertIn("answer=n", output)
        finally:
            if process.poll() is None:
                process.kill()
            reader.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
