import { arrange, same, zonesOf } from "./around.js";
import { $, $$, act, arrows, call, choose, complain, drained, icon, make, push, slide, Tape } from "./kit.js";

const LIVE = 100;
const LEAST = 0.03;
// The strip takes its own look back 15 seconds after the last word from here, in case the page is closed.
const KEEP = 5000;
const SEND = 90;
const BRUSHES = [
	["left", "Left", "#00ff3c"],
	["top", "Top", "#0050ff"],
	["right", "Right", "#ff0000"],
	["bottom", "Bottom", "#ffa000"],
	["all", "Behind or in front", "#b400ff"],
	["none", "Dark", "#000000"],
];
const STEPS = {
	sides: "Green on the left, red on the right",
	top: "Blue at the top only",
	tour: "The white ball goes around the screen",
	sunset: "Sunset: purple at the top, orange at the bottom",
	black: "Black screen: the strip goes dark",
};
const colorOf = (side) => BRUSHES.find((b) => b[0] === (side || "none"))[2];
const nameOf = (side) => BRUSHES.find((b) => b[0] === (side || "none"))[1];

let now = null;
let leds = 25;
let parts = [];
let brush = "top";
let edited = 0;
let open = false;
let looking = false;
let played = false;
let preview = 0;
let declined = false;
let soon = 0;
let shownAt = 0;
let confirmed = false;
let dots = [];

const option = (patch) => push("/api/screen", { options: patch });
const tape = new Tape($("#layout"), {
	title: (i) => nameOf(zonesOf(parts, leds)[i]),
	paint(from, to) {
		const zones = zonesOf(parts, leds).map((z, i) => (i >= from && i <= to ? (brush === "none" ? "" : brush) : z));
		keep(arrange(zones, parts));
		if (preview) soon ||= setTimeout(show, SEND);
		else if (!declined && !now?.testing) turn(true);
	},
});

function keep(next) {
	parts = next;
	edited = Date.now();
	drawLayout();
	option({ parts });
}

const send = (colors) => push("/api/screen/paint", { colors });

function show() {
	soon = 0;
	if (preview) send(zonesOf(parts, leds).map(colorOf));
}

function turn(on, tell = true) {
	if (on === !!preview) return;
	clearInterval(preview);
	preview = on ? setInterval(show, KEEP) : 0;
	shownAt = Date.now();
	confirmed = false;
	if (on) show();
	else if (tell) send([]);
	drawPreview();
}

function drawPreview() {
	const button = $("#preview");
	button.setAttribute("aria-pressed", !!preview);
	button.replaceChildren(icon(preview ? "stop" : "eye"), preview ? "Turn preview off" : "Turn preview on");
}

// The mode reads the saved layout: what was just painted goes along with the order.
async function order(action) {
	if (action !== "off") turn(false, false);
	// A color of the brush that arrives late would take the strip from what starts now.
	await drained("/api/screen");
	return act("/api/screen", { action, ...(edited ? { options: { parts } } : {}) });
}

function drawLayout() {
	const zones = zonesOf(parts, leds);
	tape.size(leds);
	tape.cells.forEach((cell, i) => {
		cell.style.background = zones[i] ? colorOf(zones[i]) : "";
	});
	tape.name();
	const monitor = $("#monitor");
	$$("i, button", monitor).forEach((one) => one.remove());
	dots = [];
	parts.forEach((part) => {
		if (part.side === "none") return;
		const count = part.side === "all" ? 1 : part.last - part.first + 1;
		const { from = 0, to = 1 } = part;
		for (let i = 0; i < count; i++) {
			const along = part.side === "all" ? 0.5 : from + ((part.flip ? count - i - 0.5 : i + 0.5) / count) * (to - from);
			const dot = make("i", { className: `dot at-${part.side}` });
			dot.style.setProperty("--along", `${along * 100}%`);
			dot.style.setProperty("--lit", colorOf(part.side));
			dots.push([dot, part.first - 1 + i, colorOf(part.side)]);
			monitor.append(dot);
		}
		if (count > 1) monitor.append(grip(part, "from"), grip(part, "to"));
	});
	$("#runs").replaceChildren(
		...parts
			.filter((p) => p.side !== "none" && p.side !== "all" && p.last > p.first)
			.map((part) => {
				const chip = make("i");
				chip.style.background = colorOf(part.side);
				return make("button", { type: "button", className: "btn small", title: "Reverse this section", onclick: () => change(part, { flip: !part.flip }) }, chip, `${nameOf(part.side)} ${part.first} to ${part.last}`, icon("swap"), make("span", { className: "sr" }, "Reverse this section"));
			}),
	);
}

