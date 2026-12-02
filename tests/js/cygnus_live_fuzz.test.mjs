import assert from 'node:assert/strict';
import {createHash, generateKeyPairSync, sign} from 'node:crypto';
import {setImmediate as nextTurn} from 'node:timers/promises';
import test from 'node:test';
import {
  createLiveEngine, FIXED_KEY_ID, MAX_ENVELOPE_BYTES, MAX_LIVE_RING,
} from '../../src/cygnus/publish/static/cygnus-live-engine.js';

const START = Date.parse('2026-11-27T16:45:00Z');
const STREAM = 'https://offline.test/events';
const MANIFEST = 'https://offline.test/history/manifest.json';
const {privateKey, publicKey} = generateKeyPairSync('ed25519');
const spki = publicKey.export({type: 'spki', format: 'der'}).toString('base64');
const utc = ms => new Date(ms).toISOString().replace('.000Z', 'Z');
const cycle = n => 'sweep-1000-v7-b' + String(n).padStart(2, '0');
const keyOf = row => row.batch + '/' + row.slug;
const SHARDS = [1, 101, 2, 102, 3, 103, 4, 104, 5, 105, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15];

function randomFor(seed) {
  let word = seed;
  return limit => {
    word ^= word << 13;
    word ^= word >>> 17;
    word ^= word << 5;
    return (word >>> 0) % limit;
  };
}

function fakeClock() {
  let now = START;
  let id = 0;
  const timers = new Map();
  function add(fn, delay, repeat) {
    timers.set(++id, {fn, at: now + delay, repeat: repeat ? delay : 0});
    return id;
  }
  return {
    nowFn: () => now,
    setTimeoutFn: (fn, delay) => add(fn, delay, false),
    setIntervalFn: (fn, delay) => add(fn, delay, true),
    clearTimeoutFn: timer => timers.delete(timer),
    clearIntervalFn: timer => timers.delete(timer),
    replayTimers: () => [...timers.values()].filter(timer => timer.repeat).length,
    tick(ms) {
      const until = now + ms;
      for (;;) {
        const next = [...timers].sort((a, b) => a[1].at - b[1].at)[0];
        if (!next || next[1].at > until) break;
        const [timer, item] = next;
        now = item.at;
        if (item.repeat) item.at += item.repeat;
        else timers.delete(timer);
        item.fn();
      }
      now = until;
    },
  };
}

const descendants = (node, predicate) => node.children.flatMap(child =>
  [...(predicate(child) ? [child] : []), ...descendants(child, predicate)]);

class Element extends EventTarget {
  children = [];
  parentNode = null;
  attributes = new Map();
  dataset = {};
  style = {setProperty(name, value) { this[name] = value; }};
  clientLeft = 0;
  clientTop = 0;
  scrollLeft = 0;
  scrollTop = 0;
  value = '';
  disabled = false;

  constructor(tag, ownerDocument) {
    super();
    this.tag = tag;
    this.tagName = tag.toUpperCase();
    this.ownerDocument = ownerDocument;
  }

  get parentElement() { return this.parentNode; }
  get childElementCount() { return this.children.length; }
  get firstElementChild() { return this.children[0]; }
  get lastElementChild() { return this.children.at(-1); }
  get isConnected() { return this === this.ownerDocument.body || Boolean(this.parentNode?.isConnected); }
  get clientWidth() { return this.getBoundingClientRect().width; }
  get clientHeight() { return this.getBoundingClientRect().height; }
  get className() { return this.getAttribute('class') ?? ''; }
  set className(value) { this.setAttribute('class', value); }
  getAttribute(name) { return this.attributes.get(name); }
  setAttribute(name, value) {
    this.attributes.set(name, String(value));
    if (name === 'value') this.value = String(value);
    if (name === 'hidden' || name === 'disabled') this[name] = true;
  }
  hasAttribute(name) { return this.attributes.has(name); }
  removeAttribute(name) {
    this.attributes.delete(name);
    if (name === 'hidden' || name === 'disabled') this[name] = false;
  }
  matches(selector) {
    return selector.split(',').some(item => {
      const part = item.trim();
      if (part === ':disabled') return this.disabled;
      if (part === '[hidden]') return Boolean(this.hidden);
      if (part.startsWith('[')) return this.hasAttribute(part.slice(1, -1));
      return part.startsWith('.') ? this.className.split(' ').includes(part.slice(1)) : this.tag === part;
    });
  }
  closest(selector) { return this.matches(selector) ? this : this.parentElement?.closest(selector) ?? null; }
  querySelectorAll(selector) { return descendants(this, el => el.matches(selector)); }
  contains(el) { return Boolean(el && (this === el || this.contains(el.parentNode))); }
  append(...children) {
    for (const child of children) if (child instanceof Element) this.insertBefore(child, null);
  }
  insertBefore(child, before) {
    child.remove();
    this.children.splice(before ? this.children.indexOf(before) : this.children.length, 0, child);
    child.parentNode = this;
    if (child.matches('.cl-cupola')) {
      this.ownerDocument.peakOverlays = Math.max(this.ownerDocument.peakOverlays,
        this.querySelectorAll('.cl-cupola').length);
    }
  }
  remove() {
    const parent = this.parentNode;
    if (!parent) return;
    parent.children.splice(parent.children.indexOf(this), 1);
    this.parentNode = null;
  }
  replaceChildren(...children) {
    for (const child of [...this.children]) child.remove();
    this.append(...children);
  }
  focus() {
    const prior = this.ownerDocument.activeElement;
    if (prior === this) return;
    this.ownerDocument.activeElement = this;
    prior?.dispatchEvent(new Event('blur'));
    this.dispatchEvent(new Event('focus'));
  }
  getBoundingClientRect() {
    const small = this.matches('.cl-punch-cell, .cl-punch-summary, .cl-batch-button, .cl-register');
    const sky = this.parentElement?.matches('.cl-sky, .cl-silhouette') ?? false;
    const width = small ? 24 : 320;
    const height = small ? 24 : sky ? 320 : 120;
    const left = small ? 24 * this.parentElement.children.indexOf(this) : 0;
    return {width, height, left, top: 0, bottom: height, right: width + left};
  }
  getClientRects() {
    if (!this.isConnected) return [];
    for (let element = this; element; element = element.parentElement) {
      if (element.hidden || element.style.display === 'none') return [];
    }
    return [this.getBoundingClientRect()];
  }
  getContext(type) {
    if (type !== '2d') return null;
    return Object.fromEntries([
      'setTransform', 'fillRect', 'beginPath', 'arc', 'stroke', 'moveTo', 'lineTo', 'fillText',
      'save', 'restore', 'fill', 'strokeRect', 'clearRect', 'drawImage', 'rect', 'clip', 'setLineDash',
    ].map(method => [method, (...args) => {
      for (const value of args) {
        if (typeof value === 'number' && !Number.isFinite(value)) {
          this.ownerDocument.errors.push(new Error(method + ' received ' + value));
        }
      }
    }]));
  }
}

