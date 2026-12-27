export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

export function make(tag, props = {}, ...inside) {
	const out = document.createElement(tag);
	for (const [key, value] of Object.entries(props)) {
		if (key.startsWith("on")) out.addEventListener(key.slice(2), value);
		else if (key in out && key !== "role") out[key] = value;
		else out.setAttribute(key, value);
	}
	out.append(...inside);
	return out;
}

export function icon(name) {
	const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
	const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
	use.setAttribute("href", `#i-${name}`);
	svg.append(use);
	return svg;
}

export function complain(message) {
	const box = $("dialog[open] .alert") ?? $("#alert");
	box.textContent = message;
	box.hidden = !message;
}

export async function call(method, path, body) {
	let answer;
	try {
		answer = await fetch(path, { method, headers: body ? { "Content-Type": "application/json" } : {}, body: body && JSON.stringify(body) });
	} catch {
		throw new Error("The server does not answer. Check that lepro-wled is still running.");
	}
	const said = await answer.json().catch(() => ({}));
	if (!answer.ok) throw new Error(said.error || `The server answered with an error (${answer.status}).`);
	return said;
}

// The light the orders are for: an address, "all", or nothing for the first one.
export const aim = { light: "" };
const aimed = (path) => (path.includes("?light=") ? path : `${path}?light=${encodeURIComponent(aim.light)}`);
export const read = (path) => call("GET", aimed(path));

export const act = (path, body = {}, method = "POST") =>
	call(method, aimed(path), body).then(
		(said) => {
			complain("");
			return said;
		},
		(error) => complain(error.message),
	);

// A slider or a brush asks far more often than a strip can follow: one request at a time, and only the newest waits.
const lanes = new Map();
export function push(where, body) {
	const path = aimed(where);
	const key = path + Object.keys(body).sort();
	const lane = lanes.get(key);
	if (lane) {
		lane.next = body;
		return;
	}
	const now = { next: null };
	lanes.set(key, now);
	act(path, body).finally(() => {
		lanes.delete(key);
		if (now.next) push(path, now.next);
	});
}

export async function drained(path) {
	while ([...lanes.keys()].some((key) => key.startsWith(path))) await new Promise((go) => setTimeout(go, 20));
}

export function slide(input, moved, say = String) {
	const show = () => {
		const { min, max, value } = input;
		input.style.setProperty("--at", `${((value - min) / (max - min)) * 100}%`);
		input.parentElement.querySelector("output").textContent = say(Number(value));
	};
	input.addEventListener("input", () => {
		input.touched = Date.now();
		show();
		moved(Number(input.value));
	});
	input.show = (value) => {
		// What the server says is late while someone drags.
		if (Date.now() - (input.touched ?? 0) < 900) return;
		input.value = value;
		show();
	};
	return input;
}

export function choose(buttons, picked) {
	const at = Math.max(0, buttons.findIndex(picked));
	buttons.forEach((button, i) => {
		const on = picked(button);
		button.setAttribute(button.getAttribute("role") === "tab" ? "aria-selected" : "aria-checked", on);
		button.tabIndex = i === at ? 0 : -1;
	});
}

export function arrows(group, selector) {
	group.addEventListener("keydown", (e) => {
		const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
		const every = $$(selector, group).filter((b) => !b.disabled);
		const at = every.indexOf(document.activeElement);
		if (!step || at < 0) return;
		e.preventDefault();
		const next = every[(at + step + every.length) % every.length];
		next.focus();
		next.click();
	});
}

export class Tape {
	constructor(box, { paint, title }) {
		Object.assign(this, { box, paint, title, cells: [], last: -1, at: 0, live: true });
		box.addEventListener("pointerdown", (e) => {
			const i = this.under(e);
			if (!this.live || e.button || i < 0) return;
			box.setPointerCapture(e.pointerId);
			this.last = i;
			paint(i, i);
		});
		box.addEventListener("pointermove", (e) => {
			const i = this.last < 0 ? -1 : this.under(e);
			if (i < 0 || i === this.last) return;
			paint(Math.min(this.last, i), Math.max(this.last, i));
			this.last = i;
		});
		box.addEventListener("lostpointercapture", () => {
			this.last = -1;
		});
		box.addEventListener("keydown", (e) => {
			const to = { ArrowRight: this.at + 1, ArrowUp: this.at + 1, ArrowLeft: this.at - 1, ArrowDown: this.at - 1, Home: 0, End: this.cells.length - 1 }[e.key];
			const press = e.key === " " || e.key === "Enter";
			if (to === undefined && !press) return;
			e.preventDefault();
			if (!press) this.focus(to);
			if (this.live && (press || e.shiftKey)) paint(this.at, this.at);
		});
	}

	under(e) {
		return this.cells.indexOf(document.elementFromPoint(e.clientX, e.clientY));
	}

	focus(i) {
		const at = Math.max(0, Math.min(this.cells.length - 1, i));
		this.cells[this.at].tabIndex = -1;
		this.at = at;
		this.cells[at].tabIndex = 0;
		this.cells[at].focus();
	}

	size(count) {
		if (this.cells.length === count) return;
		this.at = 0;
		this.cells = Array.from({ length: count }, (_, i) => make("button", { type: "button", tabIndex: i ? -1 : 0, title: `LED ${i + 1}` }));
		this.box.replaceChildren(...this.cells);
		this.box.style.setProperty("--count", count);
	}

	name() {
		this.cells.forEach((cell, i) => cell.setAttribute("aria-label", `LED ${i + 1}, ${this.title(i)}`));
	}
}
