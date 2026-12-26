export const partsOf = (hex) => [1, 3, 5].map((i) => Number.parseInt(hex.slice(i, i + 2), 16));
export const hexOf = (rgb) => `#${rgb.map((c) => Math.max(0, Math.min(255, Math.round(c))).toString(16).padStart(2, "0")).join("")}`;
export const gray = (level) => hexOf([level, level, level]);

const GUIDE = [255, 128, 64, 40];
const PRIMARIES = ["#ff0000", "#00ff00", "#0000ff"];

// A spot says which color of a profile is being set: its place among the whites or among the colors.
export const wantedOf = (profile, { of, at }) => (of === "whites" ? gray(profile.whites[at].level) : profile.colors[at].from);
export const setTo = (profile, { of, at }, to) => ({ ...profile, [of]: profile[of].map((one, i) => (i === at ? { ...one, to } : one)) });

// A white that gets dimmer keeps its balance.
export const setLevel = (profile, at, level, balance = profile.whites[at]) => ({
	...profile,
	whites: profile.whites.map((w, i) => (i === at ? { level, to: hexOf(partsOf(balance.to).map((c) => (c * level) / balance.level)) } : w)),
});

// What the guide goes through, starting from what the strip already has.
export function guided(name, from) {
	const { whites = [], colors = [], reach = 1, vivid = 1, curve = 1 } = from ?? {};
	return {
		name,
		whites: GUIDE.map((level) => whites.find((w) => w.level === level) ?? { level, to: gray(level) }),
		colors: [...PRIMARIES.map((c) => colors.find((m) => m.from === c) ?? { from: c, to: c }), ...colors.filter((m) => !PRIMARIES.includes(m.from))],
		least: GUIDE.at(-1),
		reach,
		vivid,
		curve,
	};
}

// The guide moves on from a white it just set: the next one starts with the same balance, unless it has its own.
export function carry(profile, at) {
	const [done, next] = [profile.whites[at], profile.whites[at + 1]];
	if (!next || next.to !== gray(next.level)) return profile;
	return setTo(profile, { of: "whites", at: at + 1 }, hexOf(partsOf(done.to).map((c) => (c * next.level) / done.level)));
}
