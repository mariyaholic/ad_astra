import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { setMaxListeners } from 'node:events';
import { readFile } from 'node:fs/promises';
import { register } from 'node:module';
import test from 'node:test';
import {
  bvToRgb, createCupolaState, cupolaMarkers, icrsToUnitVector, loadSkyCatalogue, parseSkyCatalogue,
  mountSpaceCupola, starProfileFor,
} from '../../src/cygnus/publish/static/cygnus-live-cupola.js';
import { companionCertaintyFor } from '../../src/cygnus/publish/static/cygnus-live-anim.js';
import { attachXoHelp, createXoWelcome, XO_HELP } from '../../src/cygnus/publish/static/cygnus-live-xo.js';
import { Raycaster, Vector2, Vector3 } from '../../src/cygnus/publish/static/vendor/three.module.min.js';

test('Cupola preserves batch identities and treats active scans as separate markers', () => {
  const target = { slug: 'toi-427-01', name: 'TOI-427.01', ra_deg: 64, dec_deg: -17 };
  const cloud = { ...target, batch: 'sweep-1000-v7-b14' };
  const colab = { ...target, slug: 'toi-503-01', name: 'TOI-503.01', batch: 'sweep-1000-v7-b102' };
  const worker = { lane: 1, stage: 'screen', target: 'TOI-427.01', ra_deg: 64, dec_deg: -17 };
  const idle = { ...worker, lane: 2, stage: 'idle' };
  const unlocated = { ...worker, lane: 3, dec_deg: null };
  assert.deepEqual(cupolaMarkers([cloud, colab, {summary: true}], [worker, idle, unlocated]), [
    {target: cloud}, {target: colab}, {worker},
  ]);
});

const sky = new URL('../../src/cygnus/publish/static/sky/', import.meta.url);
const close = (a, b, tolerance = 1e-9) => assert.ok(Math.abs(a - b) <= tolerance, `${a} differs from ${b}`);
const vectorClose = (actual, expected) => expected.forEach((v, i) => close(actual[i], v));
const dot = (a, b) => a.reduce((sum, v, i) => sum + v * b[i], 0);

test('ICRS basis is right-handed with the north pole on +Y', () => {
  vectorClose(icrsToUnitVector(0, 0), [1, 0, 0]);
  vectorClose(icrsToUnitVector(90, 0), [0, 0, -1]);
  vectorClose(icrsToUnitVector(270, 0), [0, 0, 1]);
  vectorClose(icrsToUnitVector(137, 90), [0, 1, 0]);
  vectorClose(icrsToUnitVector(52, -90), [0, -1, 0]);

  const ra = 310.3579166666666, dec = 45.28027777777777;
  const deneb = icrsToUnitVector(ra, dec);
  const east = icrsToUnitVector(ra + 90, 0);
  const north = icrsToUnitVector(ra + 180, 90 - dec);
  const nep = icrsToUnitVector(270, 66.56);
  close(Math.hypot(...deneb), 1);
  close(dot(deneb, east), 0);
  close(dot(deneb, north), 0);
  close(dot(east, north), 0);
  assert.ok(dot(deneb, nep) > 0.85);
});

test('B−V tints vary continuously from cool to warm and handle missing values', () => {
  const cool = bvToRgb(-0.3);
  const warm = bvToRgb(1.6);
  assert.ok(cool[2] > cool[0]);
  assert.ok(warm[0] > warm[2]);
  assert.ok(bvToRgb(0.1)[0] > bvToRgb(0.0)[0]);
  assert.deepEqual(bvToRgb(NaN), bvToRgb(0.65));
  assert.deepEqual(bvToRgb(null), bvToRgb(0.65));
  assert.deepEqual(bvToRgb(-9), bvToRgb(-0.4));
  assert.deepEqual(bvToRgb(9), bvToRgb(2));
  assert.ok([...warm, ...cool].every(value => value >= 0 && value <= 1));
});

test('simulated star profiles vary by target and use the transit depth and period when available', () => {
  const profiles = [3001, 5678, 3002, 3003].map(tic => {
    const target = { tic, tmag: 9.86, depth_ppm: 40000, period_days: 4 };
    const profile = starProfileFor(target);
    assert.deepEqual(profile, starProfileFor({ ...target }));
    close(profile.companionRadiusRatio, 0.20);
    assert.ok(profile.radiusScale >= 0.78 && profile.radiusScale <= 1.16);
    assert.equal(profile.spotCount, profile.spots.length);
    return profile;
  });
  assert.deepEqual(profiles.map(p => [p.spectralClass, p.coreColor, p.limbColor]), [
    ['A/F', '#cfe4ff', '#7bb4ff'], ['G', '#fff1cc', '#f5b856'],
    ['K', '#ffd399', '#e87a38'], ['M', '#ffb088', '#c93f2b'],
  ]);
  for (const field of ['radiusScale', 'limbDarkening', 'granulation', 'spotActivity', 'coronaSpread']) {
    assert.equal(new Set(profiles.map(p => p[field])).size, 4);
  }
  const [hot, solar, cool, dwarf] = profiles;
  assert.ok(hot.spotActivity > 0 && dwarf.spotActivity < cool.spotActivity && cool.spotActivity < solar.spotActivity);
  assert.ok(dwarf.spotCount > solar.spotCount && cool.spotCount >= solar.spotCount);
  assert.notEqual(starProfileFor({ tic: 5678, tmag: 3 }).spectralClass,
    starProfileFor({ tic: 5678, tmag: 17 }).spectralClass);
  assert.notEqual(starProfileFor({ slug: 'alpha' }).seed, starProfileFor({ name: 'beta' }).seed);
  assert.equal(starProfileFor({ depth_ppm: 10 }).companionRadiusRatio, 0.04);
  assert.equal(starProfileFor({ depth_ppm: 200000 }).companionRadiusRatio, 0.34);
  assert.equal(starProfileFor({ depth_ppm: null }).companionRadiusRatio, 0.11);
  assert.ok(starProfileFor({ period_days: 3 }).orbitSeconds < starProfileFor({ period_days: 20 }).orbitSeconds);
});

test('a null target produces the same valid star profile as an omitted target', () => {
  const profile = starProfileFor(null);
  assert.deepEqual(profile, starProfileFor());
  assert.equal(profile.depth, null);
  assert.ok(profile.radiusScale > 0 && Number.isFinite(profile.orbitSeconds));
  assert.ok(profile.spots.length > 0);
});

test('camera slews on a unit sphere across the RA seam and handles antipodal views', () => {
  const camera = createCupolaState();
  const home = camera.getState();
  assert.equal(home.raDeg, 270);
  assert.equal(home.decDeg, 66.56);
  assert.equal(home.fov, 58);
  home.direction[0] = 7;
  vectorClose(camera.getState().direction, icrsToUnitVector(270, 66.56));

  camera.flyTo(355, 0);
  camera.step(0, true);
  camera.flyTo(5, 0);
  assert.equal(camera.step(0.1), true);
  const midway = camera.getState();
  assert.ok(midway.raDeg > 355 || midway.raDeg < 5);
  close(Math.hypot(...midway.direction), 1);
  camera.step(20);
  assert.equal(camera.getState().raDeg, 5);
  assert.equal(camera.getState().moving, false);
  camera.flyTo(185, 0);
  camera.step(0.2);
  close(Math.hypot(...camera.getState().direction), 1);
  camera.step(20);
  vectorClose(camera.getState().direction, icrsToUnitVector(185, 0));
});

test('camera wraps RA, bounds declination, clamps zoom and resets', () => {
  const camera = createCupolaState();
  camera.flyTo(-15, 123);
  camera.setFov(900);
  camera.step(0, true);
  assert.equal(camera.getState().raDeg, 345);
  assert.ok(camera.getState().decDeg < 90 && camera.getState().decDeg > 89);
  assert.equal(camera.getState().fov, 95);
  camera.slew(20, -300);
  camera.zoom(0.04);
  camera.step(0.5);
  assert.ok(camera.getState().fov < 95 && camera.getState().fov > 4);
  camera.step(0, true);
  assert.equal(camera.getState().raDeg, 5);
  assert.ok(camera.getState().decDeg > -90 && camera.getState().decDeg < -89);
  assert.equal(camera.getState().fov, 4);
  camera.flyTo(NaN, 0);
  camera.setFov(Infinity);
  assert.equal(camera.step(1), false);
  camera.reset();
  camera.step(0, true);
  assert.deepEqual(camera.getState(), createCupolaState().getState());
});

test('flyTo slews and zooms together and preserves the pending FOV when omitted', () => {
  const camera = createCupolaState();
  camera.flyTo(305, 21, 14);
  assert.equal(camera.step(0.1), true);
  const midway = camera.getState();
  assert.ok(midway.raDeg > 270 && midway.raDeg < 305);
  assert.ok(midway.fov < 58 && midway.fov > 14);
  camera.flyTo(315, 20);
  camera.step(20);
  assert.equal(camera.getState().fov, 14);
  vectorClose(camera.getState().direction, icrsToUnitVector(315, 20));

  for (const [requested, expected] of [[0, 4], [200, 95], [Infinity, 95], [NaN, 95]]) {
    camera.flyTo(10, -20, requested);
    camera.step(0, true);
    assert.equal(camera.getState().fov, expected);
  }
});

async function catalogueFiles() {
  const [header, stars, milkyway] = await Promise.all([
    readFile(new URL('catalogue.json', sky), 'utf8'),
    readFile(new URL('stars.bin', sky)),
    readFile(new URL('milkyway.bin', sky)),
  ]);
  return [JSON.parse(header), stars, milkyway];
}

