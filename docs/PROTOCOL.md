# Lepro Bluetooth protocol

What is known about how a Lepro strip talks over Bluetooth, written so that you can build your own client.

**Confirmed** means seen on a real Lepro S1-5 (product id 45) with 25 segments. **Not confirmed** means that nobody checked it on a strip.

## Finding a strip

A strip advertises the service `0000a501-0000-1000-8000-00805f9b34fb` and manufacturer data for the company id `0x504C`. After the company id (confirmed for product id 45, but not the meaning of each flag):

| Offset | Content |
|---|---|
| 0 | flags. Bit 7: already set up. Bit 6: request. Bit 5: accepts messages in several packets |
| 1 | protocol version. This document is about version 2. Version 1 is older and different |
| 2 | cipher, 1 |
| 3 to 8 | MAC address |
| 9 to 12 | product id, big endian |

Once a device is connected, the strip stops advertising. It accepts one connection at a time.

Product ids of 33 or lower belong to models that are only driven over Wi-Fi (not confirmed).

### Pairing

There is none at the Bluetooth level: no PIN, nothing to accept in the system. Local control works on a strip already set up in the Lepro app, without sending anything that would change its owner (confirmed).

Holding the button of the controller for 5 seconds resets the strip. This is only useful to add it to the Lepro app again, and most likely removes it from there until then. Nobody checked whether a strip that was never set up accepts orders.

## Packets

Write to `1e2aa502-7292-4263-a8f1-be907f039a1f` without response, and listen to `1e2aa503-7292-4263-a8f1-be907f039a1f`. All of this section is confirmed.

Header, big endian:

| Offset | Size | Content |
|---|---|---|
| 0 | 2 | CRC-16 of everything after it, polynomial 0x8005 reflected, start 0 (CRC-16/ARC) |
| 2 | 1 | `5A` |
| 3 | 1 | kind |
| 4 | 2 | sequence number, plus one for each packet |
| 6 | 2 | opcode, or the total length in the first packet of a series |
| 8 | 2 | length of the payload in this packet |
| 10 | | payload |

| Kind | Use |
|---|---|
| `50` | message in one packet |
| `51` | first packet of several. The field at offset 6 is the total length |
| `52` | middle packet |
| `53` | last packet |

The strip answers with the same kinds, sometimes with another high bit (`54`, `D1`, `D2`).

## Session

Payloads use AES-128 in CBC mode with PKCS7 padding. The constants are the ones named in `src/lepro_wled/protocol.py`.

1. The client picks a random 32-bit number.
2. It sends **hello**, opcode `0x1000`: a fixed magic word, 0, the random number and the current time, 4 bytes each, little endian. The key of this message is the last three bytes of the MAC followed by 13 constant bytes.
3. The strip answers `0x1001`.
4. Every later message uses the session key: the last three bytes of the MAC, the random number (4 bytes, little endian) and 9 constant bytes.

No account, server or stored secret is involved. The key lasts for one connection.

The answer to hello describes the device (not confirmed, and the code tries both keys to open it):

| Offset | Content |
|---|---|
| 4 | product id, 4 bytes, little endian |
| 8 | device id. It belongs to an account, so don't publish it |
| 0x41 | number of firmware entries |
| 0x42 | per entry: firmware x.y.z, then hardware x.y.z, one byte each |

## Opcodes

| Request | Answer | Use | State |
|---|---|---|---|
| `0x1000` | `0x1001` | hello | confirmed |
| `0x1100` | `0x1101` | write data points. The answer is a number, 0 for success | confirmed, but not the number |
| `0x1102` | `0x1103` | read data points | confirmed |
| none | `0x2100` | report sent by the strip when its state changes | not confirmed |

**Never send** `0x1002`, `0x1004`, `0x1008`, `0x1010`, `0x1012` or `0x1050`. They bind and unbind the strip, replace its Wi-Fi settings and its firmware, or end its setup. The library refuses every opcode outside `0x1000`, `0x1100` and `0x1102`.

To write, send a JSON object of data points followed by a zero byte: `{"d1":1,"d2":2,"d50":"..."}`. To read, send a JSON list of names: `["d1","d2"]`.

## Data points

| Name | Meaning | State |
|---|---|---|
| `d1` | power, 0 or 1 | confirmed |
| `d2` | mode: 0 white, 1 one color, 2 scene, 3 music | confirmed |
| `d3` | level of the white, 10 to 1000 | confirmed |
| `d4` | temperature of the white, 0 (warm) to 1000 (cold) | confirmed |
| `d5` | color of the whole strip as `HHHHSSSSVVVV` in hex. Hue 0 to 359, saturation 0 to 1000, brightness 100 to 1000 | confirmed |
| `d50` | scene, see below | confirmed |
| `d52` | brightness of the scene, 100 to 1000 | confirmed |
| `d53` | number of segments. **Never write -1**: it starts a length detection that replaces the stored number | reading confirmed, writing not confirmed |
| `d60` | music settings | confirmed with the microphone of the strip |
| `d61` | palette of the music mode | not confirmed |
| `d62` | sound level sent by the client | not confirmed |

The library refuses to write any other name.

## Scenes

A scene is a text such as `N01:P10001FF0000F2100010019U3V3000640000E1;`.

- `N01:` starts a new scene with one layer. Each layer ends with `;`, and the last one is drawn on top.
- A layer is a list of fields: a letter, a digit for the variant, then hex numbers of a fixed width.
- Times are in hundredths of a second. For a movement, it is the time to cross the whole strip.
- `M01:` changes the running scene in place, without its palette (not confirmed). The library sends it neither from the page nor from the API.

