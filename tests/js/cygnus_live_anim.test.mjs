import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import * as animation from '../../src/cygnus/publish/static/cygnus-live-anim.js';
import { parseSkyCatalogue } from '../../src/cygnus/publish/static/cygnus-live-cupola.js';

const {
  companionCertaintyFor, createAnimLoop, createAstrolabeFSM, createBackdropFSM, createTransitFSM, createBusFSM,
  createPunchCardFSM, createTelemetryFSM, deriveStarProfile,
} = animation;

function eventSource(props = {}) {
  const listeners = new Map();
  return {
    ...props,
    addEventListener(type, callback) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(callback);
    },
    removeEventListener(type, callback) { listeners.get(type)?.delete(callback); },
    emit(type) {
      for (const callback of listeners.get(type) ?? []) callback({ type, target: this });
    },
    count(type) { return listeners.get(type)?.size ?? 0; },
  };
}

function rafClock() {
  const queue = new Map();
  let id = 0;
  return {
    requestAnimationFrame(callback) {
      queue.set(id, callback);
      return id++;
    },
    cancelAnimationFrame(id) { queue.delete(id); },
    fire(now) {
      const callbacks = [...queue];
      for (const [id, callback] of callbacks) {
        if (queue.delete(id)) callback(now);
      }
    },
    size: () => queue.size,
    peek: () => queue.values().next().value,
  };
}

function canvasMock({ dpr = 1, ownerDocument } = {}) {
  const commands = [];
  const stack = [];
  let points;
  let dash = [];
  function verifyNumbers(values) {
    assert.ok(values.every(Number.isFinite), `non-finite drawing argument: ${values}`);
  }
  const ctx = {
    canvas: ownerDocument ? { ownerDocument } : undefined,
    commands, globalAlpha: 0.4, fillStyle: 'old fill', strokeStyle: 'old stroke',
    lineWidth: 4, font: 'old font', textAlign: 'left', textBaseline: 'alphabetic',
    snapshot() {
      const { globalAlpha, fillStyle, strokeStyle, lineWidth, font, textAlign, textBaseline } = this;
      return { globalAlpha, fillStyle, strokeStyle, lineWidth, font, textAlign, textBaseline };
    },
    save() { stack.push({ style: this.snapshot(), dash }); },
    restore() {
      assert.ok(stack.length);
      const saved = stack.pop();
      Object.assign(this, saved.style);
      dash = saved.dash;
    },
    beginPath() { points = []; },
    closePath() { points.push(['close']); },
    moveTo(...args) { verifyNumbers(args); points.push(['move', ...args]); },
    lineTo(...args) { verifyNumbers(args); points.push(['line', ...args]); },
    arc(...args) {
      verifyNumbers(args);
      assert.ok(args[2] >= 0);
      points.push(['arc', ...args]);
    },
    fill() { commands.push({ op: 'fill', points, color: this.fillStyle, alpha: this.globalAlpha }); },
    stroke() {
      commands.push({ op: 'stroke', points, dash, color: this.strokeStyle,
        alpha: this.globalAlpha, width: this.lineWidth });
    },
    fillRect(...args) {
      verifyNumbers(args);
      assert.ok(args[2] >= 0 && args[3] >= 0);
      commands.push({ op: 'rect', args, color: this.fillStyle, alpha: this.globalAlpha });
    },
    fillText(text, x, y) {
      verifyNumbers([x, y]);
      assert.equal(typeof text, 'string');
      commands.push({ op: 'label', text, x, y, font: this.font, color: this.fillStyle, alpha: this.globalAlpha });
    },
    drawImage(canvas, ...args) {
      verifyNumbers(args);
      commands.push({ op: 'image', canvas, args, alpha: this.globalAlpha });
    },
    setTransform(...args) { commands.push({ op: 'transform', args }); },
    setLineDash(values) { dash = values; },
    getTransform: () => ({ a: dpr, d: dpr }),
    measureText: text => ({ width: text.length * 6 }),
    createRadialGradient(...args) {
      verifyNumbers(args);
      const stops = [];
      commands.push({ op: 'gradient', args, stops });
      return { addColorStop(offset, color) { stops.push([offset, color]); } };
    },
  };
  return ctx;
}

const colors = {
  bg: '#000000', well: '#111111', grid: '#222222', muted: '#777777', ink: '#ffffff',
  amber: '#ffac00', mint: '#00ffab', cyan: '#00acff', t2: '#00ff00', closed: '#ff0000',
};
const target = { slug: 'toi-test', batch: 'b1', ra_deg: 284.1, dec_deg: 44.2, depth_ppm: 10_000, tier: 'T2' };
const close = (actual, expected, tolerance = 1e-9) => {
  assert.ok(Math.abs(actual - expected) <= tolerance, `${actual} differs from ${expected}`);
};
const texts = ctx => ctx.commands.filter(command => command.op === 'label').map(command => command.text);
const isArc = (command, operation, radius) =>
  command.op === operation && command.points[0]?.[0] === 'arc' &&
  (radius === undefined || Math.abs(command.points[0][3] - radius) < 1e-8);

test('exports the animation factories and visual star profile', () => {
  assert.deepEqual(Object.keys(animation).sort(), [
    'companionCertaintyFor', 'createAnimLoop', 'createAstrolabeFSM', 'createBackdropFSM', 'createBusFSM',
    'createPunchCardFSM', 'createTelemetryFSM', 'createTransitFSM', 'deriveStarProfile', 'paintModeledCompanion',
  ]);
});

test('backdrop drift accelerates smoothly at each replay speed and settles in live or paused mode', () => {
  const settled = [];
  for (const speed of [1, 5, 20, 60]) {
    const backdrop = createBackdropFSM();
    const calm = backdrop.getState().driftSpeed;
    assert.equal(backdrop.getState().state, 'DEEP_DRIFT');
    backdrop.setMotion({ speed, playing: true, live: false });
    assert.equal(backdrop.getState().state, 'WARP_REPLAY');
    assert.equal(backdrop.getState().driftSpeed, calm);
    backdrop.step(0.05);
    const starting = backdrop.getState().driftSpeed;
    assert.ok(starting > calm);
    backdrop.step(2);
    const cruising = backdrop.getState().driftSpeed;
    assert.ok(cruising > starting);
    settled.push(cruising);

    backdrop.setMotion({ speed, playing: true, live: true });
    assert.equal(backdrop.getState().state, 'DEEP_DRIFT');
    backdrop.step(0.05);
    assert.ok(backdrop.getState().driftSpeed < cruising);
    assert.ok(backdrop.getState().driftSpeed > calm);
    backdrop.setMotion({ speed, playing: false, live: false });
    backdrop.step(8);
    assert.equal(backdrop.getState().state, 'DEEP_DRIFT');
    close(backdrop.getState().driftSpeed, calm);
  }
  assert.deepEqual(settled.slice().sort((a, b) => a - b), settled);
  assert.equal(new Set(settled).size, 4);
});

function paintBackdrop(backdrop, width = 640, height = 420) {
  const ctx = canvasMock();
  const previous = ctx.snapshot();
  ctx.setLineDash([3, 2]);
  backdrop.paint(ctx, width, height, { colors: { ...colors, font: '"Share Tech Mono", monospace' } });
  assert.deepEqual(ctx.snapshot(), previous);
  ctx.beginPath();
  ctx.stroke();
  assert.deepEqual(ctx.commands.pop().dash, [3, 2]);
  return ctx.commands;
}

test('backdrop paints stars, moving coordinate arcs, margin ticks and faint Bayer dust', () => {
  const backdrop = createBackdropFSM();
  backdrop.setMotion({ utc: '2000-01-01T12:00:00Z', playing: true, live: true });
  const first = paintBackdrop(backdrop);
  const stars = first.filter(command => command.op === 'label');
  assert.deepEqual(new Set(stars.map(star => star.text)), new Set(['·', '+', '×']));
  assert.ok(stars.every(star => star.font.includes('Share Tech Mono')));
  assert.ok(first.some(command => command.op === 'rect' && command.color === colors.ink &&
    command.args[2] === 1 && command.args[3] === 1));
  for (const color of [colors.amber, colors.mint]) {
    assert.ok(first.some(command => command.op === 'rect' && command.color === color &&
      command.alpha >= 0.03 && command.alpha <= 0.05));
  }
  const grid = first.filter(command => command.op === 'stroke');
  assert.equal(grid.length, 3);
  assert.ok(grid.every(command => command.alpha >= 0.05 && command.alpha <= 0.09));
  assert.ok(grid[2].points.some(([_type, x, y]) => x === 6 && y > 6));

  backdrop.step(1);
  const next = paintBackdrop(backdrop);
  const nextStar = next.find(command => command.op === 'label');
  assert.notEqual(nextStar.x, stars[0].x);
  assert.notEqual(nextStar.alpha, stars[0].alpha);
  assert.notDeepEqual(next.find(command => command.op === 'stroke').points, grid[0].points);
});

test('backdrop anchors GMST to UTC and advances at the sidereal rate during playback', () => {
  const backdrop = createBackdropFSM();
  const utc = '2000-01-01T12:00:00Z';
  const j2000 = 280.46061837 * Math.PI / 180;
  const siderealRate = 360.98564736629 * Math.PI / 180 / 86400;
  backdrop.setMotion({ utc, speed: 20, playing: true });
  close(backdrop.getState().gmstRad, j2000);
  backdrop.step(2);
  close(backdrop.getState().gmstRad, j2000 + siderealRate * 40);
  backdrop.setMotion({ utc: Date.parse(utc), speed: 60, playing: true, live: true });
  backdrop.step(2);
  close(backdrop.getState().gmstRad, j2000 + siderealRate * 42);
  backdrop.setMotion({ utc });
  backdrop.step(3);
  close(backdrop.getState().gmstRad, j2000);
  backdrop.setMotion({ utc: Date.parse(utc) + 86400000 });
  close(backdrop.getState().gmstRad, (280.46061837 + 0.98564736629) * Math.PI / 180);
});

