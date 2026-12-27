import asyncio
import json
import re
import socket
import struct

import aiohttp
import pytest
from aiohttp import web
from conftest import until
from lepro_bluetooth import protocol
from lepro_bluetooth.client import Strip
from lepro_bluetooth.fake import FakeStrip
from PIL import Image

from lepro_wled import screen, wled
from lepro_wled.server import Server, trusted_host
from lepro_wled.settings import Settings

RED, GREEN, BLUE = (255, 0, 0), (0, 255, 0), (0, 0, 255)


def free_udp():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as one:
        one.bind(("127.0.0.1", 0))
        return one.getsockname()[1]


@pytest.fixture
async def server(light, monkeypatch):
    for name in ("DDP", "REALTIME", "RAW"):
        monkeypatch.setattr(wled, name, free_udp())
    server = Server(light, port=0)
    await server.start()
    yield server
    await server.stop()


@pytest.fixture
async def http(server):
    async with aiohttp.ClientSession(f"http://127.0.0.1:{server.port}") as session:
        yield session


def send(port, data):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as one:
        one.sendto(data, ("127.0.0.1", port))


def hyperion(colors, seq=1):
    data = b"".join(bytes(color) for color in colors)
    return struct.pack(">BBBBIH", 0x41, seq & 15, 0x8B, 1, 0, len(data)) + data


async def test_a_hyperion_session(http, fake, server):
    look = fake.points["d50"]
    async with http.get("/json/") as answer:
        before = await answer.json()
    assert tuple(map(int, before["info"]["ver"].split("."))) >= (0, 13, 3)
    assert before["state"]["udpn"] == {"send": False, "recv": True, "sgrp": 1, "rgrp": 1}
    async with http.put("/json/state", json={"bri": 255, "live": True, "on": True, "udpn": {"send": False, "recv": False}}) as answer:
        assert answer.status == 200
    picture = [(i * 10, 255 - i * 10, 7) for i in range(25)]
    send(wled.DDP, hyperion(picture))
    await until(lambda: fake.colors == picture)
    assert fake.points["d52"] == 1000
    async with http.get("/json/info") as answer:
        info = await answer.json()
    assert info["live"] and info["lip"] == "127.0.0.1"
    send(wled.DDP, hyperion([(0, 0, 0)] * 25))
    async with http.put("/json/state", json={"live": False, "tt": 0, "on": False, "udpn": {"send": False, "recv": True}}) as answer:
        assert answer.status == 200
    await until(lambda: fake.points["d1"] == 0)
    async with http.put("/json/state", json={**before["state"], "live": False, "tt": 0}) as answer:
        assert answer.status == 200
    await until(lambda: fake.points["d1"] == 1 and fake.points["d50"] == look)


async def test_restoring_the_state_keeps_a_painted_strip(http, light, fake):
    painted = protocol.scene([RED] * 5 + [BLUE] * 20, "move", 40)
    await light.change(scene=painted)
    state = await (await http.get("/json/state")).json()
    await http.post("/json/state", json=state)
    assert fake.points["d50"] == painted


async def test_the_wled_library_drives_it(server, light, fake, monkeypatch):
    import wled as library
    from yarl import URL

    build = URL.build
    monkeypatch.setattr(library.wled.URL, "build", lambda **parts: build(**{**parts, **({"port": server.port} if "host" in parts else {})}))
    async with library.WLED("127.0.0.1") as device:
        found = await device.update()
        assert found.info.mac_address == "aabbccddeeff" and found.info.leds.count == 25
        assert found.effects[0].name == "Solid" and len(found.effects) == len(protocol.EFFECTS)
        await device.segment(0, on=True, color_primary=BLUE, brightness=255)
        await device.master(on=True, brightness=128)
        assert fake.colors == [BLUE] * 25 and fake.points["d5"] == "00F003E801F6"
        found = await device.update()
        assert found.state.segments[0].color.primary == BLUE and found.state.brightness == 128
        await device.segment(0, color_primary=(255, 255, 255), cct=128)
        assert fake.points["d2"] == protocol.WHITE and light.state.kelvin == pytest.approx(4276, abs=20)
        await device.segment(0, effect="Move", speed=200)
        assert light.state.effect == "move" and len(set(light.state.colors)) > 5
        await device.segment(0, palette="Ocean", effect="Breathe")
        assert light.state.effect == "breathe" and light.state.colors[0] == (0, 0x1A, 0x66)
        light.save_scene("Evening")
        server.wled.saved_at += 1
        await device.master(on=False)
        assert fake.points["d1"] == 0
        found = await device.update()
        assert not found.state.on and [p.name for p in found.presets.values()] == ["Evening"]
        await device.preset("Evening")
        assert fake.points["d1"] == 1 and light.scene_id == 1
        await device.connect()
        heard = []
        task = asyncio.create_task(device.listen(lambda d: heard.append(d.state.on)))
        await until(lambda: heard == [True])
        await light.change(on=False)
        await until(lambda: heard[-1] is False)
        task.cancel()


