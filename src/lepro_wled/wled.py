from __future__ import annotations

import random
import re
import time
from collections.abc import Sequence

from lepro_bluetooth import models, protocol
from lepro_bluetooth.protocol import BLACK, EFFECTS, Color, Look

from . import __version__
from .light import FASTEST, Light

VERSION = "0.15.3"
DDP, REALTIME, RAW = 4048, 21324, 19446
DDP_HOLD = 2.5
WHITE: Color = (255, 255, 255)
# Home Assistant spreads the 256 steps of a white over this range.
WARMEST, COLDEST = 2000, 6535

NAMES = tuple(EFFECTS)
LABELS = [effect.wled or effect.label for effect in EFFECTS.values()]
PALETTES: dict[str, tuple[str, ...]] = {
    "Default": (),
    "* Color 1": (),
    "* Colors 1 and 2": (),
    "* Color gradient": (),
    "Rainbow": ("ff0000", "ffaa00", "aaff00", "00ff55", "00ffff", "0055ff", "aa00ff", "ff00aa"),
    "Sunset": ("2b1a6b", "8a1f7a", "e0365a", "ff7a2e", "ffc24a"),
    "Ember": ("400000", "a01000", "ff3c00", "ff9a1a", "ffe08a"),
    "Ocean": ("001a66", "0050c8", "00a0e0", "30e0d0"),
    "Forest": ("0a3c10", "1e7a1e", "7ab82a", "d8e060"),
    "Aurora": ("00e080", "00c8c8", "3c50ff", "a03cf0"),
    "Candy": ("ff2e88", "ff8ac4", "7ad0ff", "3c78ff"),
    "Ice": ("ffffff", "b8e4ff", "60b0ff", "2050e0"),
}
PALETTE_NAMES = tuple(PALETTES)


def parse_color(value: object) -> Color | None:
    if isinstance(value, str):
        found = re.fullmatch(r"#?([0-9A-Fa-f]{6})(?:[0-9A-Fa-f]{2})?", value)
        return tuple(bytes.fromhex(found[1])) if found else None
    if not isinstance(value, Sequence) or not 3 <= len(value) <= 4 or not all(isinstance(part, int) and not isinstance(part, bool) for part in value):
        return None
    red, green, blue, *white = (max(0, min(255, part)) for part in value)
    extra = white[0] if white else 0
    return min(255, red + extra), min(255, green + extra), min(255, blue + extra)


def hexed(color: Color) -> str:
    return "#{:02x}{:02x}{:02x}".format(*color)


def blend(stops: Sequence[Color], count: int) -> list[Color]:
    out = []
    for i in range(count):
        at = i / max(1, count - 1) * (len(stops) - 1)
        a, b = stops[int(at)], stops[min(len(stops) - 1, int(at) + 1)]
        out.append(tuple(round(x + (y - x) * (at - int(at))) for x, y in zip(a, b, strict=True)))
    return out


def step(value: object, now: int, low: int, high: int) -> int:
    """WLED also takes "~" for the next value, "~-10" for ten less and "r" for a random one."""
    if isinstance(value, bool):
        return now
    if isinstance(value, int | float):
        return max(low, min(high, int(value)))
    if value == "r":
        return random.randint(low, high)
    if isinstance(value, str) and (found := re.fullmatch(r"~(-?)(\d{0,3})", value)):
        size = int(found[2] or 1) * (-1 if found[1] else 1)
        return max(low, min(high, now + size)) if found[2] else low + (now + size - low) % (high - low + 1)
    return now


def flag(value: object, now: bool) -> bool:
    return (not now) if value == "t" else value if isinstance(value, bool) else now