test('backdrop caches the verified catalogue atlas and rotates it using GMST', async () => {
  const sky = new URL('../../src/cygnus/publish/static/sky/', import.meta.url);
  const [header, stars, milkyway] = await Promise.all([
    readFile(new URL('catalogue.json', sky), 'utf8'),
    readFile(new URL('stars.bin', sky)),
    readFile(new URL('milkyway.bin', sky)),
  ]);
  const catalogue = parseSkyCatalogue(JSON.parse(header), stars, milkyway);
  const backdrop = createBackdropFSM();
  const fallback = paintBackdrop(backdrop);
  assert.ok(fallback.some(command => command.op === 'label'));
  backdrop.setCatalogue(catalogue);
  let atlasCount = 0;
  const atlas = canvasMock();
  const ownerDocument = {
    createElement(tag) {
      assert.equal(tag, 'canvas');
      atlasCount++;
      return { getContext: () => atlas };
    },
  };
  const draw = () => {
    const ctx = canvasMock({ dpr: 1.5, ownerDocument });
    backdrop.paint(ctx, 640, 420, { colors });
    return ctx.commands.filter(command => command.op === 'image');
  };
  const [first] = draw();
  assert.deepEqual(first.args, [0, 0, 640, 420]);
  assert.equal(first.canvas.width, 960);
  const stellar = atlas.commands.filter(command => command.op === 'rect');
  assert.equal(stellar.length, 8404);
  assert.ok(stellar.at(-1).alpha > stellar[0].alpha * 5);
  assert.ok(stellar.at(-1).args[2] > stellar[0].args[2]);
  assert.ok(new Set(stellar.map(command => command.color)).size >= 4);
  assert.ok(atlas.commands.filter(command => isArc(command, 'fill')).length > 1000);
  assert.ok(atlas.commands.some(command => command.op === 'stroke' && command.color === colors.cyan));
  backdrop.setMotion({ utc: '2000-01-01T12:00:00Z' });
  const [rotated, wrapped] = draw();
  close(rotated.args[0], -640 * 280.46061837 / 360);
  close(wrapped.args[0] - rotated.args[0], 640);
  assert.equal(rotated.canvas, first.canvas);
  assert.equal(atlasCount, 1);
  backdrop.setCatalogue(null);
  assert.deepEqual(draw(), []);
});

test('backdrop pulses expand from the center, fade and return to the current motion state', () => {
  const backdrop = createBackdropFSM();
  const rings = () => paintBackdrop(backdrop).filter(command => isArc(command, 'stroke'));
  backdrop.triggerPulse('unknown');
  assert.equal(backdrop.getState().state, 'DEEP_DRIFT');
  backdrop.triggerPulse('frame');
  backdrop.step(0.24);
  assert.equal(backdrop.getState().state, 'SIGNAL_PULSE');
  assert.equal(backdrop.getState().pulseKind, 'frame');
  const initial = rings();
  assert.equal(initial.length, 2);
  assert.deepEqual(initial[0].points[0].slice(1, 3), [320, 210]);
  assert.ok(initial[0].alpha > 0);
  assert.ok(initial[0].points[0][3] > initial[1].points[0][3]);
  backdrop.step(0.44);
  const expanded = rings();
  assert.ok(expanded[0].points[0][3] > initial[0].points[0][3]);
  assert.ok(expanded[0].alpha < initial[0].alpha);

  backdrop.triggerPulse('batch');
  backdrop.triggerPulse('frame');
  backdrop.setMotion({ speed: 20, playing: true });
  backdrop.step(0.12);
  assert.equal(backdrop.getState().pulseKind, 'batch');
  close(backdrop.getState().pulseElapsed, 0.12);
  assert.equal(rings().length, 4);
  backdrop.step(0.4);
  assert.equal(rings().length, 2);
  backdrop.step(0.68);
  assert.equal(backdrop.getState().state, 'WARP_REPLAY');
  assert.equal(backdrop.getState().pulseKind, null);
  assert.deepEqual(rings(), []);
  backdrop.setMotion({ live: true });
  backdrop.triggerPulse('batch');
  backdrop.step(1.2);
  assert.equal(backdrop.getState().state, 'DEEP_DRIFT');
});

test('backdrop snaps to the same static frame after motion and clears pending pulses', () => {
  const backdrop = createBackdropFSM();
  const reference = createBackdropFSM();
  reference.step(0, true);
  const staticFrame = paintBackdrop(reference);
  backdrop.setMotion({ speed: 60, playing: true });
  backdrop.triggerPulse('batch');
  backdrop.step(0.6);
  assert.notDeepEqual(paintBackdrop(backdrop), staticFrame);
  backdrop.step(0, true);
  assert.deepEqual(backdrop.getState(), {
    state: 'STATIC_REDUCED', driftSpeed: 0, gmstRad: 0, pulseKind: null, pulseElapsed: 0,
  });
  assert.deepEqual(paintBackdrop(backdrop), staticFrame);
  backdrop.triggerPulse('frame');
  backdrop.step(1000, true);
  assert.deepEqual(paintBackdrop(backdrop), staticFrame);

  backdrop.step(0);
  assert.equal(backdrop.getState().state, 'WARP_REPLAY');
  assert.equal(backdrop.getState().pulseKind, null);
  assert.deepEqual(paintBackdrop(backdrop), staticFrame);
  backdrop.step(0.25);
  assert.notDeepEqual(paintBackdrop(backdrop), staticFrame);
});

test('backdrop handles degenerate dimensions and invalid deltas', () => {
  const backdrop = createBackdropFSM();
  backdrop.triggerPulse('frame');
  for (const dt of [NaN, Infinity, -1]) backdrop.step(dt);
  assert.equal(backdrop.getState().pulseElapsed, 0);
  for (const [width, height] of [[0, 100], [100, 0], [-1, 10], [10, Infinity], [NaN, 10]]) {
    assert.deepEqual(paintBackdrop(backdrop, width, height), []);
  }
  assert.doesNotThrow(() => backdrop.paint(null, 100, 100));
  assert.deepEqual(paintBackdrop(backdrop, 1, 1).map(command => command.op), ['rect']);
});

test('animation loop starts once, coalesces requests, clamps deltas, stops and restarts', () => {
  const win = rafClock();
  const doc = eventSource({ hidden: false });
  const reducedMotion = eventSource({ matches: false });
  const frames = [];
  const loop = createAnimLoop({ win, doc, reducedMotion, onFrame: (...frame) => frames.push(frame) });
  assert.deepEqual(loop.getState(), { state: 'STOPPED', frameCount: 0, lastDt: 0 });
  loop.requestFrame();
  assert.equal(win.size(), 0);
  loop.start();
  loop.start();
  loop.requestFrame();
  loop.requestFrame();
  assert.equal(win.size(), 1);
  assert.equal(loop.getState().state, 'RUNNING');
  for (const now of [100, 116, 216, 212, NaN, 250]) win.fire(now);
  assert.deepEqual(frames, [
    [0, 100, false], [0.016, 116, false], [0.05, 216, false],
    [0, 212, false], [0, NaN, false], [0, 250, false],
  ]);
  assert.deepEqual(loop.getState(), { state: 'RUNNING', frameCount: 6, lastDt: 0 });
  const cancelled = win.peek();
  loop.stop();
  assert.equal(win.size(), 0);
  assert.equal(loop.getState().state, 'STOPPED');
  cancelled(300);
  assert.equal(frames.length, 6);
  loop.start();
  win.fire(600);
  assert.deepEqual(frames.at(-1), [0, 600, false]);
  loop.destroy();
});

test('animation pauses in hidden documents and resets the timestamp on resume', () => {
  const win = rafClock();
  const doc = eventSource({ hidden: true });
  const frames = [];
  const loop = createAnimLoop({ win, doc, onFrame: (...frame) => frames.push(frame) });
  loop.start();
  assert.equal(loop.getState().state, 'PAUSED_HIDDEN');
  assert.equal(win.size(), 0);
  doc.hidden = false;
  doc.emit('visibilitychange');
  assert.equal(loop.getState().state, 'RUNNING');
  win.fire(10);
  win.fire(27);
  doc.hidden = true;
  const stale = win.peek();
  doc.emit('visibilitychange');
  assert.equal(loop.getState().state, 'PAUSED_HIDDEN');
  loop.requestFrame();
  assert.equal(win.size(), 0);
  stale(100);
  assert.equal(frames.length, 2);
  doc.hidden = false;
  doc.emit('visibilitychange');
  win.fire(410);
  assert.deepEqual(frames, [[0, 10, false], [0.017, 27, false], [0, 410, false]]);
  doc.hidden = true;
  win.fire(460);
  assert.equal(loop.getState().state, 'PAUSED_HIDDEN');
  assert.equal(frames.length, 3);
  loop.stop();
  assert.equal(loop.getState().state, 'STOPPED');
  doc.hidden = false;
  doc.emit('visibilitychange');
  assert.equal(win.size(), 0);
  loop.destroy();
});

test('reduced motion uses only requested frames and tears down both modern listeners', () => {
  const win = rafClock();
  const doc = eventSource({ hidden: false });
  const reducedMotion = eventSource({ matches: true });
  const frames = [];
  const loop = createAnimLoop({ win, doc, reducedMotion, onFrame: (...frame) => frames.push(frame) });
  loop.start();
  assert.equal(loop.getState().state, 'REDUCED_STATIC');
  win.fire(20);
  assert.equal(win.size(), 0);
  loop.requestFrame();
  loop.requestFrame();
  assert.equal(win.size(), 1);
  win.fire(400);
  assert.deepEqual(frames, [[0, 20, true], [0, 400, true]]);
  assert.equal(win.size(), 0);
  reducedMotion.matches = false;
  reducedMotion.emit('change');
  assert.equal(loop.getState().state, 'RUNNING');
  win.fire(450);
  assert.deepEqual(frames.at(-1), [0, 450, false]);
  const oldFrame = win.peek();
  reducedMotion.matches = true;
  reducedMotion.emit('change');
  assert.equal(loop.getState().state, 'REDUCED_STATIC');
  assert.equal(win.size(), 1);
  oldFrame(460);
  assert.equal(frames.length, 3);
  doc.hidden = true;
  doc.emit('visibilitychange');
  assert.equal(win.size(), 0);
  loop.requestFrame();
  assert.equal(win.size(), 0);
  doc.hidden = false;
  doc.emit('visibilitychange');
  win.fire(500);
  assert.deepEqual(frames.at(-1), [0, 500, true]);
  loop.requestFrame();
  loop.stop();
  assert.equal(loop.getState().state, 'STOPPED');
  assert.equal(win.size(), 0);
  loop.start();
  const cancelled = win.peek();
  loop.destroy();
  loop.destroy();
  loop.stop();
  loop.start();
  loop.requestFrame();
  cancelled(550);
  assert.equal(win.size(), 0);
  assert.equal(reducedMotion.count('change'), 0);
  assert.equal(doc.count('visibilitychange'), 0);
  assert.deepEqual(loop.getState(), { state: 'DESTROYED', frameCount: 4, lastDt: 0 });
});

