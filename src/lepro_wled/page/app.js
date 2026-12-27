import { draw, rgb, still, warm } from "./effects.js";
import { $, $$, act, aim, arrows, call, choose, complain, icon, make, push, slide, Tape } from "./kit.js";
import * as profiles from "./profiles.js";
import * as screen from "./screen.js";

const SWATCHES = ["#ff2d2d", "#ff8a3c", "#ffd23c", "#4be04b", "#22d3c5", "#3c8cff", "#7a4bff", "#ff4bb4", "#ffffff"];
const EXAMPLES = [
	["One zone over a background", "N02:P10001ff0000F300101U3V3000640000E1;P100010000ffF300101R6T6000100050001000AU3V3000640000E1;"],
	["One flash", "N01:P10001ffffffF300101U3V3000640000E5000A000A00320064;"],
	["Beat in two colors", "N01:P10002ff00000000ffF300101U3V3000640000E40064000000640064C2O60064;"],
	["Soft rainbow in motion", "N01:P10003ff000000ff000000ffF601030000U3V300264012cE1;"],
];
const STATES = { none: "No strip connected", searching: "Looking for the strip", lost: "Strip out of reach", connected: "Connected" };
const calm = matchMedia("(prefers-reduced-motion: reduce)");

let state = null;
let catalog = null;
let online = false;
let tab = "light";
let reach = "all";
let brush = "#ff8a3c";
let painted = null;
let ear = null;
let shown = [];
let socket = null;

const change = (body) => push("/api/state", body);

const tape = new Tape($("#tape"), {
	title: (i) => shown[i] ?? "off",
	paint(from, to) {
		const count = state.strip.leds;
		const base = painted?.colors ?? (state.colors.length ? state.colors : Array(count).fill(state.kelvin ? "#ffffff" : "#000000"));
		painted = { colors: base.map((c, i) => (i >= from && i <= to ? brush : c)), at: Date.now() };
		setReach("one");
		change({ colors: painted.colors, effect: "solid" });
		frame();
	},
});

function look() {
	const count = state.strip.leds;
	if (!online || state.strip.status !== "connected") return { colors: Array(count).fill([0, 0, 0]) };
	if (state.driver.kind && state.live.length) return { colors: state.live.map(rgb) };
	if (!state.on) return { colors: Array(count).fill([0, 0, 0]) };
	if (painted) return { colors: painted.colors.map(rgb) };
	if (state.mode === "white") return { colors: Array(count).fill(warm(state.kelvin)) };
	if (state.mode === "music") return { colors: Array(count).fill([90, 90, 110]) };
	if (!state.colors.length) return { colors: Array(count).fill([90, 90, 110]) };
	return { colors: state.colors.map(rgb), effect: state.effect, speed: state.speed, reverse: state.reverse };
}

const glow = $("#glow").getContext("2d");
let drawing = 0;
let last = 0;
function frame(time = performance.now()) {
	cancelAnimationFrame(drawing);
	if (!state) return;
	const now = look();
	const moves = !still(now.effect) && !calm.matches && !document.hidden;
	if (moves) drawing = requestAnimationFrame(frame);
	if (moves && time - last < 32) return;
	last = time;
	const colors = moves ? draw(now.colors, now.effect, now.speed, now.reverse, time / 1000) : now.colors;
	tape.size(colors.length);
	const level = 0.45 + 0.55 * (state.brightness / 100);
	if (glow.canvas.width !== colors.length) glow.canvas.width = colors.length;
	const image = glow.createImageData(colors.length, 1);
	colors.forEach((color, i) => {
		const lit = color.map((x) => Math.round(x * level));
		image.data.set([...lit, 255], i * 4);
		tape.cells[i].style.setProperty("--lit", `rgb(${lit})`);
		tape.cells[i].toggleAttribute("data-dark", Math.max(...lit) < 12);
	});
	glow.putImageData(image, 0, 0);
}

let hot = null;
const minis = new Map();
function paintMini(id, seconds) {
	const ink = minis.get(id);
	const wide = ink.canvas.width;
	let colors = state.colors.length ? state.colors : ["#ff8a3c"];
	if (new Set(colors).size < 2 && !["solid", "breathe", "blink", "comet"].includes(id)) colors = catalog.palettes[0].colors;
	const spread = Array.from({ length: wide }, (_, i) => rgb(colors[Math.floor((i * colors.length) / wide)]));
	const image = ink.createImageData(wide, 1);
	draw(spread, id, 60, state.reverse, seconds).forEach((c, i) => image.data.set([...c, 255], i * 4));
	ink.putImageData(image, 0, 0);
}

