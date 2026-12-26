const UPRIGHT = new Set(["left", "right"]);
// How long a side is on a wide screen.
const LONG = { left: 9, right: 9, top: 16, bottom: 16, all: 0 };

// The width of the screen is 1: a section can be this far from it.
export const REACH = 0.25;
export const ASPECT = 16 / 9;
const LEAST = 0.02;
const within = (v, low = 0, high = 1) => Math.min(high, Math.max(low, v));
const round = (v) => Math.round(v * 1000) / 1000;

// A strip can go past the ends of its side.
export const past = (side) => REACH * (UPRIGHT.has(side) ? ASPECT : 1);

export function stretch({ side, from = 0, to = 1 }, end, at) {
	return { [end]: round(end === "from" ? within(at, -past(side), to - LEAST) : within(at, from + LEAST, 1 + past(side))) };
}

export function slideAlong({ side, from = 0, to = 1 }, by) {
	const moved = within(by, -past(side) - from, 1 + past(side) - to);
	return { from: round(from + moved), to: round(to + moved) };
}

// What a section follows until someone says otherwise: what is next to it, and more of it the farther it is.
function autoZone({ side, from = 0, to = 1, far = 0 }) {
	const deep = 0.12 + 0.5 * far;
	return { left: [0, from, round(deep), to], right: [round(1 - deep), from, 1, to], top: [from, 0, to, round(deep)], bottom: [from, round(1 - deep), to, 1] }[side] ?? [0, 0, 1, 1];
}

// The part of the screen a section follows, without what is past its edges.
export function zoneOf(part) {
	const [left, top, right, bottom] = part.zone ?? autoZone(part);
	const [x, y] = [within(left, 0, 1 - LEAST), within(top, 0, 1 - LEAST)];
	return [x, y, within(right, x + LEAST), within(bottom, y + LEAST)];
}

export function edgeZone(zone, edge, at) {
	return zone.map((v, i) => (i !== edge ? v : round(edge < 2 ? within(at, 0, zone[edge + 2] - LEAST) : within(at, zone[edge - 2] + LEAST))));
}

// `edges` are the two that follow the pointer. Without them, the whole zone moves.
export function dragZone(zone, dx, dy, edges) {
	if (edges) return edgeZone(edgeZone(zone, edges[0], zone[edges[0]] + dx), edges[1], zone[edges[1]] + dy);
	const [x, y] = [within(dx, -zone[0], 1 - zone[2]), within(dy, -zone[1], 1 - zone[3])];
	return [zone[0] + x, zone[1] + y, zone[2] + x, zone[3] + y].map(round);
}

// Without a distance or a zone of its own, a section keeps reading the very edge of the screen.
export function settle(part) {
	if (part.own && part.zone) return part;
	const { zone: _, own: __, far, ...rest } = part;
	return far ? { ...rest, far, zone: autoZone(part) } : rest;
}

export const same = (a, b) => a.side === b.side && a.first === b.first && a.last === b.last;

// Where the corner shared with a neighbor falls along a side: 0 is its top or left end.
function corner(side, next) {
	if (!next || next === "all" || side === "all" || UPRIGHT.has(side) === UPRIGHT.has(next)) return undefined;
	return next === "top" || next === "left" ? 0 : 1;
}

export function zonesOf(sections, leds) {
	const out = Array(leds).fill("");
	for (const s of sections) if (s.side !== "none") for (let i = s.first; i <= Math.min(s.last, leds); i++) out[i - 1] = s.side;
	return out;
}

// Turns painted LEDs into sections. A strip runs through the corners, so its neighbors tell which way each one goes,
// and the sides it covers whole tell how far it reaches along the one where it stops.
// A section keeps what was set by hand until its LEDs change.
export function arrange(zones, before = []) {
	const runs = [];
	zones.forEach((side, i) => {
		const run = runs[runs.length - 1];
		if (!side) return;
		if (run && run.side === side && run.last === i) run.last = i + 1;
		else runs.push({ side, first: i + 1, last: i + 1 });
	});
	if (!runs.length) return [{ side: "none", first: 1, last: zones.length }];
	const ends = runs.map((r, i) => {
		const [a, b] = [runs[i - 1], runs[i + 1]];
		return [a?.last === r.first - 1 ? corner(r.side, a.side) : undefined, b?.first === r.last + 1 ? corner(r.side, b.side) : undefined];
	});
	const steps = runs.flatMap((r, i) => (ends[i].every((e) => e !== undefined) && ends[i][0] !== ends[i][1] ? [LONG[r.side] / (r.last - r.first + 1)] : []));
	const step = steps.length ? steps.reduce((a, b) => a + b) / steps.length : 0;
	return runs.map((r, i) => {
		const kept = before.find((s) => s.hand && same(s, r));
		if (kept) return kept;
		// Painting a few more LEDs keeps the distance and the zone of their side.
		const like = before.find((s) => s.side === r.side && (s.far || s.own));
		const done = (s) => (like ? settle({ ...s, far: like.far, own: like.own, zone: like.zone }) : s);
		if (r.side === "all") return done(r);
		const [start, end] = ends[i];
		const flip = start !== undefined ? start === 1 : end !== undefined ? end === 0 : r.side === "left" || r.side === "bottom";
		const anchor = start ?? end;
		const share = step && (start === undefined) !== (end === undefined) ? ((r.last - r.first + 1) * step) / LONG[r.side] : 1;
		if (share > 0.85) return done({ ...r, flip, from: 0, to: 1 });
		const reach = Math.round(share * 100) / 100;
		return done({ ...r, flip, from: anchor === 0 ? 0 : 1 - reach, to: anchor === 0 ? reach : 1 });
	});
}