test('loop handles legacy matchMedia, callbacks that stop it, and missing browser globals', () => {
  const win = rafClock();
  const reducedMotion = {
    matches: false,
    addListener(fn) { this.listener = fn; },
    removeListener(fn) {
      assert.equal(fn, this.listener);
      this.listener = null;
    },
  };
  const loop = createAnimLoop({ win, reducedMotion, onFrame() { loop.stop(); } });
  loop.start();
  reducedMotion.matches = true;
  reducedMotion.listener();
  assert.equal(loop.getState().state, 'REDUCED_STATIC');
  win.fire(123);
  assert.equal(loop.getState().state, 'STOPPED');
  assert.equal(win.size(), 0);
  loop.destroy();
  assert.equal(reducedMotion.listener, null);
  const noBrowser = createAnimLoop();
  noBrowser.start();
  assert.equal(noBrowser.getState().state, 'RUNNING');
  noBrowser.destroy();
});

test('astrolabe springs between modes, locks, drags, coasts and snaps under reduced motion', () => {
  const sky = createAstrolabeFSM();
  assert.equal(sky.getState().state, 'POLAR_SWEEP');
  assert.deepEqual(sky.getProjectedPoints(), []);
  sky.setViewMode('unsupported');
  assert.equal(sky.getState().viewMode, 'polar');
  sky.toggleViewMode();
  assert.equal(sky.getState().state, 'TRANSITIONING');
  sky.step(0.05);
  assert.ok(sky.getState().pitch > 0 && sky.getState().pitch < 0.98);
  sky.setLockedTarget(target);
  assert.equal(sky.getState().state, 'TRANSITIONING');
  sky.step(2);
  assert.equal(sky.getState().state, 'LOCKED_ON');
  close(sky.getState().pitch, 0.98);
  sky.setLockedTarget(null);
  assert.equal(sky.getState().state, 'GLOBE_3D');
  const yaw = sky.getState().yaw;
  sky.step(0.2);
  assert.ok(sky.getState().yaw > yaw);
  sky.pointerMove(20, 20);
  sky.pointerDown(NaN, 20);
  assert.equal(sky.getState().state, 'GLOBE_3D');
  sky.pointerDown(10, 5);
  assert.equal(sky.getState().state, 'DRAGGING');
  sky.pointerMove(24, 17);
  const dragged = sky.getState();
  assert.ok(dragged.vx > 0 && dragged.vy > 0);
  sky.pointerUp();
  assert.equal(sky.getState().state, 'GLOBE_3D');
  sky.step(0.08);
  const coasting = sky.getState();
  assert.ok(coasting.yaw > dragged.yaw && coasting.pitch > dragged.pitch);
  assert.ok(coasting.vx < dragged.vx && coasting.vy < dragged.vy);
  sky.setViewMode('polar');
  assert.equal(sky.getState().state, 'TRANSITIONING');
  sky.step(0, true);
  assert.equal(sky.getState().state, 'POLAR_SWEEP');
  close(sky.getState().pitch, 0);
  assert.equal(sky.getState().vx, 0);
  assert.equal(sky.getState().vy, 0);
  sky.setLockedTarget(target);
  assert.equal(sky.getState().state, 'LOCKED_ON');
  sky.pointerDown(1, 1);
  assert.equal(sky.getState().state, 'DRAGGING');
  sky.pointerUp();
  assert.equal(sky.getState().state, 'LOCKED_ON');
  sky.setLockedTarget(null);
  assert.equal(sky.getState().state, 'POLAR_SWEEP');
});

test('astrolabe projects real 3D depth, exposes fresh hit coordinates, and paints its instrument marks', () => {
  const sky = createAstrolabeFSM();
  const front = { slug: 'south-at-180', ra_deg: 180, dec_deg: 0, disposition: 'closed' };
  const back = { slug: 'north-at-zero', ra_deg: 0, dec_deg: 0 };
  const invalid = { slug: 'bad', ra_deg: 4, dec_deg: 91 };
  const stars = [front, back, target, invalid, { ra_deg: null, dec_deg: 0 }];
  const polar = canvasMock();
  const options = { colors, targets: stars, selected: target, frameLabel: 'F001/010' };
  sky.setLockedTarget(target);
  sky.step(0, true);
  sky.paint(polar, 320, 250, options);
  const flat = sky.getProjectedPoints();
  assert.equal(flat.length, 3);
  assert.ok(flat.every(point => point.depth === 1 && point.visible));
  close(flat[0].x, 160);
  close(flat[1].x, 160);
  assert.ok(flat[0].y > 125 && flat[1].y < 125);
  flat[0].x = -999;
  assert.equal(sky.getProjectedPoints()[0].x, 160);
  assert.ok(['0°/360°', '90°', '180°', '270°', 'SOURCE', 'SINK', 'F001/010',
    'RA 284.1° DEC +44.2°'].every(label => texts(polar).includes(label)));
  assert.ok(polar.commands.some(command => command.op === 'gradient' && command.stops.length === 3));
  assert.ok(polar.commands.some(command => command.op === 'fill' && command.color === colors.closed));
  assert.ok(polar.commands.some(command => command.op === 'fill' && command.color === colors.t2));
  sky.setViewMode('globe');
  sky.step(0, true);
  const globe = sky.getProjectedPoints();
  close(globe[0].depth, Math.sin(0.98));
  close(globe[1].depth, -Math.sin(0.98));
  assert.equal(globe[0].visible, true);
  assert.equal(globe[1].visible, false);
  const tilted = canvasMock();
  sky.paint(tilted, 320, 250, options);
  assert.ok(tilted.commands.some(command => command.op === 'stroke' && command.dash.join() === '2,4' &&
    command.points.length > 0));
  sky.step(0.15);
  assert.notEqual(sky.getProjectedPoints()[0].x, globe[0].x);
  sky.paint(tilted, 0, 250, options);
  assert.deepEqual(sky.getProjectedPoints(), []);
});

test('radar energizes a target at its right ascension and rim packets decay', () => {
  const sky = createAstrolabeFSM();
  sky.setTelemetry({ targetsPerSec: 1.05 / (2 * Math.PI) });
  const painted = canvasMock();
  const crossing = { ...target, ra_deg: 1.05 * 180 / Math.PI, dec_deg: 10 };
  const paint = () => {
    painted.commands.length = 0;
    sky.paint(painted, 320, 250, { colors, targets: [crossing] });
    return painted.commands.filter(command => command.op === 'stroke' && command.color === colors.t2);
  };
  assert.deepEqual(paint(), []);
  sky.step(1);
  const halo = paint();
  assert.equal(halo.length, 1);
  assert.ok(halo[0].alpha > 0.99);
  sky.triggerStagePulse();
  sky.step(0.15);
  assert.ok(paint()[0].alpha < halo[0].alpha);
  assert.equal(texts(painted).filter(text => text === '◆').length, 7);
  sky.step(1);
  assert.deepEqual(paint(), []);
  assert.ok(!texts(painted).includes('◆'));
  sky.triggerStagePulse();
  sky.step(0, true);
  paint();
  assert.ok(!texts(painted).includes('◆'));
});

test('the sky keeps a pinned reticle during hover and keeps worker beacons out of target hit tests', () => {
  const sky = createAstrolabeFSM();
  const past = { ...target, batch: 'sweep-1000-v7-b14' };
  const current = { ...target, batch: 'sweep-1000-v7-b102', ra_deg: 65 };
  const workers = [
    { lane: 1, stage: 'screen', target: 'TOI-427.01', ra_deg: 150, dec_deg: 20 },
    { lane: 2, stage: 'idle', target: 'TOI-999.01', ra_deg: 190, dec_deg: 25 },
  ];
  sky.setLockedTarget(past);

  for (const mode of ['polar', 'globe']) {
    const ctx = canvasMock();
    sky.setViewMode(mode);
    sky.step(0, true);
    sky.paint(ctx, 320, 280, { colors, targets: [past, current], workers, hovered: current, selectedLane: 1 });
    assert.equal(sky.getState().state, 'LOCKED_ON');
    assert.equal(ctx.commands.filter(command => command.op === 'stroke' && command.dash.join() === '3,4').length, 2);
    for (const {x, y, target} of sky.getProjectedPoints()) assert.equal(sky.pickTarget(x, y), target);
    assert.equal(sky.pickTarget(-100, -100), null);
    assert.equal(ctx.commands.find(command => command.text === 'L1 TOI-427.01')?.color, colors.amber);
    assert.ok(!texts(ctx).includes('L2 TOI-999.01'));
  }

  const overlap = { ...past, batch: current.batch };
  sky.paint(canvasMock(), 320, 280, { colors, targets: [past, overlap] });
  const [{x, y}] = sky.getProjectedPoints();
  assert.equal(sky.pickTarget(x, y), overlap);
});

test('astrolabe sweep integrates measured throughput and the rim spans the processed fraction', () => {
  const sky = createAstrolabeFSM();
  const turn = 2 * Math.PI;
  sky.setTelemetry({ targetsPerSec: 0.05, progress: 0.4, replaySpeed: 5, playing: true });
  close(sky.getState().sweepRate, turn * 0.25);
  sky.step(1);
  close(sky.getState().sweepRad, turn * 0.25);
  sky.setTelemetry({ targetsPerSec: 0.1, progress: 0.4, replaySpeed: 5, playing: false });
  sky.step(2);
  close(sky.getState().sweepRad, turn * 0.45);
  sky.step(2, true);
  close(sky.getState().sweepRad, turn * 0.45);

  const captureRim = () => {
    const ctx = canvasMock();
    sky.paint(ctx, 320, 250, { colors });
    return ctx.commands.filter(command => isArc(command, 'stroke', 125 * 0.79 - 5 + 13));
  };
  const [track, progress] = captureRim();
  assert.equal(progress.color, colors.mint);
  const [, , , , start, end] = progress.points[0];
  const [, , , , trackStart, trackEnd] = track.points[0];
  close(end, trackEnd);
  close((end - start) / (trackEnd - trackStart), 0.4);
  sky.setTelemetry({ targetsPerSec: 0, progress: 0 });
  sky.step(1);
  close(sky.getState().sweepRad, turn * 0.45);
  assert.deepEqual(captureRim(), [track]);
});

