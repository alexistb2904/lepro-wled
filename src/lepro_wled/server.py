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
from .screen import Follow
from .wled import Wled, hexed, parse_color

log = logging.getLogger(__name__)

PAGE = Path(__file__).parent / "page"
LOCAL = ("127.0.0.1", "::1", "localhost")
MOST_PROFILES = 30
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


class Server:
    def __init__(self, light: Light, port: int | None = None, shared: bool | None = None, demo: bool = False) -> None:
        self.light, self.demo = light, demo
        self.wled = Wled(light)
        self.screen = Follow(light)
        self.asked, self.port = port, port or PORTS[0]
        self.shared = light.settings["share"] if shared is None else shared
        self.pages: set[web.WebSocketResponse] = set()
        self.programs: set[web.WebSocketResponse] = set()
        self.udp: list[asyncio.DatagramTransport] = []
        self.closed_ports: list[int] = []
        self.news, self.moving = asyncio.Event(), asyncio.Lock()
        self.zeroconf: AsyncZeroconf | None = None
        self.announced: ServiceInfo | None = None
        self.site: web.TCPSite | None = None
        self.runner: web.AppRunner | None = None
        self.teller: asyncio.Task | None = None
        self.mover: asyncio.Task | None = None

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
        await self.light.start()
        self.light.listeners.add(self.news.set)
        await self.open()
        self.teller = asyncio.create_task(self.tell())

    async def stop(self) -> None:
        if self.teller:
            self.teller.cancel()
        await self.shut()
        await self.screen.close()
        await self.light.close()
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
        drawn = None
        while True:
            live = self.light.driver and self.pages
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.news.wait(), 0.1 if live else None)
            if not self.news.is_set():
                frame = self.light.frame and self.light.frame[0]
                now = ([hexed(color) for color in frame] if frame else [], self.light.rate())
                if now != drawn:
                    drawn = now
                    await self._send(self.pages, {"live": now[0], "fps": now[1]})
                continue
            self.news.clear()
            if self.light.status == "connected" and not self.announced:
                async with self.moving:
                    await self.announce()
            await self._send(self.pages, self.status())
            await self._send(self.programs, {"state": self.wled.state(), "info": self.wled.info()})
            await asyncio.sleep(0.05)

    async def _send(self, sockets: set[web.WebSocketResponse], message: dict) -> None:
        if not sockets:
            return
        body = json.dumps(message)
        for socket_ in list(sockets):
            try:
                await asyncio.wait_for(socket_.send_str(body), 2)
            except (TimeoutError, ConnectionError, RuntimeError):
                sockets.discard(socket_)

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
        self.pages.add(socket_)
        self.news.set()
        try:
            async for message in socket_:
                if message.type == WSMsgType.TEXT and re.fullmatch(r"[0-9]{1,3}", message.data):
                    self.light.hear(int(message.data))
        finally:
            self.pages.discard(socket_)
        return socket_

    def _found(self, light: Found) -> dict:
        return {"address": light.address, "name": light.name, "signal": light.signal, "model": light.model, "support": light.support, "refusal": light.refusal}

    def status(self) -> dict:
        light, state = self.light, self.light.state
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
            "screen": self.screen.status(),
            "live": [hexed(color) for color in frame] if frame else [],
            "fps": light.rate(),
            "rate": light.settings["rate"],
            "share": {
                "on": self.shared,
                "port": self.port,
                "closed": self.closed_ports,
                "addresses": addresses() if self.shared else [],
            },
            "scenes": [{"id": s["id"], "name": s["name"], **self._preview(s["values"])} for s in light.settings["scenes"]],
            "scene_id": light.scene_id,
            "profile": light.settings["profile"],
            "profiles": correct.every(light.settings["profiles"]),
        }

    def _preview(self, values: dict) -> dict:
        look = read_state(values, self.light.count)
        return {"colors": [hexed(color) for color in look.colors], "kelvin": look.kelvin, "effect": look.effect}

    async def get_status(self, _: web.Request) -> web.Response:
        return web.json_response(self.status())

    async def get_catalog(self, _: web.Request) -> web.Response:
        return web.json_response(wled.catalog())

    async def scan(self, _: web.Request) -> web.Response:
        return web.json_response({"found": [self._found(light) for light in await self.light.scan()]})

    async def connect(self, request: web.Request) -> web.Response:
        address = text((await body_of(request)).get("address"), "address")
        if not re.fullmatch(r"[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}|[0-9A-Fa-f-]{36}", address):
            raise ValueError("address is a Bluetooth address such as AA:BB:CC:DD:EE:FF")
        await self.light.use(address.upper())
        return web.json_response(self.status())

    async def disconnect(self, _: web.Request) -> web.Response:
        await self.light.leave()
        return web.json_response(self.status())

    async def set_state(self, request: web.Request) -> web.Response:
        body, light = await body_of(request), self.light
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
        elif body.keys() & {"color", "colors", "palette", "effect", "speed", "reverse"}:
            change["look"] = self._look(body)
        if change.keys() & {"kelvin", "scene", "look"}:
            light.take()
            change.setdefault("on", True)
        await light.change(**change)
        return web.json_response(self.status())

    def _look(self, body: dict) -> dict:
        now, count = self.light.state, self.light.count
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
        body, sensed = await body_of(request), self.light.sensed
        source = body.get("source", "strip" if sensed["source"] == protocol.STRIP else "computer")
        if source not in ("strip", "computer"):
            raise ValueError("source is strip or computer")
        animation = int(number(body, "animation", 0, len(protocol.ANIMATIONS) - 1, sensed["animation"]))
        sensitivity = int(number(body, "sensitivity", 0, 100, sensed["sensitivity"]))
        on = truth(body, "on")
        if on:
            self.light.take()
        await self.light.listen(on, protocol.STRIP if source == "strip" else protocol.PHONE, animation, sensitivity)
        return web.json_response(self.status())

    async def save_scene(self, request: web.Request) -> web.Response:
        kept = self.light.save_scene(text((await body_of(request)).get("name"), "name"))
        self.wled.saved_at += 1
        return web.json_response({"id": kept["id"], "name": kept["name"]})

    async def play_scene(self, request: web.Request) -> web.Response:
        self.light.take()
        if not await self.light.play_scene(int(request.match_info["id"])):
            raise web.HTTPNotFound
        return web.json_response(self.status())

    async def drop_scene(self, request: web.Request) -> web.Response:
        if not self.light.drop_scene(int(request.match_info["id"])):
            raise web.HTTPNotFound
        self.wled.saved_at += 1
        return web.json_response(self.status())

    async def set_settings(self, request: web.Request) -> web.Response:
        body, settings = await body_of(request), self.light.settings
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
            settings["share"] = share
        settings.update(rate=rate, name=name)
        settings.save()
        if profile != settings["profile"]:
            settings["profile"] = profile or ""
            await self.light.refit()
        self.news.set()
        if share != self.shared:
            # After the answer: this very connection uses the port that is about to move.
            asyncio.get_running_loop().call_later(0.2, self._moving, share)
        return web.json_response(self.status())

    def _moving(self, share: bool) -> None:
        self.mover = asyncio.create_task(self.move(share))

    async def save_profile(self, request: web.Request) -> web.Response:
        body, settings = await body_of(request), self.light.settings
        profile, mine = correct.clean(body), settings["profiles"]
        at = next((i for i, known in enumerate(mine) if known["id"] == body.get("id")), len(mine))
        if at == MOST_PROFILES:
            raise ValueError(f"{MOST_PROFILES} color profiles at most")
        profile["id"] = mine[at]["id"] if at < len(mine) else f"p{secrets.token_hex(4)}"
        settings["profiles"] = [*mine[:at], profile, *mine[at + 1 :]]
        await self._refit(profile["id"])
        return web.json_response(profile)

    async def drop_profile(self, request: web.Request) -> web.Response:
        gone, settings = request.match_info["id"], self.light.settings
        left = [profile for profile in settings["profiles"] if profile["id"] != gone]
        if len(left) == len(settings["profiles"]):
            raise web.HTTPNotFound
        used, settings["profiles"] = settings["profile"] == gone, left
        if used:
            settings["profile"] = correct.S1_5["id"]
        await self._refit(settings["profile"] if used else gone)
        return web.json_response(self.status())

    async def _refit(self, changed: str) -> None:
        if changed == self.light.settings["profile"]:
            await self.light.refit()
        else:
            self.light.settings.save()
            self.light.changed()

    async def try_color(self, request: web.Request) -> web.Response:
        body = await body_of(request)
        color = parse_color(body.get("color")) if body.get("color") else None
        if body.get("color") and not color:
            raise ValueError("color is a color such as #ff8800, or empty to stop")
        if color and body.get("profile") is not None:
            color = correct.Correction(correct.clean(body["profile"]))(color)
        self.screen.paint([color] * self.light.count if color else [], exact=True)
        return web.json_response({"success": True})

    async def set_driver(self, request: web.Request) -> web.Response:
        self.light.muted = not truth(await body_of(request), "stream")
        if self.light.muted:
            self.light.release("stream")
        self.light.changed()
        return web.json_response(self.status())

    async def get_screen(self, _: web.Request) -> web.Response:
        monitors = [] if self.screen.status()["obstacle"] else await self.screen.sight.monitors()
        return web.json_response({**self.screen.status(), "monitors": monitors})

    async def set_screen(self, request: web.Request) -> web.Response:
        body = await body_of(request)
        if not body or body.keys() - {"action", "options"} or not isinstance(body.get("options", {}), dict):
            raise ValueError("known keys: action (on, off, toggle or test) and options")
        if "options" in body:
            self.screen.set(body["options"])
        if "action" in body:
            await self.screen.act(body["action"])
        return web.json_response(self.status())

    async def see_screen(self, _: web.Request) -> web.Response:
        return web.json_response(self.screen.view())

    async def paint_screen(self, request: web.Request) -> web.Response:
        colors = (await body_of(request)).get("colors")
        if not isinstance(colors, list) or len(colors) > 1000 or None in (parsed := [parse_color(color) for color in colors]):
            raise ValueError("colors is a list of colors such as #ff8800, one per LED")
        self.screen.paint(parsed)
        return web.json_response({"success": True})

    async def index(self, _: web.Request) -> web.FileResponse:
        return web.FileResponse(PAGE / "index.html")
