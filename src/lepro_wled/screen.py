from __future__ import annotations

import asyncio
import colorsys
import json
import logging
import math
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import mss
from lepro_bluetooth.protocol import BLACK, Color
from PIL import Image, ImageDraw, ImageFilter

from .grab import HIGH, WIDE, Full, Shared, Shrunk, small
from .light import Light, Unreachable
from .wled import hexed

log = logging.getLogger(__name__)

SIDES = ("left", "top", "right", "bottom", "all")
SOFT = 4
DEPTH = 0.3
BARS_LAST = 1.5
SHARE_AGAIN = 30
# Several lights that follow one screen share a picture this fresh.
SAME = 0.02
DRAFT = 15
PATIENCE = 8
TEST = (("sides", 6), ("top", 5), ("tour", 12), ("sunset", 6), ("black", 3))
WAYLAND = "This session uses Wayland, which does not let a program read the screen the way this mode needs. Log in with an X11 (Xorg) session to use it."
# Option: lowest, highest and default.
NUMBERS = {"rate": (1, 25, 15), "smooth": (0, 1, 0.1), "vivid": (0, 2, 1.25), "brightness": (10, 100, 100), "least": (0, 50, 0)}


def obstacle() -> str:
    wayland = sys.platform.startswith("linux") and (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("XDG_SESSION_TYPE") == "wayland")
    return WAYLAND if wayland else ""


def inside(area: dict, margins: dict) -> dict:
    def cut(side: str, whole: int) -> int:
        return max(0, min(round(whole * 0.45), margins.get(side, 0)))

    left, top = cut("left", area["width"]), cut("top", area["height"])
    return {
        "left": area["left"] + left,
        "top": area["top"] + top,
        "width": area["width"] - left - cut("right", area["width"]),
        "height": area["height"] - top - cut("bottom", area["height"]),
    }


def _number(value: object, low: float, high: float) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and low <= value <= high


def clean(options: object) -> dict:
    """Checks what the page or a settings file says, and fills in the rest."""
    given = options if isinstance(options, dict) else {}
    out: dict = {}
    for key, (low, high, default) in NUMBERS.items():
        out[key] = given.get(key, default)
        if not _number(out[key], low, high):
            raise ValueError(f"{key} is a number from {low} to {high}")
    monitor = given.get("monitor", 0)
    if not _number(monitor, 0, 32) or not isinstance(monitor, int):
        raise ValueError("monitor is a number, 0 for the main screen")
    bars = given.get("bars", True)
    if not isinstance(bars, bool):
        raise ValueError("bars is true or false")
    margins = given.get("margins", {})
    if not isinstance(margins, dict) or margins.keys() - set(SIDES[:4]) or not all(_number(n, 0, 2000) for n in margins.values()):
        raise ValueError("margins has left, top, right and bottom, from 0 to 2000 pixels")
    parts = given.get("parts", [])
    if not isinstance(parts, list) or len(parts) > 1024 or not all(isinstance(p, dict) for p in parts):
        raise ValueError("parts is a list of sections")
    return {**out, "monitor": monitor, "bars": bars, "margins": {side: round(n) for side, n in margins.items()}, "parts": [_part(p) for p in parts]}


def _part(part: dict) -> dict:
    side, first, last, begin, end = part.get("side"), part.get("first"), part.get("last"), part.get("from", 0), part.get("to", 1)
    if side not in (*SIDES, "none") or not all(_number(n, 1, 1000) and isinstance(n, int) for n in (first, last)) or first > last:
        raise ValueError(f"a section has a side ({', '.join(SIDES)}), and a first and a last LED")
    if not _number(begin, -0.5, 1.5) or not _number(end, -0.5, 1.5) or begin > end:
        raise ValueError("a section goes from 0 to 1 along its side, and from -0.5 to 1.5 when it is longer than the screen")
    out = {"side": side, "first": first, "last": last, "flip": part.get("flip") is True, "from": begin, "to": end, "hand": part.get("hand") is True}
    zone, far = part.get("zone"), part.get("far", 0)
    if not _number(far, 0, 1):
        raise ValueError("far is a number from 0 to 1")
    if zone is None:
        return out
    if not isinstance(zone, list) or len(zone) != 4 or not all(_number(n, -0.5, 1.5) for n in zone) or zone[2] - zone[0] < 0.01 or zone[3] - zone[1] < 0.01:
        raise ValueError("zone has the left, top, right and bottom of a part of the screen, from 0 to 1")
    return {**out, "far": far, "zone": zone, "own": part.get("own") is True}


