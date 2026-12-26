from __future__ import annotations

import colorsys
import json
import math
import re
import struct
from collections.abc import Sequence
from dataclasses import dataclass, field

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

WRITE = "1e2aa502-7292-4263-a8f1-be907f039a1f"
NOTIFY = "1e2aa503-7292-4263-a8f1-be907f039a1f"
ADVERTISED = "0000a501-0000-1000-8000-00805f9b34fb"
COMPANY = 0x504C

HELLO, HELLO_ANSWER = 0x1000, 0x1001
SET, SET_ANSWER = 0x1100, 0x1101
GET, GET_ANSWER = 0x1102, 0x1103
REPORT = 0x2100

HELLO_IV = bytes.fromhex("2c7eefe2947e635de09c73bd32edf3e3")
IV = bytes.fromhex("50e23b111cc0ae8731f5f3e773abc476")
KEY = bytes.fromhex("34aeb43522130ecff4d2525e6c290bf9")
MAGIC = bytes.fromhex("5a5aa5a5")
HEADER = 10
BIGGEST = 490

SINGLE, FIRST, MIDDLE, LAST = 0x50, 0x51, 0x52, 0x53
KINDS = {0x50: SINGLE, 0x54: SINGLE, 0x51: FIRST, 0xD1: FIRST, 0x52: MIDDLE, 0xD2: MIDDLE, 0x53: LAST}

STATE_KEYS = ("d1", "d2", "d3", "d4", "d5", "d50", "d52", "d53")
# Everything else is refused. The other opcodes unpair the strip, change its Wi-Fi or its firmware, d53 can start a
# length detection that replaces the stored length, and the format of the other data points is not known.
SENDABLE = (HELLO, GET, SET)
WRITABLE = frozenset(("d1", "d2", "d3", "d4", "d5", "d50", "d52", "d60", "d61", "d62"))

WHITE, COLOR, SCENE, MUSIC = 0, 1, 2, 3
WARM, COLD = 2700, 6500
MOST_COLORS = 1024
LONGEST_SCENE = 16384

Color = tuple[int, int, int]
BLACK: Color = (0, 0, 0)


def _crc_step(value: int) -> int:
    for _ in range(8):
        value = value >> 1 ^ 0xA001 if value & 1 else value >> 1
    return value


CRC = [_crc_step(i) for i in range(256)]


