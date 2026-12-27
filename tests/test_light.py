import asyncio
import json
import time

import pytest
from conftest import until
from lepro_bluetooth import correct, protocol
from lepro_bluetooth.client import Unreachable
from lepro_bluetooth.fake import ADDRESS

from lepro_wled import light as core
from lepro_wled.settings import Settings

RED, GREEN, BLUE = (255, 0, 0), (0, 255, 0), (0, 0, 255)


def pixels(color, count=25):
    return dict.fromkeys(range(count), color)


async def test_a_look_waits_for_a_strip_that_is_off(light, fake):
    await light.change(on=False)
    before = len(fake.got)
    await light.change(scene=protocol.scene([RED] * 25), level=0.5)
    assert len(fake.got) == before
    await light.change(on=True)
    assert (fake.points["d1"], fake.points["d52"], fake.colors[0]) == (1, 500, RED)


async def test_brightness_follows_the_mode(light, fake):
    await light.change(level=0.6)
    await light.change(kelvin=4000)
    assert (fake.points["d2"], fake.points["d3"]) == (protocol.WHITE, 600)
    await light.change(level=0.01)
    assert fake.points["d3"] == 10
    await light.change(scene=protocol.scene([RED] * 25))
    assert (fake.points["d2"], fake.points["d52"]) == (protocol.SCENE, 100)


async def test_a_stream_shows_then_gives_the_look_back(light, fake):
    look = fake.points["d50"]
    light.receive("127.0.0.1", pixels(GREEN), 0.1)
    await until(lambda: fake.colors == [GREEN] * 25)
    assert (light.driver, light.by) == ("stream", "127.0.0.1")
    await until(lambda: fake.points["d50"] == look)
    assert light.driver == ""


async def test_only_the_newest_changed_frame_is_sent(light, fake):
    light.settings["rate"] = 20
    fake.got.clear()
    began = time.monotonic()
    for i in range(200):
        light.receive("127.0.0.1", pixels((i, 0, 0)), 5)
        await asyncio.sleep(0.001)
    await until(lambda: fake.colors[0] == (199, 0, 0))
    sent = len(fake.got)
    assert sent <= 2 + 20 * (time.monotonic() - began)
    for _ in range(20):
        light.receive("127.0.0.1", pixels((199, 0, 0)), 5)
        await asyncio.sleep(0.005)
    assert len(fake.got) == sent
    assert fake.got[-1].keys() == {"d50"}


async def test_a_strip_that_was_off_goes_off_again_after_a_stream(light, fake):
    await light.change(on=False)
    light.receive("127.0.0.1", pixels(GREEN), 0.1)
    await until(lambda: fake.points["d1"] == 1)
    await until(lambda: fake.points["d1"] == 0)


async def test_a_program_that_dies_gives_the_strip_back(light, fake, monkeypatch):
    monkeypatch.setattr("lepro_wled.light.FIRST", 0.1)
    monkeypatch.setattr("lepro_wled.light.PATIENCE", 0.3)
    look = fake.points["d50"]
    light.lock(True, "127.0.0.1")
    await until(lambda: not light.driver)
    assert light.locked and fake.points["d50"] == look
    light.receive("127.0.0.1", pixels(GREEN), 0.01)
    await until(lambda: fake.colors == [GREEN] * 25)
    await asyncio.sleep(0.1)
    assert light.driver == "stream"
    await until(lambda: fake.points["d50"] == look)
    assert not light.locked and not light.driver
    light.receive("127.0.0.1", pixels(BLUE), 5)
    await until(lambda: fake.colors == [BLUE] * 25)


async def test_a_stream_that_starts_while_the_look_comes_back(light, fake):
    look = fake.points["d50"]
    for wait in (0, 0.001, 0.002, 0.005):
        fake.delay = 0.02
        light.receive("127.0.0.1", pixels(GREEN), 5)
        await until(lambda: fake.colors == [GREEN] * 25)
        light.release("stream")
        await asyncio.sleep(wait)
        light.receive("127.0.0.1", pixels(BLUE), 5)
        await until(lambda: fake.colors == [BLUE] * 25)
        light.release("stream")
        await until(lambda: fake.points["d50"] == look)