function dispatch(element, type, props = {}) {
  const event = new Event(type, {cancelable: true});
  for (const [name, value] of Object.entries(props)) Object.defineProperty(event, name, {value});
  element.dispatchEvent(event);
  return event;
}

function target(number, i, random) {
  const tic = 10000 + 10 * number + i;
  return {
    slug: 'tic-' + tic, name: 'TIC ' + tic, tic, batch: cycle(number),
    ra_deg: (tic * 137.507764) % 360, dec_deg: 15 + random(65),
    frame: 'ICRS', epoch: 'J2015.5', tier: i === 0 ? 'T2' : 'T0',
    disposition: i === 0 ? 'CLOSED_AFTER_INDEPENDENT_AUDIT' : null,
    depth_ppm: i === 0 ? 325 : null, depth_err_ppm: null, event_bjd: null, time_scale: 'BJD_TDB',
    tmag: null, period_days: null, loc: null, source_url: null,
  };
}

function historyFiles() {
  const files = new Map();
  const runs = ['v6', 'pre-v6'].map(run => {
    const slug = 'history-' + run;
    const entry = {...target(10, 0, () => 1), slug, name: 'History ' + run, batch: 'batch-' + run};
    const counts = run === 'v6' ? {T2: 1, T0: 23} : {T2: 1};
    const bytes = JSON.stringify({
      schema: 'cygnus.live_history_chunk/1', run, targets: [entry],
      batches: [{cycle: entry.batch, finished_utc: utc(START), elapsed_s: 50, counts,
        target_indices: [0], index: 1}],
    });
    const path = run + '.json';
    files.set(new URL(path, MANIFEST).href, bytes);
    return {run, title: run, total_targets: (counts.T0 ?? 0) + 1, recorded_targets: 1, n_batches: 1, tier_totals: counts,
      chunks: [{id: run, path, sha256: createHash('sha256').update(bytes).digest('hex'), n_targets: 1, n_batches: 1}]};
  });
  files.set(MANIFEST, JSON.stringify({
    schema: 'cygnus.live_history/1', generated_utc: utc(START), default_run: 'v6', runs,
  }));
  return files;
}

async function waitFor(predicate, label) {
  const deadline = performance.now() + 4000;
  while (!predicate()) {
    assert.ok(performance.now() < deadline, 'Waiting for ' + label);
    await nextTurn();
  }
}

function wire(body, invalid = false) {
  const payload = JSON.stringify(body);
  const signature = sign(null, Buffer.from(payload), privateKey);
  if (invalid) signature[0] ^= 1;
  return JSON.stringify({schema: 'cygnus.live_frame/3', kid: FIXED_KEY_ID, payload,
    sig: signature.toString('base64url')});
}

async function mount(t, hash = '', withAudio = false) {
  const clock = fakeClock();
  const uiClock = fakeClock();
  const raf = new Map();
  let nextFrame = 0;
  const window = new EventTarget();
  const document = new EventTarget();
  const location = new URL('https://offline.test/live/' + hash);
  const media = Object.assign(new EventTarget(), {matches: true});
  Object.assign(window, {
    innerWidth: 320, innerHeight: 320, devicePixelRatio: 1, location,
    history: {replaceState: (_state, _title, value) => { location.hash = value; }},
    matchMedia: () => media,
    getComputedStyle: element => ({visibility: element.style.visibility ?? 'visible'}),
    setTimeout: uiClock.setTimeoutFn, clearTimeout: uiClock.clearTimeoutFn,
    setInterval: uiClock.setIntervalFn, clearInterval: uiClock.clearIntervalFn,
    requestAnimationFrame(callback) { raf.set(++nextFrame, callback); return nextFrame; },
    cancelAnimationFrame: id => raf.delete(id),
  });
  Object.assign(document, {
    hidden: false, baseURI: location.href, defaultView: window, errors: [], peakOverlays: 0,
    querySelectorAll: () => [], createElement: tag => new Element(tag, document),
  });
  document.body = document.createElement('body');
  const root = document.createElement('div');
  root.dataset.historyUrl = MANIFEST;
  document.body.append(root);

  const links = [];
  class Source {
    constructor(url) { this.url = url; links.push(this); }
    close() { this.closed = true; }
    send(data) { this.onmessage({data}); }
  }
  const history = historyFiles();
  const requests = [];
  const tones = [];
  const noOp = () => {};
  const parameter = () => ({
    setTargetAtTime: noOp, setValueAtTime: noOp,
    linearRampToValueAtTime: noOp, exponentialRampToValueAtTime: noOp,
  });
  class AudioContext {
    state = 'running';
    get currentTime() { return (clock.nowFn() - START) / 1000; }
    createGain() { return {gain: parameter(), connect: noOp}; }
    createBiquadFilter() { return {frequency: parameter(), Q: parameter(), connect: noOp}; }
    createOscillator() {
      return {
        frequency: {...parameter(), setValueAtTime(value) { this.value = value; }},
        connect: noOp, stop: noOp,
        start() { tones.push([this.type, this.frequency.value]); },
      };
    }
  }
  let releaseHistory;
  const waitingHistory = new Promise(resolve => { releaseHistory = resolve; });
  function fetchFn(url, options) {
    if (url === MANIFEST) return waitingHistory.then(() => new Response(history.get(url)));
    if (history.has(url)) return Promise.resolve(new Response(history.get(url)));
    if (url !== 'https://offline.test/targets') return Promise.resolve(new Response(null, {status: 404}));
    return new Promise(resolve => {
      requests.push({
        answered: false, signal: options.signal,
        answer(status, body) {
          this.answered = true;
          resolve(new Response(body ? JSON.stringify(body) : null, {status}));
        },
      });
    });
  }
  const oldGlobals = new Map();
  for (const [name, value] of Object.entries({
    window, document, fetch: fetchFn,
    MutationObserver: class { observe() {} disconnect() {} },
    getComputedStyle: () => ({getPropertyValue: () => ''}),
    reportError: error => document.errors.push(error),
    ...(withAudio ? {AudioContext} : {}),
  })) {
    oldGlobals.set(name, Object.getOwnPropertyDescriptor(globalThis, name));
    Object.defineProperty(globalThis, name, {configurable: true, writable: true, value});
  }
  const engine = createLiveEngine({
    ...clock, EventSourceCtor: Source, fetchFn, randomFn: () => 0, streamUrl: STREAM,
    pubkeySpkiB64: spki, historyUrl: MANIFEST,
  });
  const {mountLiveDiagrams} = await import('../../src/cygnus/publish/static/cygnus-live-diagrams.js');
  const destroy = mountLiveDiagrams(root, {engine});
  t.after(() => {
    destroy();
    for (const [name, value] of oldGlobals) {
      if (value) Object.defineProperty(globalThis, name, value);
      else delete globalThis[name];
    }
    assert.equal(document.body.querySelectorAll('.cl-cupola').length, 0);
    assert.equal(clock.replayTimers(), 0);
    assert.equal(raf.size, 0);
  });
  return {
    engine, clock, window, document, links, requests, releaseHistory, tones,
    ui: name => document.body.querySelectorAll('.' + name),
    draw() {
      const callbacks = [...raf.values()];
      raf.clear();
      for (const render of callbacks) render(clock.nowFn() - START);
    },
  };
}

