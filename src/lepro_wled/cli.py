from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import signal
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

from lepro_bluetooth import correct, protocol
from lepro_bluetooth.client import SILENT, Strip, Unreachable, scan
from lepro_bluetooth.fake import ADDRESS, LIGHTS, FakeStrip

from . import __version__, wled
from .light import Light
from .server import PORTS, Server
from .settings import Settings, folder


def arguments() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lepro-wled", description="Control a Lepro Bluetooth LED strip and present it as a WLED device.")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    commands.add_parser("scan", help="list the Lepro lights nearby")
    serve = commands.add_parser("serve", help="start the control page and the WLED bridge")
    serve.add_argument(
        "--port", type=int, help="port of the page and of the WLED API. By default 80, the only one Home Assistant can use, or 8480 when 80 is taken"
    )
    serve.add_argument("--share", action="store_true", default=None, help="let the other devices of the network use the strip")
    serve.add_argument("--local", dest="share", action="store_false", help="keep the strip for this computer, whatever was saved")
    serve.add_argument("--address", help="Bluetooth address of the strip to connect to")
    serve.add_argument("--demo", action="store_true", help="use a simulated strip, without Bluetooth and without saving anything")
    serve.add_argument("--settings", type=Path, default=folder() / "settings.json", help="file that keeps the settings and the scenes")
    serve.add_argument("--verbose", action="store_true")
    serve.add_argument("--exit-with-input", action="store_true", help=argparse.SUPPRESS)
    screen = commands.add_parser("screen", help="start or stop following the screen, on a server already running")
    screen.add_argument("action", choices=("on", "off", "toggle"))
    screen.add_argument("--url", help="address of the server, found by itself on this computer")
    direct = [commands.add_parser(name, help=what) for name, what in (("on", "switch on"), ("off", "switch off"), ("read", "print what the strip says"))]
    color = commands.add_parser("color", help="show one color, or several spread along the strip")
    color.add_argument("colors", nargs="+", type=given_color, metavar="COLOR", help="such as ff8800")
    color.add_argument("--effect", choices=protocol.EFFECTS, default="solid")
    color.add_argument("--speed", type=int, default=50, help="0 to 100")
    color.add_argument("--reverse", action="store_true")
    white = commands.add_parser("white", help="show a white")
    white.add_argument("kelvin", type=int, help="2700 to 6500")
    raw = commands.add_parser("scene", help="send a raw scene string")
    raw.add_argument("text", type=given_scene)
    for command in (color, white):
        command.add_argument("--brightness", type=int, help="1 to 100")
    for command in (*direct, color, white, raw):
        command.add_argument("--address", help="Bluetooth address of the strip. By default the last one used, or the closest one")
    return parser


def given_color(value: str) -> protocol.Color:
    if not (color := wled.parse_color(value)):
        raise argparse.ArgumentTypeError(f"{value} is not a color such as ff8800")
    return color


def given_scene(value: str) -> str:
    try:
        return protocol.check_scene(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


async def serve(args: argparse.Namespace) -> None:
    settings = Settings(None if args.demo else args.settings)
    if args.demo:
        fakes = {found.address: FakeStrip(15 if found.string else 25, delay=0.015) for found in LIGHTS}
        settings["strip"] = ADDRESS

        def make(address: str, **more: object) -> Strip:
            fake = fakes.setdefault(address, FakeStrip(delay=0.015))
            return Strip(address, fake.dial, fake.find, **more)

        light = Light(settings, fakes[ADDRESS].scan, make)
    if args.address:
        settings.lead(args.address.upper())
    if not args.demo:
        light = Light(settings)
    server = Server(light, args.port, args.share, args.demo)
    done, loop = asyncio.Event(), asyncio.get_running_loop()

    def tell(loop: asyncio.AbstractEventLoop, context: dict) -> None:
        # Windows reports every browser tab that closes without a goodbye.
        if not isinstance(context.get("exception"), ConnectionResetError):
            loop.default_exception_handler(context)

    loop.set_exception_handler(tell)
    for name in ("SIGINT", "SIGTERM"):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(getattr(signal, name), done.set)
    if args.exit_with_input:

        def wait() -> None:
            sys.stdin.buffer.read()
            loop.call_soon_threadsafe(done.set)

        threading.Thread(target=wait, daemon=True).start()
    try:
        await server.start()
        print(f"READY {server.address}" if args.exit_with_input else f"Open {server.address} in a browser. Ctrl+C stops.", flush=True)
        if server.port != 80 and args.port is None:
            print("Port 80 is not available. Home Assistant needs it, and so does Hyperion for a strip given by its IP address.", flush=True)
        await done.wait()
    finally:
        await server.stop()


async def pick(address: str | None) -> str:
    if address := address or Settings(folder() / "settings.json")["strip"]:
        return address.upper()
    found = await scan()
    if not found:
        raise Unreachable(SILENT)
    return next((light for light in found if not light.refusal), found[0]).address


async def direct(args: argparse.Namespace) -> None:
    async with Strip(await pick(args.address)) as strip:
        strip.fix = correct.chosen(Settings(folder() / "settings.json"))
        level = None if getattr(args, "brightness", None) is None else args.brightness / 100
        if args.command in ("on", "off"):
            await strip.power(args.command == "on")
        elif args.command == "color":
            await strip.show(args.colors, level, args.effect, args.speed, args.reverse)
        elif args.command == "white":
            await strip.white(args.kelvin, 1 if level is None else level)
        elif args.command == "scene":
            await strip.write({"d1": 1, "d2": protocol.SCENE, "d50": args.text})
        else:
            print(json.dumps({"model": strip.found.model, "firmware": strip.info.firmware, "leds": strip.count, **await strip.read()}, indent=2))


async def listed() -> None:
    found = await scan()
    for light in found:
        print(f"{light.address}  {light.signal} dBm  {light.model or 'unknown model'}  ({light.refusal or light.support})")
    if not found:
        print(SILENT)


def call(url: str, body: dict | None = None) -> dict:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data, {"Content-Type": "application/json"})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=5) as answer:
            found = json.load(answer)
    except urllib.error.HTTPError as error:
        with contextlib.suppress(ValueError):
            raise OSError(json.load(error).get("error")) from error
        raise
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def running() -> str:
    for port in PORTS:
        with contextlib.suppress(OSError):
            if "strip" in call(f"http://127.0.0.1:{port}/api"):
                return f"http://127.0.0.1:{port}"
    raise OSError("no server is running on this computer. Start one with: lepro-wled serve")


def main() -> None:
    args = arguments().parse_args()
    logging.basicConfig(level=logging.INFO if getattr(args, "verbose", False) else logging.WARNING, format="%(message)s")
    try:
        if args.command == "screen":
            now = call(f"{(args.url or running()).rstrip('/')}/api/screen?light=all", {"action": args.action})
            print("Following the screen." if now["screen"]["on"] else "Not following the screen.")
        else:
            asyncio.run(serve(args) if args.command == "serve" else listed() if args.command == "scan" else direct(args))
    except KeyboardInterrupt:
        pass
    except OSError as error:
        sys.exit(f"lepro-wled: {error}")
