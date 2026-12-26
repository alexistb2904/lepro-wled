import asyncio
import itertools
import sys
import time
from types import SimpleNamespace

import pytest
from conftest import until
from PIL import Image

from lepro_wled import screen

RED, GREEN, BLUE, BLACK = (255, 0, 0), (0, 255, 0), (0, 0, 255), (0, 0, 0)
ROUND = [
    {"side": "right", "first": 1, "last": 9, "flip": True},
    {"side": "top", "first": 10, "last": 21, "flip": True},
    {"side": "left", "first": 22, "last": 25, "from": 0, "to": 0.5},
]


def plain(color):
    return Image.new("RGB", (64, 36), color)


def test_each_led_gets_the_color_of_its_place():
    parts = screen.clean({"parts": ROUND})["parts"]
    at = screen.spots(parts, 25)
    assert at[0][0] == 1 and at[0][1] > 0.9 and at[9][0] > 0.9 and at[20][0] < 0.1 and at[24] == (0, 0.4375)
    halves = screen.test_picture(1)[0]
    seen = screen.read(halves, at)
    assert seen[0] == RED and seen[24] == (0, 255, 60)
    top = screen.read(screen.test_picture(7)[0], at)
    assert top[15][2] > 200 and top[0] == BLACK
    assert screen.spots([], 3) == [None] * 3 and screen.read(halves, [None, "all"])[0] == BLACK
    assert screen.spots(parts, 5) == at[:5]
    assert screen.test_picture(sum(n for _, n in screen.TEST)) is None
    for count in (1, 3, 25, 300):
        assert None not in screen.spots(screen.around(count), count)


def test_a_zone_of_its_own_and_a_strip_longer_than_the_screen():
    own = {"side": "left", "first": 1, "last": 2, "zone": [0, 0, 0.5, 1]}

    def at(part, count=2):
        return screen.spots(screen.clean({"parts": [part]})["parts"], count)

    assert at(own) == [(0, 0, 0.5, 0.5), (0, 0.5, 0.5, 1)] and at({**own, "far": 1}) == [(0, 0, 0.5, 1)] * 2
    halves = screen.test_picture(1)[0]
    assert screen.read(halves, at({**own, "zone": [0.6, 0, 1, 1]})) == [RED] * 2 and screen.read(halves, at(own))[0][1] == 255
    assert at({**own, "last": 1}, 1) == [(0, 0, 0.5, 1)]
    long = {"side": "left", "first": 1, "last": 4, "from": -0.5, "to": 1.5}
    assert at(long, 4) == [(0, 0), (0, 0.25), (0, 0.75), (0, 1)]
    assert at({**long, "zone": [0, -0.5, 0.5, 1.5]}, 4) == [(0, 0, 0.5, 0.05), (0, 0, 0.5, 0.5), (0, 0.5, 0.5, 1), (0, 0.95, 0.5, 1)]


def test_the_test_lights_each_section_in_the_color_it_was_painted_with():
    sides, top = screen.test_picture(1)[0], screen.test_picture(7)[0]
    for order in itertools.permutations(("left", "top", "right", "none")):
        for flips in itertools.product((False, True), repeat=4):
            parts = [{"side": side, "first": i * 7 + 1, "last": i * 7 + 7, "flip": flip} for i, (side, flip) in enumerate(zip(order, flips, strict=True))]
            at = screen.spots(screen.clean({"parts": parts})["parts"], 28)
            seen, above = screen.read(sides, at), screen.read(top, at)
            for i, side in enumerate(order):
                middle = i * 7 + 3
                if side == "top":
                    assert above[middle][2] > 200
                else:
                    assert seen[middle] == {"left": (0, 255, 60), "right": RED, "none": BLACK}[side]


def test_a_minimum_brightness_keeps_the_hue():
    assert [screen.lift(c, 40) for c in (BLACK, (20, 10, 0), (90, 1, 1))] == [(40, 40, 40), (40, 20, 0), (90, 1, 1)]
    assert screen.lift((2, 0, 0), 0) == (2, 0, 0)