@pytest.mark.parametrize(
    ("packet", "expected"),
    [
        (bytes((1, 2, 3, 255, 0, 0, 200, 1, 1, 1)), {3: RED}),
        (bytes((2, 2, 255, 0, 0, 0, 255, 0)), {0: RED, 1: GREEN}),
        (bytes((3, 2, 0, 0, 0, 90)), {0: (90, 90, 90)}),
        (bytes((4, 2, 0, 24, 0, 0, 255, 9, 9, 9)), {24: BLUE}),
        (bytes((5, 2, 0, 1, 250, 0, 0, 9)), {1: (255, 9, 9)}),
        (bytes((2, 255, 1, 2, 3)), {0: (1, 2, 3)}),
    ],
)
def test_realtime_packets(packet, expected):
    assert wled.realtime(packet, 25)[0] == expected


@pytest.mark.parametrize("packet", [b"", b"\1", b"\0" * 40, b"\x07\x02abc", b"\x04\x02\x00", b"\x9c\xda\x00"])
def test_other_packets_are_ignored(packet):
    assert wled.realtime(packet, 25) is None


def test_ddp_packets_are_checked():
    good = hyperion([RED] * 25)
    assert wled.ddp(good, 25) == (dict.fromkeys(range(25), RED), True)
    assert wled.ddp(good, 10)[0].keys() == set(range(10))
    for bad in (b"", good[:9], good[:-1], b"\x01" + good[1:], bytes((0x43,)) + good[1:], good[:3] + b"\xfa" + good[4:]):
        assert wled.ddp(bad, 25) is None
    far = struct.pack(">BBBBIH", 0x41, 0, 0x0B, 1, 0xFFFFFFF0, 3) + b"abc"
    assert wled.ddp(far, 25) == ({}, True)
    white = struct.pack(">BBBBIH", 0x51, 0, 0x1B, 1, 4, 4) + b"time" + bytes((1, 2, 3, 10))
    assert wled.ddp(white, 25) == ({1: (11, 12, 13)}, True)


async def test_realtime_ends_by_itself_and_on_request(server, fake):
    look = fake.points["d50"]
    send(wled.REALTIME, bytes((2, 1)) + bytes(RED) * 25)
    await until(lambda: fake.colors == [RED] * 25)
    await until(lambda: fake.points["d50"] == look)
    send(wled.RAW, bytes(BLUE) * 25)
    await until(lambda: fake.colors == [BLUE] * 25)
    send(wled.REALTIME, bytes((2, 0)))
    await until(lambda: fake.points["d50"] == look)


async def test_a_second_server_says_which_ports_are_taken(light, server):
    for shared in (False, True):
        second = Server(light, port=0, shared=shared)
        second.runner = web.AppRunner(second.app())
        await second.runner.setup()
        await second.open()
        assert second.closed_ports == [wled.DDP, wled.REALTIME, wled.RAW]
        await second.shut()
        await second.runner.cleanup()