class Wled:
    def __init__(self, light: Light) -> None:
        self.light = light
        self.colors: list[Color] = [(255, 160, 0), BLACK, BLACK]
        self.palette = 0
        self.part = 255
        self.started = time.monotonic()
        self.clients = 0
        self.port = 80
        self.saved_at = int(time.time())

    @property
    def tunable(self) -> bool:
        return self.light.white == models.ADJUSTABLE

    def look(self) -> tuple[Look, int]:
        state = self.light.state
        if state.kelvin:
            return Look([WHITE] * self.light.count, "solid"), max(0, min(255, round((state.kelvin - WARMEST) * 255 / (COLDEST - WARMEST))))
        return Look(state.colors or [BLACK] * self.light.count, state.effect or "solid", state.speed, state.reverse), 127

    def _colors(self, look: Look) -> list[Color]:
        if self.palette == 0 or look.colors != self._paint(look.effect, look.colors):
            return [look.colors[0], *self.colors[1:]]
        return self.colors

    def master(self) -> int:
        return max(1, min(255, round(self.light.level * 255 * 255 / self.part)))

    def state(self) -> dict:
        look, cct = self.look()
        count = self.light.count
        return {
            "on": self.light.rest.get("d1") == 1,
            "bri": self.master(),
            "transition": 0,
            "ps": self.light.scene_id,
            "pl": -1,
            "ledmap": 0,
            "nl": {"on": False, "dur": 60, "mode": 1, "tbri": 0, "rem": -1},
            "udpn": {"send": False, "recv": True, "sgrp": 1, "rgrp": 1},
            "lor": 1 if self.light.muted else 0,
            "mainseg": 0,
            "seg": [
                {
                    "id": 0,
                    "start": 0,
                    "stop": count,
                    "len": count,
                    "grp": 1,
                    "spc": 0,
                    "of": 0,
                    "on": True,
                    "frz": False,
                    "bri": self.part,
                    "cct": cct,
                    "set": 0,
                    "lc": 5 if self.tunable else 1,
                    "col": [list(color) for color in self._colors(look)],
                    "fx": NAMES.index(look.effect),
                    "sx": round(look.speed * 2.55),
                    "ix": 128,
                    "pal": self.palette,
                    "c1": 128,
                    "c2": 128,
                    "c3": 16,
                    "sel": True,
                    "rev": look.reverse,
                    "mi": False,
                    "o1": False,
                    "o2": False,
                    "o3": False,
                    "si": 0,
                    "m12": 0,
                }
            ],
        }

    def info(self) -> dict:
        light, count = self.light, self.light.count
        streaming = light.driver == "stream"
        pid = light.strip.found.pid if light.strip else 0
        return {
            "ver": VERSION,
            "vid": 2508020,
            "cn": "Kōsen",
            "release": "lepro-wled",
            "leds": {
                "count": count,
                "pwr": 0,
                "fps": light.rate(),
                "maxpwr": 0,
                "maxseg": 1,
                "bootps": 0,
                "seglc": [5 if self.tunable else 1],
                "lc": 5 if self.tunable else 1,
                "rgbw": False,
                "wv": 0,
                "cct": int(self.tunable),
            },
            "str": False,
            "name": light.settings["name"],
            "udpport": REALTIME,
            "simplifiedui": False,
            "live": bool(light.driver),
            "liveseg": 0,
            "lm": "DDP/UDP" if streaming else light.driver.capitalize(),
            "lip": light.by if streaming else "",
            "ws": self.clients,
            "fxcount": len(NAMES),
            "palcount": len(PALETTES),
            "cpalcount": 0,
            "maps": [{"id": 0}],
            "wifi": {"bssid": "", "rssi": 0, "signal": 100, "channel": 0},
            "fs": {"u": 1, "t": 1000, "pmt": self.saved_at},
            "ndc": 0,
            "arch": "lepro-wled",
            "core": __version__,
            "lwip": 0,
            "freeheap": 100000,
            "uptime": int(time.monotonic() - self.started),
            "opt": 0,
            "brand": "lepro-wled",
            "product": f"Lepro {models.name_of(pid)}".strip(),
            "mac": self.mac(),
            "ip": "",
        }

    def mac(self) -> str:
        mac = self.light.strip.found.mac or self.light.strip.address if self.light.strip else ""
        bare = re.sub(r"[^0-9a-f]", "", mac.lower())
        return bare if len(bare) == 12 else "000000000000"

    def presets(self) -> dict:
        return {"0": {}} | {str(s["id"]): {"n": s["name"], "on": True} for s in self.light.settings["scenes"]}

    def _paint(self, effect: str, now: Sequence[Color]) -> list[Color]:
        first, second, third = self.colors
        count = self.light.count
        name = PALETTE_NAMES[self.palette]
        if name == "* Color 1":
            return [first] * count
        if name == "* Colors 1 and 2":
            return protocol.stretch([first, second], count)
        if name == "* Color gradient":
            return blend([first, second, third] if third != BLACK else [first, second], count)
        if PALETTES[name]:
            return blend([parse_color(stop) for stop in PALETTES[name]], count)
        # One color alone would make most effects invisible.
        if effect in ("solid", "breathe", "blink", "comet") or len(set(now)) > 1:
            return list(now) or [first] * count
        return blend([parse_color(stop) for stop in PALETTES["Rainbow"]], count)

    def _segment(self, wanted: dict) -> dict:
        if wanted.keys() >= {"len", "grp", "set"}:
            # A program that puts the whole state back must not flatten a painted strip into its first color.
            now = self.state()["seg"][0]
            wanted = {key: value for key, value in wanted.items() if now.get(key) != value}
        look, _ = self.look()
        out: dict = {}
        colors, effect, speed, reverse = list(look.colors), look.effect, look.speed, look.reverse
        painted = False
        given = [parse_color(color) if color else None for color in wanted["col"][:3]] if isinstance(wanted.get("col"), list) else []
        self.colors = [new or old for new, old in zip([*given, None, None, None], self.colors, strict=False)]
        cct = wanted.get("cct")
        if self.tunable and isinstance(cct, int) and not isinstance(cct, bool) and (given[0] == WHITE if given and given[0] else self.light.state.kelvin):
            out["kelvin"] = cct if cct > 255 else WARMEST + max(0, cct) / 255 * (COLDEST - WARMEST)
        elif given and given[0] and self.palette in (0, 1):
            colors, painted = [given[0]] * self.light.count, True
        if "fx" in wanted and (chosen := step(wanted["fx"], NAMES.index(effect), 0, 255)) < len(NAMES):
            effect, painted = NAMES[chosen], True
        if "pal" in wanted and (chosen := step(wanted["pal"], self.palette, 0, 255)) < len(PALETTES):
            if chosen != self.palette:
                self.palette, painted = chosen, True
                colors = [self.colors[0]] * self.light.count if chosen == 0 else colors
        elif given and self.palette > 1:
            painted = True
        if "sx" in wanted:
            speed, painted = step(wanted["sx"], round(speed * 2.55), 0, 255) / 2.55, True
        if "rev" in wanted:
            reverse, painted = flag(wanted["rev"], reverse), True
        if painted:
            colors = self._paint(effect, colors)
        if isinstance(wanted.get("i"), list):
            colors, painted = self._single(wanted["i"], colors), True
        if painted and "kelvin" not in out:
            out["look"] = protocol.look(colors, effect, speed, reverse)
        if "bri" in wanted:
            self.part = step(wanted["bri"], self.part, 1, 255)
        if isinstance(wanted.get("on"), bool | str):
            out["on"] = flag(wanted["on"], self.light.rest.get("d1") == 1)
        return out

    def _single(self, items: list, colors: list[Color]) -> list[Color]:
        colors, at, span = list(colors), 0, None
        for item in items[:3000]:
            if isinstance(item, int) and not isinstance(item, bool):
                span = (span[0], item) if span and len(span) == 1 else (item,)
                at = span[0]
            elif color := parse_color(item):
                last = span[1] if span and len(span) == 2 else at + 1
                for i in range(max(0, at), min(last, len(colors))):
                    colors[i] = color
                at, span = max(at + 1, last), None
        return colors

    async def apply(self, body: dict, by: str) -> None:
        light = self.light
        if body.get("live") is True:
            light.lock(True, by)
        if isinstance(body.get("lor"), int):
            light.muted = bool(body["lor"])
            if light.muted:
                light.release("stream")
        if isinstance(body.get("ps"), int | str) and (chosen := step(body["ps"], light.scene_id, -1, 250)) > 0:
            await light.play_scene(chosen)
        change: dict = {}
        segments = body["seg"] if isinstance(body.get("seg"), list) else [body.get("seg")]
        master, bright = self.master(), "bri" in body
        for i, seg in enumerate(segments):
            if isinstance(seg, dict) and seg.get("id", i) == 0:
                change, bright = self._segment(seg), bright or "bri" in seg
        if bright:
            master = step(body.get("bri"), master, 0, 255)
            if master:
                change["level"] = master / 255 * self.part / 255
            else:
                change["on"] = False
        if "on" in body:
            change["on"] = flag(body["on"], light.rest.get("d1") == 1) and change.get("on", True)
        await light.change(**change)
        # Last, so that a program that stops its stream and switches off in one message does not flash the look from before.
        if body.get("live") is False:
            light.lock(False, by)