function change(part, patch) {
	keep(parts.map((p) => (same(p, part) ? { ...p, ...patch, hand: true } : p)));
}

function grip(part, end) {
	const upright = part.side === "left" || part.side === "right";
	const button = make("button", { type: "button", className: `grip at-${part.side}`, role: "slider", "aria-label": `${nameOf(part.side)}, where the LEDs ${end === "from" ? "start" : "stop"}`, "aria-valuemin": 0, "aria-valuemax": 100, "aria-orientation": upright ? "vertical" : "horizontal", title: "Drag this to where the LEDs stop" });
	const place = (at) => {
		button.style.setProperty("--along", `${at * 100}%`);
		button.setAttribute("aria-valuenow", Math.round(at * 100));
	};
	const bound = (at) => Math.round((end === "from" ? Math.min(part.to - LEAST, Math.max(0, at)) : Math.max(part.from + LEAST, Math.min(1, at))) * 100) / 100;
	button.style.setProperty("--lit", colorOf(part.side));
	place(part[end] ?? (end === "from" ? 0 : 1));
	let at = null;
	button.addEventListener("pointerdown", (e) => button.setPointerCapture(e.pointerId));
	button.addEventListener("pointermove", (e) => {
		if (!button.hasPointerCapture(e.pointerId)) return;
		const box = $("#monitor").getBoundingClientRect();
		at = bound(upright ? (e.clientY - box.top) / box.height : (e.clientX - box.left) / box.width);
		place(at);
	});
	// Drawing the sections again replaces this very handle, so it waits for the end of the drag.
	button.addEventListener("lostpointercapture", () => at !== null && change(part, { [end]: at }));
	button.addEventListener("keydown", (e) => {
		const step = { ArrowUp: -0.01, ArrowLeft: -0.01, ArrowDown: 0.01, ArrowRight: 0.01 }[e.key];
		if (!step) return;
		e.preventDefault();
		const index = $$(".grip", $("#monitor")).indexOf(button);
		change(part, { [end]: bound(part[end] + step) });
		$$(".grip", $("#monitor"))[index]?.focus();
	});
	return button;
}

async function look() {
	if (!open || document.hidden || !now || !(now.on || now.testing || now.painting || now.trying)) {
		looking = false;
		return;
	}
	looking = true;
	const view = await call("GET", "/api/screen/view").catch(() => null);
	if (view) {
		const ink = $("#picture").getContext("2d");
		if (view.pixels) {
			const image = ink.createImageData(view.wide, view.high);
			for (let i = 0; i < view.wide * view.high; i++) {
				const n = Number.parseInt(view.pixels.slice(i * 6, i * 6 + 6), 16);
				image.data.set([n >> 16, (n >> 8) & 255, n & 255, 255], i * 4);
			}
			ink.putImageData(image, 0, 0);
		} else ink.clearRect(0, 0, view.wide, view.high);
		light(view.colors);
	}
	setTimeout(look, view ? LIVE : 1000);
}

function light(colors) {
	for (const [dot, i, side] of dots) dot.style.setProperty("--lit", colors[i] ?? side);
}

async function monitors() {
	const found = await call("GET", "/api/screen").catch((error) => complain(error.message));
	if (!found) return;
	$("#which").replaceChildren(make("option", { value: 0 }, "Main screen"), ...found.monitors.map((m) => make("option", { value: m.id }, `Screen ${m.id}: ${m.name}, ${m.width} × ${m.height}`)));
	$("#which").value = found.options.monitor;
}

