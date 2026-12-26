from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from bleak import BleakClient, BleakScanner
from bleak.exc import BleakError

from . import correct, models, protocol
from .protocol import Color

log = logging.getLogger(__name__)

ANSWER = 3.0
WAITING = 4
SEGMENTS = 25
BROKEN = (BleakError, OSError, EOFError, asyncio.TimeoutError)
# Listening without asking every device around for its name, which would disturb a headset. Linux needs a filter for that.
QUIET = {"scanning_mode": "passive"} if sys.platform == "win32" else {}


SILENT = (
    "No Lepro strip can be heard. Either it has no power, or it is too far away, or another device is connected to it. "
    "Check the power, bring the strip closer, and close the Lepro app on your phone and any other program that uses the strip."
)
WEAK = -80


class Unreachable(ConnectionError):
    pass


@dataclass(frozen=True)
class State:
    on: bool = False
    level: float = 1.0
    colors: list[Color] = field(default_factory=list)
    effect: str = ""
    speed: int = 50
    reverse: bool = False
    kelvin: int = 0
    raw: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Found:
    address: str
    name: str = "Lepro"
    signal: int = 0
    mac: str = ""
    pid: int = 0
    version: int = 2
    device: object = None
    owned: bool = True

    @property
    def model(self) -> str:
        return models.name_of(self.pid)

    @property
    def support(self) -> str:
        return models.support(self.pid, self.version)

    @property
    def refusal(self) -> str:
        return models.refusal(self.pid, self.version)


def whole(value: object, default: int = 0) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else default


def recognize(device, adv) -> Found | None:
    data = adv.manufacturer_data.get(protocol.COMPANY)
    if data is None or protocol.ADVERTISED not in adv.service_uuids:
        return None
    # macOS hides the real address, so the MAC that makes the key has to come from the advertisement.
    mac = ":".join(f"{byte:02X}" for byte in data[3:9]) if len(data) >= 9 else device.address
    version = data[1] if len(data) > 1 else 2
    pid = int.from_bytes(data[9:13], "big") if version > 1 and len(data) >= 13 else 0
    return Found(device.address, adv.local_name or device.name or "Lepro", adv.rssi, mac, pid, version, device, not data or data[0] & 0x80 != 0)


async def listen(work):
    try:
        return await work
    except BROKEN as error:
        raise Unreachable(f"Bluetooth is off or missing on this computer. Turn it on, then try again. ({error or type(error).__name__})") from error


async def scan(seconds: float = 6.0) -> list[Found]:
    seen = await listen(BleakScanner.discover(timeout=seconds, return_adv=True, **QUIET))
    found = [light for device, adv in seen.values() if (light := recognize(device, adv))]
    return sorted(found, key=lambda light: -light.signal)


async def find(address: str) -> Found | None:
    kept: list[Found] = []

    def ours(device, adv) -> bool:
        light = recognize(device, adv)
        if not light or address.upper() not in (light.address.upper(), light.mac):
            return False
        kept.append(light)
        return True

    await listen(BleakScanner.find_device_by_filter(ours, timeout=12, **QUIET))
    return kept[0] if kept else None


def read_state(raw: dict, count: int) -> State:
    on, mode = raw.get("d1") == 1, raw.get("d2")
    if mode == protocol.WHITE:
        kelvin = protocol.WARM + round(whole(raw.get("d4")) * (protocol.COLD - protocol.WARM) / 1000)
        return State(on, min(1.0, whole(raw.get("d3")) / 1000), kelvin=kelvin, raw=raw)
    if mode == protocol.COLOR:
        color, level = protocol.read_hsv(raw.get("d5"))
        return State(on, level, [color] * count, "solid", raw=raw)
    look = protocol.read_scene(str(raw.get("d50") or ""), count)
    return State(on, min(1.0, whole(raw.get("d52"), 1000) / 1000), look.colors, look.effect, look.speed, look.reverse, raw=raw)