test('astrolabe zooms smoothly in both 2D radar and 3D globe modes and resetView restores home', () => {
  const sky = createAstrolabeFSM();
  const sample = { ...target, ra_deg: 60, dec_deg: 20 };
  for (const mode of ['polar', 'globe']) {
    sky.setViewMode(mode);
    sky.resetView();
    sky.step(0, true);
    sky.paint(canvasMock(), 320, 280, { colors, targets: [sample] });
    const [basePt] = sky.getProjectedPoints();
    const baseDist = Math.hypot(basePt.x - 160, basePt.y - 140);

    sky.zoomBy(2);
    sky.step(0, true);
    assert.equal(sky.getState().zoom, 2);
    sky.paint(canvasMock(), 320, 280, { colors, targets: [sample] });
    const [zoomedPt] = sky.getProjectedPoints();
    const zoomedDist = Math.hypot(zoomedPt.x - 160, zoomedPt.y - 140);
    close(zoomedDist, baseDist * 2, 0.5);
    assert.equal(sky.pickTarget(zoomedPt.x, zoomedPt.y), sample);

    sky.setZoom(99);
    sky.step(0, true);
    assert.equal(sky.getState().zoom, 4.5);
    sky.setZoom(0.1);
    sky.step(0, true);
    assert.equal(sky.getState().zoom, 1);
  }

  sky.setViewMode('globe');
  sky.pointerDown(160, 140);
  sky.pointerMove(210, 110);
  sky.pointerUp();
  sky.setZoom(2.5);
  sky.step(0, true);
  assert.notEqual(sky.getState().yaw, 0);
  assert.equal(sky.getState().zoom, 2.5);

  sky.resetView();
  sky.step(0, true);
  assert.equal(sky.getState().yaw, 0);
  assert.equal(sky.getState().zoom, 1);
  assert.equal(sky.getState().goalZoom, 1);
});

const hotTarget = { ...target, slug: 'toi-hot', tic: 12423815, tmag: 6.5 };
const coolTarget = { ...target, slug: 'toi-cool', tic: 12423816, tmag: 14 };

test('visual star profiles are deterministic and vary by magnitude, temperature and host identity', () => {
  const examples = [
    [hotTarget, 'A/F', '#d8ebff', '#7eb8ff'],
    [{ tic: 12423817, tmag: 9.5 }, 'G', '#fff2cc', '#f2b955'],
    [{ tic: 12423818, tmag: 11.5 }, 'K', '#ffd49b', '#e27b3a'],
    [coolTarget, 'M', '#ffaf86', '#c9412d'],
  ];
  const profiles = examples.map(([host, spectralClass, coreColor, limbColor]) => {
    const star = deriveStarProfile(host);
    assert.deepEqual(star, deriveStarProfile({ ...host }));
    assert.equal(star.spectralClass, spectralClass);
    assert.equal(star.coreColor, coreColor);
    assert.equal(star.limbColor, limbColor);
    assert.equal(star.coronaColor, limbColor);
    assert.ok(star.radiusScale >= 0.76 && star.radiusScale <= 1.16);
    assert.ok(star.limbPower >= 0.55 && star.limbPower <= 1.15);
    assert.ok(star.spots.length <= 4);
    return star;
  });
  assert.equal(new Set(profiles.map(star => star.midColor)).size, 4);
  for (let i = 1; i < profiles.length; i++) {
    assert.ok(profiles[i].radiusScale < profiles[i - 1].radiusScale);
    assert.ok(profiles[i].limbPower > profiles[i - 1].limbPower);
  }
  const [hot, solar, amber, cool] = profiles;
  assert.deepEqual(hot.spots, []);
  assert.ok(solar.spots.length > 0);
  assert.ok(cool.spots.length >= 2);
  assert.ok(solar.spots[0].darkness < amber.spots[0].darkness);
  assert.ok(amber.spots[0].darkness < cool.spots[0].darkness);
  assert.notDeepEqual(cool.spots, deriveStarProfile({ ...coolTarget, tic: 12423819 }).spots);
  assert.deepEqual(cool, deriveStarProfile({ ...coolTarget, slug: 'same-host', depth_ppm: 200 }));
  assert.equal(deriveStarProfile({ ...hotTarget, teff_k: 3300 }).spectralClass, 'M');
  assert.notDeepEqual(deriveStarProfile({ name: 'First host' }), deriveStarProfile({ name: 'Second host' }));
});

test('transit exposes the active star and updates it on selection and metadata changes', () => {
  const transit = createTransitFSM();
  assert.equal(transit.getState().star, null);
  transit.setTarget(hotTarget);
  assert.deepEqual(transit.getState().star, deriveStarProfile(hotTarget));
  transit.step(0, true);
  transit.step(1);
  close(transit.getState().yaw, transit.getState().star.rotationSpeed);
  transit.setTarget(coolTarget);
  assert.deepEqual(transit.getState().star, deriveStarProfile(coolTarget));
  transit.step(0.2);
  const { morph } = transit.getState();
  const refreshed = { ...coolTarget, teff_k: 4500 };
  transit.setTarget(refreshed);
  assert.deepEqual(transit.getState().star, deriveStarProfile(refreshed));
  close(transit.getState().morph, morph);
  transit.setTarget(null);
  assert.equal(transit.getState().star, null);
});

test('transit morphs in 450 ms, cycles through all phases and restarts on a distinct target', () => {
  const transit = createTransitFSM();
  assert.deepEqual(transit.getState(), {
    state: 'IDLE_RINGED_ORBIT', renderMode: 'hybrid', phase: 0, morph: 1,
    yaw: 0, tilt: 23.5 * Math.PI / 180, star: null, certainty: null, fluxNorm: 1,
  });
  transit.setTarget(target);
  assert.equal(transit.getState().state, 'TARGET_MORPH');
  transit.step(0.225);
  close(transit.getState().morph, 0.5);
  transit.setTarget({ ...target });
  assert.equal(transit.getState().morph, 0.5);
  transit.step(0.224);
  assert.equal(transit.getState().state, 'TARGET_MORPH');
  transit.step(0.001);
  assert.equal(transit.getState().state, 'TRANSIT_INGRESS');
  close(transit.getState().fluxNorm, 1);
  const states = [transit.getState().state];
  for (let i = 0; i < 561; i++) {
    transit.step(0.01);
    const { state } = transit.getState();
    if (state !== states.at(-1)) states.push(state);
  }
  assert.deepEqual(states, ['TRANSIT_INGRESS', 'TRANSIT_MID', 'TRANSIT_EGRESS', 'TRANSIT_OUT', 'TRANSIT_INGRESS']);
  transit.setTarget({ ...target, batch: 'b2', depth_ppm: 625 });
  assert.equal(transit.getState().state, 'TARGET_MORPH');
  transit.step(1, true);
  assert.equal(transit.getState().state, 'TRANSIT_MID');
  close(transit.getState().phase, 0.5);
  close(transit.getState().fluxNorm, 0.999375);
  const paused = transit.getState();
  transit.step(45, true);
  assert.deepEqual(transit.getState(), paused);
  transit.step(0.1);
  assert.ok(transit.getState().phase > 0.5);
  transit.setTarget(null);
  assert.equal(transit.getState().state, 'IDLE_RINGED_ORBIT');
  assert.equal(transit.getState().fluxNorm, 1);
});

test('transit modes cycle and drag gives damped inertia with deterministic reduced motion', () => {
  const transit = createTransitFSM();
  for (const mode of ['ascii', 'stipple', 'hybrid']) {
    transit.cycleRenderMode();
    assert.equal(transit.getState().renderMode, mode);
  }
  transit.setRenderMode('stipple');
  transit.setRenderMode('wire');
  assert.equal(transit.getState().renderMode, 'stipple');
  transit.pointerMove(15, 5);
  assert.equal(transit.getState().yaw, 0);
  transit.pointerDown(1, 1);
  transit.pointerMove(14, 12);
  const dragging = transit.getState();
  assert.ok(dragging.yaw > 0 && dragging.tilt > 0.41);
  transit.pointerUp();
  transit.step(0.1);
  const first = transit.getState();
  transit.step(0.1);
  const second = transit.getState();
  assert.ok(first.yaw > dragging.yaw && first.tilt > dragging.tilt);
  assert.ok(first.yaw - dragging.yaw > second.yaw - first.yaw);
  assert.ok(first.tilt - dragging.tilt > second.tilt - first.tilt);
  transit.step(0.1, true);
  assert.deepEqual(transit.getState(), second);
});

test('transit flux tracks overlap and is symmetric about the measured central depth', () => {
  const transit = createTransitFSM();
  transit.setTarget(target);
  transit.step(0.45);
  const ingress = transit.getState().phase;
  transit.step((0.22 - ingress) * 5.6);
  const ingressFlux = transit.getState().fluxNorm;
  assert.equal(transit.getState().state, 'TRANSIT_INGRESS');
  assert.ok(ingressFlux < 1 && ingressFlux > 0.99);
  transit.step(0.28 * 5.6);
  close(transit.getState().phase, 0.5);
  close(transit.getState().fluxNorm, 0.99);
  transit.step(0.28 * 5.6);
  assert.equal(transit.getState().state, 'TRANSIT_EGRESS');
  close(transit.getState().fluxNorm, ingressFlux);
  transit.step(0.1 * 5.6);
  assert.equal(transit.getState().state, 'TRANSIT_OUT');
  close(transit.getState().fluxNorm, 1);
});

test('transit paints an 8×8 ordered stipple, sparse ASCII and colored hybrid at HiDPI', () => {
  const transit = createTransitFSM();
  const renders = new Map();
  for (const mode of ['hybrid', 'ascii', 'stipple']) {
    transit.setRenderMode(mode);
    const ctx = canvasMock({ dpr: 1.5 });
    transit.paint(ctx, 320, 240, { colors });
    renders.set(mode, ctx);
  }
  const hybrid = renders.get('hybrid');
  assert.ok(texts(hybrid).includes('INCL 23.5°'));
  assert.ok(texts(hybrid).includes('RING ALBEDO'));
  assert.ok(texts(hybrid).some(text => /^PHASE \d{3}°$/.test(text)));
  assert.ok(hybrid.commands.some(command => command.op === 'rect' && command.color === colors.cyan));
  const ascii = renders.get('ascii');
  const asciiGlyphs = ascii.commands.filter(command => command.op === 'label' && command.font.startsWith('8px'));
  assert.ok(asciiGlyphs.length > 200);
  assert.ok(asciiGlyphs.every(command => '.,:;-~=+*#%@'.includes(command.text)));
  assert.ok(new Set(asciiGlyphs.map(command => command.color)).size >= 3);
  const stipple = renders.get('stipple');
  assert.deepEqual(texts(stipple), []);
  const pixels = stipple.commands.filter(command => command.op === 'rect' && command.args[2] === 2);
  assert.ok(pixels.length > 800);
  assert.ok(pixels.every(command => command.color === colors.ink &&
    command.args.every(value => Number.isInteger(value * 1.5))));
  assert.ok(pixels.some(command => Math.abs(command.args[0] - 160) > 80), 'ring extends beyond the sphere');
  transit.step(0.4);
  const rotated = canvasMock({ dpr: 1.5 });
  transit.paint(rotated, 320, 240, { colors });
  assert.notDeepEqual(rotated.commands, stipple.commands);
});