function warmUp(id) {
	hot = id;
	const run = (time) => {
		if (hot !== id || calm.matches) return;
		paintMini(id, time / 1000);
		requestAnimationFrame(run);
	};
	if (id) requestAnimationFrame(run);
}

const across = (colors) => `linear-gradient(90deg, ${colors.length > 1 ? colors.join(", ") : `${colors[0]}, ${colors[0]}`})`;

function setReach(value) {
	reach = value;
	choose($$("[data-reach]"), (b) => b.dataset.reach === reach);
	$("#reach-hint").textContent = reach === "all" ? "A color fills the whole strip. Press or drag over the strip above to paint its LEDs." : "Pick a color, then press or drag over the strip above.";
}

function useColor(color) {
	brush = color;
	$("#picker").value = color;
	choose($$("#swatches button"), (b) => b.value === color);
	if (reach === "all") {
		painted = null;
		change({ color });
	}
}

function open(name, focus = false) {
	tab = name;
	for (const panel of $$("[role=tabpanel]")) panel.hidden = panel.id !== name;
	choose($$("[role=tab]"), (b) => b.getAttribute("aria-controls") === name);
	if (focus) $(`#tab-${name}`).focus();
	tape.live = name === "light";
	$("#tape").classList.toggle("fixed", !tape.live);
	history.replaceState(null, "", `#${name}`);
	screen.shown(name === "screen");
	if (name === "programs") addresses();
}

function addresses() {
	const port = state.share.port === 80 ? "" : `:${state.share.port}`;
	const every = [["127.0.0.1", "from this computer"], ...state.share.addresses.map((a) => [a, "from the network"])];
	$("#addresses").replaceChildren(...every.map(([a, where]) => make("li", {}, make("code", {}, a + port), make("span", {}, where))));
	$("#port-note").hidden = state.share.port === 80;
	$("#port-note").textContent = `The server uses port ${state.share.port} instead of 80. Home Assistant only talks to port 80. Hyperion too, except for a strip it finds by itself on the network.`;
	$("#closed").hidden = !state.share.closed.length;
	$("#closed").textContent = `Another program already uses UDP ${state.share.closed.join(" and ")}, so streams sent there do not reach the strip.`;
}

const DRIVERS = { stream: (by) => `A program at ${by} is driving the strip.`, screen: () => (every() ? "Your lights follow the screen." : "It follows the screen.") };
function driver() {
	const { kind, by, held } = state.driver;
	const box = $("#driver");
	box.hidden = !kind && !held;
	if (kind) $("p", box).textContent = `${state.screen.testing ? "The test is playing." : state.screen.trying ? "The strip shows a color of your profile." : state.screen.painting ? "The strip shows the sides you paint." : DRIVERS[kind](by)}${state.screen.painting || state.screen.trying || every() ? "" : ` ${state.fps} ${state.fps === 1 ? "picture" : "pictures"} per second.`}`;
	else $("p", box).textContent = "Another program is streaming, and your own look stays.";
	$("button", box).textContent = kind ? (every() ? "Take them back" : "Take it back") : "Let it stream";
	$("#stream-now").textContent = kind === "stream" ? `${by} sends pictures. ${state.fps} per second reach the strip.` : "No program is sending pictures.";
	screen.pace(state);
}

const amount = ({ leds, string }) => `${leds} ${string ? (leds === 1 ? "bulb" : "bulbs") : leds === 1 ? "LED" : "LEDs"}`;

// Only what the connected light has. A light that is away keeps the controls of a strip.
function fit({ white, string, plain }) {
	$("#white-title").hidden = white === "none";
	$("#kelvin-row").hidden = white !== "adjustable";
	$("#warm").hidden = white !== "warm";
	$("#warm").setAttribute("aria-pressed", state.mode === "white");
	$("#reach").hidden = $("#reach-hint").hidden = plain || every();
	$("#palettes-title").hidden = $("#palettes").hidden = $("#effect-column").hidden = $("#tab-music").hidden = plain;
	$("[data-reach=one]").textContent = string ? "Bulb by bulb" : "LED by LED";
	if (plain && reach !== "all") setReach("all");
	if (plain && tab === "music") open("light");
}