def crc16(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc = CRC[(crc ^ byte) & 0xFF] ^ crc >> 8
    return crc


def encrypt(data: bytes, key: bytes, iv: bytes) -> bytes:
    pad = padding.PKCS7(128).padder()
    lock = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return lock.update(pad.update(data) + pad.finalize()) + lock.finalize()


def decrypt(data: bytes, key: bytes, iv: bytes) -> bytes:
    lock = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    pad = padding.PKCS7(128).unpadder()
    return pad.update(lock.update(data) + lock.finalize()) + pad.finalize()


def frame(seq: int, kind: int, tag: int, payload: bytes) -> bytes:
    body = struct.pack(">BBHHH", 0x5A, kind, seq & 0xFFFF, tag, len(payload)) + payload
    return struct.pack(">H", crc16(body)) + body


def split(seq: int, opcode: int, payload: bytes, size: int) -> list[bytes]:
    size = max(1, min(size, BIGGEST))
    chunks = [payload[i : i + size] for i in range(0, len(payload), size)]
    out = []
    for i, chunk in enumerate(chunks):
        kind = SINGLE if len(chunks) == 1 else FIRST if i == 0 else LAST if i == len(chunks) - 1 else MIDDLE
        out.append(frame(seq + i, kind, len(payload) if kind == FIRST else opcode, chunk))
    return out


class Assembler:
    def __init__(self) -> None:
        self.parts: bytearray | None = None
        self.expected = 0

    def feed(self, raw: bytes) -> tuple[int, bytes] | None:
        if len(raw) < HEADER or raw[2] != 0x5A or raw[3] not in KINDS or struct.unpack_from(">H", raw)[0] != crc16(raw[2:]):
            return None
        tag, length = struct.unpack_from(">HH", raw, 6)
        kind, payload = KINDS[raw[3]], raw[HEADER : HEADER + length]
        if kind == SINGLE:
            self.parts = None
            return tag, payload
        if kind == FIRST:
            self.parts, self.expected = bytearray(payload), tag
            return None
        if self.parts is None:
            return None
        self.parts += payload
        if kind == MIDDLE:
            return None
        whole, self.parts = bytes(self.parts), None
        return (tag, whole) if len(whole) == self.expected else None


@dataclass(frozen=True)
class Info:
    pid: int = 0
    firmware: str = ""
    hardware: str = ""


def read_info(plain: bytes) -> Info:
    if len(plain) < 0x16:
        return Info()
    versions = plain[0x42:0x48] if len(plain) >= 0x48 and plain[0x41] else b""
    dotted = [".".join(map(str, versions[i : i + 3])) for i in (0, 3)] if versions else ["", ""]
    return Info(struct.unpack_from("<I", plain, 4)[0], *dotted)


class Session(Assembler):
    # The key is made of the MAC and a number picked by whoever connects, so it lasts one connection.
    def __init__(self, mac: str, number: int, now: int) -> None:
        super().__init__()
        self.start = bytes(int(part, 16) for part in mac.split(":")[3:])
        self.number, self.now, self.seq = number & 0xFFFFFFFF, now & 0xFFFFFFFF, 0
        self.key = self.start + struct.pack("<I", self.number) + KEY[7:]

    def _packets(self, opcode: int, payload: bytes, size: int) -> list[bytes]:
        if opcode not in SENDABLE:
            raise ValueError(f"opcode {opcode:#06x} is never sent")
        out = split(self.seq, opcode, payload, size)
        self.seq += len(out)
        return out

    def hello(self, size: int = 128) -> list[bytes]:
        plain = MAGIC + struct.pack("<III", 0, self.number, self.now)
        return self._packets(HELLO, encrypt(plain, self.start + KEY[3:], HELLO_IV), size)

    def get(self, keys: Sequence[str] = STATE_KEYS, size: int = 128) -> list[bytes]:
        return self._packets(GET, self.seal(list(keys)), size)

    def set(self, values: dict, size: int = 128) -> list[bytes]:
        if not values or values.keys() - WRITABLE:
            raise ValueError(f"data points that are never written: {sorted(values.keys() - WRITABLE)}")
        return self._packets(SET, self.seal(values), size)

    def seal(self, value: object) -> bytes:
        return encrypt(json.dumps(value, separators=(",", ":")).encode() + b"\0", self.key, IV)

    def values(self, payload: bytes) -> dict:
        try:
            found = json.loads(decrypt(payload, self.key, IV).rstrip(b"\0"))
        except ValueError:
            return {}
        return found if isinstance(found, dict) else {}

    def code(self, payload: bytes) -> int:
        try:
            return int.from_bytes(decrypt(payload, self.key, IV)[:4], "little")
        except ValueError:
            return 0

    def info(self, payload: bytes) -> Info:
        # Which key locks this answer was never seen on a real strip, so both are tried and a wild product id is dropped.
        for key, iv in ((self.key, IV), (self.start + KEY[3:], HELLO_IV)):
            try:
                found = read_info(decrypt(payload, key, iv))
            except ValueError:
                continue
            if 0 < found.pid < 10000:
                return found
        return Info()


@dataclass(frozen=True)
class Effect:
    label: str
    tail: str
    back: str = ""
    # A picture gives every LED its color. A list hands over its colors in order, wherever they are on the strip.
    picture: bool = True
    wled: str = ""
    help: str = ""


STILL = "U3V3000640000E1"
# {s} is how long one step lasts, in hundredths of a second. The order is the effect number seen by WLED programs.
EFFECTS: dict[str, Effect] = {
    "solid": Effect("Still", STILL, wled="Solid", help="The colors stay where they are."),
    "blink": Effect("Blink", "U3F300101E2{s}{s}", picture=False, help="The whole strip flashes on and off."),
    "breathe": Effect("Breathe", "U3V3000640000E4{s}0000{s}1664", help="The light swells and fades."),
    "wipe": Effect("Wipe", STILL + "S2{s}", help="The colors slide out and leave the strip dark."),
    "move": Effect("Move", "U3V300264{s}E1", "U3V300164{s}E1", help="The colors travel along the strip."),
    "gradient": Effect("Fade", "U3V3100640000E3{s}C2O6{s}", help="Each color melts into the next one."),
    "circle": Effect("Step", "U3V3100640000E1C2O6{s}", help="Each color jumps to the next one."),
    "center": Effect("Center", "U3V300264{s}E1R302011", "U3V300264{s}E1R302111", help="Both halves meet in the middle, or leave from it."),
    "comet": Effect("Comet", "U3V300264{s}E1", "U3V300164{s}E1", picture=False, help="A bright dot runs with a tail behind it. Uses the first color."),
    "twinkle": Effect("Twinkle", "F2100010001" + STILL + "C6O6{s}", picture=False, help="Every LED picks one of the colors at random."),
    "alternate": Effect("Alternate", "F300102" + STILL + "C2O6{s}", picture=False, help="Two halves swap their colors."),
    "pulse": Effect("Pulse", "F300101U3V3000640000E4{s}0000{s}0064C2O6{s}", picture=False, help="The whole strip beats, with a new color each time."),
    "flow": Effect("Flow", "F601030000U3V300264{s}E1", "F601030000U3V300164{s}E1", picture=False, help="Wide soft bands drift along the strip."),
}
TAIL = (0.03, 0.13, 0.25, 0.5, 1)


@dataclass(frozen=True)
class Look:
    colors: list[Color] = field(default_factory=list)
    effect: str = ""
    speed: int = 50
    reverse: bool = False


def pace(speed: float) -> str:
    speed = max(0.0, min(100.0, speed))
    return "1000" if speed <= 0 else f"{round(597.75 - 117.41 * math.log(speed + 1)):04X}"


SPEEDS = {pace(speed): speed for speed in range(100, -1, -1)}


def speed_of(step: str) -> int:
    if step in SPEEDS:
        return SPEEDS[step]
    return max(0, min(100, round(math.exp(min(5.0, (597.75 - int(step, 16)) / 117.41)) - 1)))


def _runs(colors: Sequence[Color]) -> list[list]:
    runs: list[list] = []
    for color in colors:
        if runs and runs[-1][0] == color:
            runs[-1][1] += 1
        else:
            runs.append([color, 1])
    return runs


def _palette(colors: Sequence[Color]) -> str:
    return f"P1{len(colors):04X}" + "".join("{:02X}{:02X}{:02X}".format(*color) for color in colors)


def _head(colors: Sequence[Color]) -> str:
    runs = _runs(colors)
    return _palette([color for color, _ in runs]) + f"F21{len(runs):04X}" + "".join(f"{count:04X}" for _, count in runs)


def _comet(color: Color, count: int, reverse: bool) -> list[Color]:
    tail = [tuple(round(part * share) for part in color) for share in TAIL][-max(1, count) :]
    dots = [*tail, *[BLACK] * (count - len(tail))]
    return dots[::-1] if reverse else dots


def scene(colors: Sequence[Color], effect: str = "solid", speed: float = 50, reverse: bool = False) -> str:
    known = EFFECTS[effect]
    if effect == "comet":
        start = _head(_comet(colors[0], len(colors), reverse))
    elif known.picture:
        start = _head(colors)
    else:
        start = _palette([color for color, _ in _runs(colors)])
    return f"N01:{start}{((reverse and known.back) or known.tail).format(s=pace(speed))};"


def look(colors: Sequence[Color], effect: str = "solid", speed: float = 50, reverse: bool = False) -> dict:
    # LED by LED, a dimmed white turns red. The mode with a single color stays neutral down to a tenth of the brightness.
    if effect == "solid" and len(set(colors)) == 1 and max(colors[0]) == 255:
        return {"d2": COLOR, "d5": hsv(colors[0])}
    return {"d2": SCENE, "d50": scene(colors, effect, speed, reverse)}


def _patterns() -> list[tuple[str, bool, re.Pattern]]:
    out = []
    for name, effect in EFFECTS.items():
        for back in (False, True) if effect.back else (False,):
            tail = (effect.back if back else effect.tail).replace("{s}", "([0-9A-F]{4})", 1).replace("{s}", "[0-9A-F]{4}")
            if name != "comet":
                out.append((name, back, re.compile(tail, re.I)))
    return out


PATTERNS = _patterns()


def read_scene(text: str, count: int) -> Look:
    found = re.fullmatch(r"N01:P1([0-9A-F]{4})(\w+);", text or "", re.I)
    size = int(found[1], 16) if found else 0
    if not size or not re.fullmatch(f"[0-9A-Fa-f]{{{6 * size}}}", found[2][: 6 * size]):
        return Look()
    paint = [tuple(bytes.fromhex(found[2][i : i + 6])) for i in range(0, 6 * size, 6)]
    tail = found[2][6 * size :]
    blocks = re.fullmatch(f"F21{size:04X}((?:[0-9A-F]{{4}}){{{size}}})(\\w+)", tail, re.I)
    for name, back, pattern in PATTERNS:
        picture = EFFECTS[name].picture
        step = pattern.fullmatch((blocks[2] if blocks else "") if picture else tail)
        if not step:
            continue
        speed = speed_of(step[1].upper()) if pattern.groups else 50
        if not picture:
            return Look(stretch(paint, count) if size <= count else paint[:count], name, speed, back)
        colors: list[Color] = []
        for i, color in enumerate(paint):
            colors += [color] * min(int(blocks[1][4 * i : 4 * i + 4], 16), count - len(colors))
        colors += [(colors or paint)[-1]] * (count - len(colors))
        if name == "move" and max(colors) != BLACK and colors == _comet(max(colors), count, back):
            return Look([max(colors)] * count, "comet", speed, back)
        return Look(colors, name, speed, back)
    return Look()


SCENE_SHAPE = re.compile(r"(?:#V:[0-9A-Fa-f]{2,200};)?(?:(?:#I[0-9A-Fa-f]{2}:)?N[0-9A-Fa-f]{2}:(?:[A-Z][0-9A-Za-z]*;){1,16})+")


def check_scene(text: object) -> str:
    if not isinstance(text, str) or len(text) > LONGEST_SCENE:
        raise ValueError("a scene is a text of 16384 characters at most")
    text = re.sub(r"\s", "", text)
    if not SCENE_SHAPE.fullmatch(text):
        raise ValueError("a scene looks like N01:P10001FF0000F2100010019U3V3000640000E1;")
    for count, units in re.findall(r"N([0-9A-Fa-f]{2}):((?:[A-Z][0-9A-Za-z]*;)+)", text):
        if int(count, 16) != units.count(";"):
            raise ValueError(f"the scene announces {int(count, 16)} layers and has {units.count(';')}")
    return text


def hsv(color: Color, level: float = 1.0) -> str:
    hue, saturation, value = colorsys.rgb_to_hsv(*(part / 255 for part in color))
    return f"{round(hue * 360) % 360:04X}{round(saturation * 1000):04X}{dim(value * level):04X}"


def read_hsv(text: object) -> tuple[Color, float]:
    text = text if isinstance(text, str) and re.fullmatch("[0-9A-Fa-f]{12}", text) else "000000000000"
    hue, saturation, value = (int(text[i : i + 4], 16) for i in (0, 4, 8))
    color = tuple(round(part * 255) for part in colorsys.hsv_to_rgb(hue / 360 % 1, min(1, saturation / 1000), 1))
    return color, min(1.0, value / 1000)


def stretch(colors: Sequence[Color], count: int) -> list[Color]:
    return [tuple(colors[i * len(colors) // count]) for i in range(count)]


def dim(level: float) -> int:
    # The strip refuses to go under a tenth of its brightness in a scene.
    return max(100, min(1000, round(level * 1000)))


def warmth(kelvin: float) -> int:
    return round(max(0.0, min(1.0, (kelvin - WARM) / (COLD - WARM))) * 1000)


ANIMATIONS = ("Flash", "Bars 1, from the start", "Bars 2", "Bars 3", "Bars 4, from the center", "Dots 1", "Dots 2", "Dots 3", "Dots 4")
PHONE, STRIP = 1, 2


def music(source: int, animation: int, sensitivity: int, low: int = 0, high: int = 100) -> str:
    return f"{source:01X}{animation:02X}{low:02X}{high:02X}{sensitivity:02X}0000"


def loudness(level: int, animation: int) -> str:
    way = (animation - 1) % 4 if animation else 0
    return f"11{level:02X}0000{way:01X}"
