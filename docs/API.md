# API

The server answers two APIs on the same port: its own, under `/api`, and the one of WLED, under `/json`. The examples use `http://127.0.0.1:8480`. Use the address your server prints when it starts.

- Bodies and answers are JSON.
- An error is `{"error": "what went wrong"}` with the status 400 for a wrong request, 403 for a refused one, 404 for an unknown scene or profile, and 503 when the strip or the screen can't be reached.
- There is no password. By default, only this computer can connect. A web page from another site can't send orders, and a request with an unknown host name is refused.

## Start and stop following the screen

This is the request for a button, a shortcut or an automation:

```sh
curl -X POST http://127.0.0.1:8480/api/screen -H "Content-Type: application/json" -d '{"action": "toggle"}'
```

`action` is one of:

| Action | Effect |
|---|---|
| `on` | Follow the screen |
| `off` | Stop following, the test or the preview. The strip goes back to its own look |
| `toggle` | `off` when it follows the screen, `on` otherwise |
| `test` | Play the 32 second test |

The answer is the status described below. `screen.on` says whether the mode runs.

In PowerShell:

```powershell
Invoke-RestMethod -Method Post http://127.0.0.1:8480/api/screen -ContentType application/json -Body '{"action": "toggle"}'
```

From a terminal, `lepro-wled screen on`, `off` and `toggle` do the same. Add `--url` when the server is on another port or another computer.

In Home Assistant, with the strip shared on the network, add this to `configuration.yaml` and call `rest_command.strip_follow_screen` from a button or an automation:

```yaml
rest_command:
  strip_follow_screen:
    url: http://192.0.2.10/api/screen
    method: post
    content_type: application/json
    payload: '{"action": "{{ action }}"}'
```

## Several lights

Add `?light=` to a request under `/api` to choose the light it is for:

| Value | Light |
|---|---|
| nothing | The first one, which is also the one WLED programs see |
| an address, such as `?light=AA:BB:CC:DD:EE:03` | That light. The status is 404 when it was never added |
| `all` | Every light. The answer is an error only when none of them could do it |

```sh
curl -X POST "http://127.0.0.1:8480/api/screen?light=all" -H "Content-Type: application/json" -d '{"action": "toggle"}'
```

Scenes, the name, the LEDs painted by hand and the place of the LEDs are for one light at a time, so `all` is refused there. The color profiles and `share` are common to all lights.

## Status

`GET /api` returns everything the page shows. The main keys:

| Key | Content |
|---|---|
| `strip` | `status` (`none`, `searching`, `connected`, `lost`), `error`, `address`, `model`, `support`, `firmware`, `leds` |
| `lights` | every light added, with its `address`, `name`, `status`, `model`, `on`, `screen` (it follows the screen), `kelvin` and `colors` |
| `on`, `brightness` | power, and 0 to 100 |
| `mode` | `white`, `color`, `scene` or `music` |
| `kelvin`, `colors`, `effect`, `speed`, `reverse`, `scene` | the look. `scene` is the raw text the strip stores |
| `music` | `on`, `source`, `animation`, `sensitivity` |
| `driver` | `kind` is empty, `stream` or `screen`. `by` is the address of the program. `held` is true when a stream was held back by hand |
| `screen` | `on`, `testing`, `painting` (the sides are previewed), `trying` (a color of a profile is shown), `error`, `obstacle` (why the mode can't run here), `slow` (the slower capture is in use), `options`, `layout` |
| `live`, `fps` | the colors sent by the current driver, and how many pictures per second reach the strip |
| `share` | `on`, `port`, `closed` (UDP ports already taken), `addresses` |
| `scenes`, `scene_id` | saved scenes, and the one shown now or -1 |
| `profiles`, `profile` | the color profiles, where `ready` marks the ones that come with the program, and the `id` of the one in use or an empty text |

`GET /api/catalog` lists the effects, palettes, music animations and the range of whites.

## Orders

Every `POST` below returns the status, unless noted.

| Request | Body |
|---|---|
| `POST /api/state` | any of `on`, `brightness` (0 to 100), `kelvin` (2700 to 6500), `color`, `colors`, `palette`, `effect`, `speed` (0 to 100), `reverse`, `scene` (raw text) |
| `POST /api/music` | `on`, and optionally `source` (`strip` or `computer`), `animation` (0 to 8), `sensitivity` (0 to 100) |
| `POST /api/scan` | none. Returns `{"found": [...]}` after about 6 seconds |
| `POST /api/connect` | `address`, and optionally `add` and `name`. With `add` true, the light joins the others. Without it, it replaces the first one |
| `POST /api/disconnect` | none. Removes the light. When it was the first one, the next one takes its place |
| `POST /api/scenes` | `name`. Saves the current look and returns its `id` |
| `POST /api/scenes/{id}/play` | none |
| `DELETE /api/scenes/{id}` | none |
| `POST /api/settings` | any of `name`, `rate` (1 to 20 pictures per second), `profile` (an `id`, or an empty text for no correction), `share`. Only this computer can change `share` |
| `POST /api/profiles` | a color profile, described below. Returns it with its `id`. Send the `id` of one of yours to replace it |
| `DELETE /api/profiles/{id}` | none. If it was in use, "Lepro S1-5" takes its place |
| `POST /api/profiles/try` | `color`, shown on the whole strip at full brightness for 15 seconds, and `profile`, the profile to pass it through or null. An empty `color` ends it at once. Returns `{"success": true}` |
| `POST /api/driver` | `stream`: false holds the current stream back, true lets it drive |
| `POST /api/screen` | `action`, `options` or both |
| `GET /api/screen` | returns the `screen` part of the status, and the list of `monitors` |
| `GET /api/screen/view` | returns the last picture read, 64 by 36 pixels in hex, and the color of each LED |
| `POST /api/screen/paint` | `colors`, shown for 15 seconds. An empty list ends it at once |

Choosing a look with `POST /api/state` (a color, a white, an effect or a scene) also turns the strip on, unless the body says `"on": false`. `brightness` alone does not. With `/json/state`, as in WLED, a strip that is off stays off until `on` is true, and shows the new look then.

Colors are written `#ff8800`. A list shorter than the strip is spread along it.

```sh
curl -X POST http://127.0.0.1:8480/api/state -H "Content-Type: application/json" \
  -d '{"colors": ["#ff0000", "#0000ff"], "effect": "move", "speed": 70, "brightness": 60}'
```

The `options` of the screen mode:

| Option | Values |
|---|---|
| `rate` | 1 to 25 updates per second |
| `smooth` | 0 to 1 second |
| `vivid` | 0 to 2, where 1 keeps the colors as they are |
| `brightness` | 10 to 100 |
| `least` | 0 to 50, the lowest brightness of a color in percent |
| `monitor` | 0 for the main screen, or the `id` of a monitor |
| `bars` | true to ignore the black bars of films |
| `margins` | `left`, `top`, `right`, `bottom`, in pixels |
| `parts` | the sections of the strip: `side` (`left`, `top`, `right`, `bottom`, `all`, `none`), `first`, `last`, `flip`, `from` and `to` between 0 and 1 for the covered part of the side (from -0.5 to 1.5 when the strip is longer than it). With `zone`, the left, top, right and bottom of a part of the screen from 0 to 1, the LEDs share that part instead of reading the edge. `far`, from 0 to 1, blends their colors |

### Color profiles

A profile says what to send so that the strip shows the color you asked for. It only changes what goes to the strip: the status, the scenes and WLED keep the colors you chose. The files the page exports have the same form.

```json
{
  "name": "Desk",
  "whites": [{"level": 255, "to": "#ffe6d2"}, {"level": 40, "to": "#2e3040"}],
  "colors": [{"from": "#ff8000", "to": "#e67800"}],
  "least": 40,
  "reach": 0.3,
  "vivid": 1,
  "curve": 1
}
```

| Key | Content |
|---|---|
| `name` | 60 characters at most |
| `whites` | up to 64 pairs: a white of this `level` (1 to 255), and the color `to` send for it |
| `colors` | up to 64 pairs: the color wanted (`from`), and the color `to` send for it. Colors in between are blended |
| `least` | 0 to 255. Dimmer whites are off |
| `reach` | 0.05 to 1, how far from white a color can be and still get the correction of the whites |
| `vivid` | saturation, 0 to 2, where 1 changes nothing |
| `curve` | contrast, 0.3 to 3, where 1 changes nothing |

Only `name` is required. A profile with a wrong value is refused as a whole, with the reason. The server keeps 30 of them.

`/api/ws` is a WebSocket that sends the status after each change, and short `{"live": [...], "fps": 15}` messages while something drives the strip. A number from 0 to 100 sent to it is taken as the sound level when the music source is `computer`.

## WLED

These work as in WLED: `/json`, `/json/state`, `/json/info`, `/json/si`, `/json/eff`, `/json/pal`, `/presets.json` and the WebSocket `/ws`. The state accepts `POST` and `PUT`.

- There is one segment, which covers the whole strip. The keys understood are `on`, `bri`, `ps`, `live`, and in `seg` the usual `on`, `bri`, `col`, `cct`, `fx`, `sx`, `rev`, `pal` and `i`.
- Effects have their own numbers. Only 0 to 3 mean the same as in WLED. Read `/json/eff` for the names.
- Presets are the saved scenes.

Streaming uses UDP, and the strip shows its own look again 2.5 seconds after the last picture, or after the timeout given in a WLED realtime packet. A program that sent `"live": true` gets 10 seconds, and sends `"live": false` to give the strip back at once. If no picture follows `"live": true` within 2 seconds, the look comes back until one does.

| Port | Format |
|---|---|
| 4048 | DDP, used by Hyperion |
| 21324 | WLED realtime: WARLS, DRGB, DRGBW and DNRGB, with their timeout |
| 19446 | raw RGB, three bytes per LED |

The last one to start wins between a stream and the screen mode. A look chosen on the page takes the strip back from both, until the stream restarts or you let it drive again.

## Python

```python
import asyncio
from lepro_wled import Strip, scan


async def main():
    found = await scan()
    async with Strip(found[0].address) as strip:
        await strip.show([(255, 0, 0), (0, 0, 255)], level=0.6)


asyncio.run(main())
```
