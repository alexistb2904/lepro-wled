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


def _own() -> dict:
    """What each light has for itself."""
    return dict(strip="", name="Lepro", rate=20, scenes=[], screen={}, profile=correct.S1_5["id"], tuned={})


def _tidy(settings: dict) -> None:
    settings["scenes"] = [
        s
        for s in settings["scenes"]
        if isinstance(s, dict) and isinstance(s.get("values"), dict) and isinstance(s.get("name"), str) and isinstance(s.get("id"), int)
    ]
    settings["tuned"] = {
        key: pair
        for key, pair in settings["tuned"].items()
        if key in ("d5", "d50") and isinstance(pair, list) and len(pair) == 2 and all(isinstance(text, str) for text in pair)
    }


def _known(found: dict, settings: dict) -> dict:
    return {key: value for key, value in found.items() if key in settings and type(value) is type(settings[key])}


class Other(dict):
    """The settings of a light besides the first one. What is not its own comes from the rest of the file."""

    def __init__(self, whole: Settings, found: dict) -> None:
        super().__init__(_own())
        self.whole = whole
        self.update(_known(found, self))
        _tidy(self)

    def __missing__(self, key: str) -> object:
        return self.whole[key]

    def save(self) -> None:
        self.whole.save()


class Settings(dict):
    def __init__(self, path: Path | None) -> None:
        super().__init__(_own(), share=False, profiles=[], others=[])
        self.path = path
        if not path or not path.exists():
            return
        try:
            found = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            path.replace(path.with_suffix(".broken.json"))
            return
        if isinstance(found, dict):
            self.update(_known(found, self))
        _tidy(self)
        self["others"] = [Other(self, one) for one in self["others"] if isinstance(one, dict) and isinstance(one.get("strip"), str) and one["strip"]]
        self["profiles"] = [{**kept, "id": p["id"]} for p in self["profiles"] if isinstance(p, dict) and isinstance(p.get("id"), str) and (kept := _checked(p))]

    def add(self, address: str, name: str) -> Other:
        self["others"].append(Other(self, {"strip": address, "name": name}))
        return self["others"][-1]

    def lead(self, address: str) -> None:
        """Makes this light the first one. When it is among the others, the two trade places."""
        one = next((one for one in self["others"] if one["strip"] == address), None)
        if not one:
            self["strip"] = address
            return
        before = {key: self[key] for key in _own()}
        self.update(one)
        one.update(before)
        if not before["strip"]:
            self["others"] = [other for other in self["others"] if other is not one]

    def save(self) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        part = self.path.with_suffix(".part")
        part.write_text(json.dumps(self, indent=2, ensure_ascii=False), encoding="utf-8")
        part.replace(self.path)