function view(h) {
  const inspector = h.ui('cl-inspector')[0];
  const slider = h.ui('cl-track')[0].lastElementChild;
  const picker = h.ui('cl-sky-select')[0];
  const run = h.ui('cl-run')[0].firstElementChild;
  return {
    picker, slider, run, title: inspector.querySelectorAll('h3')[0], options: picker.lastElementChild.children,
    mode: h.ui('cl-mode-switch')[0], cells: h.ui('cl-punch-cell'), summaries: h.ui('cl-punch-summary'),
    buttons: h.ui('cl-batch-button'), source: h.ui('cl-target-source')[0],
  };
}

async function runScenario(t, seed, overflow) {
  const random = randomFor(seed);
  const h = await mount(t, '#target=history-pre-v6');
  const {engine, window, clock, document, requests} = h;
  const state = engine.getState;
  const pick = rows => rows[random(rows.length)];
  const groups = SHARDS.map((n, index) => {
    const rows = Array.from({length: 2 + random(8)}, (_, i) => target(n, i, random));
    return {rows, batch: {cycle: cycle(n), finished_utc: utc(START + index * 1000), elapsed_s: 30 + n,
      counts: {T2: 1, T0: rows.length - 1, closed: 1}}};
  });
  const worker = {lane: 0, target: 'TIC 999999', stage: 'fetch', ra_deg: 87, dec_deg: 48};
  const event = {...worker, slug: 'tic-999999', tic: 999999, cycle: cycle(15)};
  let progress = 0;
  let sequence = 0;
  let priorBody;
  let expectedPin = null;
  let stepNumber = 0;
  let trimmedFrames = 0;
  const fromSse = new Set();
  const exercised = new Set();
  let heldFrame;

  function check() {
    h.draw();
    assert.deepEqual(document.errors, []);
    assert.ok(document.peakOverlays <= 1);
    const s = state();
    const v = view(h);
    assert.equal(clock.replayTimers(), Number(s.cursorMode === 'REPLAY'));
    if (s.frameCount === 0) assert.equal(s.frameIndex, -1);
    else assert.ok(s.frameIndex >= 0 && s.frameIndex < s.frameCount);
    if (s.cursorMode === 'LIVE') {
      assert.equal(s.usingHistory, false);
      assert.equal(s.frameIndex, s.frameCount - 1);
    }
    if (s.usingHistory) assert.equal(s.runs.find(run => run.run === s.activeRun)?.history, true);
    assert.equal(v.mode.dataset.mode, s.cursorMode === 'LIVE' ? 'live' : 'replay');
    assert.equal(Number(v.slider.max), Math.max(0, s.frameCount - 1));
    assert.equal(Number(v.slider.value), Math.max(0, s.frameIndex));
    if (s.selectedWorkerLane !== null) assert.ok(s.workers.some(row => row.lane === s.selectedWorkerLane));
    if (s.targets.length && s.selectedWorkerLane === null) assert.ok(v.options.length > 0, 'Empty radar');
    if (s.cursorMode === 'LIVE' && s.selectedWorkerLane === null) {
      assert.deepEqual(new Set(v.options.map(option => option.value)), new Set(s.targets.map(keyOf)));
    }
    const counts = new Map(s.batches.map(batch => [batch.cycle, Object.values(batch.counts).reduce((a, b) => a + b, 0)]));
    assert.equal(new Set(v.buttons.map(button => button.title)).size, v.buttons.length);
    for (const button of v.buttons) {
      const column = button.parentElement.lastElementChild;
      if (counts.has(button.title)) assert.equal(column.childElementCount, counts.get(button.title), button.title);
    }
    for (const id of counts.keys()) assert.ok(v.buttons.some(button => button.title === id), id);
    if (s.activeRun === 'v7') {
      const expectedCycles = groups.map(group => group.batch.cycle).filter(cycle => counts.has(cycle));
      assert.deepEqual(s.batches.map(batch => batch.cycle), expectedCycles, 'Engine batch order changed');
      assert.deepEqual(v.buttons.map(button => button.title).filter(cycle => counts.has(cycle)), expectedCycles,
        'Rendered batch order changed');
      const keys = new Set(s.targets.map(keyOf));
      for (const id of fromSse) assert.ok(keys.has(id), 'Lost SSE target ' + id);
    }
    const pressed = [...v.cells, ...v.summaries].filter(cell => cell.getAttribute('aria-pressed') === 'true');
    const pinnedName = expectedPin && (s.targets.find(row => keyOf(row) === expectedPin.key)?.name ?? expectedPin.name);
    assert.ok(pressed.length <= 1);
    if (expectedPin) {
      assert.equal(s.activeRun, expectedPin.run);
      assert.equal(h.ui('cl-follow')[0].hidden, false);
      assert.equal(v.source.dataset.selection, 'pinned');
      assert.equal(v.title.textContent, pinnedName);
      if (v.cells.some(cell => cell.dataset.key === expectedPin.key)) {
        assert.equal(pressed[0]?.dataset.key, expectedPin.key);
        assert.equal(s.activeTargetBatch + '/' + s.activeTarget, expectedPin.key, 'Engine pin must match the deck');
      }
    } else {
      assert.ok(h.ui('cl-follow')[0].hidden, 'An unrequested pin became visible');
      assert.equal(pressed.length, 0);
      assert.equal(s.activeTarget, null);
    }
    const cupola = h.ui('cl-cupola-pinned')[0];
    if (cupola && expectedPin && !expectedPin.summary) assert.ok(cupola.textContent.includes(pinnedName));
    else if (cupola) assert.equal(cupola.textContent, '');
  }

  async function step(label, action) {
    stepNumber += 1;
    const run = state().activeRun;
    const previousPin = expectedPin;
    try {
      await action();
      if (state().activeRun !== run && previousPin === expectedPin) expectedPin = null;
      check();
    } catch (error) {
      throw new Error('Seed ' + seed + ', step ' + stepNumber + ' (' + label + ')\n' + error.message, {cause: error});
    }
  }

  async function send(overrides = {}, {duplicate = false, invalid = false} = {}) {
    const source = h.links.at(-1);
    assert.ok(!source.closed);
    clock.tick(1000);
    const done = groups.slice(0, progress);
    const body = duplicate ? {...priorBody, seq: ++sequence, utc: utc(clock.nowFn()), kind: 'heartbeat'} : {
      run: 'v7', seq: ++sequence, utc: utc(clock.nowFn()), kind: 'delta', expected_interval_s: 2,
      session: 'cygnus-v7', host: 'Cloud CPU (1 vCPU)', processed_targets: done.reduce((n, group) => n + group.rows.length, 0),
      spoc_sectors: 98, target_goal: 1000, n_batches: progress, tier_totals: {T2: progress},
      current_cycle: progress < groups.length ? groups[progress].batch.cycle : cycle(sequence % 2 ? 15 : 105),
      workers: [worker], recent_events: [{...event, updated_utc: utc(clock.nowFn())}],
      recent_batches: done.slice(-8).map(group => group.batch),
      targets: done.slice(-2).flatMap(group => group.rows).slice(-20), ...overrides,
    };
    const stats = state().stats;
    let raw = wire(body, invalid);
    if (Buffer.byteLength(raw) > MAX_ENVELOPE_BYTES) {
      trimmedFrames += 1;
      while (Buffer.byteLength(raw) > MAX_ENVELOPE_BYTES) {
        const rows = ['targets', 'recent_events', 'recent_batches', 'workers'].map(field => body[field]).find(rows => rows?.length);
        assert.ok(rows);
        rows.shift();
        raw = wire(body, invalid);
      }
    }
    source.send(raw);
    if (invalid) {
      await waitFor(() => state().stats.droppedInvalidSig === stats.droppedInvalidSig + 1, 'signature rejection');
    } else {
      await waitFor(() => state().lastVerifiedUtc === new Date(clock.nowFn()).toISOString(), 'new signed UTC');
      assert.equal(state().stats.accepted, stats.accepted + Number(!duplicate));
      for (const row of body.targets ?? []) fromSse.add(keyOf(row));
      priorBody = body;
    }
  }

  async function answer(request, status, count = progress, version = clock.nowFn(), rows) {
    assert.ok(request && !request.answered, 'Missing catalog request');
    const done = groups.slice(0, count);
    request.answer(status, status === 200 ? {
      schema: 'cygnus.live_targets/1', run: 'v7', utc: utc(version), n_batches: done.length,
      batches: done.map(group => group.batch), targets: rows ?? done.flatMap(group => group.rows),
    } : null);
    await nextTurn();
  }

  const outstanding = () => requests.filter(request => !request.answered && !request.signal.aborted);
  const click = el => { if (el && !el.disabled) dispatch(el, 'click'); };
  const goLive = () => click(view(h).mode.firstElementChild);
  const pause = () => click(view(h).mode.lastElementChild);
  const follow = () => { click(h.ui('cl-follow')[0]); expectedPin = null; };
  function selectRun(run) {
    const select = view(h).run;
    assert.ok(select.children.some(option => option.value === run && !option.disabled));
    select.value = run;
    dispatch(select, 'change');
    expectedPin = null;
  }
  function hash(value) {
    window.location.hash = value;
    dispatch(window, 'hashchange');
  }
  function pin(row) {
    assert.ok(row);
    expectedPin = {run: state().activeRun, name: row.name, key: keyOf(row), batch: row.batch};
  }
  function punch(cell) {
    if (!cell) return;
    if (cell.matches('.cl-punch-summary')) {
      expectedPin = {
        run: state().activeRun, name: 'Batch summary', summary: true,
        batch: cell.parentElement?.parentElement?.dataset.key ?? null,
      };
    } else pin(state().targets.find(row => keyOf(row) === cell.dataset.key));
    click(cell);
  }
  function selectHeader(header) {
    if (!header) return;
    click(header);
    if (expectedPin && expectedPin.batch !== state().activeBatch) expectedPin = null;
  }
  function dropdown(option) {
    if (!option) return;
    const {picker} = view(h);
    picker.value = option.value;
    pin(state().targets.find(row => keyOf(row) === option.value));
    dispatch(picker, 'change');
  }
  function radar(withFocus) {
    const v = view(h);
    const rows = state().targets.filter(row => v.options.some(option => option.value === keyOf(row)));
    const row = pick(rows.filter(row => row.name !== expectedPin?.name));
    if (!row) return;
    if (withFocus) {
      const cell = v.cells.find(cell => cell.dataset.key !== keyOf(row) && cell.dataset.key !== expectedPin?.key);
      if (!cell) return;
      cell.focus();
      dispatch(cell, 'pointerenter');
      h.draw();
      assert.equal(view(h).source.dataset.selection, 'hover');
    }
    const canvas = h.ui('cl-sky')[0].firstElementChild;
    const angle = row.ra_deg * Math.PI / 180;
    const radius = (160 * 0.79 - 5) * (row.dec_deg + 90) / 180;
    const coords = {clientX: 160 + radius * Math.sin(angle), clientY: 160 - radius * Math.cos(angle),
      pointerId: 1, button: 0, isPrimary: true};
    dispatch(canvas, 'pointerdown', coords);
    dispatch(window, 'pointerup', coords);
    dispatch(canvas, 'click', coords);
    pin(row);
    exercised.add(withFocus ? 'focus-radar' : 'radar');
  }
  function arrows() {
    const grid = h.ui('cl-punch-grid')[0];
    const headers = view(h).buttons;
    const index = headers.findIndex((head, i) => i > 0 && !head.parentElement.lastElementChild.children.length &&
      headers[i - 1].parentElement.lastElementChild.children.length);
    if (index < 0 || index + 1 >= headers.length) return;
    const cell = headers[index - 1].parentElement.lastElementChild.firstElementChild;
    cell.focus();
    assert.equal(dispatch(grid, 'keydown', {key: 'ArrowRight', target: cell}).defaultPrevented, true);
    assert.equal(document.activeElement, headers[index]);
    dispatch(grid, 'keydown', {key: 'ArrowRight', target: headers[index]});
    assert.equal(document.activeElement, headers[index + 1]);
    dispatch(document.activeElement, 'blur');
    exercised.add('empty-column');
  }

  await step('first signed frame before history', async () => {
    progress = 1;
    await send({targets: groups[0].rows.slice(0, 1)});
    assert.equal(state().activeRun, 'v7');
  });
  await step('target-only history link', async () => {
    h.releaseHistory();
    await waitFor(() => state().activeRun === 'pre-v6', 'history hash resolution');
    pin(state().targets[0]);
    assert.equal(state().usingHistory, true);
  });
  await step('go live', goLive);
  await step('pin a signed early card', () => punch(view(h).cells[0]));
  await step('second shard opens a second catalog request', async () => {
    progress = 2;
    await send({targets: [...groups[1].rows]});
  });
  const [older, newer] = outstanding();
  const early = groups[0].rows.at(-1);
  const newerRow = {...early, name: 'Catalog current'};
  await step('newer catalog response first', async () => {
    await answer(newer, 200, 2, clock.nowFn(), [newerRow, ...groups[1].rows]);
    assert.ok(state().targets.some(row => row.name === newerRow.name) || fromSse.has(keyOf(early)));
  });
  await step('late older catalog backfills without rolling metadata back', async () => {
    await answer(older, 200, 1, clock.nowFn() - 1000, [{...early, name: 'Catalog old'}, ...groups[0].rows.slice(0, -1)]);
    assert.ok(!state().targets.some(row => row.name === 'Catalog old'));
    assert.ok(groups[0].rows.every(row => state().targets.some(entry => keyOf(entry) === keyOf(row))));
  });
  await step('hydrate a past-batch picker selection', () => {
    const olderRow = groups[0].rows.find(row => !fromSse.has(keyOf(row)));
    assert.ok(olderRow, 'Fixture needs a catalog-only target');
    dropdown(view(h).options.find(option => option.value === keyOf(olderRow)));
    assert.equal(expectedPin.key, keyOf(olderRow));
    const first = view(h).buttons.find(button => button.title === cycle(1));
    assert.deepEqual(first.parentElement.lastElementChild.children.filter(cell => cell.matches('.cl-punch-summary'))
      .map(cell => cell.dataset.outcome), ['closed']);
  });
  for (let index = 2; index < groups.length; index++) {
    await step('signed batch ' + groups[index].batch.cycle, async () => {
      progress = index + 1;
      await send();
    });
    await step('interleave navigation while the catalog is pending', pick([
      () => punch(pick(view(h).cells)),
      () => punch(view(h).cells.at(-1)),
      () => punch(pick(view(h).summaries)),
      () => dropdown(pick(view(h).options)),
      () => state().cursorMode === 'LIVE' ? pause() : goLive(),
    ]));
    await step('catalog service response', async () => {
      const request = pick(outstanding());
      if (request) await answer(request, pick([200, 404, 500]));
    });
  }
  await step('return to live for reconnect coverage', goLive);
  await step('502 closes the socket and reconnects with a verified cursor', () => {
    const source = h.links.at(-1);
    source.onerror({status: 502});
    assert.equal(state().connState, 'OFFLINE');
    assert.ok(source.closed);
    clock.tick(2000);
    assert.equal(new URL(h.links.at(-1).url).searchParams.get('since'), 'v7:' + sequence);
  });
  await step('open silent stream becomes stale and then reconnects', () => {
    const silent = h.links.at(-1);
    silent.onopen();
    clock.tick(4000);
    assert.equal(state().connState, 'STALE');
    assert.ok(!silent.closed);
    clock.tick(4000);
    assert.ok(silent.closed);
    assert.equal(state().connState, 'OFFLINE');
    clock.tick(4000);
    assert.equal(state().connState, 'CONNECTING');
  });
  await step('reconnect catalog fills all 20 batches despite unchanged totals', async () => {
    await send({}, {duplicate: true});
    await answer(outstanding()[0], 200);
    assert.equal(state().batches.length, 20);
    assert.equal(state().targets.length, groups.flatMap(group => group.rows).length);
  });
  const local = cycle(16);
  const peer = cycle(106);
  const otherWorker = {...worker, lane: 1, target: 'TIC 999998'};
  const recent_events = [
    {...event, cycle: local, updated_utc: utc(clock.nowFn())},
    {...otherWorker, cycle: peer, slug: 'tic-999998', tic: 999998, updated_utc: utc(clock.nowFn())},
  ];
  for (const current_cycle of [local, peer, local, peer]) {
    await step('alternating unfinished shards keep both columns', async () => {
      await send({current_cycle, workers: [worker, otherWorker], recent_events, targets: []});
      h.draw();
      assert.deepEqual(view(h).buttons.slice(-2).map(button => button.title), [local, peer]);
    });
  }
  await step('keyboard can cross an empty batch', () => {
    arrows();
    assert.ok(exercised.has('empty-column'));
  });
  const peerOnly = cycle(107);
  await step('a new peer cycle arrives only in worker events', () => send({
    current_cycle: local, workers: [worker, otherWorker], targets: [],
    recent_events: [recent_events[0], {...recent_events[1], cycle: peerOnly}],
  }));
  await step('a peer-only worker cycle has a selectable header', () => {
    assert.equal(state().activeBatch, local);
    selectHeader(view(h).buttons.find(button => button.title === peerOnly));
    assert.equal(state().activeBatch, peerOnly);
    assert.equal(state().cursorMode, 'PAUSED');
  });
  await step('resume live before pausing on the active worker cycle', goLive);
  await step('unfinished cycle can pause without blanking the radar', () => {
    pause();
    assert.equal(state().cursorMode, 'PAUSED');
  });
  await step('resume live before the idle frame', goLive);
  await step('idle frame can pause without blanking the radar', async () => {
    await send({current_cycle: 'idle', workers: [], targets: []});
    pause();
    assert.equal(state().cursorMode, 'PAUSED');
  });
  await step('cross-batch card selection preserves paused cursor', () => {
    const before = state().activeUtc;
    punch(view(h).cells.find(cell => cell.dataset.key.startsWith(cycle(105) + '/')));
    assert.equal(state().activeUtc, before);
  });
  await step('cross-batch card selection preserves replay cursor and timer', () => {
    click(h.ui('cl-play')[0]);
    assert.equal(state().cursorMode, 'REPLAY');
    const before = state().activeUtc;
    punch(view(h).cells.find(cell => cell.dataset.key.startsWith(cycle(1) + '/')));
    assert.equal(state().activeUtc, before);
    assert.equal(state().cursorMode, 'REPLAY');
  });
  await step('focus followed by a different radar click', () => {
    goLive();
    h.draw();
    radar(true);
    assert.ok(exercised.has('focus-radar'));
  });
  await step('Cupola open-close-open before import resolves', async () => {
    click(h.ui('cl-xo-begin')[0]);
    const toggle = h.ui('cl-cupola-toggle')[0];
    click(toggle); click(toggle); click(toggle);
    await waitFor(() => h.ui('cl-cupola').length === 1, 'Cupola overlay');
  });
  await step('Cupola worker target pins both readouts while paused', async () => {
    await send();
    pause();
    h.draw();
    const picker = h.ui('cl-cupola-picker')[0];
    const option = picker.children.find(row => row.textContent.includes(worker.target));
    assert.ok(option);
    picker.value = option.value;
    dispatch(picker, 'change');
    pin({batch: event.cycle, slug: event.slug, name: worker.target});
  });
  await step('worker-only pin survives subsequent telemetry', async () => {
    await send({workers: [], current_cycle: 'idle', targets: [], recent_events: []});
  });
  await step('close Cupola', () => click(h.ui('cl-cupola-toggle')[0]));

  function scrubExternal(change) {
    const {slider} = view(h);
    if (slider.disabled) return;
    dispatch(slider, 'pointerdown');
    slider.value = '0';
    dispatch(slider, 'input');
    assert.equal(state().cursorMode, 'SCRUB');
    if (change === 0) selectRun(state().usingHistory ? 'v7' : 'v6');
    else if (change === 1) {
      hash('#run=v7&mode=live');
      expectedPin = null;
    } else goLive();
    h.draw();
    assert.notEqual(state().cursorMode, 'SCRUB');
    if (!slider.disabled) {
      slider.value = slider.max;
      dispatch(slider, 'input');
      assert.equal(state().cursorMode, 'SCRUB');
      assert.equal(state().frameIndex, state().frameCount - 1);
      dispatch(slider, 'change');
      assert.equal(state().cursorMode, 'PAUSED');
    }
  }

  const actions = [
    ['frames', () => send(random(3) ? {targets: []} : {})],
    ['catalog', async () => {
      const pending = outstanding();
      if (pending.length) await answer(pick(pending), pick([200, 404, 500]));
    }],
    ['cards', () => punch(pick(view(h).cells))],
    ['new card', () => punch(view(h).cells.at(-1))],
    ['summary', () => punch(pick(view(h).summaries))],
    ['header', () => selectHeader(pick(view(h).buttons))],
    ['picker', () => dropdown(pick(view(h).options))],
    ['radar', () => radar(false)],
    ['focus radar', () => radar(true)],
    ['stepper', () => {
      const buttons = h.ui('cl-step')[0].children;
      const index = random(2);
      if (buttons[index].disabled) return;
      const rows = state().selectedWorkerLane === null ? state().targets : state().targets.filter(row =>
        row.name === state().workers.find(worker => worker.lane === state().selectedWorkerLane)?.target);
      const current = expectedPin ? rows.findIndex(row => keyOf(row) === expectedPin.key) : -1;
      pin(current < 0 ? rows.at(index ? 0 : -1) : rows[current + (index ? 1 : -1)]);
      click(buttons[index]);
    }],
    ['unpin', follow],
    ['live/paused', () => state().cursorMode === 'LIVE' ? pause() : goLive()],
    ['play or stop', () => click(h.ui('cl-play')[0])],
    ['hold or release the scrubber', () => {
      const {slider} = view(h);
      if (slider.disabled) return;
      if (state().cursorMode === 'SCRUB') dispatch(window, 'pointerup');
      else {
        dispatch(slider, 'pointerdown');
        slider.value = String(random(state().frameCount));
        dispatch(slider, 'input');
      }
    }],
    ['external scrub change', () => scrubExternal(random(3))],
    ['remove filtered lane', async () => {
      goLive();
      h.draw();
      click(h.ui('cl-lane')[0]);
      await send({workers: [], recent_events: [], targets: []});
      assert.equal(state().selectedWorkerLane, null);
    }],
    ['Cupola double toggle', () => {
      const button = h.ui('cl-cupola-toggle')[0];
      click(button); click(button);
    }],
    ['proxy error', () => {
      h.links.at(-1).onerror({status: 502});
      clock.tick(2000);
    }],
    ['silent timeouts', async () => {
      clock.tick(10000);
      if (state().connState !== 'CONNECTING') clock.tick(2000);
      if (!h.links.at(-1).closed) await send();
    }],
    ['duplicate heartbeat', () => send({}, {duplicate: true})],
    ['same sequence dropped as replay', async () => {
      const before = state().stats.droppedReplay;
      h.links.at(-1).send(wire(priorBody));
      await waitFor(() => state().stats.droppedReplay === before + 1, 'replayed sequence');
    }],
    ['invalid signature', () => send({}, {invalid: true})],
  ];
  for (let i = 0; i < 170; i++) {
    const [label, action] = pick(actions);
    exercised.add(label);
    await step(label, async () => {
      const transportAction = ['frames', 'remove filtered lane', 'duplicate heartbeat', 'same sequence dropped as replay',
        'invalid signature'].includes(label);
      if (h.links.at(-1).closed && transportAction) {
        clock.tick(60000);
      }
      if (h.links.at(-1).closed && transportAction) return;
      await action();
    });
  }
  for (const [label] of actions) assert.ok(exercised.has(label), 'Seed missed ' + label);
  assert.ok(trimmedFrames > 0);

  if (overflow) {
    await step('hold the oldest frame', async () => {
      while (h.links.at(-1).closed) clock.tick(2000);
      await send();
      goLive();
      engine.stepFrame(-MAX_LIVE_RING);
      heldFrame = [state().activeUtc, state().activeBatch];
      assert.equal(state().frameIndex, 0);
    });
    for (let i = 0; i < MAX_LIVE_RING + 1; i++) {
      await step('paused overflow frame ' + i, async () => {
        await send({targets: [], workers: [], recent_events: []});
        assert.deepEqual([state().activeUtc, state().activeBatch], heldFrame);
        assert.equal(state().frameIndex, 0);
      });
    }
    assert.equal(state().frameCount, MAX_LIVE_RING);
    await step('advance from the retained frame', () => {
      engine.stepFrame(1);
      assert.equal(state().frameIndex, 1);
      assert.notEqual(state().activeUtc, heldFrame[0]);
    });
    let scrubbedUtc;
    await step('hold the scrubber through eviction', () => {
      const {slider} = view(h);
      dispatch(slider, 'pointerdown');
      slider.value = '10';
      dispatch(slider, 'input');
      scrubbedUtc = state().activeUtc;
    });
    await step('eviction shifts the scrubber index while keeping the same frame', async () => {
      await send({targets: [], workers: [], recent_events: []});
      assert.equal(state().cursorMode, 'SCRUB');
      assert.equal(state().activeUtc, scrubbedUtc);
      assert.ok(state().frameIndex < 10);
    });
  }
  t.diagnostic(String(stepNumber) + ' checked steps, including ' + trimmedFrames + ' trimmed frames');
}