test('packed catalogue preserves all rows, HR stick indices, normalized cells and byte checksums', async () => {
  const [metadata, starBytes, milkywayBytes] = await catalogueFiles();
  const { stars, milkyway, constellations, landmarks } = parseSkyCatalogue(metadata, starBytes, milkywayBytes);
  assert.equal(stars.length / 4, 8404);
  assert.equal(milkyway.length / 4, 12288);
  assert.equal(constellations.Cyg.length, 8);
  assert.equal(Object.values(constellations).flat().length, 423);
  assert.ok(constellations.Cyg.some(pair => pair.some(index =>
    Math.abs(stars[index * 4] - landmarks.Deneb.ra_deg) < 0.00002)));
  const sirius = landmarks.Sirius;
  close(stars[0], sirius.ra_deg, 0.00002);
  close(stars[1], sirius.dec_deg, 0.00002);
  close(stars[2], -1.46, 1e-6);
  assert.equal(landmarks.M31.ra_deg, 10.684793);
  assert.equal(landmarks.M31.dec_deg, 41.269065);
  let missingBv = 0;
  for (let i = 0; i < stars.length; i += 4) {
    assert.ok(stars[i] >= 0 && stars[i] < 360 && Math.abs(stars[i + 1]) <= 90);
    if (i) assert.ok(stars[i + 2] >= stars[i - 2]);
    if (Number.isNaN(stars[i + 3])) missingBv++;
  }
  assert.equal(missingBv, 244);
  for (let i = 0; i < milkyway.length; i += 4) {
    close(Math.hypot(...milkyway.subarray(i, i + 3)), 1, 1e-7);
    assert.ok(milkyway[i + 3] > 0 && milkyway[i + 3] <= 1);
  }
  for (const [bytes, info] of [[starBytes, metadata.stars], [milkywayBytes, metadata.milkyway]]) {
    assert.equal(bytes.byteLength, info.byte_length);
    assert.equal(createHash('sha256').update(bytes).digest('hex'), info.sha256);
  }
});

test('binary parser reads unaligned little-endian views and rejects mismatched payloads', async () => {
  const [metadata, stars, milkyway] = await catalogueFiles();
  const offsetStars = Buffer.alloc(stars.length + 3);
  stars.copy(offsetStars, 3);
  const packed = parseSkyCatalogue(metadata, offsetStars.subarray(3), milkyway);
  close(packed.stars[2], -1.46, 1e-6);
  assert.throws(() => parseSkyCatalogue(metadata, stars.subarray(0, -1), milkyway), /manifest/);
  assert.throws(() => parseSkyCatalogue({ ...metadata, version: 999 }, stars, milkyway), /version|manifest/i);
});

test('catalogue loader retries failed requests and shares a successful self-hosted load', async t => {
  const requested = [];
  let failed = true;
  t.mock.method(globalThis, 'fetch', async url => {
    requested.push(url.href);
    if (failed) return { ok: false, status: 503 };
    const bytes = await readFile(url);
    return new Response(bytes);
  });
  await assert.rejects(loadSkyCatalogue(), /HTTP 503/);
  failed = false;
  const pending = loadSkyCatalogue();
  assert.equal(loadSkyCatalogue(), pending);
  assert.equal((await pending).stars.length, 8404 * 4);
  assert.equal(loadSkyCatalogue(), pending);
  assert.deepEqual(requested, ['catalogue.json', 'stars.bin', 'milkyway.bin', 'catalogue.json', 'stars.bin', 'milkyway.bin']
    .map(path => new URL(path, sky).href));
});

const cupolaUrl = new URL('../../src/cygnus/publish/static/cygnus-live-cupola.js', import.meta.url);
const threeUrl = new URL('./vendor/three.module.min.js', cupolaUrl);
const moduleUrl = source => `data:text/javascript,${encodeURIComponent(source)}`;
// Use the real Three.js scene, geometry and raycaster with a renderer that needs no GPU.
const testRenderer = moduleUrl(`
  export * from ${JSON.stringify(threeUrl.href)};
  export class WebGLRenderer {
    scenes = [];
    cameras = [];
    constructor({ canvas }) { canvas.renderer = this; }
    setClearColor() {}
    setPixelRatio() {}
    setSize() {}
    clear() { this.scenes.length = this.cameras.length = 0; }
    clearDepth() {}
    render(scene, camera) {
      scene.updateMatrixWorld();
      this.scenes.push(scene);
      this.cameras.push(camera);
    }
    dispose() { this.disposed = true; }
    forceContextLoss() { this.contextLost = true; }
  }
`);
register(moduleUrl(`
  export function resolve(specifier, context, nextResolve) {
    if (context.parentURL === ${JSON.stringify(cupolaUrl.href)} &&
        specifier === './vendor/three.module.min.js') {
      return { url: ${JSON.stringify(testRenderer)}, shortCircuit: true };
    }
    return nextResolve(specifier, context);
  }
`), import.meta.url);

const configuredSignals = new WeakSet();
class TestEventTarget extends EventTarget {
  capture = new EventTarget();

  addEventListener(type, callback, options) {
    if (options?.capture) this.capture.addEventListener(type, callback, options);
    else super.addEventListener(type, callback, options);
  }
}

function canvasContext() {
  const commands = [];
  const stack = [];
  return {
    commands,
    paints: 0,
    lineWidth: 1,
    globalAlpha: 1,
    dash: [],
    clearRect() { this.paints++; commands.length = 0; },
    setTransform(...args) { this.transform = args; },
    fillText(...args) { commands.push(['text', ...args]); },
    beginPath() { this.path = []; },
    moveTo(...args) { this.path.push(['move', ...args]); },
    lineTo(...args) { this.path.push(['line', ...args]); },
    arc(...args) { this.path.push(['arc', ...args]); },
    ellipse(...args) { this.path.push(['ellipse', ...args]); },
    fill() { commands.push(['fill', this.fillStyle, this.path, this.globalAlpha]); },
    stroke() { commands.push(['stroke', this.strokeStyle, this.path, this.lineWidth, this.globalAlpha, this.dash]); },
    setLineDash(dash) { this.dash = dash; },
    save() {
      const { globalAlpha, dash, fillStyle, strokeStyle, lineWidth } = this;
      stack.push({ globalAlpha, dash, fillStyle, strokeStyle, lineWidth });
    },
    clip() {},
    restore() { Object.assign(this, stack.pop()); },
    createRadialGradient() {
      const stops = [];
      return { stops, addColorStop: (...args) => stops.push(args) };
    },
  };
}

class Element extends TestEventTarget {
  children = [];
  dataset = {};
  style = {};
  attributes = new Map();
  value = '';
  hidden = false;
  parentNode = null;
  #text = '';
  #disabled = false;

  constructor(tag, document) {
    super();
    this.tag = tag;
    this.ownerDocument = document;
    this.tabIndex = ['button', 'select'].includes(tag) ? 0 : -1;
  }