const every = () => aim.light === "all";
const here = () => aim.light || state.lights[0]?.address || "";

function pickLight(address) {
	if (address === aim.light) return;
	screen.leave();
	aim.light = address;
	painted = null;
	if (every()) setReach("all");
	if (socket?.readyState === 1) socket.send(`light ${address}`);
	if (tab === "screen") screen.shown(true);
}

const barOf = (one) => (!one.on || one.status !== "connected" ? "" : one.kelvin && !one.screen ? `rgb(${warm(one.kelvin).map(Math.round)})` : one.colors.length ? across(one.colors) : "");

function drawLights() {
	const { lights } = state;
	if (aim.light && !every() && !lights.some((one) => one.address === aim.light)) pickLight("");
	if (every() && lights.length < 2) pickLight("");
	document.body.toggleAttribute("data-every", every());
	const box = $("#lights");
	box.hidden = lights.length < 2;
	const current = aim.light || lights[0]?.address;
	const wanted = lights.length < 2 ? [] : [{ address: "all", name: "All lights" }, ...lights];
	if (box.dataset.shown !== JSON.stringify(wanted.map((one) => [one.address, one.name]))) {
		box.dataset.shown = JSON.stringify(wanted.map((one) => [one.address, one.name]));
		box.replaceChildren(...wanted.map((one) => make("button", { type: "button", role: "radio", value: one.address, onclick: () => pickLight(one.address) }, one.name)));
	}
	choose($$("button", box), (b) => b.value === current);
	drawBars();
}

function drawBars() {
	const box = $("#every");
	if (!every()) return;
	if (box.children.length !== state.lights.length) box.replaceChildren(...state.lights.map(() => make("li", {}, make("span"), make("i"), make("small"))));
	state.lights.forEach((one, i) => {
		const [name, bar, note] = box.children[i].children;
		name.textContent = one.name;
		bar.style.background = barOf(one);
		note.textContent = one.status !== "connected" ? STATES[one.status] : one.screen ? "Follows the screen" : one.on ? "On" : "Off";
	});
}

const painting = () => ["scene", "color"].includes(state.mode);