async def test_the_last_one_started_drives(light, fake):
    light.receive("127.0.0.1", pixels(GREEN), 5)
    light.begin("screen", "Screen 1")
    light.show("screen", [RED] * 25)
    await until(lambda: fake.colors == [RED] * 25)
    light.receive("127.0.0.1", pixels(BLUE), 5)
    assert light.driver == "screen"
    light.heard -= 10
    light.receive("127.0.0.1", pixels(BLUE), 5)
    assert light.driver == "stream" and not light.show("screen", [RED] * 25)
    await until(lambda: fake.colors == [BLUE] * 25)


async def test_a_choice_on_the_page_holds_a_running_stream_back(light, fake):
    light.receive("127.0.0.1", pixels(GREEN), 5)
    await until(lambda: fake.colors == [GREEN] * 25)
    light.take()
    await light.change(scene=protocol.scene([RED] * 25), on=True)
    light.receive("127.0.0.1", pixels(GREEN), 5)
    await asyncio.sleep(0.1)
    assert fake.colors == [RED] * 25 and light.muted
    light.muted = False
    light.receive("127.0.0.1", pixels(GREEN), 5)
    await until(lambda: fake.colors == [GREEN] * 25)


async def test_switching_off_during_a_stream_stays_off(light, fake):
    light.receive("127.0.0.1", pixels(GREEN), 5)
    await until(lambda: fake.colors == [GREEN] * 25)
    await light.change(on=False)
    light.receive("127.0.0.1", pixels(BLUE), 5)
    await asyncio.sleep(0.1)
    assert fake.points["d1"] == 0
    await light.change(on=True)
    await until(lambda: fake.colors == [BLUE] * 25 and fake.points["d1"] == 1)


async def test_music_comes_and_goes(light, fake):
    look = fake.points["d50"]
    await light.listen(True, protocol.PHONE, 2, 70)
    assert (fake.points["d2"], fake.points["d60"]) == (protocol.MUSIC, "1020064460000")
    light.hear(80)
    await until(lambda: fake.points.get("d62") == "115000001")
    await light.listen(False)
    assert (fake.points["d2"], fake.points["d50"]) == (protocol.SCENE, look)


async def test_a_lost_strip_comes_back(light, fake):
    await light.change(scene=protocol.scene([RED] * 25))
    fake.reachable = False
    fake.cut()
    await until(lambda: light.status == "lost")
    with pytest.raises(Unreachable):
        await light.change(on=True)
    fake.reachable = True
    await until(lambda: light.status == "connected", 5)
    assert light.state.colors == [RED] * 25


async def test_a_change_made_elsewhere_is_seen(light, fake, monkeypatch):
    seen = []
    light.listeners.add(lambda: seen.append(1))
    fake.links[-1].report({"d1": 0})
    await until(lambda: light.rest["d1"] == 0)
    assert seen
    monkeypatch.setattr(core, "LOOK_AGAIN", 0.05)
    light._lost.set()
    fake.points["d1"] = 1
    await until(lambda: light.rest["d1"] == 1)


async def test_a_still_picture_is_sent_again_now_and_then(light, fake, monkeypatch):
    light.receive("127.0.0.1", pixels(GREEN), 5)
    await until(lambda: fake.colors == [GREEN] * 25)
    fake.got.clear()
    monkeypatch.setattr(core, "LOOK_AGAIN", 0.1)
    light._lost.set()
    await until(lambda: len(fake.got) > 1)
    assert light.driver == "stream"


async def test_nothing_is_said_to_the_strip_at_rest(light, fake):
    await asyncio.sleep(0.3)
    assert fake.got == []


async def test_scenes_are_kept(tmp_path, light, fake):
    light.settings.path = tmp_path / "deep" / "settings.json"
    await light.change(scene=protocol.scene([RED] * 25, "move", 30), level=0.4)
    kept = light.save_scene("Evening")
    await light.change(kelvin=3000)
    assert light.scene_id == -1 and await light.play_scene(kept["id"])
    assert (light.scene_id, light.state.effect, fake.points["d52"]) == (kept["id"], "move", 400)
    again = Settings(light.settings.path)
    assert (again["scenes"], again["strip"]) == (light.settings["scenes"], ADDRESS)
    assert light.drop_scene(kept["id"]) and not light.drop_scene(kept["id"])