  get clientWidth() { return this.isDiagram ? 320 : this.ownerDocument.viewport.width; }
  get clientHeight() { return this.isDiagram ? 84 : this.ownerDocument.viewport.height; }
  get isDiagram() { return this.matches('.cl-cupola-briefer-curve, .cl-cupola-briefer-system'); }
  getContext(kind) {
    if (this.tag === 'canvas' && kind === '2d') return this.context ??= canvasContext();
    return null;
  }
  get disabled() { return this.#disabled; }
  set disabled(value) {
    this.#disabled = Boolean(value);
    const document = this.ownerDocument;
    // Chromium moves focus to the body as soon as the focused control is disabled.
    if (this.disabled && document.activeElement === this) document.body.focus();
  }
  get textContent() { return this.#text + this.children.map(child => child.textContent).join(''); }
  set textContent(value) {
    this.replaceChildren();
    this.#text = value;
  }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  getAttribute(name) { return this.attributes.get(name) ?? null; }
  removeAttribute(name) { this.attributes.delete(name); }
  getBoundingClientRect() { return this.ownerDocument.viewport; }
  getClientRects() {
    for (let element = this; element; element = element.parentNode) {
      if (element.hidden || element.style.display === 'none') return [];
    }
    return [this.getBoundingClientRect()];
  }
  setPointerCapture() {}
  addEventListener(type, callback, options) {
    if (options?.signal && !configuredSignals.has(options.signal)) {
      configuredSignals.add(options.signal);
      setMaxListeners(0, options.signal);
    }
    super.addEventListener(type, callback, options);
  }
  fire(type, fields = {}) {
    const event = new Event(type, { cancelable: true });
    Object.defineProperty(event, 'target', { value: this });
    Object.assign(event, fields);
    const document = this.ownerDocument;
    const window = document.defaultView;
    const path = [];
    for (let element = this; element; element = element.parentNode) path.push(element);
    window.capture.dispatchEvent(event);
    if (!event.cancelBubble) document.capture.dispatchEvent(event);
    for (const element of path.toReversed()) {
      if (event.cancelBubble) break;
      element.capture.dispatchEvent(event);
    }
    for (const element of path) {
      if (event.cancelBubble) break;
      element.dispatchEvent(event);
    }
    if (!event.cancelBubble) document.dispatchEvent(event);
    if (!event.cancelBubble) window.dispatchEvent(event);
    return event;
  }
  matches(selector) {
    return selector.split(', ').some(part => {
      if (part === ':disabled') return this.disabled;
      if (part.startsWith('[')) return this[part.slice(1, -1)];
      if (part.startsWith('.')) return this.className === part.slice(1);
      return this.tag === part;
    });
  }
  closest(selector) { return this.matches(selector) ? this : this.parentNode?.closest(selector); }
  contains(node) { return node === this || Boolean(node?.parentNode && this.contains(node.parentNode)); }
  querySelectorAll(selector) {
    return this.children.flatMap(child => [
      ...(child.matches(selector) ? [child] : []), ...child.querySelectorAll(selector),
    ]);
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0]; }
  focus() { this.ownerDocument.activeElement = this; }
  append(child) {
    child.parentNode = this;
    this.children.push(child);
  }
  remove() {
    if (!this.parentNode) return;
    this.parentNode.children.splice(this.parentNode.children.indexOf(this), 1);
    this.parentNode = null;
  }
  replaceChildren() { for (const child of [...this.children]) child.remove(); }
}

const cloud = {
  name: 'TOI-427.01', slug: 'toi-427-01', batch: 'sweep-1000-v7-b09', ra_deg: 270, dec_deg: 66.56,
  tier: 'T2', tic: 442608490, tmag: 9.86, period_days: 10.28891, depth_ppm: 1734.5, snr: 12.21,
  disposition: 'unverified lead',
};
const colab = {
  name: 'TOI-503.01', slug: 'toi-503-01', batch: 'sweep-1000-v7-b101', ra_deg: 93.75, dec_deg: -23.625,
  tier: 'T0', tic: null, tmag: NaN, depth_ppm: null,
};
const worker = { lane: 3, stage: 'screen', target: cloud.name, ra_deg: cloud.ra_deg, dec_deg: cloud.dec_deg };

async function mountFixture(t, { reducedMotion = true, devicePixelRatio = 1, beforeFirstPaint, ...options } = {}) {
  const document = new TestEventTarget();
  const viewport = document.viewport = { left: 0, top: 0, width: 1000, height: 700 };
  document.createElement = tag => new Element(tag, document);
  document.body = document.createElement('body');
  const trigger = document.createElement('button');
  document.body.append(trigger);
  trigger.focus();

  let frame = 0, now = 0;
  const frames = new Map();
  document.defaultView = Object.assign(new TestEventTarget(), {
    matchMedia: () => Object.assign(new EventTarget(), { matches: reducedMotion }),
    getComputedStyle: element => ({ visibility: element.style.visibility ?? 'visible' }),
    devicePixelRatio,
    requestAnimationFrame(callback) {
      frames.set(++frame, callback);
      return frame;
    },
    cancelAnimationFrame: id => frames.delete(id),
  });
  const paint = (elapsed = 16) => {
    const pending = [...frames.values()];
    frames.clear();
    now += elapsed;
    for (const callback of pending) callback(now);
  };
  const control = mountSpaceCupola(document.body, {
    targets: [cloud, colab],
    catalogue: { stars: Float32Array.of(270, 66.56, 2, 0.1), milkyway: Float32Array.of(0, 0, 1, 0.8),
      constellations: {}, landmarks: {} },
    onError: error => { throw error; },
    ...options,
  });
  t.after(control.destroy);
  const root = document.body.querySelector('.cl-cupola');
  const canvas = root.querySelector('.cl-cupola-canvas');
  const picker = root.querySelector('.cl-cupola-picker');
  const panel = root.querySelector('.cl-cupola-briefer');
  panel.getBoundingClientRect = () => ({ left: 680, right: 980, top: 60, bottom: 660 });
  const tooltip = root.children.find(element => element.getAttribute('role') === 'tooltip');
  const briefer = name => panel.querySelector(`.cl-cupola-briefer-${name}`);
  const button = label => root.querySelectorAll('button').find(control => control.textContent === label);
  const key = (key, fields) => document.activeElement.fire('keydown', { key, ...fields });
  const pointer = (type, x = viewport.width / 2, y = viewport.height / 2) => canvas.fire(type, {
    clientX: x, clientY: y, pointerId: 1, button: 0, pointerType: 'mouse',
  });
  if (beforeFirstPaint) await beforeFirstPaint({ control, canvas, tooltip, pointer });
  assert.equal(await control.ready, true);
  paint();
  return { document, trigger, control, root, canvas, picker, panel, briefer, tooltip, button, key, pointer, paint, frames };
}

test('a pointer resting over a target is resolved as soon as the renderer is ready', async t => {
  await mountFixture(t, {
    async beforeFirstPaint({ control, canvas, tooltip, pointer }) {
      pointer('pointermove');
      assert.equal(tooltip.hidden, true);
      assert.equal(await control.ready, true);
      assert.equal(canvas.renderer.scenes.length, 0);
      assert.equal(tooltip.hidden, false);
      assert.match(tooltip.textContent, /TOI-427\.01/);
    },
  });
});

function visibleStats(grid) {
  return Object.fromEntries(grid.children.filter(item => !item.hidden).map(({ children: [dt, dd] }) =>
    [dt.textContent, dd.textContent]));
}

test('Cupola tier pills filter recorded geometry and keep active worker beacons', async t => {
  const rejected = { ...cloud, tic: cloud.tic + 1, slug: 'rejected', ra_deg: 180, tier: 'T2', disposition: 'rejected_artifact' };
  const closed = { ...colab, slug: 'closed', ra_deg: 0, disposition: 'closed' };
  const onToggleTier = t.mock.fn();
  const { control, root, canvas } = await mountFixture(t, {
    targets: [cloud, colab, rejected, closed], workers: [worker], tierFilter: ['T2'], onToggleTier,
  });
  const buttons = root.querySelector('.cl-cupola-tiers').querySelectorAll('button');
  assert.deepEqual(buttons.map(button => button.dataset.tier), ['T0', 'T1', 'T2', 'T3', 'closed']);
  const pressed = () => buttons.filter(button => button.getAttribute('aria-pressed') === 'true')
    .map(button => button.dataset.tier);
  const marker = canvas.renderer.scenes[0].children.find(child => child.renderOrder === 4);
  const assertMarkers = (targets, beacons) => {
    const { position, workerActive } = marker.geometry.attributes;
    assert.deepEqual([...workerActive.array], [...targets.map(() => 0), ...beacons.map(() => 1)]);
    assert.equal(position.count, targets.length + beacons.length);
    [...targets, ...beacons].forEach((row, index) => {
      const vector = [position.getX(index), position.getY(index), position.getZ(index)];
      const radius = Math.hypot(...vector);
      const expected = icrsToUnitVector(row.ra_deg, row.dec_deg);
      expected.forEach((coordinate, axis) => close(vector[axis] / radius, coordinate, 1e-6));
    });
  };

  assert.deepEqual(pressed(), ['T2']);
  assertMarkers([cloud], [worker]);
  buttons[0].fire('click');
  assert.deepEqual(pressed(), ['T0', 'T2']);
  assert.deepEqual(onToggleTier.mock.calls.map(call => call.arguments), [['T0']]);
  assertMarkers([cloud, colab], [worker]);

  const enabled = new Set(['closed']);
  control.update({ tierFilter: enabled });
  assert.deepEqual(pressed(), ['closed']);
  assertMarkers([rejected, closed], [worker]);
  buttons.at(-1).fire('click');
  assert.deepEqual(pressed(), []);
  assert.deepEqual(onToggleTier.mock.calls.map(call => call.arguments), [['T0'], ['closed']]);
  assert.deepEqual([...enabled], ['closed']);
  assertMarkers([], [worker]);

  control.update({ tierFilter: ['T0', 'T1', 'T2', 'T3', 'closed'] });
  assert.deepEqual(pressed(), ['T0', 'T1', 'T2', 'T3', 'closed']);
  assertMarkers([cloud, colab, rejected, closed], [worker]);
});

test('Cupola XO guidance closes on Escape, dismissal, or opening another help card', async t => {
  const onClose = t.mock.fn();
  const { control, document, trigger, root, key } = await mountFixture(t, { onClose });
  const tiers = root.querySelector('.cl-cupola-tiers').querySelectorAll('button');
  assert.ok(tiers.every(button => button.getAttribute('aria-pressed') === 'true'));
  const help = root.querySelector('.cl-xo-help-btn');
  const popover = root.querySelector('.cl-xo-popover');
  const dismiss = popover.querySelector('.cl-xo-popover-close');
  assert.equal(help.textContent, '?');
  assert.equal(help.getAttribute('aria-label'), 'Ask Ava Crescentia about 3D Cupola');
  assert.equal(help.getAttribute('aria-expanded'), 'false');
  assert.equal(help.getAttribute('aria-controls'), popover.id);
  assert.equal(popover.getAttribute('role'), 'dialog');
  assert.equal(popover.hidden, true);
  assert.ok(popover.textContent.includes(XO_HELP.cupola.officer));
  assert.ok(popover.textContent.includes(XO_HELP.cupola.summary));
  assert.deepEqual(popover.querySelectorAll('li').map(item => item.textContent), XO_HELP.cupola.tips);

  help.fire('click');
  assert.equal(help.getAttribute('aria-expanded'), 'true');
  assert.equal(popover.hidden, false);
  assert.ok(document.activeElement === dismiss);
  assert.equal(key('Escape').defaultPrevented, true);
  assert.equal(popover.hidden, true);
  assert.equal(help.getAttribute('aria-expanded'), 'false');
  assert.ok(document.activeElement === help);
  assert.equal(onClose.mock.callCount(), 0);

  help.fire('click');
  dismiss.fire('click');
  assert.equal(popover.hidden, true);
  assert.ok(document.activeElement === help);

  const onToggle = t.mock.fn();
  const other = attachXoHelp(root, 'astrolabe', { root, onToggle });
  help.fire('click');
  other.el.fire('click');
  assert.equal(popover.hidden, true);
  assert.equal(other.isOpen(), true);
  key('Escape');
  assert.equal(other.isOpen(), false);
  assert.deepEqual(onToggle.mock.calls.map(call => call.arguments), [[true], [false]]);
  other.destroy();

  help.fire('click');
  control.destroy();
  assert.equal(root.contains(popover), false);
  assert.ok(document.activeElement === trigger);
});

test('open Cupola help joins the Tab cycle and keeps pointer and wheel input over the card', async t => {
  const { control, document, root, tooltip, button, key, pointer, paint } = await mountFixture(t);
  const exit = button('2D DECK');
  const help = root.querySelector('.cl-xo-help-btn');
  const popover = root.querySelector('.cl-xo-popover');
  const dismiss = popover.querySelector('.cl-xo-popover-close');
  control.flyTo(cloud.ra_deg, cloud.dec_deg);
  paint();
  help.fire('click');
  assert.ok(document.activeElement === dismiss);
  assert.equal(key('Tab').defaultPrevented, true);
  assert.ok(document.activeElement === exit);
  assert.equal(key('Tab', { shiftKey: true }).defaultPrevented, true);
  assert.ok(document.activeElement === dismiss);

  pointer('pointermove');
  assert.equal(tooltip.hidden, false);
  popover.fire('pointerenter');
  assert.equal(tooltip.hidden, true);
  const before = control.getState();
  for (const type of ['wheel', 'pointerdown', 'pointermove', 'pointerup', 'pointercancel']) {
    const event = dismiss.fire(type, {
      deltaY: 200, clientX: type === 'pointerdown' ? 500 : 600, clientY: 350,
      button: 0, pointerId: 1, pointerType: 'mouse',
    });
    assert.equal(event.cancelBubble, true, type);
    assert.equal(event.defaultPrevented, false, type);
  }
  paint();
  assert.deepEqual(control.getState(), before);
  assert.equal(popover.hidden, false);

  exit.focus();
  exit.addEventListener('pointerdown', event => event.stopPropagation(), { once: true });
  exit.fire('pointerdown');
  assert.equal(popover.hidden, true);
  assert.ok(document.activeElement === exit);
});

test('XO welcome persists dismissal and remains usable when storage is blocked', async t => {
  const { document, button, key } = await mountFixture(t);
  const stored = new Map();
  const storage = { getItem: key => stored.get(key), setItem: (key, value) => stored.set(key, value) };
  const onClose = t.mock.fn();
  const welcome = createXoWelcome(document.body, { storage, onClose });
  const begin = welcome.el.querySelector('.cl-xo-begin');
  assert.equal(welcome.isOpen(), true);
  assert.equal(begin.textContent, 'Begin Watch');
  assert.ok(document.activeElement === begin);
  begin.fire('click');
  assert.equal(welcome.isOpen(), false);
  assert.ok(document.activeElement === button('2D DECK'));
  assert.ok(stored.has('cygnus.live.xo.welcomed.v1'));
  assert.equal(onClose.mock.callCount(), 1);
  welcome.destroy();
  const revisit = createXoWelcome(document.body, { storage });
  assert.equal(revisit.isOpen(), false);
  revisit.open();
  assert.equal(key('Escape').defaultPrevented, true);
  assert.equal(revisit.isOpen(), false);
  revisit.destroy();

  const fail = () => { throw new Error('Storage access denied'); };
  const blocked = createXoWelcome(document.body, { storage: { getItem: fail, setItem: fail } });
  assert.equal(blocked.isOpen(), true);
  blocked.el.querySelector('.cl-xo-welcome-close').fire('click');
  assert.equal(blocked.isOpen(), false);
  blocked.destroy();
});

test('the picker populates and refreshes the target briefer from recorded telemetry', async t => {
  const selected = [];
  const { panel, briefer, picker, control, paint } = await mountFixture(t, {
    onSelectTarget: target => selected.push(target),
  });
  assert.equal(panel.tag, 'aside');
  assert.equal(panel.hidden, true);
  assert.equal(panel.getAttribute('role'), 'region');
  assert.equal(panel.getAttribute('aria-label'), 'Target briefer');
  picker.focus();
  picker.value = '0';
  picker.fire('change');
  paint();
  assert.deepEqual(selected, [cloud]);
  assert.equal(control.getState().fov, 14);
  assert.equal(panel.hidden, false);
  assert.equal(briefer('title').textContent, cloud.name);
  assert.equal(briefer('badge').textContent, '[09]');
  assert.equal(briefer('badge').dataset.shard, 'cloud');
  assert.match(briefer('coords').textContent, /18ʰ00ᵐ00\.0ˢ.*\+66°33′36\.0″/);
  assert.match(briefer('coords').textContent, /ICRS 270\.00000° \/ \+66\.56000°/);
  const tiers = briefer('tiers');
  assert.equal(tiers.tag, 'ol');
  assert.deepEqual(tiers.children.map(gate => [gate.tag, gate.textContent, gate.className]), [
    ['li', 'T0', 'reached'], ['li', 'T1', 'reached'], ['li', 'T2', 'current'],
    ['li', 'T3', 'unreached'], ['li', 'T4', 'unreached'],
  ]);
  assert.equal(tiers.children[2].getAttribute('aria-current'), 'step');
  assert.equal(briefer('status').textContent, cloud.disposition);
  assert.deepEqual(visibleStats(briefer('grid')), {
    'TIC ID': '442608490', Tmag: '9.86 mag', Period: '10.28891 d', Depth: '1734.5 ppm (1.7345 ppt)', SNR: '12.21',
  });

  const refreshed = { ...cloud, tier: 'T4', depth_ppm: 0, snr: 0, disposition: 'held' };
  control.update({ targets: [refreshed, colab], pinned: cloud });
  assert.equal(tiers.children[4].className, 'current');
  assert.equal(tiers.children[2].getAttribute('aria-current'), null);
  assert.equal(briefer('status').textContent, 'held');
  assert.equal(visibleStats(briefer('grid')).Depth, '0 ppm (0 ppt)');
  assert.equal(visibleStats(briefer('grid')).SNR, '0');
  paint();
  const curve = briefer('curve');
  assert.equal(curve.parentNode.hidden, false);
  assert.match(curve.getAttribute('aria-label'), /0 ppm \(0 ppt\)/);
  const [, , trace] = curve.context.commands.find(([op, tint]) => op === 'stroke' && tint === '#8be5ea');
  assert.ok(trace.every(([, , y]) => y === 14));

  control.focusTarget(colab);
  paint();
  assert.equal(briefer('title').textContent, colab.name);
  assert.equal(briefer('badge').textContent, '[C1]');
  assert.equal(briefer('badge').dataset.shard, 'colab');
  assert.match(briefer('coords').textContent, /06ʰ15ᵐ00\.0ˢ.*−23°37′30\.0″/);
  assert.match(briefer('coords').textContent, /ICRS 93\.75000° \/ −23\.62500°/);
  assert.equal(briefer('status').textContent, '—');
  assert.deepEqual(visibleStats(briefer('grid')), {
    'TIC ID': '—', Tmag: '—', Period: '—', Depth: '—', SNR: '—',
  });
  vectorClose(control.getState().direction, icrsToUnitVector(colab.ra_deg, colab.dec_deg));
});

test('Cupola shows mint recovery batch badges in the briefer', async t => {
  const first = { ...cloud, batch: 't1-recovery-b01' };
  const later = { ...colab, batch: 't1-recovery-v7_test-2-b102' };
  const { briefer, control, paint } = await mountFixture(t, { targets: [first, later] });

  for (const [target, label] of [[first, '[R1]'], [later, '[R102]']]) {
    control.focusTarget(target);
    paint();
    assert.equal(briefer('badge').textContent, label);
    assert.equal(briefer('badge').dataset.shard, 'recovery');
  }

  const css = await readFile(new URL('./cygnus-live.css', cupolaUrl), 'utf8');
  assert.match(css, /\.cl-cupola-briefer-badge\[data-shard="recovery"\]\s*\{\s*color:\s*var\(--cl-cupola-mint\);/);
});

test('Cupola steps through canonical TICs and shows the triage trail for the latest row', async t => {
  const sweep = { ...cloud, tier: 'T1', disposition: null };
  const recovery = { ...cloud, batch: 't1-recovery-v7-b02', tier: 'T2', disposition: 'recovered_t2' };
  const triage = {
    ...cloud, slug: 'tic-triaged', batch: 't2-triage-v7-b01', tier: 'T3', disposition: 'promoted_t3',
  };
  const workerAlias = { ...cloud, batch: 't2-triage-v7-b99', workerOnly: true, tier: undefined };
  const closeout = {
    ...colab, batch: 't2-triage-v7-b01', tier: 'closed', prior_tier: 'T2', disposition: 'closed_ephemeris_drift',
  };
  const rows = [sweep, colab, workerAlias, triage, recovery];
  assert.deepEqual(cupolaMarkers(rows, []).map(row => row.target.batch), [triage.batch, colab.batch]);
  assert.deepEqual(cupolaMarkers(rows, [], new Set(['T2'])), []);

  const selected = [];
  const { briefer, button, control, picker } = await mountFixture(t, {
    targets: [sweep, recovery, colab], onSelectTarget: row => selected.push(row),
  });
  control.focusTarget(sweep);
  const trail = briefer('trail');
  const trailSteps = () => Array.from(trail.children, child => child.textContent);
  assert.deepEqual(trailSteps(), ['T1 → T2 · recovered_t2']);
  assert.equal(briefer('badge').textContent, '[R2]');
  control.update({ targets: rows, pinned: sweep });
  assert.equal(picker.children.length, 3);
  assert.match(picker.children[1].textContent, /\[T2→T3\]/);
  assert.equal(briefer('badge').textContent, '[T2→T3]');
  assert.equal(briefer('badge').dataset.shard, 'triage');
  assert.equal(trail.hidden, false);
  assert.deepEqual(trailSteps(), ['T1 → T2 · recovered_t2', 'T2 → T3 · promoted_t3']);
  assert.equal(button('Prev').disabled, true);
  button('Next').fire('click');
  assert.equal(briefer('title').textContent, colab.name);
  assert.equal(trail.hidden, true);
  assert.equal(button('Next').disabled, true);
  button('Prev').fire('click');
  assert.deepEqual(selected.map(row => row.slug), [colab.slug, triage.slug]);
  control.setTargets([...rows, {
    ...closeout,
    transitions: [{
      batch: closeout.batch, from_tier: 'T2', to_tier: 'closed', disposition: closeout.disposition, utc: null,
    }],
  }]);
  button('Next').fire('click');
  assert.deepEqual(trailSteps(), ['T2 → closed · closed_ephemeris_drift']);
  control.setTargets([closeout]);
  assert.deepEqual(trailSteps(), ['T2 → closed · closed_ephemeris_drift']);
});

test('the briefer draws both diagrams at device resolution and updates them for each target', async t => {
  const deeper = {
    ...colab, name: 'TIC 3003', slug: 'tic-3003', tic: 3003, tier: 'T2', tmag: 9.86, depth_ppm: 40000, period_days: 4,
  };
  const { briefer, control, paint } = await mountFixture(t, { targets: [cloud, deeper, colab], devicePixelRatio: 2 });
  const visuals = briefer('visuals'), curve = briefer('curve'), system = briefer('system');
  assert.equal(visuals.hidden, true);
  const [curveNote, systemNote] = visuals.querySelectorAll('.cl-cupola-briefer-model-note');
  control.focusTarget(cloud);
  paint();
  assert.equal(visuals.hidden, false);
  for (const diagram of [curve, system]) {
    assert.equal(diagram.tag, 'canvas');
    assert.equal(diagram.width, 640);
    assert.equal(diagram.height, 168);
    assert.deepEqual(diagram.context.transform, [2, 0, 0, 2, 0, 0]);
  }
  assert.match(curveNote.textContent, /1734\.5 ppm \(1\.7345 ppt\)/);
  for (const label of ['1.000', '−0.15', '+0.15', 'Orbital phase']) {
    assert.ok(curve.context.commands.some(([op, text]) => op === 'text' && text === label));
  }
  const transitPath = () => curve.context.commands.find(([op, tint]) => op === 'stroke' && tint === '#8be5ea')[2];
  const [, , ingress, egress] = transitPath();
  assert.ok(ingress[2] > 14);
  close(ingress[2], egress[2]);
  close((ingress[1] + egress[1]) / 2, (43 + 320 - 14) / 2);
  const initialModel = systemNote.textContent;
  const initialRadius = system.context.commands.find(([op, shade]) => op === 'fill' && shade === '#071018')[2][0][3];
  control.focusTarget(deeper);
  paint();
  assert.match(curve.getAttribute('aria-label'), /40000 ppm \(40 ppt\)/);
  assert.match(systemNote.textContent, /Visual model · M-type \/ Rp\/R★ ≈ 0\.20/);
  assert.notEqual(systemNote.textContent, initialModel);
  const newRadius = system.context.commands.find(([op, shade]) => op === 'fill' && shade === '#071018')[2][0][3];
  assert.ok(newRadius > initialRadius);
  assert.equal(curve.context.paints, 2);
  assert.equal(system.context.paints, 2);

  control.focusTarget(colab);
  paint();
  assert.equal(curve.parentNode.hidden, true);
  assert.equal(curve.context.paints, 2);
  assert.equal(system.parentNode.hidden, false);
  assert.equal(systemNote.textContent, `Visual model · ${starProfileFor(colab).spectralClass}-type · T0 null (no companion)`);
});

test('canvas selection flies to 14 degrees and repeated selection zooms to the 4 degree floor', async t => {
  const selected = [];
  const { control, panel, pointer, paint } = await mountFixture(t, {
    onSelectTarget: target => selected.push(target),
  });
  pointer('pointerdown', 530);
  pointer('pointermove', 500);
  pointer('pointerup', 500);
  paint();
  assert.equal(panel.hidden, true);
  assert.notEqual(control.getState().raDeg, cloud.ra_deg);
  control.flyTo(cloud.ra_deg, cloud.dec_deg);
  paint();
  for (const fov of [14, 7.7, 4.235, 4, 4]) {
    pointer('pointerdown');
    pointer('pointerup');
    paint();
    assert.equal(panel.hidden, false);
    close(control.getState().fov, fov);
    vectorClose(control.getState().direction, icrsToUnitVector(cloud.ra_deg, cloud.dec_deg));
  }
  assert.deepEqual(selected, Array(5).fill(cloud));
});

test('reselecting a target during its animated approach zooms from the destination FOV', async t => {
  const { control, pointer, paint } = await mountFixture(t, { reducedMotion: false });
  pointer('pointerdown');
  pointer('pointerup');
  paint();
  const { fov, goalFov, moving } = control.getState();
  assert.ok(moving && fov > 16);
  assert.equal(goalFov, 14);
  for (const expected of [7.7, 4.235, 4]) {
    pointer('pointerdown');
    pointer('pointerup');
    close(control.getState().goalFov, expected);
  }
});

test('a coincident worker beacon opens live scan information and leaves the target ring selectable', async t => {
  const selected = [];
  const { control, briefer, pointer, paint, panel, button } = await mountFixture(t, {
    workers: [worker], onSelectTarget: target => selected.push(target),
  });
  pointer('pointerdown');
  pointer('pointerup');
  paint();
  assert.equal(panel.hidden, false);
  assert.equal(briefer('title').textContent, worker.target);
  assert.equal(briefer('status').textContent, 'screen');
  assert.equal(briefer('tiers').hidden, true);
  assert.deepEqual(visibleStats(briefer('grid')), { 'Worker lane': '3' });
  assert.deepEqual(selected, []);

  control.setWorkers([{ ...worker, stage: 'null', ra_deg: 271 }]);
  assert.equal(briefer('status').textContent, 'null');
  assert.match(briefer('coords').textContent, /ICRS 271\.00000°/);
  button('Center').fire('click');
  paint();
  assert.equal(control.getState().raDeg, 271);
  control.setWorkers([worker]);
  button('Center').fire('click');
  paint();
  pointer('pointerdown', 506);
  pointer('pointerup', 506);
  assert.deepEqual(selected, [cloud]);
  assert.equal(briefer('tiers').hidden, false);
  assert.equal(briefer('status').textContent, cloud.disposition);
});

test('an active worker without photometry keeps a one-pixel waveform axis across frames', async t => {
  const { briefer, canvas, pointer, paint } = await mountFixture(t, { workers: [worker], reducedMotion: false });
  pointer('pointerdown');
  pointer('pointerup');
  paint();
  assert.equal(briefer('visuals').hidden, false);
  const curve = briefer('curve');
  assert.equal(curve.parentNode.hidden, false);
  assert.match(curve.getAttribute('aria-label'), /Live scan · simulated waveform/);
  for (let frame = 1; frame <= 3; frame++) {
    assert.equal(curve.context.paints, frame);
    const [, , axis, axisWidth] = curve.context.commands.find(([op, tint]) => op === 'stroke' && tint === '#325565');
    const [, , trace, traceWidth] = curve.context.commands.find(([op, tint]) => op === 'stroke' && tint === '#8be5ea');
    assert.deepEqual(axis, [['move', 8, curve.clientHeight / 2], ['line', curve.clientWidth - 8, curve.clientHeight / 2]]);
    assert.equal(axisWidth, 1);
    assert.equal(traceWidth, 1.5);
    assert.ok(trace.length > 80);
    if (frame < 3) paint();
  }
  assert.equal(briefer('system').parentNode.hidden, true);
  assert.equal(canvas.renderer.scenes[0].getObjectByName('Simulated target system').visible, false);
});

test('a worker briefer disables Unpin until a recorded target is pinned', async t => {
  const onUnpin = t.mock.fn();
  const { control, pointer, panel, button, briefer, document } = await mountFixture(t, { workers: [worker], onUnpin });
  pointer('pointerdown');
  pointer('pointerup');
  assert.equal(panel.hidden, false);
  const unpin = button('Unpin');
  assert.equal(unpin.disabled, true);
  control.update({ pinned: cloud });
  assert.equal(unpin.disabled, false);
  unpin.focus();
  control.update({ pinned: null });
  assert.equal(unpin.disabled, true);
  assert.ok(document.activeElement === briefer('close'), 'Close receives focus when Unpin is disabled');
  unpin.fire('click');
  assert.equal(onUnpin.mock.callCount(), 0);
});

test('a pinned worker-only entry disables Unpin and does not emit a recorded unpin', async t => {
  const onUnpin = t.mock.fn();
  const entry = { ...worker, name: worker.target, slug: 'lane-3/toi-427-01', workerOnly: true };
  const { panel, picker, button } = await mountFixture(t, { targets: [entry], onUnpin });
  picker.value = '0';
  picker.fire('change');
  assert.equal(panel.hidden, false);
  const unpin = button('Unpin');
  assert.equal(unpin.disabled, true);
  unpin.fire('click');
  assert.equal(onUnpin.mock.callCount(), 0);
});

test('removing the briefed worker or target pin closes the briefer and restores focus', async t => {
  const { control, document, canvas, panel, picker, briefer, pointer } = await mountFixture(t, { workers: [worker] });
  pointer('pointerdown');
  pointer('pointerup');
  assert.equal(panel.hidden, false);
  assert.equal(document.activeElement, briefer('close'));
  control.setWorkers([]);
  assert.equal(panel.hidden, true);
  assert.equal(document.activeElement, canvas);

  picker.focus();
  control.focusTarget(cloud);
  assert.equal(panel.hidden, false);
  assert.equal(document.activeElement, briefer('close'));
  control.update({ pinned: null });
  assert.equal(panel.hidden, true);
  assert.equal(document.activeElement, picker);
});

test('briefer controls zoom, recenter, step, close, and clear the pin', async t => {
  const selected = [];
  const unpin = t.mock.fn();
  const { control, root, panel, picker, button, briefer, document, pointer, paint } = await mountFixture(t, {
    onSelectTarget: target => selected.push(target), onUnpin: unpin,
  });
  picker.focus();
  picker.value = '0';
  picker.fire('change');
  paint();
  const click = label => {
    const control = button(label);
    assert.equal(control.disabled, false);
    control.focus();
    control.fire('click');
    paint();
  };
  assert.equal(button('Prev').disabled, true);
  click('Zoom In');
  close(control.getState().fov, 7.7);
  click('Zoom Out');
  close(control.getState().fov, 13.86);
  pointer('pointerdown');
  pointer('pointermove', 526, 367);
  pointer('pointerup', 526, 367);
  paint();
  assert.notEqual(control.getState().raDeg, cloud.ra_deg);
  assert.equal(panel.hidden, false);
  click('Center');
  assert.equal(control.getState().raDeg, cloud.ra_deg);
  assert.equal(control.getState().decDeg, cloud.dec_deg);
  close(control.getState().fov, 13.86);
  click('Next');
  assert.equal(control.getState().raDeg, colab.ra_deg);
  assert.equal(briefer('title').textContent, colab.name);
  assert.equal(button('Next').disabled, true);
  assert.ok(document.activeElement === briefer('close'), 'Close receives focus when Next is disabled');
  click('Prev');
  assert.equal(control.getState().raDeg, cloud.ra_deg);
  assert.deepEqual(selected, [cloud, colab, cloud]);
  click('×');
  assert.equal(panel.hidden, true);
  assert.equal(document.activeElement, picker);
  assert.match(root.querySelector('.cl-cupola-pinned').textContent, /TOI-427\.01/);
  assert.equal(unpin.mock.callCount(), 0);
  control.focusTarget(cloud);
  paint();
  click('Unpin');
  assert.equal(panel.hidden, true);
  assert.equal(picker.value, '');
  assert.equal(root.querySelector('.cl-cupola-pinned').textContent, '');
  assert.equal(unpin.mock.callCount(), 1);
  assert.deepEqual(selected, [cloud, colab, cloud]);
});

test('disabling a focused stepper restores briefer focus for Escape and Tab', async t => {
  const { canvas, document, panel, briefer, button, key, pointer } = await mountFixture(t);
  pointer('pointerdown');
  pointer('pointerup');
  for (const label of ['Next', 'Prev']) {
    const stepper = button(label);
    assert.equal(stepper.disabled, false);
    stepper.focus();
    stepper.fire('click');
    assert.equal(stepper.disabled, true);
    assert.ok(document.activeElement === briefer('close'), `Close receives focus when ${label} is disabled`);
  }
  assert.equal(key('Escape').defaultPrevented, true);
  assert.equal(panel.hidden, true);
  assert.equal(document.activeElement, canvas);
  assert.equal(key('Tab').defaultPrevented, true);
  assert.equal(document.activeElement, button('2D DECK'));
});

test('Escape closes the briefer first, and Tab wraps across visible enabled controls', async t => {
  const onClose = t.mock.fn();
  const { control, document, trigger, root, panel, picker, button, paint, key } = await mountFixture(t, { onClose });
  const exit = button('2D DECK');
  const reset = button('RESET');
  button('ANDROMEDA').style.display = 'none';
  reset.disabled = true;
  const lastVisible = button('ORION');
  assert.equal(document.activeElement, exit);
  assert.equal(key('Tab', { shiftKey: true }).defaultPrevented, true);
  assert.equal(document.activeElement, lastVisible);
  key('Tab');
  assert.equal(document.activeElement, exit);
  picker.focus();
  control.focusTarget(cloud);
  paint();
  exit.focus();
  key('Tab', { shiftKey: true });
  assert.equal(document.activeElement, button('Unpin'));
  key('Tab');
  assert.equal(document.activeElement, exit);
  button('Center').focus();
  const before = control.getState();
  let bubbled = false;
  root.addEventListener('wheel', () => { bubbled = true; });
  for (const type of ['pointerdown', 'pointermove', 'pointerup']) {
    assert.equal(panel.fire(type).cancelBubble, true);
  }
  assert.equal(panel.fire('wheel', { deltaY: 200 }).defaultPrevented, false);
  assert.equal(bubbled, false);
  paint();
  assert.deepEqual(control.getState(), before);
  key('Escape');
  assert.equal(panel.hidden, true);
  assert.equal(document.activeElement, picker);
  assert.equal(onClose.mock.callCount(), 0);
  key('Escape');
  assert.equal(document.activeElement, trigger);
  assert.equal(document.body.contains(root), false);
  assert.equal(onClose.mock.callCount(), 1);
});

test('modified browser shortcuts pass through without moving the camera or focus', async t => {
  const { control, document, button, key, paint, frames } = await mountFixture(t);
  control.flyTo(300, 35, 26);
  paint();
  const before = control.getState();
  const reset = button('RESET');
  reset.focus();
  for (const [shortcut, modifier] of [
    ['r', 'ctrlKey'], ['r', 'metaKey'], ['=', 'metaKey'], ['=', 'ctrlKey'],
    ['Tab', 'ctrlKey'], ['ArrowLeft', 'altKey'],
  ]) {
    const event = key(shortcut, { [modifier]: true });
    assert.equal(event.defaultPrevented, false, `${modifier}+${shortcut}`);
    assert.equal(event.cancelBubble, false);
    assert.equal(document.activeElement, reset);
    assert.equal(frames.size, 0);
    assert.deepEqual(control.getState(), before);
  }
});

test('a drag tolerates failed pointer capture and keeps the tooltip hidden on release over the briefer', async t => {
  const onSelectTarget = t.mock.fn();
  const { control, canvas, panel, tooltip, pointer, paint } = await mountFixture(t, { onSelectTarget });
  const endOnBriefer = (type, clientX) => panel.fire(type, {
    pointerId: 1, pointerType: 'mouse', clientX, clientY: 350,
  });
  const capture = t.mock.method(canvas, 'setPointerCapture', () => {
    throw new DOMException('Pointer is no longer active', 'NotFoundError');
  });
  control.focusTarget(cloud);
  paint();
  pointer('pointermove');
  assert.equal(tooltip.hidden, false);
  panel.getBoundingClientRect = () => ({ left: 480, right: 780, top: 300, bottom: 600 });
  pointer('pointerdown', 470);
  assert.equal(capture.mock.callCount(), 1);
  assert.equal(canvas.style.cursor, 'grabbing');
  pointer('pointermove', 510);
  paint();
  const afterDrag = control.getState();
  assert.notEqual(afterDrag.raDeg, cloud.ra_deg);
  assert.equal(endOnBriefer('pointerup', 510).cancelBubble, true);
  assert.equal(panel.hidden, false);
  assert.equal(tooltip.hidden, true);
  assert.equal(canvas.style.cursor, 'grab');
  pointer('pointermove', 450);
  paint();
  assert.deepEqual(control.getState(), afterDrag);
  assert.equal(tooltip.hidden, true);

  control.flyTo(cloud.ra_deg, cloud.dec_deg);
  paint();
  for (const type of ['pointerup', 'pointercancel']) {
    pointer('pointerdown', 470);
    assert.equal(endOnBriefer(type, 500).cancelBubble, true);
    assert.equal(canvas.style.cursor, 'grab');
    assert.equal(tooltip.hidden, true);
  }
  assert.equal(onSelectTarget.mock.callCount(), 0);
});

test('pressed Cupola buttons use system highlight colors in forced-colors mode', async () => {
  const css = await readFile(new URL('./cygnus-live.css', cupolaUrl), 'utf8');
  const forcedColors = css.match(/@media\s*\(forced-colors:\s*active\)\s*\{((?:[^{}]|\{[^{}]*\})*)\}/)?.[1];
  assert.ok(forcedColors, 'forced-colors media rule');
  const pressedSelector = '.cl-cupola button[aria-pressed="true"]';
  const pressed = [...forcedColors.matchAll(/([^{}]+)\{([^{}]*)\}/g)]
    .find(([, selectors]) => selectors.split(',').some(selector => selector.trim() === pressedSelector))?.[2];
  assert.ok(pressed, 'pressed Cupola button rule');
  assert.match(pressed, /(?:^|;)\s*color:\s*HighlightText\s*;/);
  assert.match(pressed, /(?:^|;)\s*background(?:-color)?:\s*Highlight\s*;/);
  assert.match(pressed, /(?:^|;)\s*forced-color-adjust:\s*none\s*;/);
});

test('animated camera renders intermediate frames and active worker beacons keep rendering at rest', async t => {
  const { control, canvas, paint, frames } = await mountFixture(t, { reducedMotion: false });
  const [sky] = canvas.renderer.scenes;
  const marker = sky.children.find(child => child.renderOrder === 4);
  const time = marker.material.uniforms.time;
  const start = control.getState();
  assert.equal(frames.size, 0);
  control.flyTo(310, 45, 20);
  assert.equal(frames.size, 1);
  paint();
  const first = control.getState();
  assert.ok(first.fov < start.fov && first.fov > 20);
  assert.equal(first.moving, true);
  assert.equal(frames.size, 1);
  const firstTime = time.value;
  paint();
  assert.ok(control.getState().fov < first.fov);
  assert.ok(time.value > firstTime);
  for (let i = 0; i < 180 && frames.size; i++) paint();
  assert.equal(control.getState().moving, false);
  close(control.getState().fov, 20);
  assert.equal(frames.size, 0);

  control.setWorkers([worker]);
  for (let i = 0; i < 3; i++) {
    assert.equal(frames.size, 1);
    const before = time.value;
    paint();
    assert.ok(time.value > before);
  }
  assert.equal(frames.size, 1);
  control.setWorkers([]);
  paint();
  assert.equal(frames.size, 0);
});

test('the simulated system fades in at deep zoom and stays on the target in reduced motion', async t => {
  const { control, canvas, root, paint, frames } = await mountFixture(t, { pinned: cloud });
  const [sky] = canvas.renderer.scenes;
  const group = sky.getObjectByName('Simulated target system');
  const star = group.getObjectByName('Simulated host star');
  const planet = group.getObjectByName('Simulated transiting companion');
  const corona = group.getObjectByName('Stellar corona');
  const orbit = group.getObjectByName('Simulated companion orbit');
  const { opacity } = star.material.uniforms;
  assert.equal(star.geometry.type, 'SphereGeometry');
  assert.equal(star.material.type, 'ShaderMaterial');
  assert.equal(planet.geometry.type, 'SphereGeometry');
  assert.equal(orbit.type, 'LineLoop');
  assert.equal(corona.geometry.type, 'PlaneGeometry');
  assert.equal(corona.material.uniforms.opacity, opacity);
  assert.notEqual(planet.material.uniforms.opacity, opacity);
  assert.equal(group.visible, false);
  assert.equal(control.getState().fov, 58);
  assert.equal(opacity.value, 0);

  let previousRadius = 0;
  for (const [fov, alpha] of [[24, 0], [19, 0.5], [14, 1], [7.7, 1], [4, 1]]) {
    control.flyTo(cloud.ra_deg, cloud.dec_deg, fov);
    paint();
    assert.equal(group.visible, alpha > 0);
    close(opacity.value, alpha);
    close(orbit.material.opacity, alpha * 0.36);
    close(planet.material.uniforms.opacity.value, alpha * 0.68);
    if (!alpha) continue;
    const direction = icrsToUnitVector(cloud.ra_deg, cloud.dec_deg);
    vectorClose(group.position.toArray(), direction.map(v => 856 * v));
    vectorClose(group.getWorldDirection(new Vector3()).toArray(), direction.map(v => -v));
    const radius = group.scale.x / Math.tan(fov * Math.PI / 360);
    assert.ok(radius > previousRadius);
    previousRadius = radius;
  }
  const channels = starProfileFor(cloud).coreColor.slice(1).match(/../g).map(value => parseInt(value, 16) / 255);
  vectorClose(star.material.uniforms.coreColor.value.toArray(), channels);
  assert.ok(planet.position.z > 1 && Math.hypot(planet.position.x, planet.position.y) < 1 - planet.scale.x);
  assert.ok(root.children.some(child => child.textContent.includes('VISUAL MODEL')));
  assert.equal(frames.size, 0);
  const transit = planet.position.clone();
  control.flyTo(cloud.ra_deg, cloud.dec_deg, 4);
  paint(500);
  assert.ok(planet.position.equals(transit));
  assert.equal(frames.size, 0);
});

test('switching targets at deep zoom updates the shader uniforms and system position', async t => {
  const next = { ...colab, tic: 3003, tmag: 9.86, depth_ppm: 40000 };
  const { control, canvas, paint } = await mountFixture(t, { targets: [cloud, next] });
  const group = canvas.renderer.scenes[0].getObjectByName('Simulated target system');
  const { coreColor, contrast, limbPower } = group.getObjectByName('Simulated host star').material.uniforms;
  control.focusTarget(cloud);
  control.flyTo(cloud.ra_deg, cloud.dec_deg, 7.7);
  paint();
  assert.equal(group.visible, true);
  const initialColor = coreColor.value.clone();
  vectorClose(group.position.toArray(), icrsToUnitVector(cloud.ra_deg, cloud.dec_deg).map(v => v * 856));

  control.focusTarget(next);
  paint();
  assert.equal(control.getState().fov, 7.7);
  assert.equal(group.visible, true);
  const profile = starProfileFor(next);
  assert.notDeepEqual(coreColor.value.toArray(), initialColor.toArray());
  close(contrast.value, profile.granulation);
  close(limbPower.value, profile.limbDarkening);
  vectorClose(group.position.toArray(), icrsToUnitVector(next.ra_deg, next.dec_deg).map(v => v * 856));
});

test('Cupola and Briefer remove the companion, orbit, and transit model after a rejection or T0 refresh', async t => {
  const { control, canvas, briefer, paint } = await mountFixture(t, { targets: [cloud] });
  const group = canvas.renderer.scenes[0].getObjectByName('Simulated target system');
  const star = group.getObjectByName('Simulated host star');
  const corona = group.getObjectByName('Stellar corona');
  const planet = group.getObjectByName('Simulated transiting companion');
  const orbit = group.getObjectByName('Simulated companion orbit');
  const system = briefer('system'), curve = briefer('curve');
  const spectral = starProfileFor(cloud).spectralClass;
  control.focusTarget(cloud);
  for (const [metadata, state, label] of [
    [{ tier: 'closed' }, 'rejected', 'Closed'],
    [{ disposition: 'rejected_artifact' }, 'rejected', 'Closed'],
    [{ tier: 'incomplete' }, 'rejected', 'Incomplete'],
    [{ tier: 'T0' }, 'null', 'T0 null'],
    [{ tier: undefined }, 'none', 'Evidence unavailable'],
  ]) {
    control.setTargets([cloud]);
    paint();
    assert.equal(planet.visible, true);
    assert.equal(orbit.visible, true);
    assert.equal(curve.parentNode.hidden, false);

    // Only the evidence metadata changes. The target and its measured depth stay the same.
    const refreshed = { ...cloud, ...metadata };
    control.setTargets([refreshed]);
    paint();
    const { certainty } = starProfileFor(refreshed);
    assert.equal(certainty, companionCertaintyFor(refreshed));
    assert.deepEqual([certainty.state, certainty.showCompanion, certainty.showOrbit, certainty.opacity],
      [state, false, false, 0]);
    assert.equal(group.visible, true);
    assert.deepEqual(group.children.filter(child => child.visible), [star, corona]);
    assert.equal(star.material.uniforms.opacity.value, 1);
    assert.equal(planet.material.uniforms.opacity.value, 0);
    assert.equal(orbit.material.opacity, 0);
    assert.equal(system.parentNode.hidden, false);
    const caption = `Visual model · ${spectral}-type · ${label} (no companion)`;
    assert.equal(system.getAttribute('aria-label'), caption);
    assert.equal(system.parentNode.querySelector('figcaption').textContent, caption);
    assert.equal(curve.parentNode.hidden, true);
    const { commands } = system.context;
    const disks = commands.filter(([op, , path]) => op === 'fill' && path[0][0] === 'arc');
    assert.equal(disks.length, 1);
    assert.ok(disks[0][1].stops.some(([, color]) => color === starProfileFor(refreshed).coreColor));
    assert.ok(!commands.some(([op]) => op === 'stroke'));
  }
});

test('Cupola and Briefer grade companion opacity and orbit style from T1 through confirmed', async t => {
  const { control, canvas, briefer, paint } = await mountFixture(t, { targets: [cloud] });
  const group = canvas.renderer.scenes[0].getObjectByName('Simulated target system');
  const planet = group.getObjectByName('Simulated transiting companion');
  const orbit = group.getObjectByName('Simulated companion orbit');
  const system = briefer('system');
  const grades = [
    [{ tier: 'T1' }, 'Potential companion', 0.36, 0.20],
    [{ tier: 'T2' }, 'Indicative companion', 0.68, 0.36],
    [{ tier: 'T3' }, 'Strong candidate (T3)', 0.88, 0.55],
    [{ tier: 'T4' }, 'Certain companion', 1, 0.70],
    [{ tier: 'T2', disposition: 'confirmed' }, 'Certain companion', 1, 0.70],
  ];
  control.focusTarget(cloud);
  control.flyTo(cloud.ra_deg, cloud.dec_deg, 19);
  for (const [metadata, label, opacity, orbitOpacity] of grades) {
    const row = { ...cloud, ...metadata };
    control.setTargets([row]);
    paint();
    assert.equal(planet.visible, true);
    assert.equal(orbit.visible, true);
    const outline = row.tier === 'T1';
    const dashed = opacity <= 0.68;
    const { certainty, limbColor } = starProfileFor(row);
    assert.equal(certainty.label, label);
    assert.equal(certainty.opacity, opacity);
    assert.equal(planet.material.uniforms.outlineOnly.value, Number(outline));
    close(planet.material.uniforms.opacity.value, 0.5 * opacity);
    close(orbit.material.opacity, 0.5 * orbitOpacity);
    assert.ok(orbit.geometry.hasAttribute('lineDistance'));
    assert.equal(orbit.material.gapSize > 0, dashed);
    assert.ok(system.getAttribute('aria-label').endsWith(label));
    const { commands } = system.context;
    const disk = commands.find(([op, fill]) => op === 'fill' && fill === '#071018');
    assert.equal(disk?.[3], outline ? undefined : opacity);
    const [, , path, , rimAlpha, rimDash] = commands.find(([op, stroke]) => op === 'stroke' && stroke === limbColor);
    close(path[0][5] - path[0][4], dashed ? 2 * Math.PI : 1.64);
    assert.equal(rimAlpha, outline ? 0.42 : opacity);
    assert.deepEqual(rimDash, dashed ? [2, 2] : []);
    const track = commands.find(([op, , path]) => op === 'stroke' && path.length === 65);
    assert.equal(track[4], orbitOpacity);
    assert.deepEqual(track[5], dashed ? [3, 4] : []);
  }
});

test('close-up opacity fades the pinned marker and preserves the other target and worker', async t => {
  const { control, canvas, paint } = await mountFixture(t, { pinned: cloud, workers: [worker] });
  const marker = canvas.renderer.scenes[0].children.find(child => child.renderOrder === 4);
  const { closeUpOpacity } = marker.material.uniforms;
  const { pinned, workerActive } = marker.geometry.attributes;
  assert.deepEqual([...pinned.array], [1, 0, 0]);
  assert.deepEqual([...workerActive.array], [0, 0, 1]);
  assert.match(marker.material.vertexShader, /selected = pinned;/);
  assert.match(marker.material.fragmentShader, /opacity \* \(1\.0 - selected \* closeUpOpacity\)/);
  for (const [fov, opacity] of [[58, 0], [19, 0.5], [14, 1]]) {
    control.flyTo(cloud.ra_deg, cloud.dec_deg, fov);
    paint();
    close(closeUpOpacity.value, opacity);
  }
  control.update({ pinned: null });
  paint();
  assert.deepEqual([...marker.geometry.attributes.pinned.array], [0, 0, 0]);
  assert.equal(closeUpOpacity.value, 0);
});

test('the companion completes an orbit and the phase marker follows the transiting companion', async t => {
  const { control, canvas, briefer, paint, frames } = await mountFixture(t, { reducedMotion: false });
  control.focusTarget(cloud);
  const group = canvas.renderer.scenes[0].getObjectByName('Simulated target system');
  const star = group.getObjectByName('Simulated host star');
  const planet = group.getObjectByName('Simulated transiting companion');
  const curve = briefer('curve');
  const phaseX = () => curve.context.commands.find(([op, style]) => op === 'fill' && style === '#ffcf85')?.[2][0][1];
  const projectedPhase = () => (phaseX() - 43) / (curve.clientWidth - 14 - 43) * 0.30 - 0.15;
  const { orbitSeconds } = starProfileFor(cloud);
  for (let i = 0; i < 24; i++) paint(50);
  assert.equal(group.visible, true);
  assert.equal(control.getState().moving, false);
  const start = planet.position.clone();
  close(projectedPhase(), star.material.uniforms.time.value / orbitSeconds);
  const p1 = phaseX();
  paint(50);
  assert.ok(phaseX() > p1);
  assert.notDeepEqual(planet.position.toArray(), start.toArray());
  for (let i = 0; i < Math.ceil(orbitSeconds / 0.05 / 2); i++) paint(50);
  assert.ok(planet.position.z < -1);
  assert.equal(phaseX(), undefined);
  for (let i = 0; i < Math.ceil(orbitSeconds / 0.05 / 2); i++) paint(50);
  assert.ok(planet.position.z > 1);
  assert.ok(Number.isFinite(phaseX()));

  briefer('close').fire('click');
  paint(50);
  assert.equal(frames.size, 1);
  control.flyTo(cloud.ra_deg, cloud.dec_deg, 58);
  for (let i = 0; i < 100 && frames.size; i++) paint(50);
  assert.equal(group.visible, false);
  assert.equal(frames.size, 0);
});

test('WebGL context loss cancels frames and restoration resumes rendering and picking', async t => {
  const { control, root, canvas, tooltip, pointer, paint, frames } = await mountFixture(t);
  const status = root.children.find(element => element.getAttribute('role') === 'status');
  pointer('pointermove');
  assert.equal(tooltip.hidden, false);
  const before = control.getState().fov;
  control.flyTo(cloud.ra_deg, cloud.dec_deg, 20);
  assert.equal(frames.size, 1);

  assert.equal(canvas.fire('webglcontextlost').defaultPrevented, true);
  assert.match(status.textContent, /WebGL paused/);
  assert.equal(tooltip.hidden, true);
  pointer('pointermove');
  assert.equal(tooltip.hidden, true);
  assert.equal(frames.size, 0);
  paint();
  assert.equal(control.getState().fov, before);

  canvas.fire('webglcontextrestored');
  await Promise.resolve();
  assert.equal(status.textContent, '');
  assert.equal(frames.size, 1);
  paint();
  assert.equal(control.getState().fov, 20);
  pointer('pointermove');
  assert.equal(tooltip.hidden, false);
});

test('an opaque bezel mesh blocks picking a target behind it', async t => {
  const onSelectTarget = t.mock.fn();
  const { canvas, tooltip, pointer } = await mountFixture(t, { onSelectTarget });
  const [, structure] = canvas.renderer.scenes;
  const sill = structure.getObjectByName('Angled console sill');
  sill.position.set(0, 0, 0);
  sill.updateWorldMatrix(true, false);
  assert.equal(sill.material.transparent, false);
  pointer('pointermove');
  assert.equal(tooltip.hidden, true);
  pointer('pointerdown');
  pointer('pointerup');
  assert.equal(onSelectTarget.mock.callCount(), 0);

  sill.material.transparent = true;
  pointer('pointermove');
  assert.equal(tooltip.hidden, false);
  pointer('pointerdown');
  pointer('pointerup');
  assert.deepEqual(onSelectTarget.mock.calls[0]?.arguments, [cloud]);
});

test('the projected deck leaves 88 to 92 percent clear at home and at deep zoom across aspect ratios', async t => {
  const { control, document, canvas, paint } = await mountFixture(t);
  const renderer = canvas.renderer;
  const deck = renderer.scenes[1].getObjectByName('Cupola deck');
  const opaqueMeshes = deck.children.filter(part => part.isMesh && !part.material.transparent);
  const ray = new Raycaster(), pixel = new Vector2();
  const clearFraction = () => {
    const bins = 72;
    let clear = 0;
    for (let y = 0; y < bins; y++) {
      for (let x = 0; x < bins; x++) {
        pixel.set(2 * (x + 0.5) / bins - 1, 2 * (y + 0.5) / bins - 1);
        ray.setFromCamera(pixel, renderer.cameras[1]);
        if (ray.intersectObjects(opaqueMeshes, false).length === 0) clear++;
      }
    }
    return clear / bins ** 2;
  };
  for (const [width, height] of [[1000, 700], [375, 667], [1920, 800]]) {
    Object.assign(document.viewport, { width, height });
    document.defaultView.dispatchEvent(new Event('resize'));
    close(deck.scale.x / deck.scale.y, width / height);
    control.flyTo(270, 66.56, 58);
    paint();
    close(renderer.cameras[1].aspect, width / height);
    const home = clearFraction();
    assert.ok(home > 0.88 && home < 0.92, `${width} × ${height} home opening ${home}`);
    control.flyTo(310, 45, 4);
    paint();
    const zoomed = clearFraction();
    assert.ok(zoomed > 0.88 && zoomed < 0.92, `${width} × ${height} deep-zoom opening ${zoomed}`);
    t.diagnostic(`At ${width} × ${height}, ${(100 * home).toFixed(1)}% of sampled rays cleared the deck at home and ${(100 * zoomed).toFixed(1)}% cleared it after slewing to 4°.`);
  }
});

test('the deck shifts on slew, moves closer at deep zoom, and disposes all resources once', async t => {
  const { control, canvas, paint, frames } = await mountFixture(t);
  const renderer = canvas.renderer;
  const [sky, structure] = renderer.scenes;
  const deck = structure.getObjectByName('Cupola deck');
  const home = deck.position.clone();
  const rotation = deck.rotation.clone();
  const rail = deck.getObjectByName('Cylindrical grab rail');
  assert.equal(rail.geometry.type, 'CylinderGeometry');
  assert.ok(deck.children.filter(part => part.name === 'Grab rail mounting bracket').length >= 2);
  assert.equal(deck.children.filter(part => part.name === 'Radial mullion').length, 8);
  assert.ok(deck.getObjectByName('Panoramic glass rim').material.opacity < 0.1);
  assert.ok(deck.children.some(part => part.isPointLight));
  assert.ok(structure.children.some(part => part.isHemisphereLight));

  control.focusTarget(cloud);
  control.flyTo(310, 45, 4);
  paint();
  assert.notEqual(deck.position.x, home.x);
  assert.notEqual(deck.rotation.x, rotation.x);
  assert.ok(deck.position.z > home.z && deck.position.z - home.z < 0.3);
  const marker = sky.children.find(child => child.renderOrder === 4);
  const obsolete = marker.geometry;
  const disposed = t.mock.fn();
  obsolete.addEventListener('dispose', disposed);
  control.setTargets([cloud]);
  assert.equal(disposed.mock.callCount(), 1);

  const resources = new Map();
  for (const scene of [sky, structure]) {
    scene.traverse(({ geometry, material }) => {
      for (const resource of [geometry, material]) {
        if (resource && !resources.has(resource)) {
          const dispose = t.mock.fn();
          resource.addEventListener('dispose', dispose);
          resources.set(resource, dispose);
        }
      }
    });
  }
  const group = sky.getObjectByName('Simulated target system');
  assert.equal(group.visible, true);
  for (const { geometry, material } of group.children) {
    assert.ok(resources.has(geometry) && resources.has(material));
  }
  assert.ok(resources.size > 40);
  control.destroy();
  control.destroy();
  for (const dispose of resources.values()) assert.equal(dispose.mock.callCount(), 1);
  assert.equal(disposed.mock.callCount(), 1);
  assert.equal(renderer.disposed, true);
  assert.equal(renderer.contextLost, true);
  assert.equal(frames.size, 0);
});