for (const [index, seed] of [0x17c0a, 0xa57a1, 0xc09b5].entries()) {
  test('Live viewer state-machine seed ' + seed, t => runScenario(t, seed, index === 0));
}

function watchPunchCardScroll(h) {
  const [scroll] = h.ui('cl-card-scroll');
  const grid = scroll.firstElementChild;
  const cellWidth = 34;
  const cellHeight = 24;
  const rect = (left, top, width, height) => ({left, top, width, height, right: left + width, bottom: top + height});
  scroll.getBoundingClientRect = () => rect(0, 0, 3 * cellWidth, 3 * cellHeight);
  scroll.scrollWidth = grid.childElementCount * cellWidth;
  scroll.scrollHeight = (1 + Math.max(...grid.children.map(col => col.lastElementChild.childElementCount))) * cellHeight;
  const moves = [];
  for (const axis of ['scrollLeft', 'scrollTop']) {
    let position = 0;
    Object.defineProperty(scroll, axis, {
      get: () => position,
      set(value) {
        if (value !== position) moves.push([axis, position, value]);
        position = value;
      },
    });
  }
  const position = () => [scroll.scrollLeft, scroll.scrollTop];
  for (const col of grid.children) {
    const [header, cells] = col.children;
    const left = () => grid.children.indexOf(col) * cellWidth - scroll.scrollLeft;
    header.getBoundingClientRect = () => rect(left(), 0, cellWidth, cellHeight);
    for (const cell of cells.children) {
      cell.getBoundingClientRect = () => rect(left(), (cells.children.indexOf(cell) + 1) * cellHeight - scroll.scrollTop,
        cellWidth, cellHeight);
    }
  }
  return {
    moves, position,
    show(col, control) {
      const isHeader = control === col.firstElementChild;
      scroll.scrollLeft = Math.min(Math.max(0, grid.children.indexOf(col) - 1) * cellWidth,
        scroll.scrollWidth - scroll.clientWidth);
      if (!isHeader) scroll.scrollTop = Math.min(col.lastElementChild.children.indexOf(control) * cellHeight,
        scroll.scrollHeight - scroll.clientHeight);
      dispatch(scroll, 'scroll');
      h.draw();
      const {left, right, top, bottom} = control.getBoundingClientRect();
      assert.ok(left >= 0 && right <= scroll.clientWidth && top >= (isHeader ? 0 : cellHeight) &&
        bottom <= scroll.clientHeight, `${control.title} must be fully visible before the click`);
      moves.length = 0;
    },
  };
}

