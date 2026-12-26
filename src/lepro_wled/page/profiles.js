import { carry, gray, guided, hexOf, partsOf, setLevel, setTo, wantedOf } from "./correction.js";
import { $, $$, act, icon, make, push, slide } from "./kit.js";

const SEND = 90;
// The strip takes its own look back 15 seconds after the last word from here, in case the page is closed.
const KEEP = 5000;
const BIGGEST = 64 * 1024;
const TRIALS = ["#ffffff", "#808080", "#303030", "#ffb478", "#ff8000", "#8000ff", "#00b4ff"];
const NAMES = { "#ff0000": "Red", "#00ff00": "Green", "#0000ff": "Blue" };
const HINTS = {
	white: "Your strip shows white now. Hold a white sheet of paper near it and move the sliders until you see no tint. If it looks pink, lower the red and the blue. If it looks yellow, lower the red and the green.",
	dim: "The same white, dimmer. It should look like the last one with less light. If it turns red, raise the green and the blue.",
	least: "Find the dimmest white your strip can show. Lower the brightness until it goes out or changes color, then go back up a little. Anything dimmer will be off.",
	color: "Compare your strip with the square on the screen. Move the sliders until both look alike.",
};
const percent = (part) => `${Math.round(part * 100)} %`;

let state = null;
let ready = false;
let drawn = "";

const used = () => state.profiles.find((p) => p.id === state.profile);
const nameOf = (profile, spot) => {
	const wanted = wantedOf(profile, spot);
	return spot.of === "whites" ? `White, ${percent(profile.whites[spot.at].level / 255)}` : (NAMES[wanted] ?? wanted);
};

function track(label, { value, min, max, step = 1, say = String, look = "", key = label }, moved) {
	const input = make("input", { type: "range", min, max, step, value });
	input.dataset.key = key;
	const row = make("label", { className: `slider ${look}` }, make("span", {}, label), input, make("output"));
	slide(input, moved, say).show(value);
	input.put = (next) => {
		input.touched = 0;
		input.show(next);
	};
	return row;
}