async def test_our_own_api(http, light, fake):
    async def post(path, body, status=200):
        async with http.post(path, json=body) as answer:
            assert answer.status == status, await answer.text()
            return await answer.json()

    now = await post("/api/state", {"color": "#ff0000", "brightness": 50, "effect": "breathe", "speed": 80})
    assert (now["effect"], now["speed"], now["brightness"], now["colors"][0]) == ("breathe", 80, 50, "#ff0000")
    assert (await post("/api/state", {"kelvin": 5000}))["mode"] == "white"
    now = await post("/api/state", {"palette": "Ocean", "effect": "move", "reverse": True})
    assert now["reverse"] and now["mode"] == "scene"
    text = "N01:P10002ff00000000ffF300101U3V3000640000E40064000000640064C2O60064;"
    assert (await post("/api/state", {"scene": text}))["scene"] == text
    assert (await post("/api/music", {"on": True, "source": "strip", "animation": 3, "sensitivity": 80}))["music"]["on"]
    assert fake.points["d60"] == "2030064500000"
    assert not (await post("/api/music", {"on": False}))["music"]["on"]
    kept = await post("/api/scenes", {"name": "Mine"})
    assert not (await post("/api/state", {"on": False, "color": "#ff0000"}))["on"]
    assert not (await post("/api/state", {"brightness": 70}))["on"]
    assert (await post("/api/state", {"color": "#00ff00"}))["on"] and fake.points["d1"] == 1
    await post("/api/state", {"on": False})
    now = await post(f"/api/scenes/{kept['id']}/play", {})
    assert now["on"] and now["scene_id"] == kept["id"]
    async with http.delete(f"/api/scenes/{kept['id']}") as answer:
        assert (await answer.json())["scenes"] == []
    assert len((await post("/api/scan", {}))["found"]) == 4
    assert (await post("/api/settings", {"rate": 10, "name": "Desk"}))["rate"] == 10
    for body in (
        {},
        {"on": 1},
        {"brightness": 101},
        {"color": "red"},
        {"effect": []},
        {"palette": "x"},
        {"speed": 1e9},
        {"colors": []},
        {"scene": "x"},
        {"d53": -1},
        [],
    ):
        await post("/api/state", body, 400)
    await post("/api/connect", {"address": "x"}, 400)
    assert (await post("/api/disconnect", {}))["strip"]["status"] == "none"
    await post("/api/state", {"on": True}, 503)
    async with http.put("/json/state", json={"on": True}) as answer:
        assert answer.status == 503


async def test_color_profiles(http, light, fake):
    async def ask(path, body, status=200, method="POST"):
        async with http.request(method, path, json=body) as answer:
            assert answer.status == status, await answer.text()
            return await answer.json()

    green = {"name": "Mine", "whites": [], "colors": [{"from": "#00ff00", "to": "#00c800"}]}
    async with http.get("/api") as answer:
        said = await answer.json()
    assert said["profile"] == "lepro-s1" and [one["id"] for one in said["profiles"]] == ["lepro-s1"]
    mine = await ask("/api/profiles", green | {"id": "../x"})
    assert re.fullmatch(r"p[0-9a-f]{8}", mine["id"])

    await ask("/api/settings", {"profile": mine["id"]})
    await ask("/api/state", {"color": "#00ff00", "brightness": 100})
    raw = fake.points["d5"]
    said = await ask("/api/settings", {"profile": ""})
    assert said["profile"] == "" and set(said["colors"]) == {"#00ff00"} and fake.points["d5"] != raw
    await ask("/api/settings", {"profile": mine["id"]})
    assert fake.points["d5"] == raw

    renamed = await ask("/api/profiles", mine | {"name": "Desk"})
    assert renamed["id"] == mine["id"] and light.settings["profiles"] == [renamed]
    assert (await ask("/api/profiles/try", {"color": "#202020", "profile": green}))["success"]
    await until(lambda: light.driver == "screen")
    await ask("/api/profiles/try", {"color": "", "profile": None})
    await until(lambda: light.driver == "")

    for body in ([], {"name": "x"} | {"colors": [{"from": "red", "to": "#000000"}]}, green | {"least": "3"}):
        await ask("/api/profiles", body, 400)
    await ask("/api/profiles/try", {"color": "red", "profile": None}, 400)
    await ask("/api/profiles/try", {"color": "#ffffff", "profile": {"whites": 3}}, 400)
    await ask("/api/settings", {"profile": "nobody"}, 400)
    await ask("/api/profiles/lepro-s1", None, 404, "DELETE")
    said = await ask(f"/api/profiles/{mine['id']}", None, 200, "DELETE")
    assert said["profile"] == "lepro-s1" and len(said["profiles"]) == 1 and set(said["colors"]) == {"#00ff00"}
    for _ in range(30):
        await ask("/api/profiles", green)
    await ask("/api/profiles", green, 400)