const rasterGlyph = command => command.op === 'label' && /^[\u2801-\u28ff▀▄▌▐█]$/u.test(command.text);

const stellarMarks = (ctx, star) => ctx.commands.filter(command =>
  (command.op === 'rect' || rasterGlyph(command)) &&
  (command.color?.startsWith?.('rgb(') || [star.coreColor, star.midColor, star.limbColor].includes(command.color)));

for (const mode of ['hybrid', 'ascii', 'stipple']) {
  test(`transit ${mode} renders hot and cool hosts with distinct spectral colors and radii`, () => {
    const transit = createTransitFSM();
    transit.setRenderMode(mode);
    const render = host => {
      transit.setTarget(host);
      transit.step(0, true);
      const { star, fluxNorm } = transit.getState();
      close(fluxNorm, 0.99);
      const ctx = canvasMock({ dpr: 1.5 });
      transit.paint(ctx, 320, 240, { colors });
      const halo = ctx.commands.find(command => command.op === 'gradient');
      const radius = halo.args[2];
      close(radius, 240 * 0.68 * 0.42 * star.radiusScale);
      assert.equal(halo.stops[0][1], `${star.coronaColor}55`);
      close(halo.args[5] / radius, 1.10 + 0.34 * star.coronaIntensity);
      const silhouette = ctx.commands.find(command => command.color === colors.bg && isArc(command, 'fill'));
      close(silhouette.points[0][3], radius * 0.1);

      const marks = stellarMarks(ctx, star);
      const inks = new Set(marks.map(command => command.color));
      assert.ok(inks.has(star.coreColor) && inks.has(star.midColor) && inks.has(star.limbColor));
      assert.ok(inks.size > 8);
      assert.equal(marks.some(rasterGlyph), mode !== 'stipple');
      assert.equal(marks.some(command => command.op === 'rect'), mode !== 'ascii');
      const rightEdge = Math.max(...marks.map(command => command.x ?? command.args[0]));
      close(rightEdge, halo.args[0] + radius, 8);
      return { radius, inks, rightEdge };
    };
    const hot = render(hotTarget);
    const cool = render(coolTarget);
    assert.ok(hot.radius > cool.radius);
    assert.ok(hot.rightEdge > cool.rightEdge);
    assert.ok([...hot.inks].every(color => !cool.inks.has(color)));
  });
}

test('stellar granulation animates glyph masks and Bayer pixels while the view holds its angle', () => {
  const transit = createTransitFSM();
  transit.setTarget({ ...hotTarget, depth_ppm: null });
  transit.step(0, true);
  transit.pointerDown(0, 0);
  const { star, yaw } = transit.getState();
  const render = () => ['ascii', 'stipple'].map(mode => {
    transit.setRenderMode(mode);
    const ctx = canvasMock();
    transit.paint(ctx, 320, 240, { colors });
    return stellarMarks(ctx, star).map(command => command.args ?? [command.x, command.y, command.text]);
  });
  const before = render();
  transit.step(2);
  close(transit.getState().yaw, yaw);
  const during = render();
  assert.notDeepEqual(during[0], before[0], 'ASCII masks evolve');
  assert.notDeepEqual(during[1], before[1], 'Bayer pixels evolve');
  transit.step(2, true);
  assert.deepEqual(render(), during);
});

test('rotating starspots reduce local glyph and stipple density as they cross the disk', () => {
  const transit = createTransitFSM();
  transit.setTarget({ ...coolTarget, depth_ppm: null });
  transit.step(0, true);
  const { star, tilt } = transit.getState();
  const [{ lat, lon, radius: spotRadius }] = star.spots;
  const diskRadius = 240 * 0.68 * 0.42 * star.radiusScale;
  const spotX = 160 + diskRadius * Math.cos(lat) * Math.sin(lon);
  const spotY = 240 * 0.68 * 0.49 + diskRadius *
    (Math.sin(lat) * Math.cos(tilt) - Math.cos(lat) * Math.cos(lon) * Math.sin(tilt));
  const modes = ['ascii', 'stipple'];
  const render = mode => {
    transit.setRenderMode(mode);
    const ctx = canvasMock();
    transit.paint(ctx, 320, 240, { colors });
    let density = 0;
    for (const mark of stellarMarks(ctx, star)) {
      const [x, y] = mark.args ? [mark.args[0] + 1, mark.args[1] + 1] : [mark.x, mark.y];
      if (Math.hypot(x - spotX, y - spotY) > diskRadius * spotRadius * 0.6) continue;
      if (mark.op === 'rect') density++;
      else if (mark.text === '█') density += 8;
      else if ('▀▄▌▐'.includes(mark.text)) density += 4;
      else density += (mark.text.charCodeAt(0) - 0x2800).toString(2).replaceAll('0', '').length;
    }
    return density;
  };
  const covered = modes.map(render);
  transit.step(5);
  modes.forEach((mode, i) => {
    const uncovered = render(mode);
    assert.ok(uncovered > 0 && uncovered > covered[i] * 1.4,
      `${mode} density increased from ${covered[i]} to ${uncovered} as the spot rotated away`);
  });
});

test('transit target morph retains both stellar colors and supports a preview-only host', () => {
  const transit = createTransitFSM();
  const renderHalos = options => {
    const ctx = canvasMock();
    transit.paint(ctx, 320, 240, { colors, ...options });
    return ctx.commands.filter(command => command.op === 'gradient').map(command => command.stops[0][1]);
  };
  const hot = `${deriveStarProfile(hotTarget).coronaColor}55`;
  const cool = `${deriveStarProfile(coolTarget).coronaColor}55`;
  assert.deepEqual(renderHalos({ target: coolTarget }), [cool]);
  assert.equal(transit.getState().star, null);
  transit.setTarget(hotTarget);
  transit.step(0.45);
  transit.setTarget(coolTarget);
  transit.step(0.225);
  assert.deepEqual(renderHalos(), [hot, cool]);
  transit.step(0.225);
  assert.deepEqual(renderHalos(), [cool]);
});

test('transit Braille uses varied stellar masks beneath the indicative companion', () => {
  const transit = createTransitFSM();
  transit.setRenderMode('ascii');
  const render = depth_ppm => {
    transit.setTarget({ ...target, depth_ppm });
    transit.step(0, true);
    const ctx = canvasMock();
    transit.paint(ctx, 320, 240, { colors });
    return ctx.commands;
  };
  const covered = render(500_000);
  const bare = render(null);
  const stellar = covered.filter(command => rasterGlyph(command) && command.y < 0.68 * 240);
  assert.ok(stellar.length > 100);
  assert.ok(new Set(stellar.map(command => command.text)).size > 12);
  assert.ok(stellar.some(command => '▀▄▌▐█'.includes(command.text)));
  const halo = covered.find(command => command.color === colors.cyan && isArc(command, 'stroke'));
  assert.deepEqual(halo.dash, [2, 2]);
  assert.equal(halo.alpha, 0.68);
  const centralChord = command => Math.abs(command.x - 160) < 14 && command.y >= 86 && command.y <= 102;
  const bareChord = bare.filter(command => rasterGlyph(command) && centralChord(command));
  assert.ok(bareChord.length > 0);
  assert.deepEqual(stellar.filter(centralChord), bareChord);
  const trail = covered.filter(command => rasterGlyph(command) && command.y > 185 && command.color === colors.mint);
  assert.ok(trail.length > 8);
  assert.ok(new Set(trail.map(command => command.y)).size > 1);
});

test('astrolabe uses Braille ticks with separate foreground and rear globe tones', () => {
  const sky = createAstrolabeFSM();
  sky.setViewMode('globe');
  sky.step(0, true);
  const ctx = canvasMock();
  sky.paint(ctx, 320, 250, { colors });
  const ticks = ctx.commands.filter(rasterGlyph);
  assert.ok(ticks.length > 40);
  assert.ok(ticks.some(command => command.color === colors.grid));
  assert.ok(ticks.some(command => command.color === colors.muted));
  assert.ok(ticks.every(command => command.alpha === 0.34));
});

test('planet radius follows square-root depth clamps and cursor shares planet phase', () => {
  const width = 320;
  const height = 240;
  const starRadius = Math.min(height * 0.68 * 0.42, width * 0.255) * deriveStarProfile(target).radiusScale;
  const transit = createTransitFSM();
  const paint = () => {
    const ctx = canvasMock();
    transit.paint(ctx, width, height, { colors });
    return ctx;
  };
  for (const [ppm, ratio] of [[2500, 0.05], [100, 0.04], [500_000, 0.55]]) {
    transit.setTarget({ ...target, depth_ppm: ppm });
    transit.step(0, true);
    const ctx = paint();
    const silhouette = ctx.commands.find(command => command.color === colors.bg && isArc(command, 'fill'));
    close(silhouette.points[0][3], starRadius * ratio);
    close(silhouette.points[0][1], width / 2);
    assert.ok(texts(ctx).includes(`TESS DEPTH ${ppm} ppm`));
    assert.ok(texts(ctx).includes('MID-TRANSIT'));
    assert.ok(texts(ctx).includes('1.000'));
  }
  transit.setTarget(target);
  transit.step(0, true);
  const center = paint();
  transit.step(0.38);
  const offset = paint();
  const phase = transit.getState().phase;
  const findDisk = ctx => ctx.commands.find(command => command.color === colors.bg && isArc(command, 'fill')).points[0];
  const findCursor = ctx => ctx.commands.find(command => isArc(command, 'fill', 2.6)).points[0];
  assert.ok(findDisk(offset)[1] > findDisk(center)[1]);
  close(findCursor(offset)[1], 43 + phase * (310 - 43));
  assert.ok(findCursor(offset)[2] < findCursor(center)[2]);
});

test('transit with missing or nonpositive depth paints a chord and flat baseline', () => {
  const transit = createTransitFSM();
  for (const depth_ppm of [null, 0, -100, NaN, Infinity]) {
    transit.setTarget({ ...target, depth_ppm });
    transit.step(0, true);
    assert.equal(transit.getState().fluxNorm, 1);
    const ctx = canvasMock();
    transit.paint(ctx, 320, 240, { colors });
    assert.ok(texts(ctx).includes('ILLUSTRATIVE CHORD'));
    assert.ok(texts(ctx).includes('DEPTH UNAVAILABLE'));
    assert.ok(!ctx.commands.some(command => command.color === colors.bg && isArc(command, 'fill')));
    const plot = ctx.commands.find(command => command.op === 'stroke' && command.points.length === 101);
    assert.equal(new Set(plot.points.map(([, , y]) => y)).size, 1);
  }
});