function edit(start, guide) {
	const box = $("#calibrate");
	let profile = start;
	let step = guide ? 0 : -1;
	let picked = { of: "whites", at: 0 };
	let before = false;
	let trial = "";
	// Sliding the brightness down to nothing and back would round the balance away.
	let balance = null;
	let soon = 0;
	let sent = "";
	const tour = [...start.whites.map((_, at) => ({ of: "whites", at })), ...[0, 1, 2].map((at) => ({ of: "colors", at }))];
	const spot = () => (step >= 0 ? tour[step] : picked);
	const send = () => {
		soon = 0;
		if (!ready || !box.open) return;
		const wanted = wantedOf(profile, spot());
		const body = trial ? { color: trial, profile: before ? null : profile } : { color: before ? wanted : profile[spot().of][spot().at].to, profile: null };
		push("/api/profiles/try", body);
	};
	const live = () => {
		const now = JSON.stringify([profile, spot(), before, trial]);
		if (now !== sent) soon ||= setTimeout(send, SEND);
		sent = now;
	};
	const change = (next) => {
		profile = next;
		live();
	};
	const go = (next) => {
		before = false;
		balance = null;
		if (next > step && spot().of === "whites") profile = carry(profile, spot().at);
		step = next < tour.length ? next : -1;
		if (step < 0) picked = { of: "whites", at: 0 };
		draw();
		$("h2", box).focus();
	};
	const pick = (next) => {
		trial = "";
		before = false;
		balance = null;
		picked = next;
		draw();
	};
	const add = (of, one) => {
		profile = { ...profile, [of]: [...profile[of], one] };
		pick({ of, at: profile[of].length - 1 });
	};
	const button = (text, click, more = {}) => {
		const out = make("button", { type: "button", className: "btn", onclick: click, ...more }, text);
		out.dataset.key = text;
		return out;
	};

	function mixer() {
		const { of, at } = spot();
		const walking = step >= 0;
		const last = of === "whites" && at === profile.whites.length - 1;
		const to = () => profile[of][at].to;
		const reset = button("Start this color again", () => {
			balance = null;
			change(setTo(profile, spot(), wantedOf(profile, spot())));
			draw();
		});
		const rows = ["Red", "Green", "Blue"].map((name, i) =>
			track(name, { value: partsOf(to())[i], min: 0, max: 255, look: name.toLowerCase() }, (value) => {
				balance = null;
				change(setTo(profile, { of, at }, hexOf(partsOf(to()).map((c, n) => (n === i ? value : c)))));
				follow();
			}),
		);
		const follow = () => {
			reset.disabled = to() === wantedOf(profile, { of, at });
			$(".wanted", box).style.background = wantedOf(profile, { of, at });
		};
		reset.disabled = to() === wantedOf(profile, { of, at });
		const bright =
			of === "whites" && (last || !walking)
				? [
						track("Brightness", { value: profile.whites[at].level, min: 1, max: walking ? 128 : 255, say: (v) => percent(v / 255) }, (level) => {
							balance ??= profile.whites[at];
							const next = setLevel(profile, at, level, balance);
							change(walking ? { ...next, least: level } : next);
							rows.forEach((row, i) => $("input", row).put(partsOf(to())[i]));
							const chip = $(".points [aria-pressed=true]", box);
							if (chip) chip.lastChild.textContent = nameOf(profile, { of, at });
							follow();
						}),
					]
				: [];
		const from =
			of === "colors" && !walking
				? [
						make(
							"label",
							{ className: "from" },
							make("span", {}, "Color wanted"),
							make("input", {
								type: "color",
								value: profile.colors[at].from,
								onchange: (e) => {
									const next = e.target.value;
									if (next === "#000000") return draw();
									const { from, to } = profile.colors[at];
									change({ ...profile, colors: profile.colors.map((m, i) => (i === at ? { from: next, to: to === from ? next : to } : m)) });
									draw();
								},
							}),
						),
					]
				: [];
		const drop =
			!walking && profile[of].length > (of === "whites" ? 1 : 0)
				? [
						button("Delete this color", () => {
							profile = { ...profile, [of]: profile[of].filter((_, i) => i !== at) };
							pick({ of: "whites", at: 0 });
						}),
					]
				: [];
		return [[...bright, ...from, ...rows], [reset, ...drop]];
	}

	function draw() {
		const kept = document.activeElement?.dataset.key;
		const walking = step >= 0;
		const now = spot();
		const [rows, acts] = trial ? [[make("p", { className: "hint" }, "The strip shows this color with your profile. Press Without correction to compare.")], []] : mixer();
		const compare = button("Without correction", () => {
			before = !before;
			compare.setAttribute("aria-pressed", before);
			live();
		});
		compare.setAttribute("aria-pressed", before);
		const pair = make("div", { className: "pair" }, make("figure", {}, make("div", { className: "wanted" }), make("figcaption", {}, "Color wanted")), make("div", { className: "mix" }, ...rows, make("div", { className: "acts" }, compare, ...acts)));
		$(".wanted", pair).style.background = trial || wantedOf(profile, now);
		const last = now.of === "whites" && now.at === profile.whites.length - 1;
		const hint = now.of === "colors" ? `${HINTS.color} Color: ${nameOf(profile, now).toLowerCase()}.` : last ? HINTS.least : now.at ? HINTS.dim : HINTS.white;
		const title = make("h2", { tabIndex: -1 }, walking ? "Calibrate the strip" : "Edit the profile");
		const leave = make("button", { type: "button", className: "bare", "aria-label": "Close", onclick: quit }, icon("close"));
		box.replaceChildren(
			make("header", {}, title, leave),
			make("p", { className: "note alert", role: "alert", hidden: true }),
			...(ready ? [] : [make("p", { className: "hint" }, "No strip is connected, so the colors are not shown live.")]),
			...(walking ? [make("p", {}, hint), pair] : [...points(), pair, ...more()]),
			make(
				"footer",
				{},
				...(walking
					? [make("span", { className: "hint" }, `Color ${step + 1} of ${tour.length}`), ...(step ? [button("Back", () => go(step - 1))] : []), button("Next", () => go(step + 1), { className: "btn main" })]
					: [button("Save", save, { className: "btn main" })]),
			),
		);
		if (kept) $$("[data-key]", box).find((one) => one.dataset.key === kept)?.focus();
		live();
	}

	function points() {
		const all = ["whites", "colors"].flatMap((of) => profile[of].map((_, at) => ({ of, at })));
		return [
			make("label", { className: "field" }, make("span", {}, "Name"), make("input", { value: profile.name, maxLength: 60, oninput: (e) => (profile = { ...profile, name: e.target.value }) })),
			make("h3", {}, "Corrected colors"),
			make("p", { className: "hint" }, "Pick one to change it, or add the color you want to get right."),
			make(
				"div",
				{ className: "points" },
				...all.map((one) => {
					const chip = make("i");
					chip.style.background = wantedOf(profile, one);
					const out = button("", () => pick(one));
					out.append(chip, make("span", {}, nameOf(profile, one)));
					out.dataset.key = `${one.of}${one.at}`;
					out.setAttribute("aria-pressed", !trial && one.of === picked.of && one.at === picked.at);
					return out;
				}),
				button("+ White", () => add("whites", { level: 200, to: gray(200) })),
				button("+ Color", () => add("colors", { from: "#ff8000", to: "#ff8000" })),
			),
		];
	}

	function more() {
		const attempt = (color) => {
			trial = trial === color ? "" : color;
			before = false;
			draw();
		};
		const setting = (key, label, options) => track(label, { value: profile[key], ...options }, (value) => change({ ...profile, [key]: value }));
		return [
			make("h3", {}, "Try a color"),
			make("p", { className: "hint" }, "See what the whole profile makes of any color."),
			make(
				"div",
				{ className: "swatches" },
				...TRIALS.map((color) => {
					const out = button("", () => attempt(color), { className: "", title: color });
					out.dataset.key = color;
					out.setAttribute("aria-label", `Try ${color}`);
					out.setAttribute("aria-pressed", trial === color);
					out.style.background = color;
					return out;
				}),
				make("label", { className: "from" }, make("span", {}, "Other"), make("input", { type: "color", value: trial || "#ff8a3c", onchange: (e) => attempt(e.target.value) })),
			),
			make(
				"details",
				{ open: advanced, ontoggle: (e) => (advanced = e.target.open) },
				make("summary", {}, "Advanced"),
				setting("least", "Dimmest white", { min: 0, max: 128, say: (v) => percent(v / 255) }),
				make("p", { className: "hint" }, "Below this, whites are off. At 0 % they are all sent."),
				setting("reach", "Reach of the whites", { min: 0.05, max: 1, step: 0.05, say: percent }),
				make("p", { className: "hint" }, "How far from white a color can be and still get the correction of the whites. Lower it if skin tones or pastels look worse."),
				setting("vivid", "Saturation", { min: 0, max: 2, step: 0.05, say: percent }),
				setting("curve", "Contrast curve", { min: 0.3, max: 3, step: 0.05 }),
				make("p", { className: "hint" }, "Above 1, dark colors get darker. Below 1, they get brighter."),
			),
		];
	}
	let advanced = false;

	async function save() {
		const kept = await act("/api/profiles", { ...profile, name: profile.name.trim() || start.name });
		if (!kept) return;
		if (guide && !(await act("/api/settings", { profile: kept.id }))) return;
		start = profile;
		box.close();
	}

	function quit() {
		if (JSON.stringify(profile) === JSON.stringify(start) || confirm("Leave without saving this profile?")) box.close();
	}
	box.oncancel = (e) => {
		e.preventDefault();
		quit();
	};
	const beat = setInterval(send, KEEP);
	box.onclose = () => {
		clearInterval(beat);
		clearTimeout(soon);
		push("/api/profiles/try", { color: "", profile: null });
		box.replaceChildren();
	};
	box.showModal();
	draw();
	$("h2", box).focus();
}