function render() {
	const { strip } = state;
	const ready = online && strip.status === "connected";
	drawLights();
	drawFound();
	document.title = $("#name").textContent = every() ? "All lights" : state.name;
	const more = strip.status === "connected" ? `${strip.model ? `, ${strip.model}` : ""}${strip.plain ? "" : `, ${amount(strip)}`}` : strip.error ? `. ${strip.error}` : "";
	const linked = state.lights.filter((one) => one.status === "connected").length;
	$("#state").textContent = online && every() ? `${linked} of ${state.lights.length} connected${state.demo ? ", simulated" : ""}` : online ? STATES[strip.status] + more + (state.demo ? ", simulated" : "") : "The server does not answer. Trying again.";
	$("#state").dataset.kind = online ? strip.status : "lost";
	$(".stage").toggleAttribute("data-off", !ready || (!state.on && !state.driver.kind));
	$("#power").setAttribute("aria-pressed", state.on);
	for (const one of $$("#power, #brightness, #light :is(button, input), #music :is(button, input, select), #follow, #try, #raw button")) one.disabled = !ready;
	tape.live = ready && tab === "light";
	if (painted && Date.now() - painted.at > 1200) painted = null;
	$("#brightness").show(state.brightness);
	$("#speed").show(state.speed);
	fit(strip);
	$("#kelvin").show(state.kelvin || 4000);
	$("#kelvin").classList.toggle("unused", !state.kelvin);
	choose($$("#effects button"), (b) => painting() && b.value === state.effect);
	const effect = catalog.effects.find((e) => e.id === state.effect);
	$("#effect-help").textContent = painting() && effect ? effect.help : state.mode === "scene" ? "The strip plays a scene made elsewhere. Pick a color or an effect to replace it." : "Pick an effect to bring the colors back.";
	choose($$("[data-reverse]"), (b) => (b.dataset.reverse === "true") === state.reverse);
	for (const b of $$("[data-reverse]")) b.disabled = !ready || !effect?.directions;
	$("#speed").disabled = !ready || !effect?.speed;
	for (const id of minis.keys()) if (id !== hot) paintMini(id, 0.7);
	$("#scenes").replaceChildren(
		...(state.scenes.length ? [] : [make("p", { className: "hint" }, "Set up the strip the way you like it, give it a name and save it. Home Assistant sees your scenes as presets.")]),
		...state.scenes.map((s) => {
			const bar = make("i");
			bar.style.background = s.kelvin ? `rgb(${warm(s.kelvin).map(Math.round)})` : s.colors.length ? across(s.colors) : "";
			return make(
				"div",
				{ className: "scene" },
				make("button", { type: "button", disabled: !ready, "aria-pressed": s.id === state.scene_id, onclick: () => act(`/api/scenes/${s.id}/play`) }, bar, s.name),
				make("button", { type: "button", className: "bare", "aria-label": `Delete ${s.name}`, title: "Delete", onclick: () => remove(s) }, icon("close")),
			);
		}),
	);
	const { music } = state;
	$("#listen").replaceChildren(icon(music.on ? "stop" : "music"), music.on ? "Stop the music mode" : "Start the music mode");
	$("#animation").value = music.animation;
	$("#sensitivity").show(music.sensitivity);
	if (!music.on && ear?.light === here()) hush();
	else if (document.activeElement !== $("#ear")) $("#ear").value = music.source === "strip" ? "strip" : $("#ear").value === "strip" ? "mic" : $("#ear").value;
	earHint();
	$("#share").checked = state.share.on;
	$("#rate").show(state.rate);
	const facts = [["Address", strip.address], ["Model", strip.model || "unknown"], ["Firmware", strip.firmware || "unknown"], [strip.string ? "Bulbs" : "LEDs", strip.leds], ["Support", SUPPORT[strip.support]]];
	$("#now").replaceChildren(
		...(strip.status === "none"
			? [make("p", {}, "No strip yet. Plug it in, then look for it.")]
			: [make("dl", { className: "facts" }, ...(ready ? facts : facts.slice(0, 1)).flatMap(([k, v]) => [make("dt", {}, k), make("dd", {}, v)])), make("button", { type: "button", className: "btn", onclick: part }, state.lights.length > 1 ? "Remove this light" : "Disconnect")]),
	);
	if (document.activeElement !== $("#strip-name")) $("#strip-name").value = state.name;
	if (document.activeElement !== $("#raw-text")) $("#raw-text").value = state.scene;
	$("#about").textContent = `lepro-wled ${state.version}. Not made by Lepro.`;
	if (tab === "programs") addresses();
	screen.update(state);
	profiles.update(state, ready);
	driver();
	frame();
	shown = look().colors.map((c) => (Math.max(...c) ? `red ${Math.round(c[0])}, green ${Math.round(c[1])}, blue ${Math.round(c[2])}` : "off"));
	tape.name();
}

const SUPPORT = { tested: "Tested", expected: "Should work, never tried", limited: "Not a strip: power, brightness, one color and white. Never tried" };

async function remove(scene) {
	if (confirm(`Delete the scene "${scene.name}"?`)) await act(`/api/scenes/${scene.id}`, undefined, "DELETE");
}

let heard = null;

function drawFound() {
	if (!heard) return;
	const box = $("#found");
	const now = JSON.stringify([heard, state.lights.map((one) => one.address)]);
	if (box.dataset.shown === now) return;
	box.dataset.shown = now;
	box.replaceChildren(
		...(heard.length ? [] : [make("li", {}, "No Lepro light can be heard. Either it has no power, or it is too far away, or another device is connected to it. Check the power, bring it closer, and close the Lepro app on your phone.")]),
		...heard.map((one) => {
			const mine = state.lights.some((light) => light.address === one.address);
			const add = async () => (await act("/api/connect", { address: one.address, add: true, name: one.model ? `Lepro ${one.model}` : "Lepro" })) && pickLight(one.address);
			return make(
				"li",
				{},
				make("div", {}, make("strong", {}, one.model ? `Lepro ${one.model}` : "Lepro light"), make("span", {}, `${one.address}, ${one.signal > -60 ? "strong" : one.signal > -80 ? "fair" : "weak"} signal`), make("span", {}, one.refusal || SUPPORT[one.support])),
				mine ? make("span", { className: "hint" }, "Added") : make("button", { type: "button", className: "btn", disabled: one.support === "refused", onclick: add }, state.lights.length ? "Add" : "Connect"),
			);
		}),
	);
}

const part = () => (state.lights.length < 2 || confirm(`Remove "${state.name}"? Its scenes and its place around the screen are deleted.`)) && act("/api/disconnect");

