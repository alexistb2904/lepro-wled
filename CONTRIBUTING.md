# Contributing

## Report a model

Reports from other models are the most useful thing you can send, whether it worked or not. Open an issue with:

- the model printed on the box or the power supply
- the line of `lepro-wled scan` for your light, **with the Bluetooth address replaced by `AA:BB:CC:DD:EE:FF`**
- the output of `lepro-wled read`
- what you tried (color, white, colors per LED, each effect, streaming) and what the light did

Never post the address, a network name or a Bluetooth capture. A capture can contain your Wi-Fi password.

## Share a color profile

A profile made on one model helps everyone who has the same. Calibrate your strip, press **Export** next to the profile, and attach the file to an issue with the model and the product id. The file holds colors and the name you gave it, nothing about your strip or your network.

## Change the code

```sh
pip install -e ".[dev]"
ruff check . && ruff format --check .
pytest
node --test tests/*.test.mjs
```

The tests use a simulated strip and need no Bluetooth. `lepro-wled serve --demo` starts the page with the same one.

- Never send an opcode or a data point outside the lists at the top of `protocol.py` in [lepro-bluetooth](https://github.com/alexistb2904/lepro-ha/tree/main/library), where the protocol lives. Some of them unpair the strip, replace its firmware or change its Wi-Fi.
- Try a new effect on a real strip before you add it, and say on which model.
- Write your own code. Don't paste any from another project.

## Build the desktop app

The app in `desktop/` is a window around the same page. It starts the server and stops it when you quit. You need Rust, Node and the [requirements of Tauri](https://tauri.app/start/prerequisites/).

```sh
pip install . pyinstaller
python desktop/build_server.py
cd desktop
npx @tauri-apps/cli@2 build
```

Run `build_server.py` again after a change to the Python code. To release, put the new version in `pyproject.toml`, `src/lepro_wled/__init__.py`, `Cargo.toml`, `Cargo.lock` and `tauri.conf.json`, then push a tag such as `v1.1.0`. The files are built and published if every test passes.
