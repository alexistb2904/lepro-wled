from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import time
from collections import deque
from collections.abc import Callable, Sequence

from lepro_bluetooth import client, correct, models, protocol
from lepro_bluetooth.client import Found, State, Strip, Unreachable, read_state
from lepro_bluetooth.protocol import BLACK, Color

from .settings import Settings

log = logging.getLogger(__name__)

FASTEST = 20
LOUD_GAP = 0.06
LOOK_AGAIN = 30
PATIENT = 60
QUIET = 3.0
# A program that says "live" and then dies never says it stopped. Hyperion sends about 25 pictures per second even when nothing moves.
FIRST, PATIENCE = 2.0, 10.0
KEPT = ("d1", "d2", "d3", "d4", "d5", "d50", "d52")
OF_MODE = {protocol.WHITE: ("d3", "d4"), protocol.COLOR: ("d5",), protocol.SCENE: ("d50", "d52"), protocol.MUSIC: ("d60", "d52")}
MOST_SCENES = 250


class Light:
    def __init__(self, settings: Settings, scan=client.scan, make=Strip) -> None:
        self.settings, self.scan_with, self.make = settings, scan, make
        self.strip: Strip | None = None
        self.status, self.error = "none", ""
        # Shared by all the lights: two searches at the same time get in each other's way.
        self.turn = asyncio.Lock()
        # `rest` is what the strip shows when nothing drives it. `sent` is what it was last told, pictures of a stream included.
        self.rest: dict = {}
        self.sent: dict = {}
        self.fix = correct.chosen(settings)
        # The last look sent with its colors corrected, and the one it stands for. Kept on disk, or a restart would correct it twice.
        self.tuned: dict = settings["tuned"]
        self.stale = False
        self.driver, self.by, self.lit = "", "", True
        self.frame: tuple[list[Color], float | None, bool] | None = None
        self.canvas: list[Color] = []
        self.locked = self.muted = False
        self.heard = -math.inf
        self.loud: int | None = None
        self.sensed = {"source": protocol.STRIP, "animation": 1, "sensitivity": 50}
        self.before = protocol.SCENE
        self.times: deque[float] = deque(maxlen=FASTEST * 2 + 2)
        self.listeners: set[Callable[[], None]] = set()
        self._fresh, self._lost, self._order = asyncio.Event(), asyncio.Event(), asyncio.Lock()
        self._until = math.inf
        self._next = 0.0
        self._timer: asyncio.TimerHandle | None = None
        self._keeper: asyncio.Task | None = None
        self._pumper: asyncio.Task | None = None
        self._tasks: set[asyncio.Task] = set()

    @property
    def count(self) -> int:
        return self.strip.count if self.strip else client.SEGMENTS

    @property
    def plain(self) -> bool:
        return bool(self.strip and self.strip.found.plain)

    @property
    def white(self) -> str:
        return self.strip.found.white if self.strip else models.ADJUSTABLE

    @property
    def state(self) -> State:
        return read_state(self.rest, self.count)

    @property
    def level(self) -> float:
        if self.rest.get("d2") == protocol.MUSIC:
            return min(1.0, client.whole(self.rest.get("d52"), 1000) / 1000)
        return self.state.level if self.rest else 1.0

    @property
    def scene_id(self) -> int:
        return next((s["id"] for s in self.settings["scenes"] if self.rest and all(self.rest.get(k) == v for k, v in s["values"].items())), -1)

    def rate(self) -> int:
        now = time.monotonic()
        return round(sum(now - at < 2 for at in self.times) / 2)

    def changed(self) -> None:
        for tell in list(self.listeners):
            tell()

    def _set(self, status: str, error: str = "") -> None:
        if (status, error) != (self.status, self.error):
            self.status, self.error = status, error
            self.changed()

    def _later(self, work) -> None:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def start(self) -> None:
        self._pumper = asyncio.create_task(self._pump())
        if self.settings["strip"]:
            await self.use(self.settings["strip"])

    async def _settle(self) -> None:
        """Gives the light its own look back before the connection goes."""
        if self.driver:
            self.release(self.driver)
        if self._tasks:
            await asyncio.wait(set(self._tasks), timeout=3)

    async def close(self) -> None:
        await self._settle()
        for task in (self._keeper, self._pumper, *self._tasks):
            if task:
                task.cancel()
        if self._timer:
            self._timer.cancel()
        if self.strip:
            await self.strip.close()
        self.settings.save()

    async def scan(self, seconds: float = 6.0) -> list[Found]:
        async with self.turn:
            found = await self.scan_with(seconds)
        # A connected strip stops announcing itself, so a scan alone would make it vanish from the list.
        if self.strip and self.strip.connected and all(f.address != self.strip.address for f in found):
            found.insert(0, self.strip.found)
        return found

    async def use(self, address: str) -> None:
        await self._part()
        self.strip = self.make(address, on_report=self._adopt, on_lost=self._lost.set)
        self.settings["strip"] = address
        self.settings.save()
        self._set("searching")
        self._keeper = asyncio.create_task(self._keep())

    def adopt_settings(self) -> None:
        self.fix, self.tuned = correct.chosen(self.settings), self.settings["tuned"]

    async def leave(self) -> None:
        await self._part()
        self.settings["strip"] = ""
        self.settings.save()
        self._set("none")

    async def _part(self) -> None:
        await self._settle()
        if self._keeper:
            self._keeper.cancel()
            await asyncio.gather(self._keeper, return_exceptions=True)
        if self.strip:
            await self.strip.close()
        self.strip, self.rest, self.sent, self.stale = None, {}, {}, False

    async def _keep(self) -> None:
        wait = 2
        while True:
            self._lost.clear()
            try:
                if not self.strip.connected:
                    # One that hangs must not keep the others waiting for their turn.
                    async with self.turn, asyncio.timeout(PATIENT):
                        await self.strip.connect()
                    self._adopt(self.strip.raw)
                elif not self.driver:
                    self._adopt(await self.strip.read())
                else:
                    # A still picture sends nothing, and the link has to be used to stay open.
                    self.sent.pop("d50", None)
                    self._fresh.set()
            except (Unreachable, TimeoutError) as error:
                log.info("%s", error or "no answer")
                self._set("lost", str(error) or "The light does not answer.")
                await asyncio.sleep(wait)
                wait = min(60, wait * 2)
                continue
            wait = 2
            self._set("connected")
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._lost.wait(), LOOK_AGAIN)
                self._set("lost", "The strip hung up. Trying again.")

    def _adopt(self, raw: dict) -> None:
        self.sent.update(raw)
        raw = correct.asked(raw, self.tuned)
        if self.driver:
            self._fresh.set()
        if self.driver and self.rest:
            return
        if not self.stale or raw.get("d1") == 1:
            self.stale = bool(self.driver)
            before = dict(self.rest)
            self.rest.update({key: raw[key] for key in KEPT if key in raw})
            if self.rest != before:
                self.changed()

    def _ready(self) -> Strip:
        if not self.strip or self.status != "connected":
            raise Unreachable({"none": "No strip is connected.", "searching": "Still connecting to the strip."}.get(self.status, self.error))
        return self.strip

    def _broken(self) -> None:
        if self.status == "connected":
            self._lost.set()

    def _note(self, values: dict) -> Callable[[], None]:
        # Noted before the strip answers: a stream can start or stop meanwhile, and what it sends next has to win.
        before = {key: self.sent.get(key) for key in values}
        self.sent.update(values)

        def undo() -> None:
            self.sent.update({key: before[key] for key, value in values.items() if self.sent.get(key) == value})

        return undo

    async def _write(self, values: dict) -> None:
        strip, undo = self._ready(), self._note(values)
        try:
            await strip.write(values)
        except Unreachable:
            undo()
            self._broken()
            raise

    def _whole(self, points: dict) -> dict:
        mode = points.get("d2", protocol.SCENE)
        return {"d1": 1, "d2": mode} | {key: points[key] for key in OF_MODE.get(mode, ()) if key in points}

    def _tune(self, values: dict, target: dict) -> dict:
        key = {protocol.SCENE: "d50", protocol.COLOR: "d5"}.get(target.get("d2"))
        if not isinstance(target.get(key), str) or not values.keys() & {key, "d52"}:
            return values
        wire = correct.wire(target, self.fix)[key]
        self.tuned[key] = [wire, target[key]]
        return values if key not in values and self.sent.get(key) == wire else {**values, key: wire}

    async def _put(self, patch: dict) -> None:
        async with self._order:
            self._ready()
            target = self.rest | patch
            on = target.get("d1") == 1
            if self.driver:
                if "d1" in patch and on != self.lit:
                    await self._write({"d1": int(on)})
                    self.lit = on
                self._fresh.set()
            elif on:
                stale, self.stale = self.stale, False
                values = self._whole(target) if stale or self.rest.get("d1") != 1 else patch
                try:
                    if values:
                        await self._write(self._tune(values, target))
                except Unreachable:
                    self.stale = self.stale or stale
                    raise
            else:
                if self.sent.get("d1") != 0:
                    await self._write({"d1": 0})
                # Whether a look sent to a strip that is off would light it is not known, so it waits for the next switch on.
                self.stale = self.stale or bool(patch.keys() - {"d1"})
            self.rest = target
        self.changed()

    async def change(self, **asked: object) -> None:
        if patch := self.plan(**asked):
            await self._put(patch)

    def plan(self, on: bool | None = None, level: float | None = None, kelvin: float | None = None, scene: str | None = None, look: dict | None = None) -> dict:
        """What to send for a change. A ValueError when the light can't do it."""
        patch: dict = dict(look or {})
        if kelvin is not None:
            if self.white == models.NO_WHITE:
                raise ValueError("This light has no white. Pick a color instead.")
            if self.white == models.WARM_ONLY:
                kelvin = protocol.WARM
            patch = {"d2": protocol.WHITE, "d4": protocol.warmth(kelvin)}
        elif scene is not None:
            patch = {"d2": protocol.SCENE, "d50": scene}
        if self.plain:
            patch = protocol.plain(patch)
        mode = patch.get("d2", self.rest.get("d2", protocol.SCENE))
        if level is None and (mode != self.rest.get("d2") or "d5" in patch):
            level = self.level
        if level is not None:
            patch |= protocol.brightness(mode, level, self.rest | patch)
        if on is not None:
            patch["d1"] = int(on)
        return patch

    async def refit(self) -> None:
        """Shows the same look again after the color profile changed."""
        self.fix = correct.chosen(self.settings)
        self.settings.save()
        self.stale = True
        with contextlib.suppress(Unreachable):
            await self._put({})
        self.changed()

    async def listen(self, on: bool, source: int = protocol.STRIP, animation: int = 1, sensitivity: int = 50) -> None:
        self.loud = None
        if on and self.plain:
            raise ValueError("This light has no music mode.")
        if on:
            self.take()
        if not on:
            if self.rest.get("d2") == protocol.MUSIC:
                await self._put({"d2": self.before})
            return
        level = protocol.brightness(protocol.MUSIC, self.level, {})
        if self.rest.get("d2") != protocol.MUSIC:
            self.before = self.rest.get("d2", protocol.SCENE)
        self.sensed = {"source": source, "animation": animation, "sensitivity": sensitivity}
        await self._put({"d1": 1, "d2": protocol.MUSIC, "d60": protocol.music(source, animation, sensitivity), **level})

    def hear(self, level: int) -> None:
        self.loud = max(0, min(100, level))
        self._fresh.set()

    def save_scene(self, name: str) -> dict:
        self._ready()
        scenes = self.settings["scenes"]
        values = {key: value for key, value in self._whole(self.rest).items() if key != "d1"}
        kept = next((s for s in scenes if s["name"] == name), None)
        if not kept:
            free = next((i for i in range(1, MOST_SCENES + 1) if all(s["id"] != i for s in scenes)), None)
            if not free:
                raise ValueError(f"{MOST_SCENES} scenes at most")
            kept = {"id": free, "name": name}
            scenes.append(kept)
        kept["values"] = values
        self.settings.save()
        self.changed()
        return kept

    def drop_scene(self, number: int) -> bool:
        left = [s for s in self.settings["scenes"] if s["id"] != number]
        gone = len(left) < len(self.settings["scenes"])
        self.settings["scenes"] = left
        self.settings.save()
        self.changed()
        return gone

    def scene(self, number: int) -> dict | None:
        found = next((s for s in self.settings["scenes"] if s["id"] == number), None)
        if not found:
            return None
        values = {k: v for k, v in found["values"].items() if k in protocol.WRITABLE}
        return {**(protocol.plain(values) if self.plain else values), "d1": 1}

    async def play_scene(self, number: int) -> bool:
        values = self.scene(number)
        if values:
            await self._put(values)
        return bool(values)

    def begin(self, driver: str, by: str) -> None:
        if (driver, by) == (self.driver, self.by):
            return
        self.driver, self.by, self.lit, self.stale = driver, by, True, True
        self.frame, self.canvas = None, [BLACK] * self.count
        self.times.clear()
        self.changed()

    def show(self, driver: str, colors: Sequence[Color], level: float | None = None, exact: bool = False) -> bool:
        if driver != self.driver:
            return False
        self.frame = list(colors), level, exact
        self._fresh.set()
        return True

    def release(self, driver: str) -> None:
        if driver == self.driver:
            self.driver, self.by, self.frame = "", "", None
            self._later(self._restore())
            self.changed()

    async def _restore(self) -> None:
        with contextlib.suppress(Unreachable):
            await self._put({})

    def take(self) -> None:
        self.muted = self.locked or time.monotonic() - self.heard < QUIET
        self.driver, self.by, self.frame = "", "", None

    def lock(self, on: bool, by: str) -> None:
        self.locked, self.muted = on, False
        if on:
            self.begin("stream", by)
            self._expect(time.monotonic() + FIRST)
        else:
            self.release("stream")

    def receive(self, by: str, pixels: dict[int, Color], hold: float, show: bool = True) -> None:
        now = time.monotonic()
        starts = not self.locked and now - self.heard > QUIET
        self.heard = now
        if starts:
            self.muted = False
        if self.muted or not self.strip or self.driver not in ("", "stream") and not starts:
            return
        if self.driver != "stream":
            self.begin("stream", by)
        for i, color in pixels.items():
            if 0 <= i < len(self.canvas):
                self.canvas[i] = color
        self._expect(now + (max(hold, PATIENCE) if self.locked else hold))
        if show:
            self.show("stream", self.canvas)

    def _expect(self, until: float) -> None:
        self._until = until
        if until < math.inf and not self._timer:
            self._timer = asyncio.get_running_loop().call_later(max(0, until - time.monotonic()), self._late)

    def _late(self) -> None:
        self._timer = None
        if time.monotonic() >= self._until:
            if self.driver == "stream" and self.frame:
                self.locked = False
            self.release("stream")
        else:
            self._expect(self._until)

    def _wanted(self) -> dict:
        if self.driver:
            if not self.frame or not self.lit:
                return {}
            colors, level, exact = self.frame
            dimmed = protocol.dim(self.level if level is None else level)
            shown = protocol.stretch(colors, self.count)
            if self.fix and not exact:
                fixed = {color: self.fix(color, dimmed / 1000) for color in set(shown)}
                shown = [fixed[color] for color in shown]
            values = {"d1": 1, "d2": protocol.SCENE, "d50": protocol.scene(shown), "d52": dimmed}
            return protocol.plain(values) if self.plain else values
        if self.loud is not None and self.rest.get("d2") == protocol.MUSIC and self.rest.get("d1") == 1:
            return {"d62": protocol.loudness(self.loud, self.sensed["animation"])}
        return {}

    async def _pump(self) -> None:
        while True:
            await self._fresh.wait()
            self._fresh.clear()
            values = {key: value for key, value in self._wanted().items() if self.sent.get(key) != value}
            if not values:
                continue
            began, undo = time.monotonic(), self._note(values)
            try:
                taken = await self._ready().stream(values)
            except Unreachable:
                undo()
                self._broken()
                await asyncio.sleep(1)
                self._fresh.set()
                continue
            if not taken:
                undo()
                await asyncio.sleep(0.01)
                self._fresh.set()
                continue
            self.times.append(began)
            gap = LOUD_GAP if "d62" in values else 1 / max(1, min(FASTEST, self.settings["rate"]))
            # Counted from the time planned, because a sleep often ends a little early.
            self._next = max(began, self._next) + gap
            await asyncio.sleep(max(0, self._next - time.monotonic()))