async function find() {
	const button = $("#scan");
	button.disabled = true;
	button.textContent = "Looking for lights";
	heard = null;
	$("#found").replaceChildren();
	const said = await act("/api/scan");
	button.disabled = false;
	button.textContent = "Look for lights";
	if (!said) return;
	heard = said.found;
	delete $("#found").dataset.shown;
	drawFound();
}

function earHint() {
	$("#ear-hint").textContent = { strip: "Only works if the controller of the strip has a microphone.", mic: "The browser asks to use the microphone. Keep this page open while it listens.", sound: "The browser asks what to share. Choose a screen or a tab, and tick the box that shares its sound. Keep this page open." }[$("#ear").value];
}

function hush() {
	if (!ear) return;
	clearInterval(ear.timer);
	for (const track of ear.stream.getTracks()) track.stop();
	ear.context.close();
	ear = null;
	$("#loud").hidden = true;
}

async function hark(kind) {
	const light = here();
	// The sound of this page goes to one light, or to all of them.
	if (ear && ear.light !== light) act(`/api/music?light=${ear.light}`, { on: false });
	hush();
	const media = navigator.mediaDevices;
	if (!media) throw new Error("The browser only gives the sound to a page opened at 127.0.0.1 or localhost.");
	let stream;
	try {
		stream = await (kind === "mic" ? media.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false } }) : media.getDisplayMedia({ video: true, audio: true }));
	} catch {
		throw new Error(kind === "mic" ? "The browser was not allowed to use the microphone." : "No sound was shared.");
	}
	if (!stream.getAudioTracks().length) {
		for (const track of stream.getTracks()) track.stop();
		throw new Error("That share has no sound. Try again and tick the box that shares it.");
	}
	const context = new AudioContext();
	const meter = context.createAnalyser();
	context.createMediaStreamSource(stream).connect(meter);
	const wave = new Float32Array(meter.fftSize);
	const timer = setInterval(() => {
		meter.getFloatTimeDomainData(wave);
		const power = Math.sqrt(wave.reduce((sum, x) => sum + x * x, 0) / wave.length);
		const level = Math.min(100, Math.round(Math.sqrt(power) * 1.6 * (40 + state.music.sensitivity)));
		$("#loud").value = level;
		if (socket?.readyState === 1) socket.send(`${level} ${light}`);
	}, 60);
	stream.getAudioTracks()[0].addEventListener("ended", () => act(`/api/music?light=${light}`, { on: false }));
	ear = { light, stream, context, timer };
	$("#loud").hidden = false;
}

async function music(on) {
	const kind = $("#ear").value;
	try {
		if (on && kind !== "strip") await hark(kind);
		else if (ear?.light === here()) hush();
	} catch (error) {
		return complain(error.message);
	}
	const said = await act("/api/music", { on, source: kind === "strip" ? "strip" : "computer", animation: Number($("#animation").value), sensitivity: Number($("#sensitivity").value) });
	if (!said) hush();
}