export function shown(visible) {
	if (visible && !open) monitors();
	open = visible;
	if (!open) turn(false);
	if (open && !looking) look();
}

export function update(state) {
	now = state.screen;
	if (leds !== state.strip.leds || Date.now() - edited > 1500) {
		const next = now.layout;
		if (leds !== state.strip.leds || JSON.stringify(next) !== JSON.stringify(parts)) {
			leds = state.strip.leds;
			parts = next;
			drawLayout();
		}
	}
	// Something else drives the strip now, or this page slept for too long.
	if (preview && !now.painting && (confirmed || Date.now() - shownAt > 1500)) turn(false, false);
	confirmed ||= now.painting;
	drawPreview();
	$("#preview").disabled = $("#try").disabled || now.testing;
	$("#follow").replaceChildren(icon(now.on ? "stop" : "screen"), now.on ? "Stop following" : "Follow the screen");
	$("#follow").disabled = !!now.obstacle;
	$("#try").replaceChildren(icon(now.testing ? "stop" : "play"), now.testing ? "Stop the test" : "Play the test");
	$("#step").textContent = STEPS[now.step] ?? "";
	for (const [id, text] of [["#obstacle", now.obstacle], ["#screen-error", now.error && `The screen can't be read: ${now.error}. Trying again.`]]) {
		$(id).textContent = text || "";
		$(id).hidden = !text;
	}
	$("#slow").hidden = !now.slow;
	for (const input of $$("[data-option]")) input.show(now.options[input.dataset.option]);
	$("#bars").checked = now.options.bars;
	for (const input of $$("[data-margin]")) if (document.activeElement !== input) input.value = now.options.margins[input.dataset.margin] ?? 0;
	if (document.activeElement !== $("#which")) $("#which").value = now.options.monitor;
	if (played && !now.testing) {
		played = false;
		if (document.fullscreenElement) document.exitFullscreen();
	}
	if (!(now.on || now.testing || now.painting || now.trying)) {
		$("#picture").getContext("2d").clearRect(0, 0, 64, 36);
		light([]);
	}
	if (open && !looking) look();
	pace(state);
}

export function pace(state) {
	$("#follow-rate").textContent = now?.on ? `${state.fps} ${state.fps === 1 ? "picture" : "pictures"} sent per second` : "";
}

export function start() {
	$("#brushes").replaceChildren(
		...BRUSHES.map(([side, name, color]) => {
			const chip = make("i");
			chip.style.background = color;
			return make("button", { type: "button", role: "radio", value: side, onclick: () => pick(side) }, chip, name);
		}),
	);
	const pick = (side) => {
		brush = side;
		choose($$("button", $("#brushes")), (b) => b.value === side);
	};
	pick(brush);
	arrows($("#brushes"), "button");
	for (const input of $$("[data-option]")) slide(input, (value) => option({ [input.dataset.option]: value }), (value) => Math.round(value * (input.dataset.times ?? 1) * 100) / 100 + (input.dataset.unit ?? ""));
	$("#bars").addEventListener("change", (e) => option({ bars: e.target.checked }));
	$("#which").addEventListener("change", (e) => option({ monitor: Number(e.target.value) }));
	for (const input of $$("[data-margin]"))
		input.addEventListener("change", () => {
			input.value = Math.min(2000, Math.max(0, Math.round(Number(input.value)) || 0));
			option({ margins: Object.fromEntries($$("[data-margin]").map((one) => [one.dataset.margin, Number(one.value) || 0])) });
		});
	$("#preview").addEventListener("click", () => {
		declined = !!preview;
		turn(!preview);
	});
	$("#follow").addEventListener("click", () => order(now?.on ? "off" : "on"));
	$("#try").addEventListener("click", async () => {
		if (now?.testing) return order("off");
		// The colors only make sense with the picture where the strip is: filling the screen.
		$("#around").requestFullscreen?.().catch(() => {});
		played = !!(await order("test"));
		if (!played && document.fullscreenElement) document.exitFullscreen();
	});
	document.addEventListener("visibilitychange", () => open && !looking && look());
}