test('Transitus Lucis keeps rejected and ungraded targets host-only and draws a faint search chord for T0', () => {
  const transit = createTransitFSM();
  for (const [metadata, state, label] of [
    [{ tier: 'closed', disposition: 'confirmed' }, 'rejected', 'Closed · no companion modeled'],
    [{ tier: 'T4', disposition: 'Rejected_artifact' }, 'rejected', 'Closed · no companion modeled'],
    [{ tier: 'T3', disposition: 'False positive' }, 'rejected', 'Closed · no companion modeled'],
    [{ tier: 'T2', disposition: 'FP' }, 'rejected', 'Closed · no companion modeled'],
    [{ tier: 'incomplete' }, 'rejected', 'Incomplete · no companion modeled'],
    [{ tier: 'T3', disposition: 'Incomplete coverage' }, 'rejected', 'Incomplete · no companion modeled'],
    [{ tier: 'T0', disposition: 'verified' }, 'null', 'T0 null · no companion modeled'],
    [{ disposition: 'no detection' }, 'null', 'T0 null · no companion modeled'],
    [{}, 'none', 'Evidence unavailable · no companion modeled'],
  ]) {
    const before = state === 'null' ? { ...target, slug: 'previous-target' } : target;
    transit.setTarget({ ...before, tier: 'T4' });
    transit.step(0, true);
    // Exercise both evidence refreshes and target switches with a positive residual.
    transit.setTarget({ ...target, tier: undefined, ...metadata });
    const { certainty, fluxNorm } = transit.getState();
    assert.deepEqual([certainty.state, certainty.showCompanion, certainty.showOrbit, certainty.opacity, certainty.label],
      [state, false, false, 0, label]);
    assert.equal(fluxNorm, 1);
    for (const mode of ['hybrid', 'ascii', 'stipple']) {
      transit.setRenderMode(mode);
      const ctx = canvasMock();
      transit.paint(ctx, 320, 240, { colors });
      assert.ok(ctx.commands.some(command => command.op === 'gradient'));
      assert.ok(stellarMarks(ctx, transit.getState().star).length > 0);
      assert.ok(!ctx.commands.some(command => (isArc(command, 'fill') && command.color === colors.bg) ||
        (isArc(command, 'stroke') && command.color === colors.cyan)));
      const chords = ctx.commands.filter(command => command.op === 'stroke' && command.dash.length);
      assert.deepEqual(chords.map(command => [command.dash, command.alpha]), state === 'null' ? [[[3, 5], 0.18]] : []);
      const plot = ctx.commands.filter(command => command.op === 'stroke' && command.points[0]?.[2] >= 240 * 0.68);
      assert.deepEqual(plot.map(command => command.points.length), [2, 2]);
      assert.ok(plot.every(command => command.points.every(point => point[2] === command.points[0][2])));
      assert.ok(texts(ctx).includes('FLAT BASELINE'));
      assert.ok(!texts(ctx).includes('MID-TRANSIT'));
    }
  }
});

test('Transitus Lucis increases companion opacity from a T1 outline to a T4 disk', () => {
  const transit = createTransitFSM();
  const grades = [
    [{ tier: 'T1' }, 'potential', 'Potential companion', 0.36],
    [{ tier: 'T2' }, 'indicative', 'Indicative companion', 0.68],
    [{ tier: 'T3' }, 'strong', 'Strong candidate (T3)', 0.88],
    [{ tier: 'T4' }, 'certain', 'Certain companion', 1],
    [{ disposition: 'confirmed planet' }, 'certain', 'Certain companion', 1],
    [{ disposition: 'established' }, 'certain', 'Certain companion', 1],
    [{ disposition: 'Verified' }, 'certain', 'Certain companion', 1],
    [{ disposition: 'CP' }, 'certain', 'Certain companion', 1],
  ];
  for (const [metadata, state, label, opacity] of grades) {
    const row = { ...target, tier: undefined, ...metadata };
    transit.setTarget(row);
    transit.step(0, true);
    const certainty = companionCertaintyFor(row);
    const outline = state === 'potential';
    const dashed = outline || state === 'indicative';
    assert.equal(transit.getState().certainty, certainty);
    assert.deepEqual([certainty.state, certainty.showCompanion, certainty.showOrbit, certainty.opacity,
      certainty.outlineOnly, certainty.label], [state, true, true, opacity, outline, label]);
    const ctx = canvasMock();
    transit.paint(ctx, 320, 240, { colors });
    const disk = ctx.commands.find(command => isArc(command, 'fill') && command.color === colors.bg);
    assert.equal(disk?.alpha, outline ? undefined : opacity);
    const rim = ctx.commands.find(command => isArc(command, 'stroke') && command.color === colors.cyan);
    assert.equal(rim.alpha, outline ? 0.42 : opacity);
    assert.deepEqual(rim.dash, dashed ? [2, 2] : []);
    close(rim.points[0][5] - rim.points[0][4], dashed ? 2 * Math.PI : 1.64);
    const chord = ctx.commands.find(command => command.op === 'stroke' && command.alpha === certainty.orbitOpacity);
    assert.deepEqual(chord.dash, dashed ? [3, 5] : []);
  }
});

test('bus handles heartbeat gaps, stage changes, explicit bursts, completions and focus', () => {
  const bus = createBusFSM();
  const worker = { lane: 0, stage: 'fetch', target: 'toi-test' };
  assert.equal(bus.getState().state, 'WAITING_TELEMETRY');
  bus.triggerBurst();
  assert.equal(bus.getState().state, 'WAITING_TELEMETRY');
  bus.updateWorkers([worker], null, 4);
  assert.equal(bus.getState().state, 'ACTIVE_STREAM');
  bus.updateWorkers([{ ...worker, stage: 'screen' }], 0, 4);
  assert.equal(bus.getState().state, 'STAGE_TRANSITION_BURST');
  bus.step(0.699);
  assert.equal(bus.getState().state, 'STAGE_TRANSITION_BURST');
  bus.step(0.001);
  assert.equal(bus.getState().state, 'LANE_FOCUSED');
  bus.updateWorkers([{ ...worker, stage: 'screen' }], null, 4);
  assert.equal(bus.getState().state, 'ACTIVE_STREAM');
  bus.updateWorkers([{ ...worker, stage: 'screen' }], 9, 5);
  assert.equal(bus.getState().state, 'STAGE_TRANSITION_BURST');
  bus.step(0, true);
  assert.equal(bus.getState().state, 'ACTIVE_STREAM');
  bus.updateWorkers([{ ...worker, stage: 'screen' }], null, 3);
  assert.equal(bus.getState().state, 'ACTIVE_STREAM');
  bus.triggerBurst();
  assert.equal(bus.getState().state, 'STAGE_TRANSITION_BURST');
  bus.step(0.7);
  assert.equal(bus.getState().state, 'ACTIVE_STREAM');
  bus.updateWorkers([worker], 0, 3);
  assert.equal(bus.getState().state, 'STAGE_TRANSITION_BURST');
  bus.updateWorkers([], 0, 3);
  const { state, selectedLane, batchCount, burst } = bus.getState();
  assert.deepEqual({ state, selectedLane, batchCount, burst },
    { state: 'WAITING_TELEMETRY', selectedLane: 0, batchCount: 3, burst: 0 });
  bus.updateWorkers([worker], 0, 3);
  assert.equal(bus.getState().state, 'LANE_FOCUSED');
  bus.updateWorkers([], null, 3);
  assert.equal(bus.getState().state, 'WAITING_TELEMETRY');
});

test('bus paints outlined lanes, real stage registers and focused traces, and caches base dots', () => {
  const bus = createBusFSM();
  const workers = [
    { lane: 0, stage: 'null', target: 'recorded-A' },
    { lane: 1, stage: 'fetch', target: 'recorded-B' },
    { lane: 2, stage: 'idle' },
  ];
  const registers = top => Array.from({ length: 5 }, (_, i) => ({ x: 65 + i * 50, y: top, width: 22, height: 4 }));
  const lanesRects = new Map(workers.map(({ lane }) => [lane, {
    rect: { left: 3, top: 5 + lane * 50, right: 333, bottom: 45 + lane * 50 },
    registerRects: registers(30 + lane * 50),
  }]));
  const offscreens = [];
  const ownerDocument = {
    createElement(tag) {
      assert.equal(tag, 'canvas');
      const offscreen = { getContext: () => canvasMock() };
      offscreens.push(offscreen);
      return offscreen;
    },
  };
  const ctx = canvasMock({ dpr: 2, ownerDocument });
  bus.updateWorkers(workers, 0, 2);
  bus.paint(ctx, 340, 160, { colors, lanesRects });
  assert.equal(offscreens.length, 1);
  assert.equal(offscreens[0].width, 680);
  assert.equal(offscreens[0].height, 320);
  assert.ok(ctx.commands.some(command => command.op === 'image' && command.canvas === offscreens[0]));
  assert.equal(texts(ctx).filter(text => text.startsWith('╔')).length, 3);
  assert.equal(texts(ctx).filter(text => text.startsWith('╚')).length, 3);
  assert.ok(texts(ctx).includes('║'));
  assert.ok(texts(ctx).includes('──◈──▶'));
  assert.ok(texts(ctx).includes('▪▫▪'));
  const conduits = ctx.commands.filter(command => command.op === 'stroke' && command.color === colors.mint);
  assert.deepEqual(conduits.map(command => command.width), [2, 1]);
  assert.deepEqual(conduits.map(command => command.points.at(-1)[1]), [187, 87]);
  assert.ok(conduits[0].alpha > conduits[1].alpha);
  const registersAtThirdStage = ctx.commands.filter(command => command.op === 'rect' && command.args[0] === 165);
  assert.ok(registersAtThirdStage.some(command => command.args[1] === 30 && command.color === colors.mint));
  assert.ok(registersAtThirdStage.some(command => command.args[1] === 80 && command.color === colors.grid));
  ctx.commands.length = 0;
  bus.triggerBurst();
  bus.step(0.17);
  bus.paint(ctx, 340, 160, { colors, lanesRects });
  assert.equal(offscreens.length, 1);
  const firstRegister = ctx.commands.find(command => command.op === 'rect' && command.args[0] === 65 && command.args[1] === 28);
  const secondRegister = ctx.commands.find(command => command.op === 'rect' && command.args[0] === 115 && command.args[1] === 28);
  assert.equal(firstRegister.color, colors.mint);
  assert.equal(secondRegister.color, colors.amber);
  bus.paint(ctx, 341, 160, { colors, lanesRects });
  assert.equal(offscreens.length, 2);
});

