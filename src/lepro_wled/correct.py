from __future__ import annotations

import re
from collections.abc import Callable

from . import protocol
from .protocol import Color

# What a strip needs to show the colors it is asked for. Whites are pairs of a brightness and the color to send for it,
# colors pairs of the color wanted and the color to send. Under `least`, a white is too dim for the strip to show.
# This one was measured with a camera on one S1-5: LED by LED, it rounds dim whites down until only the red is left.
S1_5 = {
    "id": "lepro-s1",
    "name": "Lepro S1-5",
    "least": 36,
    "reach": 0.3,
    "vivid": 1,
    "curve": 1,
    "colors": [],
    "whites": [
        {"level": 36, "to": "#2e2d3e"},
        {"level": 40, "to": "#2e3040"},
        {"level": 48, "to": "#303746"},
        {"level": 64, "to": "#404650"},
        {"level": 80, "to": "#50545b"},
        {"level": 96, "to": "#606265"},
        {"level": 110, "to": "#6e6e6e"},
    ],
}
READY = [S1_5]
MOST = 64
# Setting: lowest, highest and default.
NUMBERS = {"least": (0, 255, 0), "reach": (0.05, 1, 1), "vivid": (0, 2, 1), "curve": (0.3, 3, 1)}

Fix = Callable[..., Color]


def _hex(value: object, what: str) -> str:
    if not isinstance(value, str) or not re.fullmatch("#[0-9a-fA-F]{6}", value):
        raise ValueError(f"{what} is a color such as #ff8800")
    return value.lower()


def _number(value: object, what: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not low <= value <= high:
        raise ValueError(f"{what} is a number from {low} to {high}")
    return value


def _entries(given: dict, name: str) -> list[dict]:
    found = given.get(name, [])
    if not isinstance(found, list) or len(found) > MOST or not all(isinstance(one, dict) for one in found):
        raise ValueError(f"{name} is a list of {MOST} colors at most")
    return found


def clean(given: object) -> dict:
    """Checks a profile that comes from a file or from the network, and fills in the rest."""
    name = given.get("name") if isinstance(given, dict) else None
    if not isinstance(name, str) or not 0 < len(name.strip()) <= 60 or not name.isprintable():
        raise ValueError("this is not a color profile: it needs a name of 60 characters at most")
    whites = [{"level": _number(w.get("level"), "level", 1, 255), "to": _hex(w.get("to"), "to")} for w in _entries(given, "whites")]
    colors = [{"from": _hex(c.get("from"), "from"), "to": _hex(c.get("to"), "to")} for c in _entries(given, "colors")]
    if any(color["from"] == "#000000" for color in colors):
        raise ValueError("black can't be corrected")
    return {
        "name": name.strip(),
        "whites": whites or [{"level": 255, "to": "#ffffff"}],
        "colors": colors,
        **{key: _number(given.get(key, default), key, low, high) for key, (low, high, default) in NUMBERS.items()},
    }


def _parse(text: str) -> Color:
    return tuple(bytes.fromhex(text[1:]))


def _apart(one, other) -> float:
    return sum((a - b) ** 2 for a, b in zip(one, other, strict=True))


class Correction:
    """The colors to send so that the strip shows the ones asked for. Takes a profile that went through `clean`."""

    def __init__(self, profile: dict) -> None:
        self.least, self.reach, self.vivid, self.curve = (profile[key] for key in NUMBERS)
        self.whites = sorted({255: (255, 255, 255), **{white["level"]: _parse(white["to"]) for white in profile["whites"]}}.items())
        self.anchors: list[tuple] = []
        for color in profile["colors"]:
            wanted, to = _parse(color["from"]), _parse(color["to"])
            top = max(wanted)
            self.anchors.append(([part / top for part in wanted], [(a - b) / top for a, b in zip(to, self._base(wanted), strict=True)]))
        # White has its own values, and a color nobody corrected stays as it is.
        fixed = [at for at, _ in self.anchors]
        for still in ((1, 1, 1), (1, 0, 0), (0, 1, 0), (0, 0, 1)):
            if fixed and all(_apart(still, at) >= 1e-6 for at in fixed):
                self.anchors.append((still, (0, 0, 0)))

    def _white(self, level: float) -> list[float]:
        above = next(i for i, (at, _) in enumerate(self.whites) if at >= level)
        high, to = self.whites[above]
        if not above:
            return [part * level / high for part in to]
        low, was = self.whites[above - 1]
        return [a + (b - a) * (level - low) / (high - low) for a, b in zip(was, to, strict=True)]

    def _base(self, color) -> list[float]:
        top = max(color)
        level = min(255, 255 * (top / 255) ** self.curve)
        color = [max(0, level - (top - part) * self.vivid * level / top) for part in color]
        near = max(0, 1 - (1 - min(color) / level) / self.reach)
        if level < self.least:
            return [part * (1 - near) for part in color]
        return [part + (white - level) * near for part, white in zip(color, self._white(level), strict=True)]

    def _shift(self, color) -> list[float]:
        """How far the corrected colors around this one pull it, the closest ones most."""
        away = [(_apart(color, at), shift) for at, shift in self.anchors]
        exact = next((shift for distance, shift in away if distance < 1e-6), None)
        if exact:
            return exact
        whole = sum(1 / distance for distance, _ in away)
        return [sum(shift[i] / distance for distance, shift in away) / whole for i in range(3)]

    def __call__(self, color: Color, level: float = 1) -> Color:
        """`level` is the brightness the strip puts on top of the color."""
        top = max(color) * level
        if top <= 0:
            return tuple(color)
        out = self._base([part * level for part in color])
        if self.anchors:
            out = [part + shift * top for part, shift in zip(out, self._shift([part * level / top for part in color]), strict=True)]
        out = [max(0, part) for part in out]
        fit = min(1 / level, 255 / max(1, *out))
        return tuple(round(part * fit) for part in out)


def every(profiles: list[dict]) -> list[dict]:
    return [*({**profile, "ready": True} for profile in READY), *profiles]


def chosen(settings: dict) -> Fix | None:
    profile = next((profile for profile in every(settings["profiles"]) if profile["id"] == settings["profile"]), None)
    return Correction(profile) if profile else None


def wire(points: dict, fix: Fix | None) -> dict:
    """What to send for this look. A scene this program can't read stays as it is."""
    if not fix:
        return points
    if points.get("d2") == protocol.COLOR and points.get("d5"):
        # The mode with a single color stays neutral when it is dimmed, so only the color itself needs its correction.
        color, level = protocol.read_hsv(points["d5"])
        return {**points, "d5": protocol.hsv(fix(color), level)}
    text = str(points.get("d50") or "")
    if points.get("d2") != protocol.SCENE or not protocol.read_scene(text, 1).effect:
        return points
    size, dimmed = 6 * int(text[6:10], 16), points.get("d52")
    level = dimmed / 1000 if isinstance(dimmed, int) and dimmed > 0 else 1
    colors = [fix(tuple(bytes.fromhex(part)), level) for part in re.findall("......", text[10 : 10 + size])]
    return {**points, "d50": text[:10] + "".join("{:02X}{:02X}{:02X}".format(*color) for color in colors) + text[10 + size :]}