def ddp(data: bytes, count: int) -> tuple[dict[int, Color], bool] | None:
    if len(data) < 10 or data[0] >> 6 != 1 or data[0] & 0x06 or data[3] in (246, 250, 251):
        return None
    push = bool(data[0] & 0x01)
    width = 4 if data[2] >> 3 & 0x07 == 3 else 3
    start = int.from_bytes(data[4:8], "big") // width
    body = data[14 if data[0] & 0x10 else 10 :]
    size = int.from_bytes(data[8:10], "big")
    if len(body) < size or not push and data[0] & 0x08:
        return None
    return _pixels(body[:size], start, width, count), push


def raw(data: bytes, count: int) -> dict[int, Color]:
    return _pixels(data, 0, 3, count)


def _pixels(data: bytes, start: int, width: int, count: int) -> dict[int, Color]:
    many = min(len(data) // width, max(0, count - start))
    if width == 3:
        return {start + i: tuple(data[3 * i : 3 * i + 3]) for i in range(many)}
    return {start + i: parse_color(list(data[4 * i : 4 * i + 4])) for i in range(many)}


def realtime(data: bytes, count: int) -> tuple[dict[int, Color], float] | None:
    """The pixels of a WARLS, DRGB, DRGBW, DNRGB or DNRGBW packet and how long they hold. None for any other packet."""
    if len(data) < 2 or not 1 <= data[0] <= 5:
        return None
    kind, seconds = data[0], data[1]
    hold = float("inf") if seconds == 255 else float(seconds)
    if kind == 1:
        body = data[2:]
        return {body[i]: tuple(body[i + 1 : i + 4]) for i in range(0, len(body) - 3, 4) if body[i] < count}, hold
    width = 4 if kind in (3, 5) else 3
    if kind in (2, 3):
        return _pixels(data[2:], 0, width, count), hold
    if len(data) < 4:
        return None if seconds else ({}, hold)
    return _pixels(data[4:], int.from_bytes(data[2:4], "big"), width, count), hold


def catalog() -> dict:
    return {
        "effects": [
            {
                "id": name,
                "name": effect.label,
                "help": effect.help,
                "directions": bool(effect.back),
                "speed": "{s}" in effect.tail,
                "wled": i,
            }
            for i, (name, effect) in enumerate(EFFECTS.items())
        ],
        "palettes": [{"name": name, "colors": [f"#{stop}" for stop in stops]} for name, stops in PALETTES.items() if stops],
        "animations": list(protocol.ANIMATIONS),
        "kelvin": [protocol.WARM, protocol.COLD],
        "rate": FASTEST,
    }