test('empty bus interpolates tier loads across five columns and advances its cursor at measured throughput', () => {
  const bus = createBusFSM();
  const metrics = {
    tierTotals: { T0: 705, T1: 31, T2: 251, T3: 0, closed: 24, incomplete: 49 },
    batches: [
      { counts: { T0: 12, T2: 8 }, elapsed_s: 100 },
      { counts: { T0: 5, T3: 3, incomplete: 2 }, elapsed_s: 50 },
      { counts: { T1: 9 }, elapsed_s: 0 },
    ],
    processed: 1011, goal: 2000, replaySpeed: 5, playing: true,
  };
  bus.updateWorkers([], null, 3, metrics);
  const complete = 1011 / 1060;
  assert.deepEqual(bus.getState().stageLoads, [1011 / 2000, complete, complete, 282 / 1060, complete]);
  close(bus.getState().targetsPerSec, 0.2);
  const render = () => {
    const ctx = canvasMock();
    bus.paint(ctx, 300, 100, { colors });
    assert.deepEqual(texts(ctx), []);
    const grid = ctx.commands.filter(command => command.op === 'stroke' && command.color === colors.grid);
    const bars = ctx.commands.filter(command => command.op === 'rect' && command.color === colors.amber);
    assert.equal(grid.length, 5);
    assert.equal(bars.length, 5);
    const trace = ctx.commands.find(command => command.op === 'stroke' && command.color === colors.mint);
    for (const [stage, load] of bus.getState().stageLoads.entries()) {
      const [x, y, width, height] = bars[stage].args;
      close(height, 46 * load);
      close(x + width / 2, grid[stage].points[0][1]);
      const [, traceX, traceY] = trace.points[8 + stage * 16];
      close(traceX, x + width / 2);
      close(traceY, y);
    }
    const cursor = ctx.commands.find(command => isArc(command, 'fill'));
    return { trace, cursor };
  };
  const first = render();
  bus.step(0.4);
  const next = render();
  assert.deepEqual(next.trace, first.trace);
  close(next.cursor.points[0][1] - first.cursor.points[0][1], 300 * 0.82 * 0.4);
  bus.step(2, true);
  assert.deepEqual(render(), next);

  bus.updateWorkers([], null, 1, { batches: [{ counts: { T0: 7, T2: 3, incomplete: 2 }, elapsed_s: 240 }] });
  assert.deepEqual(bus.getState().stageLoads, [1, 10 / 12, 10 / 12, 3 / 12, 10 / 12]);
  close(bus.getState().targetsPerSec, 0.05);
  const updated = render();
  assert.notDeepEqual(updated.trace, first.trace);
  bus.step(2);
  close(render().cursor.points[0][1] - updated.cursor.points[0][1], 300 * 0.82 * 0.1);
  bus.updateWorkers([], null, 0, { batches: [] });
  close(bus.getState().targetsPerSec, 0.025);
});

test('active bus fills completed stages and estimates current fill from time in stage', () => {
  const bus = createBusFSM();
  const worker = { lane: 0, stage: 'screen', target: 'recorded-A' };
  const metrics = { batches: [{ counts: { T0: 8 }, elapsed_s: 160 }], goal: 100 };
  function paint() {
    const ctx = canvasMock();
    bus.paint(ctx, 340, 60, { colors });
    const fills = ctx.commands.filter(command => command.op === 'rect' && command.alpha === 0.88)
      .map(command => command.args[2]);
    const packet = ctx.commands.find(command => command.text === '──◈──▶');
    return { fractions: fills.map(width => width / (332 * 0.78 / 5 * 0.7)), packet };
  }
  bus.updateWorkers([worker], null, 1, metrics);
  close(bus.getState().stageLoads[0], 0.15);
  const initial = paint();
  close(initial.fractions[0], 1);
  close(initial.fractions[1], 0.08);
  bus.step(1);
  const progressing = paint();
  close(progressing.fractions[1], 0.25);
  assert.ok(progressing.packet.x > initial.packet.x);
  bus.updateWorkers([{ ...worker }], null, 1, { batches: [{ counts: { T0: 8 }, elapsed_s: 80 }] });
  close(paint().fractions[1], 0.5);
  bus.step(1);
  close(paint().fractions[1], 0.98);
  bus.updateWorkers([{ ...worker, stage: 'null' }], null, 1);
  const moved = paint();
  close(moved.fractions[1], 1);
  close(moved.fractions[2], 0.08);
  bus.step(1);
  bus.updateWorkers([{ ...worker, stage: 'null', target: 'recorded-B' }], null, 1);
  close(paint().fractions[2], 0.08);
});

test('triage worker registers light in gate order with cyan traces and gold badges', () => {
  const bus = createBusFSM();
  const worker = { lane: 2, target: 'TIC 901', cycle: 't2-triage-v7-b01', ra_deg: 54, dec_deg: 19 };
  const gold = '#fed021';
  const stages = [
    ['triage_gate', 'GATE'], ['held_out', 'HELD-OUT'], ['prf_fit', 'PRF FIT'],
    ['dispose', 'DISPOSE'], ['deliver', 'DELIVER'],
  ];
  for (const [index, [stage, badge]] of stages.entries()) {
    bus.updateWorkers([{ ...worker, stage }], null, 1);
    bus.step(0, true);
    const ctx = canvasMock();
    bus.paint(ctx, 400, 80, { colors: { ...colors, t3: gold } });
    const registers = ctx.commands.filter(command => command.op === 'rect' && command.color === colors.cyan &&
      command.alpha === 0.88);
    assert.equal(registers.length, index + 1, stage);
    assert.ok(ctx.commands.some(command => command.op === 'rect' && command.color === gold), stage);
    assert.ok(ctx.commands.some(command => command.text === badge && command.color === gold), stage);
  }
  const sky = createAstrolabeFSM();
  const ctx = canvasMock();
  sky.paint(ctx, 400, 400, { colors, targets: [{ ...target, batch: worker.cycle }] });
  assert.ok(ctx.commands.some(command => isArc(command, 'stroke', 4.8) && command.color === colors.cyan));
});

test('punch card ripples diagonally, expires, and switches to and from replay', () => {
  const card = createPunchCardFSM();
  assert.equal(card.getState().state, 'IDLE_BREATHE');
  const ambient = card.getCellEffect(0, 0, 'early', false);
  card.step(0.3);
  assert.notDeepEqual(card.getCellEffect(0, 0, 'early', false), ambient);
  card.onBatchChange('cycle-1', false);
  assert.equal(card.getState().state, 'BATCH_ARRIVAL_WAVE');
  const early = () => card.getCellEffect(0, 0, 'early', true);
  const late = () => card.getCellEffect(5, 5, 'late', false);
  assert.ok(early().wave > late().wave);
  card.step(0.39);
  assert.ok(late().wave > early().wave);
  card.onBatchChange('cycle-1', false);
  assert.ok(late().wave > early().wave, 'repeating the batch keeps the same wave');
  card.step(1);
  assert.equal(card.getState().state, 'IDLE_BREATHE');
  assert.equal(early().wave, 0);
  card.onBatchChange('cycle-1', true);
  assert.equal(card.getState().state, 'REPLAY_SWEEP');
  assert.ok(early().pulse > late().pulse);
  const replayPulse = early().pulse;
  card.step(0.1);
  assert.notEqual(early().pulse, replayPulse);
  card.onBatchChange('cycle-1', false);
  assert.equal(card.getState().state, 'IDLE_BREATHE');
  card.onBatchChange('cycle-2', true);
  card.onBatchChange('cycle-3', false);
  assert.equal(card.getState().state, 'BATCH_ARRIVAL_WAVE');
  card.onBatchChange(null, false);
  assert.equal(card.getState().state, 'IDLE_BREATHE');
});

test('punch card eases hover and pin locks, resumes underlying effects, and snaps in reduced motion', () => {
  const card = createPunchCardFSM();
  const effect = key => card.getCellEffect(1, 1, key, false);
  card.setHoverCell('hover');
  assert.equal(card.getState().state, 'CELL_LOCK');
  card.step(0.08);
  assert.ok(effect('hover').glow > effect('elsewhere').glow);
  assert.ok(effect('hover').glow < 0.7);
  card.setPinnedCell('pin');
  card.setHoverCell(null);
  card.onBatchChange(1, true);
  assert.equal(card.getState().state, 'CELL_LOCK');
  card.step(0, true);
  assert.deepEqual(effect('pin'), { glow: 1, wave: 0, pulse: 0 });
  assert.deepEqual(effect('hover'), { glow: 0.08, wave: 0, pulse: 0 });
  for (const key of ['pin', 'hover', 'other']) {
    for (const value of Object.values(card.getCellEffect(NaN, -1, key, true))) {
      assert.ok(value >= 0 && value <= 1);
    }
  }
  card.setPinnedCell(null);
  card.step(1);
  assert.equal(card.getState().state, 'REPLAY_SWEEP');
  assert.equal(effect('pin').glow, effect('other').glow);
  card.onBatchChange(2, false);
  card.setHoverCell('other');
  card.setHoverCell(null);
  assert.equal(card.getState().state, 'BATCH_ARRIVAL_WAVE');
  card.step(0, true);
  assert.equal(card.getState().state, 'IDLE_BREATHE');
});

test('punch card keeps one locked TIC cell across sweep, recovery, and triage', () => {
  const card = createPunchCardFSM();
  const sweep = { ...target, tic: 901, tier: 'T1', batch: 'sweep-1000-v7-b42' };
  const recovery = { ...sweep, tier: 'T2', batch: 't1-recovery-v7-b01' };
  const triage = { ...sweep, slug: 'tic-901', tier: 'T3', batch: 't2-triage-v7-b01' };
  const fallback = { slug: 'unassigned', tier: 'T0' };
  const effect = key => card.getCellEffect(0, 0, key, false);
  const legacyKey = `${sweep.batch}/${sweep.slug}`;
  card.setPinnedCell(legacyKey);
  card.step(0, true);
  assert.equal(card.setTargets([sweep, fallback]).length, 2);
  assert.equal(card.getState().pinnedCell, 'tic:901');
  assert.deepEqual(effect('tic:901'), {
    glow: 1, wave: 0, pulse: 0, lane_kind: 'sweep', prior_tier: null, upgraded: false,
  });
  assert.equal(card.setTargets([sweep, fallback, recovery]).length, 2);
  assert.deepEqual(effect(recovery), {
    glow: 1, wave: 0, pulse: 0, lane_kind: 't1_recovery', prior_tier: 'T1', upgraded: true,
  });
  const canonical = card.setTargets([sweep, fallback, triage, recovery]);
  assert.deepEqual(canonical.map(row => row.slug), [triage.slug, fallback.slug]);
  const moved = { glow: 1, wave: 0, pulse: 0, lane_kind: 't2_triage', prior_tier: 'T1', upgraded: true };
  assert.deepEqual(effect(triage), moved);
  assert.deepEqual(effect(legacyKey), moved);
  assert.deepEqual(effect('tic:901'), moved);
  card.setTargets(canonical);
  assert.deepEqual(effect('tic:901'), moved);
  card.setHoverCell(fallback);
  assert.equal(card.getState().hoverCell, 'unassigned');
  card.step(0, true);
  close(effect(fallback).glow, 0.7);
});

