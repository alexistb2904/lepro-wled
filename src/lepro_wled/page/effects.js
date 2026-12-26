const mix = (a, b, at) => a.map((x, i) => x + (b[i] - x) * at);
const dim = (color, by) => color.map((x) => x * by);
const DARK = [0, 0, 0];
const TAIL = [1, 0.5, 0.25, 0.13, 0.03];

export const rgb = (hex) => [1, 3, 5].map((i) => Number.parseInt(hex.slice(i, i + 2), 16));

export function warm(kelvin) {
	const at = (Math.max(2700, Math.min(6500, kelvin)) - 2700) / 3800;
	return mix([255, 169, 87], [255, 249, 253], at);
}

function runsOf(colors) {
	const runs = [];
	colors.forEach((c, i) => {
		if (!i || c.some((x, k) => x !== colors[i - 1][k])) runs.push(c);
	});
	return runs;
}

// An estimate of what the strip shows, because the strip never tells.
export function draw(colors, effect, speed, reverse, seconds) {
	const n = colors.length;
	const step = (speed <= 0 ? 4096 : 597.75 - 117.41 * Math.log(speed + 1)) / 100;
	const turn = seconds / step;
	const beat = Math.floor(turn);
	const part = turn - beat;
	const around = (list, i) => list[((Math.floor(i) % list.length) + list.length) % list.length];
	const way = reverse ? 1 : -1;
	const runs = runsOf(colors);
	const swell = turn % 2 < 1 ? part : 1 - part;
	let run = -1;
	switch (effect) {
		case "move":
			return colors.map((_, i) => around(colors, i + way * turn * n));
		case "center":
			return colors.map((_, i) => around(colors, Math.min(i, n - 1 - i) * 2 + way * turn * n));
		case "breathe":
			return colors.map((c) => dim(c, 0.22 + 0.78 * swell));
		case "blink":
			return colors.map(() => (beat % 2 ? DARK : around(runs, beat / 2)));
		case "pulse":
			return colors.map(() => dim(around(runs, turn / 2), swell));
		case "gradient":
		case "circle":
			return colors.map((c, i) => {
				if (!i || c.some((x, k) => x !== colors[i - 1][k])) run++;
				return effect === "circle" ? around(runs, run + beat) : mix(around(runs, run + beat), around(runs, run + beat + 1), part);
			});
		case "wipe":
			return colors.map((_, i) => (i < part * n ? DARK : colors[Math.floor(i - part * n)]));
		case "comet":
			return colors.map((_, i) => dim(colors[0], TAIL[Math.floor((((reverse ? i : -i) + turn * n) % n + n) % n)] ?? 0));
		case "twinkle":
			return colors.map((_, i) => around(runs, Math.abs(Math.sin((i + 1) * 12.9898 + beat * 78.233) * 43758.5453)));
		case "alternate":
			return colors.map((_, i) => around(runs, Math.floor((i * 2) / n) + beat));
		case "flow":
			return colors.map((_, i) => {
				const at = (i / n) * 3 + way * turn * 3;
				return mix(around(runs, at), around(runs, Math.floor(at) + 1), at - Math.floor(at));
			});
		default:
			return colors;
	}
}

export const still = (effect) => !effect || effect === "solid";