const bare = ({ name, whites, colors, least, reach, vivid, curve }) => ({ name, whites, colors, least, reach, vivid, curve });
const copy = (p) => ({ ...bare(p), name: `${p.name.slice(0, 53)} (copy)` });

function download(profile) {
	const url = URL.createObjectURL(new Blob([JSON.stringify(bare(profile), null, 2)], { type: "application/json" }));
	make("a", { href: url, download: `${profile.name.replace(/[^\w-]+/g, "-").replace(/^-+|-+$/g, "") || "profile"}.json` }).click();
	setTimeout(() => URL.revokeObjectURL(url), 10000);
}

async function load(input, fail) {
	const [file] = input.files;
	input.value = "";
	if (!file) return;
	if (file.size > BIGGEST) return fail("This file is too big to be a color profile.");
	let found;
	try {
		found = JSON.parse(await file.text());
	} catch {
		return fail("This file is not a color profile.");
	}
	if (!found || typeof found !== "object" || Array.isArray(found)) return fail("This file is not a color profile.");
	// Its id belongs to where it comes from: here it is always a new profile.
	delete found.id;
	await act("/api/profiles", found);
}

export function update(next, connected) {
	state = next;
	ready = connected;
	$("#guide").disabled = !ready;
	const now = JSON.stringify([state.profile, state.profiles]);
	if (now === drawn) return;
	drawn = now;
	const group = (label, list) => (list.length ? [make("optgroup", { label }, ...list.map((p) => make("option", { value: p.id }, p.name)))] : []);
	$("#profile").replaceChildren(
		make("option", { value: "" }, "No correction"),
		...group("Ready made", state.profiles.filter((p) => p.ready)),
		...group("My profiles", state.profiles.filter((p) => !p.ready)),
	);
	$("#profile").value = state.profile;
	$("#profiles").replaceChildren(
		...state.profiles.map((p) => {
			const small = (text, click) => {
				const out = make("button", { type: "button", className: "btn small", onclick: click }, text);
				out.setAttribute("aria-label", `${text}: ${p.name}`);
				return out;
			};
			const looks = make("span", { className: "looks" });
			looks.setAttribute("aria-hidden", "true");
			for (const { to } of [...p.whites, ...p.colors].slice(0, 7)) {
				const dot = make("i");
				dot.style.background = to;
				looks.append(dot);
			}
			return make(
				"li",
				{},
				looks,
				make("strong", {}, p.name),
				make(
					"div",
					{ className: "acts" },
					p.ready ? small("Edit a copy", () => edit(copy(p), false)) : small("Edit", () => edit({ ...bare(p), id: p.id }, false)),
					...(p.ready ? [] : [small("Duplicate", () => act("/api/profiles", copy(p)))]),
					small("Export", () => download(p)),
					...(p.ready ? [] : [small("Delete", () => confirm(`Delete the profile "${p.name}"?`) && act(`/api/profiles/${p.id}`, undefined, "DELETE"))]),
				),
			);
		}),
	);
}

export function start(fail) {
	$("#profile").addEventListener("change", (e) => act("/api/settings", { profile: e.target.value }));
	$("#guide").addEventListener("click", () => edit(guided(`${state.name}, calibrated`.slice(0, 60), used()), true));
	$("#import").addEventListener("click", () => $("#profile-file").click());
	$("#profile-file").addEventListener("change", (e) => load(e.target, fail));
}
