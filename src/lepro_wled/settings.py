from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from lepro_bluetooth import correct


def folder() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "lepro-wled"


def _checked(profile: dict) -> dict | None:
    try:
        return correct.clean(profile)
    except ValueError:
        return None


class Settings(dict):
    def __init__(self, path: Path | None) -> None:
        super().__init__(strip="", name="Lepro", rate=20, share=False, scenes=[], screen={}, profiles=[], profile=correct.S1_5["id"], tuned={})
        self.path = path
        if not path or not path.exists():
            return
        try:
            found = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            path.replace(path.with_suffix(".broken.json"))
            return
        if isinstance(found, dict):
            self.update({key: value for key, value in found.items() if key in self and type(value) is type(self[key])})
        self["scenes"] = [
            s
            for s in self["scenes"]
            if isinstance(s, dict) and isinstance(s.get("values"), dict) and isinstance(s.get("name"), str) and isinstance(s.get("id"), int)
        ]

        self["profiles"] = [{**kept, "id": p["id"]} for p in self["profiles"] if isinstance(p, dict) and isinstance(p.get("id"), str) and (kept := _checked(p))]
        self["tuned"] = {
            key: pair
            for key, pair in self["tuned"].items()
            if key in ("d5", "d50") and isinstance(pair, list) and len(pair) == 2 and all(isinstance(text, str) for text in pair)
        }

    def save(self) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        part = self.path.with_suffix(".part")
        part.write_text(json.dumps(self, indent=2, ensure_ascii=False), encoding="utf-8")
        part.replace(self.path)