def test_smoothing_always_arrives():
    now = [BLACK]
    for _ in range(300):
        now = screen.glide(now, [(100, 3, 255)], 0.01)
    assert now == [(100, 3, 255)]


def test_the_bars_of_a_film_are_found(monkeypatch):
    film = plain(BLACK)
    film.paste((200, 0, 0), (0, 5, 64, 31))
    assert screen.bars_of(film) == (0, 6) and screen.bars_of(plain(BLACK)) is None
    assert screen.bars_of(screen.test_picture(7)[0]) == (0, 0)
    monkeypatch.setattr(screen, "BARS_LAST", 0.05)
    sight = screen.Sight()
    assert sight.film(film).getpixel((30, 0)) == BLACK
    time.sleep(0.07)
    cut = sight.film(film)
    assert cut.getpixel((30, 0)) == (200, 0, 0) and sight.film(film) is cut


def test_margins():
    area = {"left": 100, "top": 0, "width": 1000, "height": 500}
    assert screen.inside(area, {"left": 15, "bottom": 20, "right": 1999}) == {"left": 115, "top": 0, "width": 535, "height": 480}


@pytest.mark.parametrize(
    "bad",
    [
        {"rate": 0},
        {"rate": True},
        {"monitor": 1.5},
        {"bars": 1},
        {"margins": {"left": -1}},
        {"margins": {"middle": 1}},
        {"parts": [1]},
        {"parts": [{"side": "up", "first": 1, "last": 2}]},
        {"parts": [{"side": "left", "first": 3, "last": 2}]},
        {"parts": [{"side": "left", "first": 1, "last": 2, "from": 0.9, "to": 0.1}]},
        {"parts": [{"side": "left", "first": 1, "last": 10**9}]},
        {"parts": [{"side": "left", "first": 1, "last": 2, "to": 2}]},
        {"parts": [{"side": "left", "first": 1, "last": 2, "far": 2}]},
        {"parts": [{"side": "left", "first": 1, "last": 2, "zone": [0, 0, 1]}]},
        {"parts": [{"side": "left", "first": 1, "last": 2, "zone": [0.5, 0, 0.5, 1]}]},
    ],
)
def test_options_are_checked(bad):
    with pytest.raises(ValueError):
        screen.clean(bad)


def test_a_full_windows_falls_back_and_comes_back(monkeypatch):
    def crowded(area):
        raise screen.Full("full")

    monkeypatch.setattr(screen, "Shared", crowded)
    monkeypatch.setattr(screen, "Shrunk", lambda: SimpleNamespace(grab=lambda area: "slow", close=lambda: None))
    sight = screen.Sight()
    assert sight._windows({}) == "slow" and sight.full
    monkeypatch.setattr(screen, "Shared", lambda area: SimpleNamespace(area=area, grab=lambda: "fast", close=lambda: None))
    sight.retry = 0
    assert sight._windows({}) == "fast" and not sight.full