function listen() {
	socket = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/ws`);
	socket.addEventListener("open", () => aim.light && socket.send(`light ${aim.light}`));
	socket.addEventListener("message", (e) => {
		const said = JSON.parse(e.data);
		if (said.strip) {
			// Sent just before another light was picked.
			if (aim.light && !every() && said.strip.address !== aim.light && said.lights.some((one) => one.address === aim.light)) return;
			state = said;
			online = true;
			render();
		} else {
			Object.assign(state, said);
			drawBars();
			driver();
			frame();
		}
	});
	socket.addEventListener("close", () => {
		if (online) {
			online = false;
			render();
		}
		setTimeout(listen, 1500);
	});
}

function wire() {
	const picked = ["light", "screen", "music", "programs", "strip"].includes(location.hash.slice(1)) ? location.hash.slice(1) : "light";
	for (const b of $$("[role=tab]")) b.addEventListener("click", () => open(b.getAttribute("aria-controls")));
	arrows($("nav"), "[role=tab]");
	arrows($("#lights"), "button");
	for (const group of $$("[role=radiogroup]")) if (group.id !== "brushes") arrows(group, "[role=radio]");
	$("#power").addEventListener("click", () => act("/api/state", { on: !state.on }));
	slide($("#brightness"), (brightness) => change({ brightness }), (v) => `${v} %`);
	slide($("#speed"), (speed) => change({ speed }));
	Object.assign($("#kelvin"), { min: catalog.kelvin[0], max: catalog.kelvin[1] });
	slide($("#kelvin"), (kelvin) => {
		painted = null;
		change({ kelvin });
	}, (v) => `${v} K`);
	$("#warm").addEventListener("click", () => {
		painted = null;
		change({ kelvin: catalog.kelvin[0] });
	});
	slide($("#rate"), (rate) => push("/api/settings", { rate }));
	slide($("#sensitivity"), (sensitivity) => state.music.on && push("/api/music", { on: true, sensitivity }));
	for (const b of $$("[data-reach]")) b.addEventListener("click", () => setReach(b.dataset.reach));
	for (const b of $$("[data-reverse]")) b.addEventListener("click", () => change({ reverse: b.dataset.reverse === "true" }));
	$("#picker").addEventListener("input", (e) => useColor(e.target.value));
	$("#swatches").replaceChildren(
		...SWATCHES.map((color) => {
			const b = make("button", { type: "button", value: color, title: color, "aria-label": `Color ${color}`, onclick: () => useColor(color) });
			b.setAttribute("aria-checked", "false");
			b.style.background = color;
			return b;
		}),
	);
	$("#palettes").replaceChildren(
		...catalog.palettes.map((p) => {
			const bar = make("i");
			bar.style.background = across(p.colors);
			return make("button", { type: "button", onclick: () => ((painted = null), change({ palette: p.name })) }, bar, p.name);
		}),
	);
	$("#effects").replaceChildren(
		...catalog.effects.map((e) => {
			const mini = make("canvas", { width: 36, height: 1 });
			mini.setAttribute("aria-hidden", "true");
			minis.set(e.id, mini.getContext("2d"));
			const several = !["solid", "breathe", "blink", "comet"].includes(e.id);
			const use = () => {
				painted = null;
				// One color alone would make this effect invisible.
				change({ effect: e.id, ...(several && new Set(state.colors).size < 2 ? { palette: catalog.palettes[0].name } : {}) });
			};
			return make("button", { type: "button", role: "radio", value: e.id, onclick: use, onpointerenter: () => warmUp(e.id), onpointerleave: () => warmUp(null), onfocus: () => warmUp(e.id), onblur: () => warmUp(null) }, mini, make("span", {}, e.name));
		}),
	);
	$("#keep").addEventListener("submit", async (e) => {
		e.preventDefault();
		const name = $("#scene-name").value.trim();
		if (name && (await act("/api/scenes", { name }))) $("#scene-name").value = "";
	});
	$("#rename").addEventListener("submit", (e) => {
		e.preventDefault();
		$("#strip-name").blur();
		act("/api/settings", { name: $("#strip-name").value });
	});
	$("#raw").addEventListener("submit", (e) => {
		e.preventDefault();
		painted = null;
		act("/api/state", { scene: $("#raw-text").value });
	});
	$("#examples").replaceChildren(make("option", { value: "" }, "Examples"), ...EXAMPLES.map(([name, text]) => make("option", { value: text }, name)));
	$("#examples").addEventListener("change", (e) => {
		if (e.target.value) $("#raw-text").value = e.target.value;
	});
	$("#animation").replaceChildren(...catalog.animations.map((name, i) => make("option", { value: i }, name)));
	$("#listen").addEventListener("click", () => music(!state.music.on));
	$("#animation").addEventListener("change", () => state.music.on && act("/api/music", { on: true, animation: Number($("#animation").value) }));
	$("#ear").addEventListener("change", () => (state.music.on ? music(true) : earHint()));
	$("#share").addEventListener("change", (e) => act("/api/settings", { share: e.target.checked }));
	$("#scan").addEventListener("click", find);
	$("#driver button").addEventListener("click", () => {
		if (state.driver.kind === "screen") return act("/api/screen", { action: "off" });
		return act("/api/driver", { stream: !state.driver.kind });
	});
	document.addEventListener("visibilitychange", () => frame());
	calm.addEventListener("change", () => frame());
	screen.start();
	profiles.start(complain);
	setReach("all");
	choose($$("#swatches button"), (b) => b.value === brush);
	open(state.strip.status === "none" ? "strip" : picked);
}

async function start() {
	try {
		[catalog, state] = await Promise.all([call("GET", "/api/catalog"), call("GET", "/api")]);
	} catch {
		$("#state").textContent = "The server does not answer. Trying again.";
		setTimeout(start, 1500);
		return;
	}
	online = true;
	wire();
	render();
	listen();
}

start();