class Strip:
    def __init__(
        self, address: str, client=BleakClient, find=find, on_report: Callable[[dict], None] | None = None, on_lost: Callable[[], None] | None = None
    ) -> None:
        self.address = address
        self.found = Found(address)
        self.info = protocol.Info()
        self.count = SEGMENTS
        self.raw: dict = {}
        self.fix: correct.Fix | None = correct.Correction(correct.S1_5)
        self._client, self._find = client, find
        self._on_report, self._on_lost = on_report, on_lost
        self._link = None
        self._session: protocol.Session | None = None
        self._answers: asyncio.Queue = asyncio.Queue()
        self._lock = asyncio.Lock()
        self._size = 128
        self._unanswered = 0
        self._heard = 0.0

    @property
    def connected(self) -> bool:
        return bool(self._link and self._link.is_connected)

    async def __aenter__(self) -> Strip:
        await self.connect()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    async def connect(self) -> None:
        async with self._lock:
            await self._connect()

    async def _connect(self) -> None:
        if self.connected:
            return
        await self._drop()
        linked = answered = False
        try:
            found = await self._find(self.address)
            if not found:
                raise Unreachable(SILENT)
            if found.refusal:
                raise Unreachable(found.refusal)
            self.found = found
            link = self._client(found.device or found.address, timeout=15, disconnected_callback=self._gone)
            self._link, self._answers, self._unanswered = link, asyncio.Queue(), 0
            await link.connect()
            linked = True
            session = self._session = protocol.Session(found.mac or found.address, secrets.randbits(32), int(time.time()))
            await link.start_notify(protocol.NOTIFY, lambda _, data: self._received(session, bytes(data)))
            command = link.services.get_characteristic(protocol.WRITE)
            if not command:
                raise Unreachable("This device has none of the Bluetooth services of a Lepro light.")
            self._size = max(20, command.max_write_without_response_size) - protocol.HEADER
            self.info = session.info(await self._ask(session.hello(self._size), protocol.HELLO_ANSWER))
            answered = True
            state = await self._read()
            self.count = min(1000, whole(state.get("d53"))) if whole(state.get("d53")) > 0 else SEGMENTS
        except BROKEN as error:
            await self._drop()
            if isinstance(error, Unreachable):
                raise
            log.info("%s", self._why(error))
            raise Unreachable(self._advice(linked, answered)) from error
        except BaseException:
            await self._drop()
            raise

    def _why(self, error: BaseException) -> str:
        return f"The Bluetooth connection failed: {error or type(error).__name__}"

    def _advice(self, linked: bool, answered: bool) -> str:
        if answered and not self.found.owned:
            return "The strip refuses to talk because it was never set up, or because it was reset. Set it up once in the Lepro app, then try again."
        if linked:
            return "The strip accepted the connection and then stayed silent. Close the Lepro app and any other program that uses the strip."
        if self.found.signal < WEAK:
            return "The strip is too far away for a good connection. Bring it closer to this computer."
        return "The strip is in range but refused the connection. Another device may be using it: close the Lepro app."

    def _gone(self, link) -> None:
        if link is self._link and self._on_lost:
            self._on_lost()

    async def _drop(self) -> None:
        link, self._link, self._session = self._link, None, None
        if link:
            with contextlib.suppress(*BROKEN):
                await link.disconnect()

    async def close(self) -> None:
        async with self._lock:
            await self._drop()

    def _received(self, session: protocol.Session, raw: bytes) -> None:
        if session is not self._session or not (message := session.feed(raw)):
            return
        self._heard = time.monotonic()
        if message[0] == protocol.REPORT:
            if self._on_report and (values := session.values(message[1])):
                self._on_report(values)
            return
        if message[0] == protocol.SET_ANSWER:
            self._unanswered = max(0, self._unanswered - 1)
        self._answers.put_nowait(message)

    def _forget(self) -> None:
        while not self._answers.empty():
            self._answers.get_nowait()

    async def _send(self, packets: list[bytes]) -> None:
        async with asyncio.timeout(ANSWER):
            for packet in packets:
                await self._link.write_gatt_char(protocol.WRITE, packet, response=False)

    async def _ask(self, packets: list[bytes], answer: int) -> bytes:
        # The answers to the pictures sent before would pass for the answer to this one.
        with contextlib.suppress(asyncio.TimeoutError):
            async with asyncio.timeout(1):
                while self._unanswered:
                    await self._answers.get()
        self._unanswered = 0
        self._forget()
        await self._send(packets)
        async with asyncio.timeout(ANSWER):
            while True:
                opcode, payload = await self._answers.get()
                if opcode == answer:
                    return payload

    async def _read(self) -> dict:
        self.raw = self._session.values(await self._ask(self._session.get(size=self._size), protocol.GET_ANSWER))
        return self.raw

    async def _again(self, call):
        async with self._lock:
            for last in (False, True):
                fresh = not self.connected
                await self._connect()
                try:
                    return await call()
                except BROKEN as error:
                    await self._drop()
                    if last or fresh:
                        raise Unreachable(self._why(error)) from error

    async def write(self, values: dict) -> None:
        async def call() -> None:
            answer = await self._ask(self._session.set(values, self._size), protocol.SET_ANSWER)
            # The layout of this answer is not confirmed, so it only goes to the log.
            if code := self._session.code(answer):
                log.info("The strip answered %s to %s", code, ", ".join(values))

        await self._again(call)

    async def stream(self, values: dict) -> bool:
        """False when the strip lags behind: this picture was skipped, a newer one can follow."""
        async with self._lock:
            await self._connect()
            self._forget()
            if self._unanswered >= WAITING:
                if time.monotonic() - self._heard > ANSWER:
                    await self._drop()
                return False
            try:
                await self._send(self._session.set(values, self._size))
            except BROKEN as error:
                await self._drop()
                raise Unreachable(self._why(error)) from error
            self._unanswered += 1
            return True

    async def read(self) -> dict:
        return await self._again(self._read)

    async def state(self) -> State:
        return read_state(await self.read(), self.count)

    async def power(self, on: bool) -> None:
        await self.write({"d1": int(on)})

    async def show(self, colors: Sequence[Color], level: float | None = None, effect: str = "solid", speed: float = 50, reverse: bool = False) -> None:
        if not self.connected:
            await self.connect()
        look = protocol.look(protocol.stretch(colors, self.count), effect, speed, reverse)
        dimmed = protocol.dim(read_state(self.raw, self.count).level if level is None else level)
        if "d5" in look:
            look["d5"] = f"{look['d5'][:8]}{dimmed:04X}"
        else:
            look["d52"] = dimmed
        await self.write({"d1": 1, **correct.wire(look, self.fix)})

    async def white(self, kelvin: int, level: float = 1.0) -> None:
        await self.write({"d1": 1, "d2": protocol.WHITE, "d3": max(10, round(min(1.0, level) * 1000)), "d4": protocol.warmth(kelvin)})
