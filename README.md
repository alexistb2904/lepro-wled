# lepro-wled: control Lepro LED strip lights from your PC

An app to control Lepro LED strip lights over Bluetooth from a Windows or Linux computer, without the Lepro app and without an account. It also shows the strip as a [WLED](https://kno.wled.ge) device, so Hyperion, Home Assistant and other programs that know WLED can drive it.

> [!TIP]
> **Looking for a direct Home Assistant integration?** Use [lepro-ha](https://github.com/alexistb2904/lepro-ha): it controls the strip over Bluetooth from Home Assistant, without this app or WLED.

![The control page for a Lepro LED strip, with the strip drawn at the top](docs/page.png)

> [!IMPORTANT]
> **This was tested on one strip only: a Lepro S1-5.** Other models should work in theory because they use the same protocol, but nobody has checked. Nothing guarantees that it keeps working: Lepro can change the firmware of its strips at any time.
>
> This project is not made by Lepro and has no link with the company.

## What it does

- A control page in your browser: power, brightness, whites, one color or one per LED, 13 effects, your own scenes, music mode.
- Color profiles: calibrate your strip so that white looks white, even when it is dim.
- Several lights at once: control them together or one by one.
- Follow the screen: the strip shows the colors at the edges of your screen, for games and films.
- A WLED bridge: Hyperion can stream to the strip, Home Assistant can control it.
- Commands for a terminal, and a small JSON API for scripts and buttons.

## How it works

The program opens a Bluetooth connection from your computer to the strip and sends it messages the strip understands. Nothing goes through the internet.

A web server then runs on your computer. It serves the control page and answers the way a WLED controller does, so a program that supports WLED needs no change.

The strip accepts about 20 pictures per second. When a program sends more, the newest picture is shown and the others are skipped.

## What you need

- A computer with Bluetooth, within a few meters of the strip.
- Windows 10 or 11, or Linux with BlueZ. macOS may work, but nobody has tried it.
- Python 3.11 or newer, or the desktop app, which needs no Python.
- The Lepro app closed on your phone. The strip talks to one device at a time.

There is nothing to pair, on the strip or in the system. Don't hold the button of the strip: that resets it and most likely removes it from the Lepro app. The strip used for the tests was already set up in the Lepro app. A brand new one was never tried.

## From install to the first color

**With the desktop app.** Download the file for your system from the Releases page of this repository (`.exe` for Windows, `.deb` or `.AppImage` for Linux), install it and open it. Go to step 3. Closing the window leaves it running next to the clock, so that Hyperion and Home Assistant keep working. Use **Quit** in the menu of its icon to stop it. The files are not signed, so Windows may show a warning first.

**With Python:**

1. Download this repository, open a terminal in its folder and install it:

   ```sh
   pip install .
   ```

2. Start the server, then open the address it prints in your browser:

   ```sh
   lepro-wled serve
   ```

3. In the **Setup** tab, press **Look for lights**, then **Connect** next to yours.
4. Go to the **Light** tab and pick a color.

The strip is remembered, so the server connects to it by itself the next time.

To look around without a strip, use `lepro-wled serve --demo`. It simulates one.

## Several lights

In the **Setup** tab, press **Look for lights** again, then **Add** next to each one. You can have up to 7, and each keeps its own name, scenes, color profile and place around the screen.

Buttons at the top of the page then choose what you control:

- **All lights** sends the same color, white, effect or brightness to every light. In the **Screen** tab, it makes them all follow the screen. A light that can't do what you ask is left as it is.
- **One light** gives you everything, including its LEDs one by one, its scenes and where its LEDs are around the screen.

Set the place of each light first, then choose **All lights** and press **Follow the screen**. The screen is read once for all of them, as long as they use the same **Screen** and the same **Pixels to ignore at each edge**. On Windows, lights with different ones share a slower method.

Hyperion, Home Assistant and other WLED programs only see the first light. This was tried with simulated lights and never with several real ones. How many your Bluetooth adapter can hold at once depends on the adapter.

## Follow the screen

1. In the **Screen** tab, pick a side, then press or drag over the LEDs that are on that side of your screen. The strip shows the same colors while the preview is on.
2. Pull the round handles on the drawing if your LEDs stop before the corner, or go past the edge of the screen. If a section runs the wrong way, press its button to reverse it.
3. If a side of the strip is far from the screen, drag it away on the drawing. It then follows more of the screen, and its colors blend. You can also drag the colored area and its corners to choose the part it follows. Zoom in with **+** or Ctrl and the wheel, or type exact values under the drawing.
4. Press **Play the test**. The left LEDs should turn green, the right ones red, then the top ones blue.
5. Press **Follow the screen**.

| Situation | Result |
|---|---|
| Game in a window or in borderless fullscreen | Works |
| Game in exclusive fullscreen | The picture can come out black. Switch the game to borderless fullscreen |
| Protected film or series (Netflix and similar) | Comes out black, because the system hides it from every program |
| Linux with X11 | Supported, but never tried on a real desktop |
| Linux with Wayland | Not supported. Wayland does not let a program read the screen freely, so the mode needs an X11 session |

Windows lets only a few programs use its fast way to read a screen at the same time. If the places are taken, the page says so and a slower method is used. The fast one comes back by itself once you close a recording or streaming app.

On the PC used for the tests, following the screen 15 times per second took about 2 % of one processor core, and nothing at all once stopped.

You can start and stop the mode from a shortcut or an automation:

```sh
lepro-wled screen toggle
```

With several lights, the command is for all of them.

[docs/API.md](docs/API.md) shows how to do the same with a web request.

## Calibrate the colors

An LED strip rarely shows the exact color it is asked for. On the S1-5, dim whites turn red. A color profile corrects what is sent to the strip, for the page, Hyperion and Home Assistant alike. The "Lepro S1-5" profile is in use from the start. To make your own:

1. In the **Setup** tab, under **Color profile**, press **Calibrate**. The strip shows white at full brightness.
2. Hold a white sheet of paper near the strip and move the sliders until you see no tint. The strip follows as you move them.
3. Press **Next** and do the same for the dimmer whites, then for red, green and blue.
4. Give the profile a name, try a few other colors with it, and press **Save**. The strip uses it at once.

**Edit** lets you add colors later, and the advanced settings are there too. Choose **No correction** to send colors as they are.

**Export** saves a profile as a small file, and **Import a file** adds one that somebody gave you. If you calibrated another model, [share your profile](CONTRIBUTING.md#share-a-color-profile).

## Hyperion

**Hyperion on the same computer**

1. Leave `lepro-wled serve` running.
2. Open Hyperion and go to **LED Hardware**.
3. Choose **wled** as the controller type.
4. Type `127.0.0.1` as the target IP.
5. Set the number of LEDs to 25, or to the number shown in the **Setup** tab, and save.
6. Describe where the LEDs are in the **LED Layout** part.

**Hyperion on another computer**

Turn on **Share the strip on the network** in the **Programs** tab, and let the program through if the Windows firewall asks. The strip then shows up in Hyperion's list of WLED devices. You can also type the address given in the **Programs** tab.

The picture sent by Hyperion wins over your own look. When Hyperion stops, your look comes back. If Hyperion crashes or is killed, it takes about 10 seconds.

This was tried with Hyperion 2.1.2-beta.1 on Windows, on the same computer, with a rainbow effect at 19 pictures per second. Keep the smoothing of Hyperion on, as it is by default. Without it, a color that never changes can be sent only once, and your look comes back after 10 seconds.

## Home Assistant

1. In the **Programs** tab, turn on **Share the strip on the network**.
2. In Home Assistant, go to **Settings**, then **Devices & services**. A WLED device should be waiting there. Press **Configure**.
3. If it isn't there, press **Add integration**, choose **WLED** and type the address shown in the **Programs** tab.

Your scenes appear as WLED presets.

To control the strip from Home Assistant without this server, use [lepro-ha](https://github.com/alexistb2904/lepro-ha) instead. Not both at once: the strip accepts one connection.

**Port 80.** Home Assistant only talks to WLED on port 80. The server uses that port when it is free and falls back to 8480 when it isn't, and the page tells you. On Windows, IIS or another web server is the usual reason. On Linux, a normal user can't open port 80 by default. This command allows it until the next restart:

```sh
sudo sysctl net.ipv4.ip_unprivileged_port_start=80
```

## Commands

```sh
lepro-wled scan                       # list the Lepro lights nearby
lepro-wled on
lepro-wled off
lepro-wled color ff8800 --brightness 60
lepro-wled color ff0000 0000ff --effect move --speed 70
lepro-wled white 3000
lepro-wled read                       # what the strip says about itself
lepro-wled serve --share              # start the server for the whole network
lepro-wled screen on                  # follow the screen, through the running server
```

Apart from `screen`, these commands connect to the strip themselves, so stop the server first. `lepro-wled COMMAND --help` lists the options.

## Sharing and safety

By default, only programs on your computer can reach the strip. When you share it, any device on your network can control it without a password, as with a real WLED device. Don't open the port to the internet.

## Supported models

| Model | Product id | State |
|---|---|---|
| S1-5 | 45 | Tested |
| ZB1 string lights | 55 | Tried by a user with [lepro-ha](https://github.com/alexistb2904/lepro-ha), not with this program. Their white is always warm |
| Other S1, S2, N1, SW1, OE1, PG1, E1, EE1, WL1, STV1 | 42, 44, 46, 47, 50, 63, 68 to 70, 72 to 75, 88, 96 to 112, 115 to 118 | Should work, never tried |
| Lamps, bulbs and spots | other ids above 33 | Should work with one color at a time and white if they have it, never tried. No effects, no scenes, no music |
| Models with a product id of 33 or lower | 1 to 33 | Won't work. They only use Wi-Fi and the Lepro servers |
| Plugs and cameras | 77 to 79, 82, 83, 86, 95, 113, 114, 123 | Won't work |

`lepro-wled scan` tells you which one you have. An S1-5 from an older series can have the id 23, which won't work. If you try another model, please [say how it went](CONTRIBUTING.md#report-a-model).

Tried on the S1-5, with a camera watching: finding it and connecting (2 to 8 seconds), whites, one color, colors per LED, all the effects, following the screen, and Hyperion.

Not tested yet:

- Home Assistant with a real installation. Only the Python library it uses was tried, with a simulated strip.
- What happens after the strip loses power, or after someone uses its own button.
- The desktop app with a real strip. It was tried without one.
- The music mode in detail. It starts with the microphone of the strip and gives your look back, but nobody judged how it follows the sound. Listening with the computer was only tried on a simulated strip.

## Troubleshooting

**No strip is found.** The strip has no power, it is too far away, or another device is connected to it. From the computer, these three look the same. Check the power, bring the strip closer, and close the Lepro app. If your phone still holds the strip, turn off its Bluetooth for a moment.

**It says Bluetooth is off or missing.** Turn Bluetooth on in the system settings. On Linux, check that the `bluetooth` service is running.

**The strip works in the Lepro app but is never found.** Some models have no Bluetooth control. See the table above.

**The connection drops.** The server looks for the strip again by itself, about once a minute after the first tries. Distance and walls are the usual cause.

**Dark whites turn red.** When its LEDs are set one by one, the strip rounds the green and blue of a dark color down to nothing before the red. The "Lepro S1-5" color profile makes up for it: dim whites get more green and blue, and the darkest ones, which the strip can't show, are off. Check that it is chosen in the **Setup** tab. It was tuned on a single S1-5, so if yours still shows a tint, [calibrate it](#calibrate-the-colors).

**Dark scenes go off when following the screen.** Raise **Minimum brightness** in the settings of the **Screen** tab. Whites need about 15 %. The color stays the same, black becomes a faint white, and the LEDs you painted Dark stay off.

**The test shows the colors on the wrong side.** Paint the LEDs again with the preview on and check them against your screen. If only the order inside a side is wrong, reverse that section.

**The colors of a program don't show up.** The **Programs** tab says who drives the strip. If you took the strip back by hand, press **Let it stream**.

**Another program already uses the ports.** The server needs UDP 4048 for Hyperion. A second copy of this server, or another WLED bridge, can hold it. The page names the ports that are taken. Close the other program, then start this server again.

## Limits

- 7 lights per server. WLED programs only see the first one.
- 20 pictures per second at most, and a brightness of at least 10 % for colors and effects. Both are limits of the strip.
- The strip never says what an effect looks like at a given moment, so the moving picture on the page is an estimate.
- The music mode can use the microphone of the strip, if it has one. Otherwise the page listens, and it has to stay open. In the Linux app, listening may need the page in a real browser instead.
- WLED features such as several segments, playlists and nightlight are not there.

## More

- [docs/API.md](docs/API.md): control the strip from your own scripts.
- [lepro-bluetooth](https://github.com/alexistb2904/lepro-ha/tree/main/library): the Python library that talks to the strip, with the notes on its protocol.
- [CONTRIBUTING.md](CONTRIBUTING.md): report a model or change the code.

MIT license. Lepro is a trademark of its owner, and WLED is a separate project.

---

<p align="center">
  <a href="https://github.com/alexistb2904/DashHub"><img src="docs/dashhub.webp" alt="DashHub on a Nest Hub, a phone and a tablet, on a desk with red light behind the monitor" width="100%"></a>
</p>

<p align="center">
  <strong>lepro-wled was first made for <a href="https://github.com/alexistb2904/DashHub">DashHub</a>.</strong><br>
  DashHub is a free, open source app that turns an old phone, a tablet or a Google Nest Hub into a touch dashboard for your PC.<br>
  It controls Lepro strips too, next to your other lights, your music, Discord and OBS.
</p>

<p align="center">
  <a href="https://github.com/alexistb2904/DashHub"><strong>See DashHub on GitHub</strong></a> ·
  <a href="https://dashhub.alexistb.com/demo/editor.html">Try the editor in your browser</a> ·
  <a href="https://dashhub.alexistb.com">Website</a>
</p>