def test_wayland_is_explained(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    assert screen.obstacle() == ""
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    assert "Wayland" in screen.obstacle()


@pytest.fixture
async def follow(light, monkeypatch):
    monkeypatch.setattr(screen, "obstacle", lambda: "")
    halves = plain(RED)
    halves.paste(BLUE, (32, 0, 64, 36))
    look = SimpleNamespace(picture=halves, fails=False, asked=0)
    follow = screen.Follow(light)

    async def sees(monitor, margins):
        look.asked += 1
        if look.fails:
            raise OSError("locked")
        return look.picture

    follow.sight.look = sees
    follow.test = look
    follow.set({"rate": 25, "smooth": 0, "bars": False, "parts": ROUND})
    yield follow
    await follow.close()


async def test_following(follow, light, fake, monkeypatch):
    before = {key: fake.points[key] for key in ("d2", "d50", "d52")}
    await follow.act("on")
    await until(lambda: fake.colors[0] == BLUE and fake.colors[24] == RED)
    assert light.driver == "screen" and follow.status()["on"] and fake.points["d52"] == 1000

    reads = []
    real = screen.read
    monkeypatch.setattr(screen, "read", lambda *a: reads.append(1) or real(*a))
    fake.got.clear()
    asked = follow.test.asked
    await asyncio.sleep(0.4)
    assert not fake.got and not reads and follow.test.asked > asked

    follow.test.picture = plain(GREEN)
    await until(lambda: fake.colors == [GREEN] * 25)
    follow.set({"brightness": 40})
    await until(lambda: fake.points["d52"] == 400)
    follow.test.picture = plain(BLACK)
    follow.set({"least": 20, "brightness": 100, "parts": [{"side": "all", "first": 1, "last": 20}]})
    await until(lambda: fake.colors == [(51, 58, 72)] * 20 + [BLACK] * 5)
    await follow.act("toggle")
    await until(lambda: {key: fake.points[key] for key in before} == before)
    assert not follow.busy and not light.driver and follow.task is None


async def test_a_screen_that_can_not_be_read(follow, fake):
    follow.test.fails = True
    with pytest.raises(OSError, match="locked"):
        await follow.act("on")
    assert not follow.on
    follow.test.fails = False
    await follow.act("on")
    follow.test.fails = True
    await until(lambda: follow.error)
    follow.test.fails = False
    await until(lambda: not follow.error)
    assert follow.on


async def test_painting_shows_then_fades(follow, light, fake, monkeypatch):
    look = fake.points["d50"]
    monkeypatch.setattr(screen, "DRAFT", 0.4)
    follow.paint([RED, BLUE])
    await until(lambda: fake.colors == [RED, BLUE] + [BLACK] * 23)
    await until(lambda: fake.points["d50"] == look)
    assert follow.test.asked == 0 and not light.driver
    follow.paint([RED])
    await follow.act("on")
    assert follow.draft is None
    await until(lambda: fake.colors[0] == BLUE)
    follow.paint([GREEN] * 25)
    await until(lambda: fake.colors == [GREEN] * 25)
    await until(lambda: fake.colors[0] == BLUE)


async def test_the_test_waits_for_a_slow_strip(follow, light, fake, monkeypatch):
    monkeypatch.setattr(screen, "TEST", (("sides", 0.3), ("top", 0.3)))
    stream = light.strip.stream

    async def busy(values):
        return False

    light.strip.stream = busy
    await follow.act("test")
    await asyncio.sleep(0.8)
    assert follow.step == "sides"
    light.strip.stream = stream
    await until(lambda: fake.colors[0] == RED)
    await until(lambda: not follow.busy)


async def test_the_test_ends_by_itself(follow, fake, monkeypatch):
    look = fake.points["d50"]
    monkeypatch.setattr(screen, "TEST", (("sides", 0.3), ("top", 0.3)))
    await follow.act("test")
    await until(lambda: fake.colors[0] == RED and fake.colors[24] == (0, 255, 60) and follow.step == "sides")
    await until(lambda: fake.colors[15][2] > 200)
    await until(lambda: fake.points["d50"] == look and not follow.busy)


async def test_a_new_stream_stops_the_mode(follow, light, fake):
    await follow.act("on")
    await until(lambda: fake.colors[0] == BLUE)
    light.receive("127.0.0.1", dict.fromkeys(range(25), GREEN), 5)
    await until(lambda: not follow.on and fake.colors == [GREEN] * 25)
    assert light.driver == "stream"
    await follow.act("on")
    await until(lambda: light.driver == "screen" and fake.colors[0] == BLUE)


@pytest.mark.skipif(sys.platform != "win32", reason="needs a desktop session, checked on Windows")
async def test_a_real_screen_is_read():
    sight = screen.Sight()
    try:
        monitors = await sight.monitors()
        picture = await sight.look(0, {})
    except Exception as error:
        pytest.skip(f"no desktop here: {error}")
    assert picture.size == (screen.WIDE, screen.HIGH) and monitors
    await sight.close()
