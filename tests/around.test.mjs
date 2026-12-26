import assert from "node:assert/strict";
import { test } from "node:test";
import { arrange, dragZone, edgeZone, settle, slideAlong, stretch, zoneOf, zonesOf } from "../src/lepro_wled/page/around.js";
import { draw } from "../src/lepro_wled/page/effects.js";

const paint = (...runs) => runs.flatMap(([side, n]) => Array(n).fill(side));

test("a strip that goes down the right side and stops half way down the left one", () => {
	const [right, top, left] = arrange(paint(["right", 9], ["top", 12], ["left", 4]));
	assert.deepEqual(right, { side: "right", first: 1, last: 9, flip: true, from: 0, to: 1 });
	assert.deepEqual(top, { side: "top", first: 10, last: 21, flip: true, from: 0, to: 1 });
	assert.deepEqual([left.flip, left.from, left.to], [false, 0, 0.59]);
});

test("the usual way round, through the bottom too", () => {
	const all = arrange(paint(["left", 9], ["top", 16], ["right", 9], ["bottom", 5]));
	assert.deepEqual(all.map((s) => s.flip), [true, false, false, true]);
	assert.deepEqual([all[3].from, all[3].to], [0.69, 1]);
});

test("a gap cuts a strip, a lone section takes its whole side", () => {
	const zones = paint(["top", 2], ["", 2], ["right", 3], ["all", 1]);
	const out = arrange(zones);
	assert.deepEqual(out.map((s) => [s.side, s.first, s.last]), [["top", 1, 2], ["right", 5, 7], ["all", 8, 8]]);
	assert.deepEqual([out[1].from, out[1].to], [0, 1]);
	assert.deepEqual(zonesOf(out, 8), zones);
	assert.deepEqual(arrange(["", ""]), [{ side: "none", first: 1, last: 2 }]);
});

test("painting one side after the other ends like painting them all at once", () => {
	const whole = paint(["right", 9], ["top", 12], ["left", 4]);
	let sections = [];
	for (const end of [9, 21, 25]) sections = arrange(whole.map((zone, i) => (i < end ? zone : "")), sections);
	assert.deepEqual(sections, arrange(whole));
});

test("a section moved by hand stays as it is until its LEDs change", () => {
	const moved = arrange(paint(["right", 9], ["top", 12])).map((s) => (s.side === "right" ? { ...s, from: 0.2, flip: false, hand: true } : s));
	assert.deepEqual(arrange(paint(["right", 9], ["top", 11]), moved)[0], moved[0]);
	assert.equal(arrange(paint(["right", 8], ["top", 12]), moved)[0].flip, true);
});

test("a section can go past its side, away from the screen, and follow a zone of its own", () => {
	const left = arrange(paint(["left", 9]))[0];
	assert.deepEqual([stretch(left, "from", -0.123), stretch(left, "to", 9), stretch(left, "from", 2)], [{ from: -0.123 }, { to: 1.444 }, { from: 0.98 }]);
	assert.deepEqual(slideAlong({ ...left, side: "top" }, -9), { from: -0.25, to: 0.75 });
	assert.deepEqual(settle({ ...left, far: 0 }), left);
	assert.deepEqual(settle({ ...left, far: 1 }).zone, [0, 0, 0.62, 1]);
	assert.deepEqual(zoneOf(settle({ ...left, from: -0.2, to: 0.5, far: 0.2 })), [0, 0, 0.22, 0.5]);
	const own = { ...left, own: true, zone: [0.1, 0.1, 0.4, 0.4] };
	assert.deepEqual([settle({ ...own, far: 1 }).zone, settle({ ...own, own: false }).zone], [own.zone, undefined]);
	assert.deepEqual(dragZone([0.2, 0.2, 0.5, 0.5], 1, -1), [0.7, 0, 1, 0.3]);
	assert.deepEqual(dragZone([0.2, 0.2, 0.5, 0.5], 1, 0.1, [0, 3]), [0.48, 0.2, 0.5, 0.6]);
	assert.deepEqual(edgeZone([0, 0, 0.5, 0.5], 2, 0.333), [0, 0, 0.333, 0.5]);
	const after = arrange(paint(["left", 5], ["top", 4]), arrange(paint(["left", 4], ["top", 5])).map((s) => (s.side === "left" ? { ...s, ...own, last: 4 } : s)));
	assert.deepEqual([after[0].zone, after[0].last, after[1].zone], [own.zone, 5, undefined]);
});

test("every effect draws a color for each LED", () => {
	const colors = Array.from({ length: 25 }, (_, i) => [i * 10, 0, 255 - i * 10]);
	for (const effect of ["solid", "blink", "breathe", "wipe", "move", "gradient", "circle", "center", "comet", "twinkle", "alternate", "pulse", "flow"])
		for (const reverse of [false, true])
			for (const seconds of [0, 0.37, 5.1, 1234.5]) {
				const out = draw(colors, effect, 60, reverse, seconds);
				assert.equal(out.length, 25, effect);
				assert.ok(out.every((c) => c.length === 3 && c.every((x) => x >= -0.01 && x <= 255.01)), effect);
			}
});