def around(count: int) -> list[dict]:
    """Where a strip goes until someone says so: up the left side, across the top and down the right one."""
    side = round(count * 9 / 34)
    if not side:
        return [_part({"side": "all", "first": 1, "last": count})]
    return [
        _part({"side": "left", "first": 1, "last": side, "flip": True}),
        _part({"side": "top", "first": side + 1, "last": count - side}),
        _part({"side": "right", "first": count - side + 1, "last": count}),
    ]


def spots(parts: list[dict], count: int) -> list:
    """For each LED its place on the screen, from 0 to 1: a point, or an area. None leaves it dark, a side alone means the whole of it."""
    out: list = [None] * count
    for p in parts:
        n = p["last"] - p["first"] + 1
        for i in range(n if p["side"] != "none" else 0):
            if p["first"] - 1 + i >= count:
                break
            if "zone" in p:
                whole = count == 1 or p["side"] == "all"
                out[p["first"] - 1 + i] = onto(p["zone"]) if whole else share(p, n - i - 1 if p["flip"] else i, n)
                continue
            along = max(0, min(1, p["from"] + (n - i - 0.5 if p["flip"] else i + 0.5) / n * (p["to"] - p["from"])))
            places = {"left": (0, along), "right": (1, along), "top": (along, 0), "bottom": (along, 1)}
            out[p["first"] - 1 + i] = p["side"] if count == 1 or p["side"] == "all" else places[p["side"]]
    return out


def share(part: dict, i: int, n: int) -> tuple:
    """What one LED of a section takes of its zone. The farther it is, the more it takes of its neighbors too."""
    left, top, right, bottom = part["zone"]
    begin, end = max(0, i / n - part["far"] / 2), min(1, (i + 1) / n + part["far"] / 2)
    if part["side"] in ("left", "right"):
        return onto((left, top + begin * (bottom - top), right, top + end * (bottom - top)))
    return onto((left + begin * (right - left), top, left + end * (right - left), bottom))


def onto(area) -> tuple:
    """An area kept on the screen. What is past an edge, as the end of a strip longer than the screen, takes the color of that edge."""

    def side(begin: float, end: float) -> tuple:
        return (0, 0.05) if end <= 0 else (0.95, 1) if begin >= 1 else (max(0, begin), min(1, end))

    (left, right), (top, bottom) = side(area[0], area[2]), side(area[1], area[3])
    return left, top, right, bottom


def read(picture: Image.Image, places: list, vivid: float = 1.25) -> list[Color]:
    """The color of each place. The blur makes neighbors melt together, corners included."""
    soft = picture.filter(ImageFilter.GaussianBlur(SOFT)).load()
    whole: dict[str | tuple, Color] = {}

    def mean(side: str | tuple) -> Color:
        if side not in whole:
            sides = {"left": (0, 0, DEPTH, 1), "right": (1 - DEPTH, 0, 1, 1), "top": (0, 0, 1, DEPTH), "bottom": (0, 1 - DEPTH, 1, 1)}
            left, top, right, bottom = sides.get(side, (0, 0, 1, 1)) if isinstance(side, str) else side
            box = (left * WIDE, top * HIGH, right * WIDE, bottom * HIGH)
            whole[side] = picture.resize((1, 1), Image.BOX, box=box).getpixel((0, 0))
        return whole[side]

    def at(place) -> Color:
        return mean(place) if isinstance(place, str) or len(place) == 4 else soft[round(place[0] * (WIDE - 1)), round(place[1] * (HIGH - 1))]

    return [BLACK if place is None else bright(at(place), vivid) for place in places]


def bright(color: Color, vivid: float) -> Color:
    # A LED at half its power still looks bright, and the mean of a picture is paler than the picture.
    h, s, v = colorsys.rgb_to_hsv(*(part / 255 for part in color))
    return tuple(round(part * 255) for part in colorsys.hsv_to_rgb(h, min(1, s * vivid), v**1.4))


def glide(before: list[Color] | None, after: list[Color], part: float) -> list[Color]:
    if not before or len(before) != len(after):
        return after

    def near(a: int, b: int) -> int:
        # At least one step each time, or a slow glide would stop short of its aim.
        return b if abs(b - a) < 2 else a + (round((b - a) * part) or (1 if b > a else -1))

    return [tuple(near(a, b) for a, b in zip(p, q, strict=True)) for p, q in zip(before, after, strict=True)]


