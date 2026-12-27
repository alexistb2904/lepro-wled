import { ASPECT, arrange, dragZone, edgeZone, past, REACH, same, settle, slideAlong, stretch, zoneOf, zonesOf } from "./around.js";
import { $, $$, act, arrows, choose, complain, drained, icon, make, push, read, slide, Tape } from "./kit.js";

const LIVE = 100;
const ZOOM = 8;
// How close to an end of the screen, in pixels, what is dragged sticks to it.
const STICK = 5;
// The two edges of a zone that each corner moves.
const CORNERS = [
	[0, 1],
	[2, 1],
	[0, 3],
	[2, 3],
];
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
let chosen = 0;
let held = null;
let zoom = 1;

const option = (patch) => push("/api/screen", { options: patch });
const tape = new Tape($("#layout"), {
	title: (i) => nameOf(zonesOf(parts, leds)[i]),
	paint(from, to) {
		const zones = zonesOf(parts, leds).map((z, i) => (i >= from && i <= to ? (brush === "none" ? "" : brush) : z));
		const next = arrange(zones, parts);
		chosen = next.find((p) => p.first <= to + 1 && p.last > to)?.first ?? chosen;
		keep(next);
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
	const focused = monitor.contains(document.activeElement) && document.activeElement.dataset.key;
	$$("i, button", monitor).forEach((one) => one.remove());
	const shown = parts.filter((p) => p.side !== "none");
	if (!shown.some((p) => p.first === chosen)) chosen = shown[0]?.first ?? 0;
	// The chosen one comes last, above the others.
	for (const part of [...shown].sort((a, b) => (a.first === chosen) - (b.first === chosen))) monitor.append(...handles(part));
	dots = [];
	parts.forEach((part) => {
		if (part.side === "none") return;
		const count = part.side === "all" ? 1 : part.last - part.first + 1;
		const { from = 0, to = 1 } = part;
		for (let i = 0; i < count; i++) {
			const along = part.side === "all" ? 0.5 : from + ((part.flip ? count - i - 0.5 : i + 0.5) / count) * (to - from);
			const dot = make("i", { className: `dot at-${part.side}` });
			dot.style.setProperty("--along", `${along * 100}%`);
			dot.style.setProperty("--away", part.side === "all" ? 0 : (part.far ?? 0) * REACH);
			dot.style.setProperty("--lit", colorOf(part.side));
			dots.push([dot, part.first - 1 + i, colorOf(part.side)]);
			monitor.append(dot);
		}
	});
	if (focused) $(`[data-key="${focused}"]`, monitor)?.focus({ preventScroll: true });
	drawPicked();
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
	keep(parts.map((p) => (same(p, part) ? settle({ ...p, ...patch, hand: true }) : p)));
}

// Drawing the sections again replaces what is being dragged, so the frame around the drawing follows the pointer.
function handle(part, props, how) {
	const button = make("button", { type: "button", ...props });
	const pick = () => {
		if (chosen === part.first) return;
		chosen = part.first;
		drawLayout();
	};
	button.addEventListener("pointerdown", (e) => {
		if (e.button) return;
		e.preventDefault();
		e.stopPropagation();
		const box = $("#monitor").getBoundingClientRect();
		held = { x: e.clientX, y: e.clientY, move: (dx, dy) => how(dx / box.width, dy / box.height, box) };
		$("#room").setPointerCapture(e.pointerId);
		pick();
	});
	button.addEventListener("click", pick);
	button.addEventListener("keydown", (e) => {
		const step = { ArrowUp: [0, -0.005], ArrowDown: [0, 0.005], ArrowLeft: [-0.005, 0], ArrowRight: [0.005, 0] }[e.key];
		if (!step) return;
		e.preventDefault();
		how(...step.map((v) => v * (e.shiftKey ? 5 : 1)));
	});
	return button;
}

// Close to an end of the screen, what is dragged sticks to it. The keyboard goes by exact steps.
const stick = (v, size) => (size && [0, 1].find((end) => Math.abs(v - end) * size < STICK)) ?? v;

function handles(part) {
	const name = nameOf(part.side);
	const upright = part.side === "left" || part.side === "right";
	const { from = 0, to = 1, far = 0 } = part;
	const [left, top, right, bottom] = zoneOf(part);
	const put = (one, styles) => {
		for (const [key, value] of Object.entries({ "--lit": colorOf(part.side), ...styles })) one.style.setProperty(key, value);
		return one;
	};
	const zone = (dx, dy, edges) => change(part, { own: true, zone: dragZone([left, top, right, bottom], dx, dy, edges) });
	const area = { left: `${left * 100}%`, top: `${top * 100}%`, width: `${(right - left) * 100}%`, height: `${(bottom - top) * 100}%` };
	const on = part.first === chosen;
	const out = on
		? [
				put(handle(part, { className: "zone on", "data-key": "zone", "aria-label": "Part of the screen these LEDs follow", title: "Part of the screen these LEDs follow" }, (dx, dy) => zone(dx, dy)), area),
				...CORNERS.map(([x, y]) =>
					put(handle(part, { className: `corner${(x === 0) === (y === 1) ? " down" : ""}`, "data-key": `corner${x}${y}`, "aria-label": "Resize this part", title: "Resize this part" }, (dx, dy) => zone(dx, dy, [x, y])), { left: `${(x ? right : left) * 100}%`, top: `${(y === 1 ? top : bottom) * 100}%` }),
				),
			]
		: [put(make("i", { className: "zone" }), area)];
	if (part.side === "all") return [...out, handle(part, { className: "bar at-all", "aria-label": name, "data-key": `bar${part.first}` }, () => {})];
	const place = { "--away": far * REACH, "--from": `${from * 100}%`, "--long": `${(to - from) * 100}%` };
	out.push(
		put(
			handle(part, { className: `bar at-${part.side}${on ? " on" : ""}`, "aria-label": `Move ${name}`, title: name, "data-key": `bar${part.first}` }, (dx, dy, box) => {
				const [by, size] = upright ? [dy, box?.height] : [dx, box?.width];
				const away = { left: -dx, right: dx, top: -dy / ASPECT, bottom: dy / ASPECT }[part.side];
				const stuck = [from, to].map((end) => stick(end + by, size) - end).find((v) => Math.abs(v - by) > 1e-9);
				// Pulling a strip away does not make it slip along its side.
				const along = size && Math.abs(by) * size < STICK * 2 ? 0 : (stuck ?? by);
				change(part, { ...slideAlong(part, along), far: Math.round(Math.min(1, Math.max(0, far + away / REACH)) * 1000) / 1000 });
			}),
			place,
		),
	);
	if (!on || part.first === part.last) return out;
	for (const end of ["from", "to"]) {
		const at = part[end] ?? (end === "from" ? 0 : 1);
		const props = { className: `grip at-${part.side}`, role: "slider", "data-key": end, "aria-label": `${name}, where the LEDs ${end === "from" ? "start" : "stop"}`, "aria-valuemin": Math.round(-past(part.side) * 100), "aria-valuemax": Math.round((1 + past(part.side)) * 100), "aria-valuenow": Math.round(at * 100), "aria-orientation": upright ? "vertical" : "horizontal", title: "Drag this to where the LEDs stop" };
		out.push(put(handle(part, props, (dx, dy, box) => change(part, stretch(part, end, stick(at + (upright ? dy : dx), upright ? box?.height : box?.width)))), { ...place, "--along": `${at * 100}%` }));
	}
	return out;
}

function drawPicked() {
	const part = parts.find((p) => p.first === chosen && p.side !== "none");
	const panel = $("#picked");
	panel.inert = !part;
	const { side = "top", from = 0, to = 1, far = 0 } = part ?? {};
	$("#picked-name").textContent = part ? `${nameOf(side)} ${part.first} to ${part.last}` : "No side painted yet";
	$("#far").show(far * 100);
	const zone = zoneOf(part ?? { side });
	const values = { from, to, left: zone[0], top: zone[1], right: zone[2], bottom: zone[3] };
	for (const input of $$("[data-exact]", panel)) {
		if (document.activeElement !== input) input.value = Math.round(values[input.dataset.exact] * 1000) / 10;
		input.disabled = side === "all" && ["from", "to"].includes(input.dataset.exact);
	}
	$("#far").disabled = side === "all";
	$("#auto").disabled = !part?.own;
}

function zoomTo(next, x, y) {
	const [room, monitor] = [$("#room"), $("#monitor")];
	const [frame, box] = [room.getBoundingClientRect(), monitor.getBoundingClientRect()];
	const at = { x: x ?? frame.left + frame.width / 2, y: y ?? frame.top + frame.height / 2 };
	const [u, v] = [(at.x - box.left) / box.width, (at.y - box.top) / box.height];
	zoom = Math.min(ZOOM, Math.max(1, next));
	room.style.setProperty("--zoom", zoom);
	const now = monitor.getBoundingClientRect();
	room.scrollBy(now.left + u * now.width - at.x, now.top + v * now.height - at.y);
	$("#zoom-all").textContent = `${Math.round(zoom * 100)} %`;
	$("#zoom-all").setAttribute("aria-label", `Show everything, ${Math.round(zoom * 100)} %`);
	$("#zoom-out").disabled = zoom <= 1;
	$("#zoom-in").disabled = zoom >= ZOOM;
}

function startDrawing() {
	const room = $("#room");
	room.addEventListener("pointerdown", (e) => {
		// A finger already scrolls the drawing.
		if (e.button || e.pointerType !== "mouse") return;
		held = { x: e.clientX, y: e.clientY, pan: [room.scrollLeft, room.scrollTop] };
		room.setPointerCapture(e.pointerId);
	});
	room.addEventListener("pointermove", (e) => {
		if (!held) return;
		const [dx, dy] = [e.clientX - held.x, e.clientY - held.y];
		if (held.pan) room.scrollTo(held.pan[0] - dx, held.pan[1] - dy);
		else if (dx || dy || held.moved) {
			held.moved = true;
			held.move(dx, dy);
		}
	});
	room.addEventListener("lostpointercapture", () => {
		held = null;
	});
	room.addEventListener("wheel", (e) => {
		if (!e.ctrlKey || document.fullscreenElement) return;
		e.preventDefault();
		zoomTo(zoom * Math.exp(-e.deltaY / 400), e.clientX, e.clientY);
	});
	$("#zoom-in").addEventListener("click", () => zoomTo(zoom * 1.5));
	$("#zoom-out").addEventListener("click", () => zoomTo(zoom / 1.5));
	$("#zoom-all").addEventListener("click", () => zoomTo(1));
	zoomTo(1);
	const picked = () => parts.find((p) => p.first === chosen);
	slide($("#far"), (value) => picked() && change(picked(), { far: value / 100 }), (value) => `${Math.round(value)} %`);
	$("#auto").addEventListener("click", () => picked() && change(picked(), { own: false }));
	for (const input of $$("[data-exact]"))
		input.addEventListener("change", () => {
			const [part, key, at] = [picked(), input.dataset.exact, input.valueAsNumber / 100];
			input.blur();
			if (part && Number.isFinite(at)) change(part, key === "from" || key === "to" ? stretch(part, key, at) : { own: true, zone: edgeZone(zoneOf(part), ["left", "top", "right", "bottom"].indexOf(key), at) });
			else drawPicked();
		});
}

async function look() {
	if (!open || document.hidden || !now || !(now.on || now.testing || now.painting || now.trying)) {
		looking = false;
		return;
	}
	looking = true;
	const view = await read("/api/screen/view").catch(() => null);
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
	const found = await read("/api/screen").catch((error) => complain(error.message));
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

// Before another light is picked: what was being edited belongs to this one.
export function leave() {
	turn(false);
	edited = 0;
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
	startDrawing();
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