test('alternating known shard cycles does not restart a punch card arrival wave', () => {
  const card = createPunchCardFSM();
  const local = 'sweep-1000-v7-b15';
  const peer = 'sweep-1000-v7-b105';
  card.onBatchChange(local, false, true);
  card.step(2);
  for (const cycle of [peer, local, peer, local]) {
    card.onBatchChange(cycle, false, false);
    assert.equal(card.getState().batchCycle, cycle);
    assert.equal(card.getState().state, 'IDLE_BREATHE');
  }
  card.onBatchChange(local, false, true);
  assert.equal(card.getState().state, 'BATCH_ARRIVAL_WAVE');
});

test('telemetry updates all seven counters with integer springs and reduced-motion snaps', () => {
  const telemetry = createTelemetryFSM();
  const targets = { processed: 500, batches: 25, T0: 63, T1: 58, T2: 15, T3: 4, closed: 13 };
  assert.deepEqual(telemetry.getDisplay(), { processed: 0, batches: 0, T0: 0, T1: 0, T2: 0, T3: 0, closed: 0 });
  telemetry.setTargets(targets);
  telemetry.step(0.1);
  for (const [key, value] of Object.entries(telemetry.getDisplay())) {
    assert.ok(Number.isInteger(value) && value > 0 && value < targets[key]);
  }
  const partial = telemetry.getDisplay().processed;
  telemetry.setTargets({ processed: 50 });
  for (let i = 0; i < 60; i++) telemetry.step(0.05);
  assert.ok(telemetry.getDisplay().processed < partial);
  assert.deepEqual(telemetry.getDisplay(), { ...targets, processed: 50 });
  telemetry.setTargets({ processed: 623, T0: NaN, T1: Infinity, T2: -8, T3: 3.6, closed: null });
  telemetry.step(0, true);
  assert.deepEqual(telemetry.getDisplay(), { ...targets, processed: 623, T2: 0, T3: 4 });
});

test('telemetry plots the wait ramp and paints each connection state', () => {
  const telemetry = createTelemetryFSM();
  assert.equal(telemetry.getState().state, 'CONNECTING');
  const states = ['CONNECTING', 'FRESH', 'STALE', 'OFFLINE'];
  for (const from of states) {
    for (const to of states) {
      telemetry.setHealth(from);
      telemetry.setHealth(to);
      assert.equal(telemetry.getState().state, to);
    }
  }
  telemetry.setHealth('unknown');
  assert.equal(telemetry.getState().state, 'OFFLINE');
  function capture(health) {
    const ctx = canvasMock();
    telemetry.paintWaveform(ctx, 180, 42, { colors, connState: health });
    return ctx.commands.filter(command => command.op === 'stroke' && command.color !== colors.grid);
  }
  telemetry.setHealth('CONNECTING');
  telemetry.setMetrics({ expectedIntervalS: 30, nowMs: 0 });
  const initial = capture();
  const mid = 42 * 0.57;
  assert.ok(initial.every(command => command.color === colors.amber));
  close(initial[0].points.at(-1)[2], mid);
  telemetry.step(15);
  const waiting = capture();
  close(waiting[0].points.at(-1)[2], mid - 42 * 0.39 * 0.5);
  assert.ok(waiting[0].points.every((point, i, points) => i === 0 || point[2] <= points[i - 1][2]));
  telemetry.setHealth('FRESH');
  telemetry.setMetrics({ lastVerifiedUtc: '1970-01-01T00:00:15Z', verified: 1, nowMs: 15_000 });
  const fresh = capture();
  assert.ok(fresh.every(command => command.color === colors.mint));
  assert.ok(fresh[0].points.at(-2)[2] < fresh[0].points.at(-1)[2]);
  telemetry.step(1, true);
  assert.deepEqual(capture(), fresh);
  telemetry.step(60);
  telemetry.setHealth('STALE');
  const stale = capture();
  assert.ok(stale.every(command => command.color === colors.amber));
  close(stale[0].points.at(-1)[2], mid - 42 * 0.39 * 0.5 * Math.exp(-2));
  const offline = capture('OFFLINE');
  assert.ok(offline.length > 10);
  assert.ok(offline.every(command => command.color === colors.muted && command.points.length === 2 &&
    command.points[0][2] === command.points[1][2]));
  assert.equal(telemetry.getState().state, 'STALE');
});

test('telemetry freshness follows verification age and records one impulse per count change', () => {
  const telemetry = createTelemetryFSM();
  const nowMs = Date.parse('2026-11-27T16:45:00Z');
  const metrics = { lastVerifiedUtc: new Date(nowMs).toISOString(), expectedIntervalS: 30 };
  assert.equal(telemetry.getState().freshness, 0);
  telemetry.setHealth('FRESH');
  telemetry.setMetrics({ ...metrics, nowMs: nowMs - 500, verified: 1, dropped: 0 });
  assert.equal(telemetry.getState().freshness, 1);
  assert.equal(telemetry.getState().samples.length, 64);
  close(telemetry.getState().samples.at(-1), 0.95);
  const late = { ...metrics, nowMs: nowMs + 60_000, verified: 1, dropped: 0 };
  telemetry.setMetrics(late);
  const before = telemetry.getState();
  close(before.freshness, Math.exp(-2));
  telemetry.setMetrics(late);
  assert.deepEqual(telemetry.getState(), before);
  telemetry.setMetrics({ ...late, verified: 3, dropped: 2 });
  const { freshness, samples } = telemetry.getState();
  close(samples.at(-2), 0.5 * freshness + 0.9);
  close(samples.at(-1), 0.5 * freshness - 2);
  telemetry.setMetrics({ ...late, verified: 2, dropped: 1 });
  assert.deepEqual(telemetry.getState().samples, samples);
  telemetry.setMetrics({ nowMs: nowMs + 120_000 });
  assert.ok(telemetry.getState().samples.every(sample => sample >= 0 && sample <= 0.5));
  close(telemetry.getState().freshness, Math.exp(-4));
});

test('all paint functions handle degenerate dimensions and preserve mock canvas state', () => {
  const sky = createAstrolabeFSM();
  const transit = createTransitFSM();
  const bus = createBusFSM();
  const telemetry = createTelemetryFSM();
  const paints = [sky.paint, transit.paint, bus.paint, telemetry.paintWaveform];
  for (const paint of paints) {
    const ctx = canvasMock();
    const saved = ctx.snapshot();
    for (const [w, h] of [[0, 180], [240, 0], [-1, 180], [240, -1], [NaN, 12], [12, Infinity]]) {
      paint(ctx, w, h);
    }
    assert.deepEqual(ctx.commands, []);
    assert.doesNotThrow(() => paint(null, 100, 100));
    assert.doesNotThrow(() => paint({}, 120, 100));
    paint(ctx, 1, 1);
    paint(ctx, 255, 175, { colors, targets: [target], hovered: target });
    assert.deepEqual(ctx.snapshot(), saved);
    assert.ok(ctx.commands.length > 1);
  }
  transit.setTarget(target);
  transit.step(0.225);
  const morph = canvasMock();
  transit.paint(morph, 320, 240, { colors, target });
  assert.ok(texts(morph).includes('INCL 23.5°'));
  assert.ok(texts(morph).includes('INGRESS'));
  assert.ok(morph.commands.some(command => command.op === 'rect' && command.alpha === 0.5));
});

test('empty telemetry yields zero stage loads and measured zero throughput halts radar and bus phase', () => {
  const bus = createBusFSM();
  const sky = createAstrolabeFSM();
  bus.updateWorkers([], null, 0, {
    tierTotals: {},
    batches: [{ elapsed_s: 60, counts: {} }],
    processed: 0,
    goal: 100,
    playing: true,
    live: true,
  });
  assert.deepEqual(bus.getState().stageLoads, [0, 0, 0, 0, 0]);
  assert.equal(bus.getState().targetsPerSec, 0);
  const startPhase = bus.getState().phase;
  bus.step(0.5);
  assert.equal(bus.getState().phase, startPhase);
  sky.setTelemetry({ targetsPerSec: bus.getState().targetsPerSec, progress: 0, replaySpeed: 1, playing: true });
  const beforeSweep = sky.getState().sweep;
  sky.step(0.5);
  assert.equal(sky.getState().sweep, beforeSweep);
});

test('worker stage fill freezes when paused and tracks unclamped wall-clock elapsed time when active', () => {
  const bus = createBusFSM();
  const worker = { lane: 0, stage: 'fetch', target: 'toi-101' };
  const lanesRects = new Map([[0, {
    rect: { left: 4, top: 4, right: 304, bottom: 44 },
    registerRects: Array.from({ length: 5 }, (_, i) => ({ x: 60 + i * 48, y: 20, width: 40, height: 6 })),
  }]]);
  const fillWidth = () => {
    const ctx = canvasMock();
    bus.paint(ctx, 320, 80, { colors, lanesRects });
    const rects = ctx.commands.filter(cmd => cmd.op === 'rect' && cmd.args[0] === 60 && cmd.args[1] === 20);
    return rects.at(-1).args[2];
  };
  // Paused replay: stageElapsed must stay frozen across steps
  bus.updateWorkers([worker], null, 1, {
    tierTotals: { T0: 10 },
    batches: [{ elapsed_s: 20, counts: { T0: 10 } }],
    processed: 10,
    goal: 100,
    playing: false,
    live: false,
  });
  const pausedBefore = fillWidth();
  bus.step(0.05, false, 1000);
  bus.step(0.05, false, 2000);
  assert.equal(fillWidth(), pausedBefore);

  // Live at 10 FPS (dt clamped 0.05, wall clock +100ms per tick -> 1.0s over 10 ticks)
  bus.updateWorkers([worker], null, 1, {
    tierTotals: { T0: 10 },
    batches: [{ elapsed_s: 20, counts: { T0: 10 } }],
    processed: 10,
    goal: 100,
    playing: false,
    live: true,
  });
  bus.step(0.05, false, 1000);
  for (let i = 1; i <= 10; i++) bus.step(0.05, false, 1000 + i * 100);
  // targetsPerSec = 0.5 -> estimatedStageSeconds = clamp(1/(0.5*5), 2, 60) = 2s; ~1.05s / 2s => > 0.5 fill (> 20px of 40px)
  assert.ok(fillWidth() > 20, `expected >20px wall-clock fill, got ${fillWidth()}`);
});