def lift(color: Color, least: int) -> Color:
    """A color no darker than `least`, its hue kept. Black has none and turns to a faint white, without a jump in between."""
    top = max(color)
    if top >= least:
        return color
    hue = min(1, top / 16)
    return tuple(round(least * (c / top * hue + 1 - hue)) if top else least for c in color)


def test_picture(at: float) -> tuple[Image.Image, str] | None:
    for step, length in TEST:  # noqa: B007
        if at < length:
            break
        at -= length
    else:
        return None
    picture = Image.new("RGB", (WIDE, HIGH))
    draw = ImageDraw.Draw(picture)
    if step == "sides":
        # The colors the page gives to each side.
        draw.rectangle((0, 0, WIDE // 2 - 1, HIGH), "#00ff3c")
        draw.rectangle((WIDE // 2, 0, WIDE, HIGH), "#ff0000")
    elif step == "top":
        draw.rectangle((0, 0, WIDE, HIGH // 3), "#0050ff")
    elif step == "tour":
        way = at / length * 2 * (WIDE + HIGH)
        if way < WIDE:
            x, y = way, 0
        elif way < WIDE + HIGH:
            x, y = WIDE, way - WIDE
        elif way < 2 * WIDE + HIGH:
            x, y = 2 * WIDE + HIGH - way, HIGH
        else:
            x, y = 0, 2 * (WIDE + HIGH) - way
        draw.ellipse((x - 11, y - 11, x + 11, y + 11), "white")
    elif step == "sunset":
        for y in range(HIGH):
            down = y / (HIGH - 1)
            draw.line((0, y, WIDE, y), (round(40 + 200 * down), round(30 + 60 * down), round(140 - 110 * down)))
        draw.ellipse((44, 9, 56, 21), "#ffb020")
        picture = picture.filter(ImageFilter.GaussianBlur(2))
    return picture, step


def bars_of(picture: Image.Image) -> tuple[int, int] | None:
    """How many columns and rows are black on both sides at once, as around a film. None for a picture all black, which says nothing."""
    light = picture.convert("L").tobytes()
    out = []
    for lines in ([light[y * WIDE : (y + 1) * WIDE] for y in range(HIGH)], [light[x::WIDE] for x in range(WIDE)]):
        lit = [i for i, line in enumerate(lines) if max(line) > 14]
        if not lit:
            return None
        before, after = lit[0], len(lines) - 1 - lit[-1]
        # The line where the film begins is half black.
        out.append(min(before, after) + 1 if min(before, after) and abs(before - after) < 2 and before < len(lines) // 3 else 0)
    return out[1], out[0]


# Windows and X11 want a screen read from one same thread, and several lights share it.
READER = ThreadPoolExecutor(1, "screen")


class Sight:
    """Reads a part of a screen."""

    def __init__(self) -> None:
        self.tries = 0
        self.display = self.shared = self.shrunk = None
        self.retry, self.full = -math.inf, False
        self.users: set[Follow] = set()
        self.last: Image.Image | None = None
        self.at = -math.inf
        self.bars, self.guess, self.since = (0, 0), (0, 0), 0.0
        self.cut: tuple | None = None

    async def look(self, monitor: int, margins: dict) -> Image.Image:
        return await asyncio.get_running_loop().run_in_executor(READER, self._look, monitor, margins)

    async def monitors(self) -> list[dict]:
        return await asyncio.get_running_loop().run_in_executor(READER, self._monitors)

    async def close(self) -> None:
        await asyncio.get_running_loop().run_in_executor(READER, self._close)

    def film(self, picture: Image.Image) -> Image.Image:
        """The picture without the black bars of a film. New bars have to last, or a dark scene would pass for them."""
        if self.cut and self.cut[0] is picture:
            return self.cut[1]
        now, seen = time.monotonic(), bars_of(picture)
        if seen is not None:
            if seen != self.guess:
                self.guess, self.since = seen, now
            if now - self.since > BARS_LAST or seen[0] < self.bars[0] or seen[1] < self.bars[1]:
                self.bars = seen
        x, y = self.bars
        out = picture.resize((WIDE, HIGH), Image.BOX, box=(x, y, WIDE - x, HIGH - y)) if x or y else picture
        # While bars are still being timed, the same picture has to be looked at again.
        self.cut = (picture, out) if self.guess == self.bars else None
        return out

    def _open(self):
        self.display = self.display or mss.MSS()
        return self.display

    def _monitors(self) -> list[dict]:
        fresh = not self.shared and not self.shrunk
        try:
            return [
                {"id": i, "name": m.get("name") or f"Screen {i}", "width": m["width"], "height": m["height"], "main": bool(m.get("is_primary"))}
                for i, m in enumerate(self._open().monitors[1:], 1)
            ]
        finally:
            if fresh:
                self._close()

    def _area(self, monitor: int) -> dict:
        every = self._open().monitors[1:]
        if not every:
            raise OSError("no screen was found")
        if 0 < monitor <= len(every):
            return every[monitor - 1]
        return next((m for m in every if m.get("is_primary")), every[0])

    def _look(self, monitor: int, margins: dict) -> Image.Image:
        if len(self.users) > 1 and self.last and time.monotonic() - self.at < SAME:
            return self.last
        area = inside(self._area(monitor), margins)
        if sys.platform == "win32":
            picture = self._windows(area)
        else:
            taken = self.display.grab(area)
            picture = small(taken.bgra, *taken.size)
        # The same object for the same picture is what tells the rest that there is nothing to do.
        if picture is not self.last and picture != self.last:
            self.last = picture
        self.at = time.monotonic()
        return self.last

    def _windows(self, area: dict) -> Image.Image:
        if self.shared and self.shared.area != area:
            self._unshare(0)
        if not self.shared and time.monotonic() >= self.retry:
            try:
                self.shared, self.full, self.tries = Shared(area), False, 0
            except OSError as error:
                self.full = isinstance(error, Full)
                # Windows shares a screen with four programs at most, and never one that is turned.
                # The first refusal may only be another light that has not let go of the screen yet.
                self.retry = time.monotonic() + (SHARE_AGAIN if self.tries else 1)
                self.tries += 1
        if self.shared:
            try:
                return self.shared.grab()
            except OSError:
                self._unshare(1)
                # The screen may have another size now.
                self.display.close()
                self.display = None
        self.shrunk = self.shrunk or Shrunk()
        return self.shrunk.grab(area)

    def _unshare(self, wait: float) -> None:
        self.shared.close()
        self.shared, self.retry = None, time.monotonic() + wait

    def _close(self) -> None:
        for one in (self.shared, self.shrunk, self.display):
            if one:
                one.close()
        self.display = self.shared = self.shrunk = self.last = self.cut = None
        self.retry, self.full, self.tries = -math.inf, False, 0


class Follow:
    def __init__(self, light: Light, sights: dict[str, Sight] | None = None) -> None:
        self.light = light
        # One reader for each part of a screen, whatever the number of lights that follow it.
        self.sights = {} if sights is None else sights
        self.on = False
        self.testing: float | None = None
        self.draft: tuple[list[Color], float, bool] | None = None
        self.error, self.step = "", ""
        self.patience = 0.0
        self.picture: Image.Image | None = None
        self.colors: list[Color] | None = None
        self.task: asyncio.Task | None = None
        try:
            self.options = clean(light.settings["screen"])
        except ValueError:
            self.options = clean({})
        self.sight = self._sight()

    def _sight(self) -> Sight:
        key = json.dumps([self.options["monitor"], self.options["margins"]], sort_keys=True)
        if key not in self.sights:
            self.sights[key] = Sight()
        return self.sights[key]

    async def _leave(self, sight: Sight) -> None:
        sight.users.discard(self)
        if not sight.users:
            # Windows shares a screen with four programs: the place goes back at once.
            await sight.close()

    @property
    def busy(self) -> bool:
        return self.on or self.testing is not None or self.draft is not None

    def set(self, patch: dict) -> None:
        known = self.options.keys()
        if patch.keys() - known:
            raise ValueError(f"known options: {', '.join(known)}")
        self.options = clean(self.options | patch)
        if not self.task:
            self.sight = self._sight()
        self.light.settings["screen"] = self.options
        self.light.settings.save()
        self.light.changed()

    async def act(self, action: str) -> None:
        if action == "toggle":
            action = "off" if self.on else "on"
        if action == "on":
            if reason := obstacle():
                raise ValueError(reason)
            try:
                await self.sight.look(self.options["monitor"], self.options["margins"])
                self._drive(on=True)
            except Exception as error:
                if not self.sight.users:
                    await self.sight.close()
                raise error if isinstance(error, Unreachable) else OSError(f"The screen can't be read: {error}") from error
        elif action == "test":
            self.patience = time.monotonic() + PATIENCE
            self._drive(on=self.on, testing=time.monotonic())
        elif action == "off":
            await self.stop()
        else:
            raise ValueError("action is on, off, toggle or test")

    def paint(self, colors: list[Color], exact: bool = False) -> None:
        """Shows these colors for a moment. Exact ones skip the brightness of the mode and the color profile."""
        if not colors:
            self.draft = None
            return
        count = self.light.count
        shown = (list(colors) + [BLACK] * count)[:count], time.monotonic() + DRAFT, exact
        self._drive(on=self.on, draft=shown)

    def _drive(self, on: bool = False, testing: float | None = None, draft: tuple | None = None) -> None:
        if self.light.status != "connected":
            raise Unreachable(self.light.error or "No strip is connected.")
        self.on, self.testing, self.draft = on, testing, draft
        self.light.begin("screen", "this computer")
        if not self.task or self.task.done():
            self.task = asyncio.create_task(self._run())
        self.light.changed()

    async def stop(self) -> None:
        self.on, self.testing, self.draft = False, None, None
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        self.light.changed()

    async def close(self) -> None:
        await self.stop()
        await self._leave(self.sight)

    def _expire(self, now: float) -> None:
        if self.testing is not None and now - self.testing >= sum(length for _, length in TEST):
            self.testing = None
        if self.draft and self.draft[1] < now:
            self.draft = None

    async def _run(self) -> None:
        seen: tuple = ()
        aim: list[Color] = []
        self.colors = None
        self.sight = self._sight()
        self.sight.users.add(self)
        try:
            while self.light.driver == "screen":
                began, options = time.monotonic(), self.options
                self._expire(began)
                if not self.busy:
                    break
                rate, step = options["rate"], ""
                try:
                    if self.draft:
                        picture = None
                    elif self.testing is not None:
                        # The clock of the test waits for the strip, or the first pictures would be over before it shows them.
                        if began < self.patience and not self.light.times:
                            self.testing = began
                        picture, step = test_picture(began - self.testing)
                    else:
                        if self.sight is not (wanted := self._sight()):
                            await self._leave(self.sight)
                            self.sight = wanted
                            wanted.users.add(self)
                        picture = await self.sight.look(options["monitor"], options["margins"])
                        if options["bars"]:
                            picture = self.sight.film(picture)
                except Exception as error:
                    if not self.error:
                        log.warning("the screen can't be read: %s", error)
                        self.error = str(error) or type(error).__name__
                        self.light.changed()
                    # A screen was unplugged or changed: start over with those there now.
                    await self.sight.close()
                    await asyncio.sleep(1)
                    continue
                if self.error or step != self.step:
                    self.error, self.step = "", step
                    self.light.changed()
                self.picture = picture
                if picture:
                    count = self.light.count
                    # Most of the time nothing moves on a screen: the same picture gives the same colors.
                    if not (seen and seen[0] is picture and seen[1] is options and seen[2] == count):
                        places, least = spots(options["parts"] or around(count), count), round(options["least"] * 2.55)
                        read_now = read(picture, places, options["vivid"])
                        seen, aim = (picture, options, count), [lift(c, least) if at else c for c, at in zip(read_now, places, strict=True)]
                    smooth = options["smooth"]
                    colors = self.colors if self.colors == aim else glide(self.colors, aim, 1 - math.exp(-1 / (rate * smooth)) if smooth else 1)
                else:
                    colors, seen = self.draft[0], ()
                exact = bool(self.draft and self.draft[2])
                level = 1 if exact else options["brightness"] / 100
                if colors is not self.colors or self.light.frame is None or self.light.frame[1:] != (level, exact):
                    self.colors = colors
                    self.light.show("screen", colors, level, exact)
                await asyncio.sleep(max(0.005, 1 / rate - (time.monotonic() - began)))
        finally:
            if self.task is asyncio.current_task():
                self.task = None
            self.on, self.testing, self.draft = False, None, None
            self.picture, self.colors, self.error, self.step = None, None, "", ""
            self.light.release("screen")
            await asyncio.shield(self._leave(self.sight))

    def status(self) -> dict:
        return {
            "on": self.on,
            "testing": self.testing is not None,
            "painting": bool(self.draft and not self.draft[2]),
            "trying": bool(self.draft and self.draft[2]),
            "step": self.step,
            "error": self.error,
            "obstacle": obstacle(),
            "slow": self.sight.full,
            "options": self.options,
            "layout": self.options["parts"] or around(self.light.count),
        }

    def view(self) -> dict:
        return {
            "wide": WIDE,
            "high": HIGH,
            "pixels": self.picture.tobytes().hex() if self.picture else "",
            "colors": [hexed(color) for color in self.colors or []],
            "step": self.step,
            "slow": self.sight.full,
        }
