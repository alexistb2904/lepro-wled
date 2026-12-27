from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import logging
import re
import secrets
import socket
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import ifaddr
from aiohttp import WSMsgType, web
from lepro_bluetooth import correct, models, protocol
from lepro_bluetooth.client import Found, Unreachable, read_state
from zeroconf import IPVersion, ServiceInfo
from zeroconf.asyncio import AsyncZeroconf

from . import __version__, wled
from .light import FASTEST, Light
from .screen import Follow, Sight
from .wled import Wled, hexed, parse_color

log = logging.getLogger(__name__)

PAGE = Path(__file__).parent / "page"
LOCAL = ("127.0.0.1", "::1", "localhost")
MOST_PROFILES = 30
# Bluetooth adapters rarely hold more connections than that.
MOST_LIGHTS = 7
ALL = "all"
PORTS = (80, *range(8480, 8490))
HOME = (".local", ".lan", ".home", ".home.arpa", ".internal", ".fritz.box")
MODES = {protocol.WHITE: "white", protocol.COLOR: "color", protocol.SCENE: "scene", protocol.MUSIC: "music"}
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-cache",
}


def addresses() -> list[str]:
    every = [str(one.ip) for adapter in ifaddr.get_adapters() for one in adapter.ips if one.is_IPv4]
    return sorted({ip for ip in every if not ip.startswith(("127.", "169.254."))})


def trusted_host(host: str, shared: bool) -> bool:
    """Refuses a page that gave its own domain the address of this computer to get past the browser."""
    try:
        name = (urlsplit(f"//{host}").hostname or "").rstrip(".")
    except ValueError:
        return False
    if name in LOCAL:
        return True
    if not shared:
        return False
    with contextlib.suppress(ValueError):
        ipaddress.ip_address(name)
        return True
    return bool(name) and ("." not in name or name.endswith(HOME) or name == socket.gethostname().lower())


def same_origin(request: web.Request) -> bool:
    if request.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
        return False
    origin = request.headers.get("Origin")
    return origin is None or urlsplit(origin).netloc == request.host


async def body_of(request: web.Request) -> dict:
    try:
        body = await request.json()
    except ValueError as error:
        raise ValueError("the body has to be JSON") from error
    if not isinstance(body, dict):
        raise ValueError("the body has to be a JSON object")
    return body


def number(body: dict, key: str, low: float, high: float, default: float | None = None) -> float:
    value = body.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int | float) or not low <= value <= high:
        raise ValueError(f"{key} is a number from {low} to {high}")
    return value


def truth(body: dict, key: str) -> bool:
    if not isinstance(body.get(key), bool):
        raise ValueError(f"{key} is true or false")
    return body[key]


def text(value: object, what: str, longest: int = 40) -> str:
    if not isinstance(value, str) or not 0 < len(value.strip()) <= longest or not value.isprintable():
        raise ValueError(f"{what} is a text of {longest} characters at most")
    return value.strip()


def udp_socket(host: str, port: int) -> socket.socket:
    out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        if sys.platform == "win32":
            # Windows lets one program take 127.0.0.1 and another every address on the same port. One of them then hears nothing.
            out.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        out.setblocking(False)
        out.bind((host, port))
    except OSError:
        out.close()
        raise
    return out


class Udp(asyncio.DatagramProtocol):
    def __init__(self, take) -> None:
        self.take = take
        self.gone = asyncio.Event()

    def connection_lost(self, _) -> None:
        self.gone.set()

    def datagram_received(self, data: bytes, addr) -> None:
        self.take(data, addr[0])


@dataclass(eq=False)
class Unit:
    light: Light
    screen: Follow