def test_damaged_settings_are_set_aside(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{", encoding="utf-8")
    assert Settings(path)["rate"] == 20 and path.with_suffix(".broken.json").exists()
    path.write_text(json.dumps({"rate": "x", "scenes": [1, {"id": 1, "name": "a", "values": {}}], "evil": 1}), encoding="utf-8")
    kept = Settings(path)
    assert kept["rate"] == 20 and len(kept["scenes"]) == 1 and "evil" not in kept


async def test_one_color_uses_the_mode_that_stays_neutral(light, fake):
    await light.change(look=protocol.look([(255, 255, 255)] * 25), level=0.3)
    assert (fake.points["d2"], fake.points["d5"]) == (protocol.COLOR, "00000000012C")
    await light.change(level=0.01)
    assert fake.points["d5"] == "000000000064"
    await light.change(look=protocol.look([RED] * 25))
    assert fake.points["d5"] == "000003E80064" and light.state.colors == [RED] * 25
    assert protocol.look([(200, 200, 200)] * 25)["d2"] == protocol.look([RED, BLUE])["d2"] == protocol.SCENE


async def test_dim_whites_are_corrected_on_the_way_out_only(light, fake):
    white, half = (255, 255, 255), [(255, 255, 255)] * 12 + [RED] * 13
    await light.change(look=protocol.look(half), level=1)
    assert fake.colors == half
    await light.change(level=0.25)
    assert fake.colors == [(204, 223, 255)] * 12 + [RED] * 13 and light.state.colors == half
    light._adopt(await light.strip.read())
    assert light.state.colors == half
    before = len(fake.got)
    await light.change(level=0.26)
    await light.change(level=1)
    assert fake.colors[0] == white and len(fake.got) == before + 2
    light.begin("stream", "a program")
    light.show("stream", [(48, 48, 48)] * 25, 1)
    await until(lambda: fake.colors == [(48, 55, 70)] * 25)


async def test_a_restart_does_not_correct_twice(fake, tmp_path):
    path, half = tmp_path / "settings.json", [(255, 255, 255)] * 12 + [RED] * 13
    settings = Settings(path)
    settings["profiles"] = [{"id": "mine", **correct.clean({"name": "Mine", "whites": [{"level": 255, "to": "#ffe6d2"}]})}]
    settings["profile"] = "mine"
    for look in (half, [(255, 255, 255)] * 25):
        for again in (False, True):
            light = core.Light(Settings(path) if again else settings, fake.scan, lambda address, **more: core.Strip(address, fake.dial, fake.find, **more))
            await light.start()
            await light.use(ADDRESS)
            await until(lambda light=light: light.status == "connected")
            if not again:
                await light.change(look=protocol.look(look), level=1)
            assert light.state.colors == look and fake.colors[0] == (255, 230, 210)
            await light.refit()
            assert light.state.colors == look and fake.colors[0] == (255, 230, 210)
            await light.close()
        settings = Settings(path)


async def test_an_exact_color_skips_the_correction(light, fake):
    light.begin("screen", "this computer")
    light.show("screen", [(48, 48, 48)] * 25, 1, exact=True)
    await until(lambda: fake.colors == [(48, 48, 48)] * 25)
    light.show("screen", [(48, 48, 48)] * 25, 1)
    await until(lambda: fake.colors == [(48, 55, 70)] * 25)


async def test_a_bulb_shows_one_color_at_a_time(light, fake):
    await light.use("AA:BB:CC:DD:EE:02")
    await until(lambda: light.status == "connected")
    assert (light.plain, light.count) == (True, 1)
    await light.change(look=protocol.look([(128, 0, 0)], "breathe"), level=0.5)
    assert (fake.points["d2"], fake.points["d5"]) == (protocol.COLOR, protocol.hsv(RED, 0.5))
    light.receive("127.0.0.1", pixels(BLUE, 1), 0.1)
    await until(lambda: fake.points["d5"] == protocol.hsv(BLUE, 0.5))
    with pytest.raises(ValueError):
        await light.listen(True)
    with pytest.raises(ValueError):
        await light.change(scene="N01:Y25444546405000500000032101;")
    assert all("d50" not in values and "d52" not in values for values in fake.got)


async def test_string_lights_have_one_white(light, fake):
    await light.use("AA:BB:CC:DD:EE:03")
    await until(lambda: light.status == "connected")
    assert (light.plain, light.white, light.strip.found.string) == (False, "warm", True)
    await light.change(kelvin=6500, level=0.4)
    assert (fake.points["d2"], fake.points["d3"], fake.points["d4"]) == (protocol.WHITE, 400, 0)
