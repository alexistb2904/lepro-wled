from __future__ import annotations

import asyncio
import json
import struct
from types import SimpleNamespace

from . import protocol
from .client import Found
from .protocol import Color

ADDRESS = "AA:BB:CC:DD:EE:FF"
LIGHTS = (
    Found(ADDRESS, "LP", -48, ADDRESS, 45),
    Found("AA:BB:CC:DD:EE:01", "LP", -61, "AA:BB:CC:DD:EE:01", 101),
    Found("AA:BB:CC:DD:EE:02", "LP", -77, "AA:BB:CC:DD:EE:02", 34),
)


class FakeStrip:
    def __init__(self, count: int = 25, delay: float = 0.0) -> None:
        self.count, self.delay = count, delay
        self.points = {"d1": 1, "d2": 2, "d3": 1000, "d4": 500, "d5": "0000000003E8", "d50": protocol.scene([(255, 160, 60)] * count), "d52": 800, "d53": count}
        self.reachable = True
        self.silent = False
        self.got: list[dict] = []
        self.links: list[FakeLink] = []

    @property
    def colors(self) -> list[Color]:
        if self.points["d2"] == protocol.COLOR:
            return [protocol.read_hsv(self.points["d5"])[0]] * self.count
        return protocol.read_scene(self.points["d50"], self.count).colors

    async def scan(self, seconds: float = 0) -> list[Found]:
        await asyncio.sleep(min(seconds, 1))
        return list(LIGHTS) if self.reachable else []

    async def find(self, address: str) -> Found | None:
        return next((light for light in LIGHTS if light.address == address.upper()), None) if self.reachable else None

    def client(self, device, timeout: float = 0, disconnected_callback=None) -> FakeLink:
        link = FakeLink(self, device, disconnected_callback)
        self.links.append(link)
        return link

    def cut(self) -> None:
        for link in self.links:
            link.cut()


class FakeLink:
    def __init__(self, strip: FakeStrip, mac: str, on_lost) -> None:
        self.strip, self.mac, self.on_lost = strip, mac, on_lost
        self.is_connected = False
        self.services = SimpleNamespace(get_characteristic=lambda _: SimpleNamespace(max_write_without_response_size=244))
        self.inbox = protocol.Assembler()
        self.session: protocol.Session | None = None
        self.seq = 0
        self.notify = None

    async def connect(self) -> None:
        self.is_connected = True

    async def disconnect(self) -> None:
        self.is_connected = False

    def cut(self) -> None:
        if self.is_connected:
            self.is_connected = False
            self.on_lost(self)

    async def start_notify(self, _, callback) -> None:
        self.notify = callback

    async def write_gatt_char(self, _, data: bytes, response: bool = False) -> None:
        if not self.is_connected:
            raise OSError("not connected")
        if (message := self.inbox.feed(bytes(data))) and not self.strip.silent:
            opcode, payload = self.answer(*message)
            asyncio.get_running_loop().call_later(self.strip.delay, self.say, opcode, payload)

    def say(self, opcode: int, payload: bytes) -> None:
        packets = protocol.split(self.seq, opcode, payload, 200)
        self.seq += len(packets)
        for packet in packets if self.is_connected else ():
            self.notify(None, bytearray(packet))

    def report(self, values: dict) -> None:
        self.strip.points.update(values)
        self.say(protocol.REPORT, self.session.seal(values))

    def answer(self, opcode: int, payload: bytes) -> tuple[int, bytes]:
        if opcode == protocol.HELLO:
            start = bytes.fromhex(self.mac.replace(":", ""))[3:]
            magic, _, number, now = struct.unpack("<4sIII", protocol.decrypt(payload, start + protocol.KEY[3:], protocol.HELLO_IV))
            assert magic == protocol.MAGIC
            self.session = protocol.Session(self.mac, number, now)
            pid = next(light.pid for light in LIGHTS if light.mac == self.mac)
            plain = bytes((2, 0, 0, 0)) + struct.pack("<I", pid) + bytes(0x41 - 8) + bytes((1, 1, 0, 9, 1, 0, 0))
            return protocol.HELLO_ANSWER, protocol.encrypt(plain, self.session.key, protocol.IV)
        if opcode == protocol.GET:
            keys = json.loads(protocol.decrypt(payload, self.session.key, protocol.IV).rstrip(b"\0"))
            return protocol.GET_ANSWER, self.session.seal({key: self.strip.points[key] for key in keys if key in self.strip.points})
        assert opcode == protocol.SET
        values = self.session.values(payload)
        self.strip.points.update(values)
        self.strip.got.append(values)
        return protocol.SET_ANSWER, protocol.encrypt(bytes(4), self.session.key, protocol.IV)