class Server:
    def __init__(self, light: Light, port: int | None = None, shared: bool | None = None, demo: bool = False) -> None:
        self.news = asyncio.Event()
        # Other programs only see the first light, as one WLED device.
        self.light, self.demo = light, demo
        self.wled = Wled(light)
        self.sights: dict[str, Sight] = {}
        self.screen = Follow(light, self.sights)
        self.settings = light.settings
        self.units = [Unit(light, self.screen)]
        for one in self.settings["others"][: MOST_LIGHTS - 1]:
            self._join(one)
        self.asked, self.port = port, port or PORTS[0]
        self.shared = light.settings["share"] if shared is None else shared
        # Each open page, and the light it shows.
        self.pages: dict[web.WebSocketResponse, str] = {}
        self.programs: set[web.WebSocketResponse] = set()
        self.udp: list[asyncio.DatagramTransport] = []
        self.closed_ports: list[int] = []
        self.moving, self.joining = asyncio.Lock(), asyncio.Lock()
        self.zeroconf: AsyncZeroconf | None = None
        self.announced: ServiceInfo | None = None
        self.site: web.TCPSite | None = None
        self.runner: web.AppRunner | None = None
        self.teller: asyncio.Task | None = None
        self.mover: asyncio.Task | None = None

    def _join(self, settings: dict) -> Unit:
        light = Light(settings, self.light.scan_with, self.light.make)
        light.turn = self.light.turn
        light.listeners.add(self.news.set)
        self.units.append(Unit(light, Follow(light, self.sights)))
        return self.units[-1]

    def named(self, address: str) -> list[Unit]:
        """The lights an address stands for: all of them, one, or the first when it is empty."""
        if address == ALL:
            return self.units
        if not address:
            return self.units[:1]
        found = [unit for unit in self.units if unit.light.settings["strip"] == address.upper()]
        if not found:
            raise web.HTTPNotFound
        return found

    def chosen(self, request: web.Request) -> list[Unit]:
        return self.named(request.query.get("light", ""))

    def only(self, request: web.Request) -> Unit:
        found = self.chosen(request)
        if request.query.get("light") == ALL and len(found) > 1:
            raise ValueError("this is for one light at a time")
        return found[0]

    async def each(self, request: web.Request, work) -> web.Response:
        """Does the same with every light asked for. One that can't is only an error when none could."""
        said = await asyncio.gather(*(work(unit) for unit in self.chosen(request)), return_exceptions=True)
        wrong = [one for one in said if isinstance(one, Exception)]
        if len(wrong) == len(said):
            raise wrong[0]
        for one in wrong:
            log.info("one light was left out: %s", one or type(one).__name__)
        return self.shown(request)

    def shown(self, request: web.Request) -> web.Response:
        return web.json_response(self.status(request.query.get("light", "")))

    def app(self) -> web.Application:
        app = web.Application(middlewares=[self.guard], client_max_size=256 * 1024)
        add = app.router
        for path in (
            "/json",
            "/json/",
            "/json/si",
            "/json/state",
            "/json/info",
            "/json/eff",
            "/json/effects",
            "/json/pal",
            "/json/palettes",
            "/json/fxdata",
            "/json/nodes",
            "/json/cfg",
        ):
            add.add_get(path, self.json_get)
        for path in ("/json", "/json/", "/json/si", "/json/state"):
            add.add_route("POST", path, self.json_set)
            add.add_route("PUT", path, self.json_set)
        add.add_get("/presets.json", self.presets)
        add.add_get("/ws", self.wled_socket)
        add.add_get("/api", self.get_status)
        add.add_get("/api/catalog", self.get_catalog)
        add.add_get("/api/ws", self.page_socket)
        add.add_post("/api/scan", self.scan)
        add.add_post("/api/connect", self.connect)
        add.add_post("/api/disconnect", self.disconnect)
        add.add_post("/api/state", self.set_state)
        add.add_post("/api/music", self.set_music)
        add.add_post("/api/scenes", self.save_scene)
        add.add_post("/api/scenes/{id:[0-9]{1,3}}/play", self.play_scene)
        add.add_delete("/api/scenes/{id:[0-9]{1,3}}", self.drop_scene)
        add.add_post("/api/settings", self.set_settings)
        add.add_post("/api/profiles", self.save_profile)
        add.add_post("/api/profiles/try", self.try_color)
        add.add_delete("/api/profiles/{id:[0-9a-z]{1,40}}", self.drop_profile)
        add.add_post("/api/driver", self.set_driver)
        add.add_get("/api/screen", self.get_screen)
        add.add_post("/api/screen", self.set_screen)
        add.add_get("/api/screen/view", self.see_screen)
        add.add_post("/api/screen/paint", self.paint_screen)
        add.add_get("/", self.index)
        add.add_static("/page/", PAGE)
        return app

    @web.middleware
    async def guard(self, request: web.Request, handler) -> web.StreamResponse:
        if not trusted_host(request.host, self.shared):
            return web.json_response({"error": "unknown host name"}, status=403)
        if (request.method not in ("GET", "HEAD") or "Upgrade" in request.headers) and not same_origin(request):
            return web.json_response({"error": "another site can't control this strip"}, status=403)
        try:
            response = await handler(request)
        except web.HTTPNotFound:
            return web.json_response({"error": "there is nothing here by that name"}, status=404)
        except (ValueError, OverflowError) as error:
            return web.json_response({"error": str(error)}, status=400)
        except OSError as error:
            return web.json_response({"error": str(error)}, status=503)
        if not response.prepared:
            response.headers.update(HEADERS)
        return response

    async def start(self) -> None:
        self.runner = web.AppRunner(self.app(), access_log=None, handle_signals=False, shutdown_timeout=2)
        await self.runner.setup()
        self.light.listeners.add(self.news.set)
        for unit in self.units:
            await unit.light.start()
        await self.open()
        self.teller = asyncio.create_task(self.tell())

    async def stop(self) -> None:
        if self.teller:
            self.teller.cancel()
        await self.shut()
        for unit in self.units:
            await unit.screen.close()
        await asyncio.gather(*(unit.light.close() for unit in self.units))
        for socket_ in (*self.pages, *self.programs):
            await socket_.close()
        if self.runner:
            await self.runner.cleanup()

    async def open(self) -> None:
        host = "0.0.0.0" if self.shared else "127.0.0.1"
        for port in (self.asked,) if self.asked is not None else dict.fromkeys((self.port, *PORTS)):
            site = web.TCPSite(self.runner, host, port)
            try:
                await site.start()
            except OSError as error:
                log.info("port %s is not available: %s", port, error.strerror or error)
                continue
            self.site = site
            self.port = self.wled.port = site._server.sockets[0].getsockname()[1]
            break
        else:
            raise OSError(f"port {self.asked or PORTS[0]} is not available")
        self.closed_ports = []
        for port, take in ((wled.DDP, self.take_ddp), (wled.REALTIME, self.take_realtime), (wled.RAW, self.take_raw)):
            try:
                transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(lambda take=take: Udp(take), sock=udp_socket(host, port))
            except OSError as error:
                log.warning("UDP port %s is not available: %s", port, error.strerror or error)
                self.closed_ports.append(port)
                continue
            self.udp.append(transport)

    async def shut(self) -> None:
        for transport in self.udp:
            transport.close()
            await transport.get_protocol().gone.wait()
        self.udp = []
        await self.silence()
        if self.site:
            await self.site.stop()
            self.site = None

    @property
    def address(self) -> str:
        return "http://127.0.0.1" + ("" if self.port == 80 else f":{self.port}")

    async def move(self, shared: bool) -> None:
        async with self.moving:
            if shared != self.shared:
                await self.shut()
                self.shared = shared
                await self.open()
                self.news.set()

    async def announce(self) -> None:
        mac = self.wled.mac()
        if not self.shared or not self.light.strip or mac == "000000000000" or self.announced:
            return
        name = re.sub(r"[^a-z0-9]+", "-", self.light.settings["name"].lower()).strip("-") or "lepro"
        info = ServiceInfo(
            "_wled._tcp.local.",
            f"{name}-{mac[-4:]}._wled._tcp.local.",
            self.port,
            server=f"{name}-{mac[-4:]}.local.",
            properties={"mac": mac},
            parsed_addresses=addresses(),
        )
        self.announced = info
        try:
            self.zeroconf = AsyncZeroconf(ip_version=IPVersion.V4Only)
            await self.zeroconf.async_register_service(info, allow_name_change=True)
        except Exception as error:
            log.warning("the strip could not be announced on the network: %s", error)

    async def silence(self) -> None:
        zeroconf, self.zeroconf, self.announced = self.zeroconf, None, None
        if zeroconf:
            await zeroconf.async_unregister_all_services()
            await zeroconf.async_close()

    async def tell(self) -> None:
        drawn: dict = {}
        while True:
            live = self.pages and any(unit.light.driver for unit in self.units)
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.news.wait(), 0.1 if live else None)
            if not self.news.is_set():
                for address, pages in self._by_light().items():
                    if not self._has(address):
                        continue
                    light = self.named(address)[0].light
                    frame = light.frame and light.frame[0]
                    now = {"live": [hexed(color) for color in frame] if frame else [], "fps": light.rate()}
                    if address == ALL:
                        now["lights"] = self._briefs()
                    if now != drawn.get(address):
                        drawn[address] = now
                        await self._send(pages, now)
                continue
            self.news.clear()
            if self.light.status == "connected" and not self.announced:
                async with self.moving:
                    await self.announce()
            for address, pages in self._by_light().items():
                # A light can be removed while a page is slow to take its message.
                if self._has(address):
                    await self._send(pages, self.status(address))
            await self._send(self.programs, {"state": self.wled.state(), "info": self.wled.info()})
            await asyncio.sleep(0.05)

    def _has(self, address: str) -> bool:
        return address in ("", ALL) or any(unit.light.settings["strip"] == address for unit in self.units)

    def _by_light(self) -> dict[str, set[web.WebSocketResponse]]:
        out: dict = {}
        for socket_, address in list(self.pages.items()):
            if not self._has(address):
                address = self.pages[socket_] = ""
            out.setdefault(address, set()).add(socket_)
        return out

    async def _send(self, sockets: set[web.WebSocketResponse], message: dict) -> None:
        if not sockets:
            return
        body = json.dumps(message)
        for socket_ in list(sockets):
            try:
                await asyncio.wait_for(socket_.send_str(body), 2)
            except (TimeoutError, ConnectionError, RuntimeError):
                self.programs.discard(socket_)
                self.pages.pop(socket_, None)

    def take_ddp(self, data: bytes, by: str) -> None:
        if found := wled.ddp(data, self.light.count):
            self.light.receive(by, found[0], wled.DDP_HOLD, found[1])

    def take_realtime(self, data: bytes, by: str) -> None:
        if not (found := wled.realtime(data, self.light.count)):
            return
        if found[1]:
            self.light.receive(by, *found)
        else:
            self.light.release("stream")

    def take_raw(self, data: bytes, by: str) -> None:
        if len(data) >= 3:
            self.light.receive(by, wled.raw(data, self.light.count), wled.DDP_HOLD)

    async def json_get(self, request: web.Request) -> web.Response:
        path = request.path.rstrip("/").removeprefix("/json").strip("/")
        if path in ("state", "info", "si", ""):
            whole = {"state": self.wled.state(), "info": self.wled.info()}
            return web.json_response(whole.get(path) or whole | ({"effects": wled.LABELS, "palettes": wled.PALETTE_NAMES} if not path else {}))
        lists = {"eff": wled.LABELS, "effects": wled.LABELS, "pal": wled.PALETTE_NAMES, "palettes": wled.PALETTE_NAMES}
        if path == "fxdata":
            return web.json_response(["!;!,!,!;!" if "{s}" in effect.tail else ";!;!" for effect in protocol.EFFECTS.values()])
        if path == "nodes":
            return web.json_response({"nodes": []})
        if path == "cfg":
            return web.json_response(
                {"id": {"name": self.light.settings["name"]}, "hw": {"led": {"total": self.light.count, "cct": False, "cr": False, "cb": 0, "ins": []}}}
            )
        return web.json_response(lists[path])

    async def json_set(self, request: web.Request) -> web.Response:
        body = await body_of(request)
        inner = body.get("state") if isinstance(body.get("state"), dict) else body
        await self.wled.apply(inner, request.remote or "")
        if not body.get("v"):
            return web.json_response({"success": True})
        return web.json_response(self.wled.state() if request.path == "/json/state" else {"state": self.wled.state(), "info": self.wled.info()})

    async def presets(self, _: web.Request) -> web.Response:
        return web.json_response(self.wled.presets())

    async def wled_socket(self, request: web.Request) -> web.StreamResponse:
        socket_ = web.WebSocketResponse(heartbeat=30, max_msg_size=64 * 1024)
        await socket_.prepare(request)
        self.programs.add(socket_)
        self.wled.clients = len(self.programs)
        try:
            await socket_.send_json({"state": self.wled.state(), "info": self.wled.info()})
            async for message in socket_:
                if message.type != WSMsgType.TEXT:
                    continue
                try:
                    body = json.loads(message.data)
                    if not isinstance(body, dict):
                        raise ValueError("not an object")
                    if body.keys() - {"v", "lv"}:
                        await self.wled.apply(body, request.remote or "")
                    await socket_.send_json({"state": self.wled.state(), "info": self.wled.info()})
                except (ValueError, OverflowError, Unreachable):
                    await socket_.send_json({"error": 9})
        finally:
            self.programs.discard(socket_)
            self.wled.clients = len(self.programs)
        return socket_

    async def page_socket(self, request: web.Request) -> web.StreamResponse:
        socket_ = web.WebSocketResponse(heartbeat=30, max_msg_size=1024)
        await socket_.prepare(request)
        await socket_.send_json(self.status())
        self.pages[socket_] = ""
        self.news.set()
        try:
            async for message in socket_:
                if message.type != WSMsgType.TEXT:
                    continue
                if heard := re.fullmatch(r"([0-9]{1,3}) ?(\S*)", message.data):
                    for unit in self.named(heard[2]) if self._has(heard[2]) else ():
                        unit.light.hear(int(heard[1]))
                elif message.data.startswith("light "):
                    self.pages[socket_] = message.data[6:]
                    self.news.set()
        finally:
            self.pages.pop(socket_, None)
        return socket_

    def _found(self, light: Found) -> dict:
        return {"address": light.address, "name": light.name, "signal": light.signal, "model": light.model, "support": light.support, "refusal": light.refusal}

    def _brief(self, unit: Unit) -> dict:
        light, strip = unit.light, unit.light.strip
        look = light.frame[0] if light.frame else light.state.colors
        return {
            "address": light.settings["strip"],
            "name": light.settings["name"],
            "status": light.status,
            "model": strip.found.model if strip else "",
            "on": light.rest.get("d1") == 1,
            "screen": unit.screen.on,
            "kelvin": light.state.kelvin,
            "colors": [hexed(color) for color in look],
        }

    def status(self, address: str = "") -> dict:
        found = self.named(address)
        # All together, they show as the first one that answers.
        unit = next((one for one in found if one.light.status == "connected"), found[0])
        out = self._status(unit)
        if address == ALL:
            out["on"] = any(one.light.rest.get("d1") == 1 for one in found)
            out["screen"]["on"] = any(one.screen.on for one in found)
            out["screen"]["testing"] = any(one.screen.testing is not None for one in found)
            whites = [one.light.white for one in found if one.light.status == "connected"]
            out["strip"]["white"] = next((white for white in (models.ADJUSTABLE, models.WARM_ONLY) if white in whites), models.NO_WHITE)
            out["strip"]["plain"] = all(one.light.plain for one in found)
            out["strip"]["string"] = False
        return {**out, "lights": self._briefs()}

    def _briefs(self) -> list[dict]:
        return [self._brief(one) for one in self.units if one.light.settings["strip"]]

    def _status(self, unit: Unit) -> dict:
        light, state = unit.light, unit.light.state
        strip, rest = light.strip, light.rest
        mode = MODES.get(rest.get("d2"), "scene")
        frame = light.frame and light.frame[0]
        return {
            "version": __version__,
            "demo": self.demo,
            "name": light.settings["name"],
            "strip": {
                "status": light.status,
                "error": light.error,
                "address": strip.address if strip else "",
                "model": models.name_of(strip.found.pid or strip.info.pid) if strip else "",
                "support": models.support(strip.found.pid or strip.info.pid, strip.found.version) if strip else "",
                "firmware": strip.info.firmware if strip else "",
                "leds": light.count,
                "white": light.white,
                "string": bool(strip and strip.found.string),
                "plain": light.plain,
            },
            "on": rest.get("d1") == 1,
            "brightness": round(light.level * 100),
            "mode": mode,
            "kelvin": state.kelvin,
            "colors": [hexed(color) for color in state.colors],
            "effect": state.effect,
            "speed": state.speed,
            "reverse": state.reverse,
            "scene": str(rest.get("d50") or "") if mode == "scene" else "",
            "music": {
                "on": mode == "music",
                "source": "strip" if light.sensed["source"] == protocol.STRIP else "computer",
                **{k: light.sensed[k] for k in ("animation", "sensitivity")},
            },
            "driver": {"kind": light.driver, "by": light.by, "held": light.muted},
            "screen": unit.screen.status(),
            "live": [hexed(color) for color in frame] if frame else [],
            "fps": light.rate(),
            "rate": light.settings["rate"],
            "share": {
                "on": self.shared,
                "port": self.port,
                "closed": self.closed_ports,
                "addresses": addresses() if self.shared else [],
            },
            "scenes": [{"id": s["id"], "name": s["name"], **self._preview(light, s["values"])} for s in light.settings["scenes"]],
            "scene_id": light.scene_id,
            "profile": light.settings["profile"],
            "profiles": correct.every(light.settings["profiles"]),
        }

    def _preview(self, light: Light, values: dict) -> dict:
        look = read_state(values, light.count)
        return {"colors": [hexed(color) for color in look.colors], "kelvin": look.kelvin, "effect": look.effect}

    async def get_status(self, request: web.Request) -> web.Response:
        return self.shown(request)

    async def get_catalog(self, _: web.Request) -> web.Response:
        return web.json_response(wled.catalog())

    async def scan(self, _: web.Request) -> web.Response:
        found = await self.light.scan()
        heard = {light.address for light in found}
        found += [unit.light.strip.found for unit in self.units if unit.light.status == "connected" and unit.light.strip.address not in heard]
        return web.json_response({"found": [self._found(light) for light in found]})

    async def connect(self, request: web.Request) -> web.Response:
        body = await body_of(request)
        address, add = text(body.get("address"), "address"), truth(body, "add") if "add" in body else False
        name = text(body.get("name", "Lepro"), "name")
        if not re.fullmatch(r"[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}|[0-9A-Fa-f-]{36}", address):
            raise ValueError("address is a Bluetooth address such as AA:BB:CC:DD:EE:FF")
        address = address.upper()
        async with self.joining:
            known = next((unit.light for unit in self.units if unit.light.settings["strip"] == address), None)
            if known:
                if known.status != "connected":
                    await known.use(address)
            else:
                if add and self.settings["strip"]:
                    if len(self.units) >= MOST_LIGHTS:
                        raise ValueError(f"{MOST_LIGHTS} lights at most")
                    unit = self._join(self.settings.add(address, self._free_name(name)))
                    await unit.light.start()
                    self.settings.save()
                else:
                    if add and self.settings["name"] == "Lepro":
                        self.settings["name"] = self._free_name(name)
                    await self.light.use(address)
        return web.json_response(self.status(address))

    def _free_name(self, name: str) -> str:
        taken = {unit.light.settings["name"] for unit in self.units if unit.light.settings["strip"]}
        return next(name if i == 1 else f"{name} {i}" for i in range(1, MOST_LIGHTS + 2) if (name if i == 1 else f"{name} {i}") not in taken)

    async def disconnect(self, request: web.Request) -> web.Response:
        async with self.joining:
            unit = self.only(request)
            if unit is not self.units[0]:
                self.units.remove(unit)
                await unit.screen.close()
                await unit.light.close()
                self.settings["others"].remove(unit.light.settings)
                self.settings.save()
            elif len(self.units) == 1:
                await self.light.leave()
            else:
                await self._promote()
        self.news.set()
        return web.json_response(self.status())

    async def _promote(self) -> None:
        """The first light leaves, and the next one takes its place in front of the other programs."""
        await self.screen.stop()
        await self.light.leave()
        heir = self.units.pop(1)
        await heir.screen.close()
        await heir.light.close()
        self.settings["others"].remove(heir.light.settings)
        self.settings.update(heir.light.settings)
        self.light.adopt_settings()
        self.screen.set(heir.screen.options)
        self.wled.saved_at += 1
        await self.light.use(self.settings["strip"])
        async with self.moving:
            await self.silence()

    async def set_state(self, request: web.Request) -> web.Response:
        body = await body_of(request)
        known = {"on", "brightness", "kelvin", "color", "colors", "palette", "effect", "speed", "reverse", "scene"}
        if not body or body.keys() - known:
            raise ValueError(f"known keys: {', '.join(sorted(known))}")
        change: dict = {}
        if "on" in body:
            change["on"] = truth(body, "on")
        if "brightness" in body:
            change["level"] = number(body, "brightness", 0, 100) / 100
        if "kelvin" in body:
            change["kelvin"] = number(body, "kelvin", protocol.WARM, protocol.COLD)
        elif "scene" in body:
            change["scene"] = protocol.check_scene(body["scene"])
        paints = bool(body.keys() & {"color", "colors", "palette", "effect", "speed", "reverse"}) and not change.keys() & {"kelvin", "scene"}

        async def work(unit: Unit) -> None:
            mine = {**change, "look": self._look(unit.light, body)} if paints else dict(change)
            if mine.keys() & {"kelvin", "scene", "look"}:
                mine.setdefault("on", True)
                # Refused before the screen or a program loses the light.
                unit.light.plan(**mine)
                unit.light.take()
            await unit.light.change(**mine)

        return await self.each(request, work)

    def _look(self, light: Light, body: dict) -> dict:
        now, count = light.state, light.count
        colors = now.colors or [wled.WHITE] * count
        if "color" in body or "colors" in body:
            given = body["colors"] if "colors" in body else [body["color"]]
            if not isinstance(given, list) or not 1 <= len(given) <= max(count, 25) or None in (parsed := [parse_color(color) for color in given]):
                raise ValueError(f"colors is a list of 1 to {count} colors such as #ff8800")
            colors = protocol.stretch(parsed, count)
        if "palette" in body:
            stops = wled.PALETTES.get(body["palette"]) if isinstance(body["palette"], str) else None
            if not stops:
                raise ValueError(f"unknown palette, one of: {', '.join(name for name, stops in wled.PALETTES.items() if stops)}")
            colors = wled.blend([parse_color(stop) for stop in stops], count)
        effect = body.get("effect", now.effect or "solid")
        if not isinstance(effect, str) or effect not in protocol.EFFECTS:
            raise ValueError(f"unknown effect, one of: {', '.join(protocol.EFFECTS)}")
        reverse = truth(body, "reverse") if "reverse" in body else now.reverse
        return protocol.look(colors, effect, number(body, "speed", 0, 100, now.speed), reverse)

    async def set_music(self, request: web.Request) -> web.Response:
        body, sensed = await body_of(request), self.chosen(request)[0].light.sensed
        source = body.get("source", "strip" if sensed["source"] == protocol.STRIP else "computer")
        if source not in ("strip", "computer"):
            raise ValueError("source is strip or computer")
        animation = int(number(body, "animation", 0, len(protocol.ANIMATIONS) - 1, sensed["animation"]))
        sensitivity = int(number(body, "sensitivity", 0, 100, sensed["sensitivity"]))
        on = truth(body, "on")

        async def work(unit: Unit) -> None:
            await unit.light.listen(on, protocol.STRIP if source == "strip" else protocol.PHONE, animation, sensitivity)

        return await self.each(request, work)

    async def save_scene(self, request: web.Request) -> web.Response:
        kept = self.only(request).light.save_scene(text((await body_of(request)).get("name"), "name"))
        self.wled.saved_at += 1
        return web.json_response({"id": kept["id"], "name": kept["name"]})

    async def play_scene(self, request: web.Request) -> web.Response:
        light, number_ = self.only(request).light, int(request.match_info["id"])
        if not light.scene(number_):
            raise web.HTTPNotFound
        light.take()
        await light.play_scene(number_)
        return self.shown(request)

    async def drop_scene(self, request: web.Request) -> web.Response:
        if not self.only(request).light.drop_scene(int(request.match_info["id"])):
            raise web.HTTPNotFound
        self.wled.saved_at += 1
        return self.shown(request)

    async def set_settings(self, request: web.Request) -> web.Response:
        body, chosen = await body_of(request), self.chosen(request)
        settings = chosen[0].light.settings
        if "name" in body:
            self.only(request)
        if not body or body.keys() - {"rate", "name", "share", "profile"}:
            raise ValueError("known keys: rate, name, share, profile")
        profile = body.get("profile", settings["profile"])
        if profile and all(known["id"] != profile for known in correct.every(settings["profiles"])):
            raise ValueError("unknown color profile")
        rate = int(number(body, "rate", 1, FASTEST, settings["rate"]))
        name = text(body.get("name", settings["name"]), "name")
        share = truth(body, "share") if "share" in body else self.shared
        if share != self.shared:
            if request.remote not in LOCAL:
                raise web.HTTPForbidden(text="only this computer can change that")
            self.settings["share"] = share
        for light in (unit.light for unit in chosen):
            if "rate" in body:
                light.settings["rate"] = rate
            if "name" in body:
                light.settings["name"] = name
            if "profile" in body and profile != light.settings["profile"]:
                light.settings["profile"] = profile or ""
                await light.refit()
        self.settings.save()
        self.news.set()
        if share != self.shared:
            # After the answer: this very connection uses the port that is about to move.
            asyncio.get_running_loop().call_later(0.2, self._moving, share)
        return self.shown(request)

    def _moving(self, share: bool) -> None:
        self.mover = asyncio.create_task(self.move(share))

    async def save_profile(self, request: web.Request) -> web.Response:
        body, settings = await body_of(request), self.settings
        profile, mine = correct.clean(body), settings["profiles"]
        at = next((i for i, known in enumerate(mine) if known["id"] == body.get("id")), len(mine))
        if at == MOST_PROFILES:
            raise ValueError(f"{MOST_PROFILES} color profiles at most")
        profile["id"] = mine[at]["id"] if at < len(mine) else f"p{secrets.token_hex(4)}"
        settings["profiles"] = [*mine[:at], profile, *mine[at + 1 :]]
        await self._refit(profile["id"])
        return web.json_response(profile)

    async def drop_profile(self, request: web.Request) -> web.Response:
        gone, settings = request.match_info["id"], self.settings
        left = [profile for profile in settings["profiles"] if profile["id"] != gone]
        if len(left) == len(settings["profiles"]):
            raise web.HTTPNotFound
        settings["profiles"] = left
        await self._refit(gone, correct.S1_5["id"])
        return self.shown(request)

    async def _refit(self, changed: str, instead: str = "") -> None:
        for light in (unit.light for unit in self.units):
            if light.settings["profile"] == changed:
                light.settings["profile"] = instead or changed
                await light.refit()
        self.settings.save()
        self.news.set()

    async def try_color(self, request: web.Request) -> web.Response:
        body = await body_of(request)
        color = parse_color(body.get("color")) if body.get("color") else None
        if body.get("color") and not color:
            raise ValueError("color is a color such as #ff8800, or empty to stop")
        if color and body.get("profile") is not None:
            color = correct.Correction(correct.clean(body["profile"]))(color)
        chosen = self.chosen(request)
        there = [unit for unit in chosen if unit.light.status == "connected"]
        for unit in there or chosen:
            if color or unit.screen.draft:
                unit.screen.paint([color] * unit.light.count if color else [], exact=True)
        return web.json_response({"success": True})

    async def set_driver(self, request: web.Request) -> web.Response:
        self.light.muted = not truth(await body_of(request), "stream")
        if self.light.muted:
            self.light.release("stream")
        self.light.changed()
        return self.shown(request)

    async def get_screen(self, request: web.Request) -> web.Response:
        screen = self.chosen(request)[0].screen
        monitors = [] if screen.status()["obstacle"] else await screen.sight.monitors()
        return web.json_response({**screen.status(), "monitors": monitors})

    async def set_screen(self, request: web.Request) -> web.Response:
        body = await body_of(request)
        if not body or body.keys() - {"action", "options"} or not isinstance(body.get("options", {}), dict):
            raise ValueError("known keys: action (on, off, toggle or test) and options")
        chosen, action = self.chosen(request), body.get("action")
        if len(chosen) > 1 and "parts" in body.get("options", {}):
            raise ValueError("the place of the LEDs is for one light at a time")
        if action == "toggle":
            action = "off" if any(unit.screen.on for unit in chosen) else "on"

        async def work(unit: Unit) -> None:
            if "options" in body:
                unit.screen.set(body["options"])
            if "action" in body:
                await unit.screen.act(action)

        return await self.each(request, work)

    async def see_screen(self, request: web.Request) -> web.Response:
        found = self.chosen(request)
        return web.json_response(next((unit for unit in found if unit.screen.busy), found[0]).screen.view())

    async def paint_screen(self, request: web.Request) -> web.Response:
        colors = (await body_of(request)).get("colors")
        if not isinstance(colors, list) or len(colors) > 1000 or None in (parsed := [parse_color(color) for color in colors]):
            raise ValueError("colors is a list of colors such as #ff8800, one per LED")
        self.only(request).screen.paint(parsed)
        return web.json_response({"success": True})

    async def index(self, _: web.Request) -> web.FileResponse:
        return web.FileResponse(PAGE / "index.html")
