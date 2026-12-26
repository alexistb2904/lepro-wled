import json
from dataclasses import replace

import pytest

from lepro_wled import models, protocol
from lepro_wled.client import Strip, Unreachable, listen, read_state, recognize
from lepro_wled.fake import ADDRESS, FakeStrip
from lepro_wled.protocol import EFFECTS, Session, check_scene, read_scene, scene

RED, GREEN, BLUE, DARK = (255, 0, 0), (0, 255, 0), (0, 0, 255), (0, 0, 0)


def test_a_frame_is_built_as_the_strip_wants_it():
    built = protocol.frame(7, protocol.SINGLE, protocol.SET, b"abc")
    assert built[2:] == bytes.fromhex("5a50000711000003") + b"abc"
    assert int.from_bytes(built[:2], "big") == protocol.crc16(built[2:])
    assert protocol.crc16(b"123456789") == 0xBB3D


@pytest.mark.parametrize("size", [1, 100, 490, 5000])
def test_a_message_survives_being_cut(size):
    payload = bytes(i % 251 for i in range(size))
    box = protocol.Assembler()
    heard = [box.feed(packet) for packet in protocol.split(3, protocol.GET_ANSWER, payload, 200)]
    if size > 200:
        assert heard == [None] * (len(heard) - 1) + [(len(payload), payload)] or heard[-1] == (protocol.GET_ANSWER, payload)
    else:
        assert heard == [(protocol.GET_ANSWER, payload)]


def test_damaged_packets_are_ignored():
    box = protocol.Assembler()
    good = protocol.frame(0, protocol.SINGLE, protocol.SET, b"abc")
    for bad in (b"", good[:5], good[:-1] + b"x", b"\0" + good[1:]):
        assert box.feed(bad) is None


def test_only_known_opcodes_and_data_points_leave():
    session = Session(ADDRESS, 1, 1)
    for opcode in (0x1002, 0x1004, 0x1008, 0x1010, 0x1012, 0x1050):
        with pytest.raises(ValueError):
            session._packets(opcode, b"x", 100)
    for values in ({"d53": -1}, {"d53": 25}, {"d1": 1, "d14": 1}, {}):
        with pytest.raises(ValueError):
            session.set(values)


def test_a_scene_is_written_the_way_the_app_does():
    assert scene([RED] * 25) == "N01:P10001FF0000F2100010019U3V3000640000E1;"
    assert scene([RED] * 10 + [BLUE] * 15, "move", 50) == "N01:P10002FF00000000FFF210002000A000FU3V3002640088E1;"
    assert scene([RED] * 10 + [BLUE] * 15, "blink", 50) == "N01:P10002FF00000000FFU3F300101E200880088;"


@pytest.mark.parametrize("effect", EFFECTS)
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("count", [6, 25, 300])
def test_every_effect_is_read_back(effect, reverse, count):
    colors = [(255, 0, 0), (0xF2, 0x10, 0), (0, 0, 255)]
    painted = [colors[i % 3] for i in range(count)]
    text = scene(painted, effect, 70, reverse)
    assert check_scene(text) == text
    look = read_scene(text, count)
    assert look.effect == effect
    assert look.colors == (painted if effect != "comet" else [colors[0]] * count)
    assert look.reverse == (reverse and bool(EFFECTS[effect].back))
    assert look.speed == (50 if effect == "solid" else 70)


@pytest.mark.parametrize("text", ["", "N01:P1", "N01:P10000F210000U3V3000640000E1;", "N01:P10009FF0000F2100010019U3V3000640000E1;", "T01:M05P5;", None])
def test_a_scene_that_is_not_understood_gives_no_colors(text):
    assert read_scene(text, 25).colors == []


def test_speeds_go_both_ways():
    assert protocol.pace(0) == "1000"
    assert [protocol.speed_of(protocol.pace(speed)) for speed in range(101)] == list(range(101))
    assert 0 <= protocol.speed_of("0000") <= 100 and protocol.speed_of("FFFF") == 0


@pytest.mark.parametrize("text", [5, "", "hello", "N02:P10001FF0000;", "#V:W;N01:P1;", "T01:P1;", "M01:V3;", "N01:P1\n;'", "N01:" + "A" * 20000 + ";"])
def test_scenes_that_make_no_sense_are_refused(text):
    with pytest.raises(ValueError):
        check_scene(text)


def test_the_examples_of_the_documentation_are_accepted():
    check_scene("N02:P10001ff0000F300101U3V3000640000E1;P100010000ffF300101R6T6000100050001000AU3V3000640000E1;")
    check_scene("#V:0205190000000014190000000000;#I00:N01:P1;#I01:N01:P1;")


