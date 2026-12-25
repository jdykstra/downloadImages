"""Persistence for the graphical interface's last-used fields."""

import json
import os
import sys
import tempfile
from pathlib import Path


def settings_path() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ["APPDATA"]) if os.environ.get("APPDATA") else Path.home() / "AppData" / "Roaming"
    else:
        base = Path.home() / "Library" / "Application Support"
    return base / "downloadImages" / "settings.json"


def load_settings(path: Path) -> dict:
    try:
        with path.open(encoding="utf-8") as file:
            data = json.load(file)
    except FileNotFoundError:
        return {"tag": "Downloaded Images", "description": "", "destinations": []}

    if (
        not isinstance(data, dict)
        or not isinstance(data.get("tag"), str)
        or not isinstance(data.get("description"), str)
        or not isinstance(data.get("destinations"), list)
        or not all(isinstance(item, str) for item in data["destinations"])
    ):
        raise ValueError("Invalid GUI settings format")
    return data


def save_settings(path: Path, tag: str, description: str, destinations: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as file:
            temporary_path = Path(file.name)
            json.dump(
                {"tag": tag, "description": description, "destinations": destinations},
                file,
                ensure_ascii=False,
                indent=2,
            )
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()