async def test_wled_shortcuts(http, light, fake):
    async def put(body):
        async with http.post("/json/state", json={**body, "v": True}) as answer:
            assert answer.status == 200, await answer.text()
            return await answer.json()

    assert not (await put({"on": "t"}))["on"]
    assert (await put({"on": "t", "bri": 100}))["bri"] == 100
    assert (await put({"bri": "~20"}))["bri"] == 120
    await put({"seg": {"i": [0, "FF0000", 2, 5, [0, 0, 255], "00FF00"]}})
    assert fake.colors[0] == RED and fake.colors[2:5] == [BLUE] * 3 and fake.colors[5] == GREEN
    assert not (await put({"bri": 0}))["on"]
    for odd in (
        {"seg": [5, None, {"id": 3, "fx": 2}]},
        {"seg": {"fx": 999, "pal": "z", "col": ["zz"], "sx": None}},
        {"bri": None, "on": None},
        {"seg": {"i": [[], {}, -5, "x"]}},
    ):
        await put(odd)


async def test_a_page_hears_what_happens(http, light, fake):
    async with http.ws_connect("/api/ws") as page:
        assert (await page.receive_json())["on"]
        await light.change(on=False)
        async with asyncio.timeout(2):
            while (await page.receive_json()).get("on") is not False:
                pass
        await light.change(on=True)
        light.receive("127.0.0.1", dict.fromkeys(range(25), GREEN), 5)
        async with asyncio.timeout(2):
            while (await page.receive_json()).get("live", [""])[:1] != ["#00ff00"]:
                pass
        await light.listen(True, protocol.PHONE, 1, 50)
        light.release("stream")
        await page.send_str("55")
        await until(lambda: fake.points.get("d62") == "113700000")


async def test_other_sites_are_refused(http, server, fake):
    here = f"http://127.0.0.1:{server.port}"
    for headers in (
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Host": "evil.example"},
        {"Origin": here.replace("127.0.0.1", "localhost")},
    ):
        for path in ("/json/state", "/api/state", "/api/scan"):
            async with http.post(path, data=json.dumps({"on": False}), headers=headers) as answer:
                assert answer.status == 403
        with pytest.raises(aiohttp.WSServerHandshakeError):
            await http.ws_connect("/ws", headers=headers)
    async with http.get("/json", headers={"Host": "evil.example"}) as answer:
        assert answer.status == 403
    async with http.post("/api/state", json={"on": True}, headers={"Origin": here}) as answer:
        assert answer.status == 200
    assert fake.points["d1"] == 1


def test_host_names():
    for host in ("127.0.0.1", "localhost:80", "[::1]:8480"):
        assert trusted_host(host, False)
    for host in ("192.0.2.20", "strip.local", "evil.example", "", "[", "127.0.0.1.evil.example"):
        assert not trusted_host(host, False)
    for host in ("192.0.2.20:80", "strip.local", "desk", "[fe80::1]"):
        assert trusted_host(host, True)
    assert not trusted_host("evil.example", True)


async def test_bodies_are_bounded(http):
    async with http.post("/json/state", data=b"{" + b" " * 300_000) as answer:
        assert answer.status in (400, 413)
    async with http.post("/json/state", data=b"\xff\xfe") as answer:
        assert answer.status == 400


async def test_sharing_moves_every_port(server, http, monkeypatch):
    announced = []

    class Quiet:
        def __init__(self, **_):
            pass

        async def async_register_service(self, info, **_):
            announced.append(info)

        async def async_unregister_all_services(self):
            announced.clear()

        async def async_close(self):
            pass

    monkeypatch.setattr("lepro_wled.server.AsyncZeroconf", Quiet)
    port = server.port
    server.asked = None
    async with http.post("/api/settings", json={"share": True}) as answer:
        assert answer.status == 200
    await until(lambda: server.shared and len(server.udp) == 3)
    assert server.port == port and server.site._server.sockets[0].getsockname()[0] == "0.0.0.0"
    await until(lambda: announced)
    assert announced[0].port == port and announced[0].properties == {b"mac": b"aabbccddeeff"}
    await server.move(False)
    assert not announced
    assert server.site._server.sockets[0].getsockname()[0] == "127.0.0.1" and server.zeroconf is None