test('Interleaved Cloud and Colab punch-card clicks preserve columns and scroll position', async t => {
  const h = await mount(t);
  const state = h.engine.getState;
  const order = [9, 101, 10, 11, 12, 102, 13, 14, 15];
  const batches = new Map(order.map((n, i) => [n, {
    cycle: cycle(n), finished_utc: utc(START - (order.length - i + Number(n === 102)) * 1000),
    elapsed_s: 30, counts: {T2: 1, T0: 1, closed: 3},
  }]));
  const shuffled = [102, 15, 9, 14, 101, 13, 12, 11];
  const targets = [...shuffled, 10].flatMap(n => [target(n, 0, () => 1), target(n, 1, () => 1)]);
  const unfinished = [16, 103].map(cycle);
  const stamped = utc(h.clock.nowFn());
  const workers = unfinished.map((_, lane) => ({lane, target: null, stage: 'fetch', ra_deg: null, dec_deg: null}));
  const raw = wire({
    run: 'v7', seq: 1, utc: stamped, kind: 'delta', expected_interval_s: 2, session: 'cygnus-v7',
    host: 'Cloud CPU (1 vCPU)', processed_targets: 45, spoc_sectors: 98, target_goal: 1000, n_batches: order.length,
    tier_totals: {T2: 9, T0: 9, closed: 27}, current_cycle: unfinished[0], workers,
    recent_events: [...workers].reverse().map(worker => ({...worker, slug: null, tic: null,
      cycle: unfinished[worker.lane], updated_utc: stamped})),
    recent_batches: shuffled.map(n => batches.get(n)), targets: targets.slice(0, 1),
  });
  assert.ok(Buffer.byteLength(raw) <= MAX_ENVELOPE_BYTES);
  h.links[0].send(raw);
  await waitFor(() => state().stats.accepted === 1, 'interleaved shard frame');
  assert.equal(state().batches.length, 8);
  h.requests[0].answer(200, {
    schema: 'cygnus.live_targets/1', run: 'v7', utc: stamped, n_batches: order.length,
    batches: [...shuffled, 10].map(n => batches.get(n)), targets,
  });
  await waitFor(() => state().targets.length === targets.length, 'interleaved shard catalog');
  h.draw();

  const completed = order.map(cycle);
  const expectedColumns = [...completed, ...unfinished];
  const renderedColumns = () => view(h).buttons.map(button => button.title);
  const expectedTargets = state().targets.map(keyOf);
  const [grid] = h.ui('cl-punch-grid');
  assert.deepEqual(renderedColumns(), expectedColumns);
  assert.equal(view(h).cells.length, 18);
  assert.equal(view(h).summaries.length, 27);
  const viewport = watchPunchCardScroll(h);
  for (const column of [...grid.children]) {
    h.engine.goLive();
    h.draw();
    const [header, rows] = column.children;
    const cells = [...rows.children];
    for (const control of [...cells, header, ...cells]) {
      const before = state();
      const label = `${column.dataset.key} ${control === header ? 'header' : control.dataset.key} in ${before.cursorMode}`;
      viewport.show(column, control);
      const position = viewport.position();
      control.focus();
      dispatch(control, 'click', {detail: 1});
      h.draw();
      h.draw();
      const after = state();
      if (control === header) {
        assert.equal(after.activeBatch, before.activeBatch === header.title ? null : header.title, label);
      } else {
        assert.equal(control.getAttribute('aria-pressed'), 'true', label);
      }
      assert.deepEqual(after.batches.map(batch => batch.cycle), completed, label);
      assert.deepEqual(after.activeCycles, unfinished, label);
      assert.deepEqual(after.targets.map(keyOf), expectedTargets, label);
      assert.deepEqual(renderedColumns(), expectedColumns, label);
      assert.deepEqual(viewport.moves, [], label);
      assert.deepEqual(viewport.position(), position, label);
    }
  }
  assert.deepEqual(h.document.errors, []);
});

