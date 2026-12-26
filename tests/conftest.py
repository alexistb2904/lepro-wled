import asyncio

import pytest

from lepro_wled.client import Strip
from lepro_wled.fake import ADDRESS, FakeStrip
from lepro_wled.light import Light
from lepro_wled.settings import Settings


@pytest.fixture
def fake():
    return FakeStrip()


@pytest.fixture
async def light(fake):
    light = Light(Settings(None), fake.scan, lambda address, **more: Strip(address, fake.client, fake.find, **more))
    await light.start()
    await light.use(ADDRESS)
    await until(lambda: light.status == "connected")
    yield light
    await light.close()


async def until(ready, seconds=3.0):
    async with asyncio.timeout(seconds):
        while not ready():
            await asyncio.sleep(0.005)