async def test_several_lights(http, fake, server, tmp_path, monkeypatch):
    bulb, string = "AA:BB:CC:DD:EE:02", "AA:BB:CC:DD:EE:03"
    others = {address: FakeStrip(15) for address in (bulb, string)}
    server.settings.path = tmp_path / "settings.json"
    server.light.make = lambda address, **more: Strip(address, others[address].dial, others[address].find, **more)

    async def post(path, body, status=200):
        async with http.post(path, json=body) as answer:
            assert answer.status == status, await answer.text()
            return await answer.json()

    first = server.settings["strip"]
    for address in (bulb, string, string):
        await post("/api/connect", {"address": address, "add": True, "name": "Desk"})
    assert [unit.light.settings["name"] for unit in server.units] == ["Lepro", "Desk", "Desk 2"]
    await until(lambda: all(unit.light.status == "connected" for unit in server.units))

    # One at a time, or all of them.
    await post(f"/api/state?light={bulb}", {"color": "#0000ff"})
    assert others[bulb].colors[0] == BLUE != fake.colors[0]
    now = await post("/api/state?light=all", {"color": "#ff0000", "brightness": 50})
    assert fake.colors[0] == others[bulb].colors[0] == others[string].colors[0] == RED and [one["on"] for one in now["lights"]] == [True] * 3
    await post("/api/state?light=all", {"kelvin": 5000})
    assert fake.points["d4"] == others[bulb].points["d4"] != 0 == others[string].points["d4"]
    await post("/api/scenes?light=all", {"name": "Mine"}, 400)
    await post("/api/state?light=AA:BB:CC:DD:EE:09", {"on": True}, 404)

    # They follow one screen together, read once for all, and one can stop alone.
    monkeypatch.setattr(screen, "obstacle", lambda: "")
    looks = []

    async def sees(monitor, margins):
        looks.append(monitor)
        return Image.new("RGB", (screen.WIDE, screen.HIGH), GREEN)

    server.screen.sight.look = sees
    assert (await post("/api/screen?light=all", {"action": "toggle"}))["screen"]["on"]
    assert len(server.sights) == 1 and len({id(unit.screen.sight) for unit in server.units}) == 1
    await until(lambda: fake.colors[0] == GREEN and others[string].colors[0] == GREEN and others[bulb].points["d5"].startswith("0078"))
    now = await post(f"/api/screen?light={string}", {"action": "off"})
    assert [one["screen"] for one in now["lights"]] == [True, True, False]
    await post("/api/screen?light=all", {"options": {"parts": []}}, 400)
    assert not (await post("/api/screen?light=all", {"action": "toggle"}))["screen"]["on"]

    # A light that can't do it keeps following the screen.
    await post("/api/screen?light=all", {"action": "on"})
    await post("/api/music?light=all", {"on": True})
    await until(lambda: [unit.screen.on for unit in server.units] == [False, True, False])
    await post("/api/music?light=all", {"on": False})
    assert not (await post("/api/screen?light=all", {"action": "off"}))["screen"]["on"]

    # A page shows the light it asks for.
    async with http.ws_connect("/api/ws") as page:
        assert (await page.receive_json())["strip"]["address"] == first
        await page.send_str(f"light {string}")
        async with asyncio.timeout(3):
            while (await page.receive_json()).get("strip", {}).get("address") != string:
                pass

    # Kept on disk. When the first one leaves, the next one takes its place for the other programs.
    kept = Settings(server.settings.path)
    assert [one["strip"] for one in kept["others"]] == [bulb, string] and kept["others"][0]["profiles"] is kept["profiles"]
    await post("/api/screen", {"options": {"monitor": 2, "parts": [{"side": "top", "first": 1, "last": 25}]}})
    now = await post("/api/disconnect", {})
    assert [one["address"] for one in now["lights"]] == [bulb, string] and server.settings["name"] == "Desk"
    assert server.screen.options["monitor"] == 0 and server.settings["screen"]["parts"] == []
    await until(lambda: server.light.status == "connected")
    now = await post(f"/api/disconnect?light={string}", {})
    assert [one["address"] for one in now["lights"]] == [bulb] and Settings(server.settings.path)["others"] == []


def test_first_light_trades_places():
    settings = Settings(None)
    settings.update(strip="A", name="Desk")
    settings.add("B", "Shelf")
    settings.lead("B")
    assert (settings["strip"], settings["name"]) == ("B", "Shelf") and [(one["strip"], one["name"]) for one in settings["others"]] == [("A", "Desk")]
    settings.lead("C")
    assert settings["strip"] == "C" and len(settings["others"]) == 1