The fields used here:

| Field | Then | Meaning |
|---|---|---|
| `P1` | count (4 digits), then `RRGGBB` for each | palette |
| `F2` | 1, count (4), then a length (4) for each color | how many LEDs each color covers, repeated along the strip |
| `F3` | 1, part (2), out of (2) | the same as a share of the strip. `F300101` is all of it |
| `F6` | part (2), out of (2), extra (4) | the same with soft edges |
| `U3` | | the layer covers the strip |
| `V3` | reverse (1), 1 digit, move (1), level in percent (2), time (4) | move is 0 for none, 1 towards the first LED, 2 towards the last |
| `E1` | | no fade |
| `E2` | on (4), off (4) | blink |
| `E3` | time (4) | crossfade |
| `E4` | rise (4), hold (4), fall (4), lowest (2), highest (2) | breathe, in percent |
| `E5` | like `E4` | one pulse |
| `C2`, `C6` | | the colors step in order, or at random |
| `O6` | time (4) | length of a color step |
| `S2` | time (4) | the pattern slides out and leaves black |
| `R3` | copies (2), reverse (1), mirror (1), repeat (1) | mirrors the layer |
| `T6` | from: part (2), out of (2), extra (4). To: the same | limits the layer to some LEDs |

### Effects

`HEAD` is the palette followed by `F2` and the lengths. `ssss` is the time. For an effect, confirmed means that a camera saw it move on the strip.

| Effect | Text | State |
|---|---|---|
| Still | `HEAD U3V3000640000E1;` | confirmed |
| Breathe | `HEAD U3V3000640000E4ssss0000ssss1664;` | confirmed |
| Move | `HEAD U3V300264ssssE1;`, or `164` for the other way | confirmed |
| Fade | `HEAD U3V3100640000E3ssssC2O6ssss;` | confirmed |
| Step | `HEAD U3V3100640000E1C2O6ssss;` | confirmed |
| Center | `HEAD U3V300264ssssE1R302011;`, or `R302111` to leave from the center | confirmed |
| Blink | `PALETTE U3F300101E2ssssssss;` | confirmed |
| Wipe | `HEAD U3V3000640000E1S2ssss;` | confirmed |
| Comet | Move, with a fading tail of one color over black | confirmed |
| Twinkle | `PALETTE F2100010001U3V3000640000E1C6O6ssss;` | confirmed |
| Alternate | `PALETTE F300102U3V3000640000E1C2O6ssss;` | confirmed |
| Pulse | `PALETTE F300101U3V3000640000E4ssss0000ssss0064C2O6ssss;` | confirmed |
| Flow | `PALETTE F601030000U3V300264ssssE1;` | confirmed |

The spaces are only there for reading. The page turns a speed from 0 to 100 into a time with `597.75 - 117.41 × ln(speed + 1)`, and 40.96 seconds for a speed of 0.

### One color per LED

Give each run of equal colors its length in `F2`. Four LEDs red then the rest blue, on 25: `N01:P10002FF00000000FFF21000200040015U3V3000640000E1;` (confirmed).

### Dim colors

Measured with a camera on **a single S1-5**. Another strip or another model can behave differently.

In mode 2 (`d50`), the strip rounds green and blue down to nothing before red. A white of equal red, green and blue looks like this:

| Value of the three colors | What the strip shows |
|---|---|
| 110 and more | neutral white |
| 96 | the blue is gone |
| about 64 | the green goes too |
| 48 | pure red |
| 32 | off |

`d52` multiplies the colors before this rounding, so a full white at `d52` 250 is red as well.

Mode 1 (`d5`) does not have the problem. It stays neutral down to a brightness of 100, and at full power it gives the same color as mode 2. The server uses it when the whole strip shows one color whose strongest part is 255.

For the rest, the "Lepro S1-5" color profile in `src/lepro_wled/correct.py` raises the green and blue of dim colors that are close to white, and turns off whites below 36. Doing the same to other colors made them worse, so it leaves them alone. A profile only changes what is sent. When the strip reports its look, the server translates it back to the colors that were asked for.

## Streaming

There is no streaming mode. Sending a new Still scene for each picture works, up to about 20 pictures per second on the tested strip, without waiting for each answer (confirmed). When several answers are missing, wait before sending more.

Whether each scene is written to flash memory is not known. That is why this project never sends a picture twice in a row, apart from one every 30 seconds to keep the connection open.

## Music

The strip accepts the mode with its own microphone and leaves it again (confirmed). How it reacts to sound was not judged, and source 1 was never tried.

`d60` is `source(1) animation(2) lowest(2) highest(2) sensitivity(2) 0000` in hex, sent with `d1` 1 and `d2` 3. The source is 1 for a level sent by the client, 2 for the microphone of the controller. The animations are 0 for flashes, 1 to 4 for bars and 5 to 8 for dots.

With source 1, the client sends `d62`, at most every 60 ms: `1 1 level(2) 00 00 direction(1)`. The direction is 0 for animations 0, 1 and 5, 1 for 2 and 6, 2 for 3 and 7, 3 for 4 and 8.

## Not known

- Whether a write goes to flash memory.
- A setting for the order of the LEDs or for a slow switch on. No data point is known for them.
- What a strip that was never set up accepts.
- Anything about models other than the S1-5.