class Adv:
    def __init__(self, data, uuids=(protocol.ADVERTISED,)):
        self.manufacturer_data, self.service_uuids, self.local_name, self.rssi = {protocol.COMPANY: data}, uuids, "LP", -50


class Device:
    address, name = "aa:bb", None


def test_an_advertisement_gives_the_address_and_the_model():
    found = recognize(Device, Adv(bytes.fromhex("a00201aabbccddeeff0000002d")))
    assert (found.mac, found.pid, found.model, found.support) == (ADDRESS, 45, "S1-5", models.TESTED)
    assert recognize(Device, Adv(bytes.fromhex("a00101aabbccddeeff34350000"))).support == models.REFUSED
    assert recognize(Device, Adv(b"", ())) is None
    assert models.support(101) == models.EXPECTED and models.support(34) == models.LIMITED and models.support(77) == models.REFUSED
    assert recognize(Device, Adv(bytes.fromhex("a00201aabbccddeeff00000017"))).refusal.startswith("This Lepro model only works over Wi-Fi")
    assert found.owned and not recognize(Device, Adv(bytes.fromhex("200201aabbccddeeff0000002d"))).owned


def test_white_and_single_colors_are_read():
    white = read_state({"d1": 1, "d2": 0, "d3": 500, "d4": 0}, 25)
    assert (white.on, white.level, white.kelvin) == (True, 0.5, 2700)
    red = read_state({"d1": 0, "d2": 1, "d5": protocol.hsv(RED, 0.4)}, 3)
    assert (red.on, red.level, red.colors) == (False, 0.4, [RED] * 3)
    assert read_state({"d2": 1, "d5": "zz"}, 2).colors == [(255, 255, 255)] * 2
    assert read_state({}, 25).colors == []


def test_music_strings():
    assert protocol.music(protocol.STRIP, 1, 50) == "2010064320000"
    assert protocol.loudness(100, 1) == "116400000"
    assert [protocol.loudness(0, a)[-1] for a in range(9)] == list("001230123")


async def test_the_client_talks_to_a_strip():
    fake = FakeStrip()
    async with Strip(ADDRESS, fake.client, fake.find) as strip:
        assert (strip.info.pid, strip.info.firmware, strip.count) == (45, "1.0.9", 25)
        await strip.show([RED, BLUE], 0.5)
        assert fake.colors == protocol.stretch([RED, BLUE], 25) and fake.points["d52"] == 500
        await strip.white(6500, 0.3)
        state = await strip.state()
        assert (state.on, state.kelvin, state.level) == (True, 6500, 0.3)
        fake.cut()
        await strip.power(False)
        assert fake.points["d1"] == 0
    assert not strip.connected


async def test_the_client_says_when_nobody_answers(monkeypatch):
    fake = FakeStrip()
    fake.reachable = False
    with pytest.raises(Unreachable, match="no power, or it is too far away, or another device"):
        await Strip(ADDRESS, fake.client, fake.find).connect()
    fake.reachable, fake.silent = True, True
    monkeypatch.setattr("lepro_wled.client.ANSWER", 0.05)
    with pytest.raises(Unreachable, match="stayed silent"):
        await Strip(ADDRESS, fake.client, fake.find).connect()
    assert not any(link.is_connected for link in fake.links)


async def test_bluetooth_switched_off_is_named():
    async def off():
        raise OSError("no adapter")

    with pytest.raises(Unreachable, match="Bluetooth is off or missing"):
        await listen(off())


async def test_a_refused_connection_names_the_likely_cause():
    fake = FakeStrip()

    async def refuse(self):
        raise OSError("busy")

    def client(*args, **more):
        link = fake.client(*args, **more)
        link.connect = refuse.__get__(link)
        return link

    for signal, words in ((-50, "in range but refused"), (-90, "too far away")):

        async def find(address, signal=signal):
            return replace(await fake.find(address), signal=signal)

        with pytest.raises(Unreachable, match=words):
            await Strip(ADDRESS, client, find).connect()


async def test_a_strip_that_lags_skips_pictures():
    fake = FakeStrip(delay=0.05)
    async with Strip(ADDRESS, fake.client, fake.find) as strip:
        taken = [await strip.stream({"d50": scene([(i, 0, 0)] * 25)}) for i in range(6)]
        assert taken == [True] * 4 + [False] * 2
        await strip.write({"d1": 0})
        assert fake.points["d1"] == 0 and json.dumps(fake.got[-1]) == '{"d1": 0}'