test('History run selector remains usable when LIVE has no frames', async t => {
  const h = await mount(t);
  h.releaseHistory();
  await waitFor(() => h.engine.getState().historyLoaded, 'recorded history');
  h.draw();
  dispatch(view(h).mode.firstElementChild, 'click');
  h.draw();
  assert.equal(h.engine.getState().frameIndex, -1);
  assert.equal(h.engine.getState().usingHistory, false);
  const {run} = view(h);
  assert.equal(run.value, 'v7');
  assert.equal(run.disabled, false);
  run.value = 'pre-v6';
  dispatch(run, 'change');
  h.draw();
  assert.equal(run.value, 'pre-v6');
  assert.equal(h.engine.getState().usingHistory, true);
});

test('A dropped signature plays the live verification alert', async t => {
  const h = await mount(t, '', true);
  h.links[0].send(wire({run: 'v7', seq: 1}, true));
  await waitFor(() => h.engine.getState().stats.droppedInvalidSig === 1, 'signature rejection');
  assert.deepEqual(h.tones, [['triangle', 118]]);
});

test('Catalog retries with unchanged totals and recovers a batch omitted from SSE after reconnect', async t => {
  const h = await mount(t);
  const old = target(1, 0, () => 20);
  const recent = target(105, 0, () => 32);
  const batch = row => ({cycle: row.batch, finished_utc: utc(START), elapsed_s: 30, counts: {T2: 1}});
  const body = {
    run: 'v7', kind: 'heartbeat', expected_interval_s: 2, n_batches: 2, processed_targets: 2,
    target_goal: 1000, spoc_sectors: 98, tier_totals: {T2: 2}, session: 'cygnus-v7',
    host: 'Cloud CPU (1 vCPU)', current_cycle: recent.batch, recent_batches: [batch(recent)],
    targets: [recent], workers: [], recent_events: [],
  };
  async function heartbeat(seq) {
    h.links.at(-1).send(wire({...body, seq, utc: utc(h.clock.nowFn())}));
    await waitFor(() => h.engine.getState().lastVerifiedUtc === new Date(h.clock.nowFn()).toISOString(), 'heartbeat');
  }
  await heartbeat(1);
  assert.deepEqual(h.engine.getState().batches.map(row => row.cycle), [recent.batch]);
  h.requests[0].answer(500);
  await nextTurn();
  h.clock.tick(2000);
  await heartbeat(2);
  assert.equal(h.requests.length, 1);
  h.clock.tick(3000);
  await heartbeat(3);
  assert.equal(h.requests.length, 2);
  h.requests[1].answer(404);
  await nextTurn();
  h.links[0].onerror({status: 502});
  h.clock.tick(2000);
  await heartbeat(4);
  assert.equal(h.requests.length, 3);
  h.requests[2].answer(200, {
    schema: 'cygnus.live_targets/1', run: 'v7', utc: utc(h.clock.nowFn()), n_batches: 1,
    batches: [batch(recent)], targets: [recent],
  });
  await nextTurn();
  h.clock.tick(2000);
  await heartbeat(5);
  h.clock.tick(3000);
  await heartbeat(6);
  assert.equal(h.requests.length, 4);
  h.requests[3].answer(200, {
    schema: 'cygnus.live_targets/1', run: 'v7', utc: utc(h.clock.nowFn()), n_batches: 2,
    batches: [batch(old), batch(recent)], targets: [old, recent],
  });
  await waitFor(() => h.engine.getState().batches.length === 2, 'missing batch backfill');
  h.draw();
  assert.ok(view(h).buttons.some(button => button.title === old.batch));
  const {picker, options} = view(h);
  assert.ok(options.some(option => option.value === keyOf(old)));
  picker.value = keyOf(old);
  dispatch(picker, 'change');
  h.draw();
  assert.equal(view(h).title.textContent, old.name);
  assert.equal(h.engine.getState().activeTarget, old.slug);
});
