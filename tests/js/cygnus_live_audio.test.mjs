import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { setImmediate as settle } from 'node:timers/promises';

import {
  computeFilterCutoff,
  computeTransitDipHz,
  createObservatoryAudio,
} from '../../src/cygnus/publish/static/cygnus-live-audio.js';

function createFakeAudioContext({ initialState = 'running', decodeFailsFor = [] } = {}) {
  const instances = [];
  class FakeAudioParam {
    constructor(initial = 0) {
      this.value = initial;
      this.calls = [];
    }
    setValueAtTime(v, t) { this.value = v; this.calls.push(['set', v, t]); }
    linearRampToValueAtTime(v, t) { this.value = v; this.calls.push(['lin', v, t]); }
    exponentialRampToValueAtTime(v, t) { this.value = v; this.calls.push(['exp', v, t]); }
    setTargetAtTime(v, t, tc) { this.value = v; this.calls.push(['target', v, t, tc]); }
    cancelScheduledValues(t) { this.calls.push(['cancel', t]); }
  }
  class FakeNode {
    constructor(kind) {
      this.kind = kind;
      this.connections = [];
    }
    connect(dest) { this.connections.push(dest); return dest; }
    disconnect() { this.connections = []; }
  }
  class FakeAudioContext {
    constructor() {
      this.state = initialState;
      this.currentTime = 1.0;
      this.destination = new FakeNode('destination');
      this.oscillators = [];
      this.sources = [];
      this.decoded = [];
      this.gains = [];
      this.filters = [];
      this.listeners = new Map();
      this.closed = false;
      this.resumeCalls = 0;
      this.suspendCalls = 0;
      instances.push(this);
    }
    addEventListener(type, fn) {
      if (!this.listeners.has(type)) this.listeners.set(type, new Set());
      this.listeners.get(type).add(fn);
    }
    emit(type) {
      for (const fn of this.listeners.get(type) || []) fn();
    }
    createGain() {
      const node = new FakeNode('gain');
      node.gain = new FakeAudioParam(1);
      this.gains.push(node);
      return node;
    }
    createBiquadFilter() {
      const node = new FakeNode('filter');
      node.type = 'lowpass';
      node.frequency = new FakeAudioParam(1000);
      node.Q = new FakeAudioParam(1);
      this.filters.push(node);
      return node;
    }
    createDynamicsCompressor() {
      const node = new FakeNode('compressor');
      node.threshold = new FakeAudioParam(0);
      node.knee = new FakeAudioParam(0);
      node.ratio = new FakeAudioParam(1);
      node.attack = new FakeAudioParam(0);
      node.release = new FakeAudioParam(0);
      return node;
    }
    createBufferSource() {
      const node = new FakeNode('bufferSource');
      node.buffer = null;
      node.loop = false;
      node.started = false;
      node.stopped = false;
      node.start = () => { node.started = true; };
      node.stop = time => { node.stopped = true; node.stopTime = time; };
      node.end = () => node.onended?.();
      this.sources.push(node);
      return node;
    }
    createOscillator() {
      const node = new FakeNode('oscillator');
      node.type = 'sine';
      node.frequency = new FakeAudioParam(440);
      node.started = false;
      node.stopped = false;
      node.start = () => { node.started = true; };
      node.stop = () => { node.stopped = true; };
      this.oscillators.push(node);
      return node;
    }
    async decodeAudioData(buffer) {
      const tag = new TextDecoder().decode(new Uint8Array(buffer));
      this.decoded.push(tag);
      if (decodeFailsFor.includes(tag)) throw new Error('decode failed');
      return { tag, duration: 64 };
    }
    async resume() {
      this.resumeCalls++;
      this.state = 'running';
      this.emit('statechange');
    }
    async suspend() {
      this.suspendCalls++;
      this.state = 'suspended';
      this.emit('statechange');
    }
    async close() {
      this.closed = true;
      this.state = 'closed';
    }
  }
  return { FakeAudioContext, instances };
}

function createFakeStorage(initial = {}) {
  const map = new Map(Object.entries(initial));
  return {
    getItem(key) { return map.has(key) ? map.get(key) : null; },
    setItem(key, value) { map.set(key, String(value)); },
    dump() { return Object.fromEntries(map); },
  };
}

function createEventTarget() {
  const listeners = new Map();
  return {
    hidden: false,
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      listeners.get(type)?.delete(fn);
    },
    dispatch(type) {
      for (const fn of [...(listeners.get(type) || [])]) fn();
    },
    listenerCount(type) {
      return listeners.get(type)?.size || 0;
    },
  };
}

test('computeFilterCutoff and computeTransitDipHz derive strictly from telemetry values', () => {
  assert.equal(computeFilterCutoff({ live: false, playing: false }), 1350);
  const idleFresh = computeFilterCutoff({ live: true, health: 'FRESH', targetsPerSec: 0, activeWorkers: 0 });
  const activeFast = computeFilterCutoff({ live: true, health: 'FRESH', targetsPerSec: 0.8, activeWorkers: 4 });
  assert.ok(activeFast > idleFresh, `expected active cutoff ${activeFast} > idle ${idleFresh}`);

  assert.equal(computeTransitDipHz(0), 0);
  assert.equal(computeTransitDipHz(-50), 0);
  const shallow = computeTransitDipHz(250);
  const deep = computeTransitDipHz(12000);
  assert.ok(shallow > 0 && deep > shallow, `expected deep dip ${deep} > shallow ${shallow}`);
});

test('audio starts enabled by default, loads MuseScore loop, and supports one-click OFF toggle', async () => {
  const { FakeAudioContext, instances } = createFakeAudioContext({ initialState: 'running' });
  const storage = createFakeStorage();
  const win = createEventTarget();
  const doc = createEventTarget();
  const fetched = [];
  const fetchFn = async url => {
    fetched.push(url);
    if (url.endsWith('manifest.json')) return { ok: false };
    return { ok: true, arrayBuffer: async () => new TextEncoder().encode('ogg-data').buffer };
  };

  const audio = createObservatoryAudio({
    audioBase: 'static/audio/cygnus-nocturne',
    originBase: 'https://cygnus-sky.pages.dev/live/',
    AudioContextCtor: FakeAudioContext,
    fetchFn,
    storage,
    win,
    doc,
  });

  assert.equal(audio.getState().enabled, true);
  audio.start();
  await new Promise(resolve => setTimeout(resolve, 10));

  assert.equal(instances.length, 1);
  assert.equal(fetched.length, 2);
  assert.equal(fetched[0], 'https://cygnus-sky.pages.dev/live/static/audio/manifest.json');
  assert.match(fetched[1], /^https:\/\/cygnus-sky\.pages\.dev\/live\/static\/audio\/cygnus-nocturne\.(ogg|m4a)$/);
  assert.equal(instances[0].sources.length, 1);
  assert.equal(instances[0].sources[0].loop, true);
  assert.equal(instances[0].sources[0].started, true);

  // Easy OFF toggle persists preference and suspends AudioContext
  assert.equal(audio.toggle(), false);
  assert.equal(audio.getState().enabled, false);
  assert.equal(storage.dump()['cygnus.live.audio'], 'off');
  assert.equal(instances[0].suspendCalls, 1);

  // Toggling back ON resumes
  assert.equal(audio.toggle(), true);
  assert.equal(storage.dump()['cygnus.live.audio'], 'on');
  assert.equal(instances[0].resumeCalls, 1);

  audio.destroy();
  assert.equal(instances[0].closed, true);
});

test('suspended AudioContext unlocks automatically on first page interaction and cleans up listeners', async () => {
  const { FakeAudioContext, instances } = createFakeAudioContext({ initialState: 'suspended' });
  // Simulate strict browser autoplay blocking initial resume(), succeeding on user gesture
  let allowResume = false;
  const origResume = FakeAudioContext.prototype.resume;
  FakeAudioContext.prototype.resume = async function () {
    this.resumeCalls++;
    if (!allowResume) throw new Error('NotAllowedError');
    return origResume.call(this);
  };

  const win = createEventTarget();
  const doc = createEventTarget();
  const audio = createObservatoryAudio({
    audioBase: null,
    AudioContextCtor: FakeAudioContext,
    storage: createFakeStorage(),
    win,
    doc,
  });

  audio.start();
  await new Promise(resolve => setTimeout(resolve, 10));
  assert.equal(instances[0].state, 'suspended');
  assert.equal(win.listenerCount('pointerdown'), 1);

  allowResume = true;
  win.dispatch('pointerdown');
  await new Promise(resolve => setTimeout(resolve, 10));
  assert.equal(instances[0].state, 'running');
  assert.equal(win.listenerCount('pointerdown'), 0);

  audio.destroy();
});

test('rejects cross-origin audio URLs and falls back from ogg to m4a on decode error', async () => {
  const { FakeAudioContext, instances } = createFakeAudioContext({
    initialState: 'running',
    decodeFailsFor: ['bad-ogg'],
  });
  const fetched = [];
  const fetchFn = async url => {
    fetched.push(url);
    if (url.endsWith('manifest.json')) return { ok: false };
    const body = url.endsWith('.ogg') ? 'bad-ogg' : 'good-m4a';
    return { ok: true, arrayBuffer: async () => new TextEncoder().encode(body).buffer };
  };

  // Cross-origin URL must never be fetched
  const blocked = createObservatoryAudio({
    audioBase: 'https://evil.example/track',
    originBase: 'https://cygnus-sky.pages.dev/live/',
    AudioContextCtor: FakeAudioContext,
    fetchFn,
    storage: createFakeStorage(),
    win: createEventTarget(),
    doc: createEventTarget(),
  });
  blocked.start();
  await new Promise(resolve => setTimeout(resolve, 10));
  assert.equal(fetched.length, 0);
  blocked.destroy();

  // Same-origin fallback from .ogg to .m4a succeeds
  const fallback = createObservatoryAudio({
    audioBase: 'audio/cygnus-nocturne',
    originBase: 'https://mariyaholic.github.io/cygnus-live.html',
    AudioContextCtor: FakeAudioContext,
    fetchFn,
    storage: createFakeStorage(),
    win: createEventTarget(),
    doc: createEventTarget(),
  });
  fallback.start();
  await new Promise(resolve => setTimeout(resolve, 15));
  assert.equal(fetched.length, 3);
  assert.ok(fetched[0].endsWith('manifest.json'));
  assert.ok(fetched[1].endsWith('.ogg'));
  assert.ok(fetched[2].endsWith('.m4a'));
  assert.equal(instances.at(-1).sources.length, 1);
  assert.equal(instances.at(-1).sources[0].buffer.tag, 'good-m4a');
  fallback.destroy();
});

test('calculation-driven SFX rate-limit pings, skip zero-depth transits, and duck on hidden tab', () => {
  const { FakeAudioContext, instances } = createFakeAudioContext({ initialState: 'running' });
  const doc = createEventTarget();
  const audio = createObservatoryAudio({
    audioBase: null,
    AudioContextCtor: FakeAudioContext,
    storage: createFakeStorage(),
    win: createEventTarget(),
    doc,
  });
  audio.start();
  const ctx = instances[0];

  assert.equal(audio.playFramePing({ freshness: 0.9, tier: 'T2' }), true);
  // Second ping within 180ms is rate-limited
  assert.equal(audio.playFramePing({ freshness: 0.9, tier: 'T2' }), false);
  ctx.currentTime += 0.25;
  assert.equal(audio.playFramePing({ dropped: true }), true);

  assert.equal(audio.playStageStep(2), true);
  assert.equal(audio.playTransitDip(0), false);
  assert.equal(audio.playTransitDip(4200), true);
  assert.equal(audio.playSwitchClick(true), true);
  assert.ok(ctx.oscillators.length >= 5);

  // Hidden tab ducks master gain and suppresses transient SFX
  doc.hidden = true;
  doc.dispatch('visibilitychange');
  assert.equal(audio.playSwitchClick(true), false);
  assert.ok(ctx.gains[0].gain.value < 0.25);

  audio.destroy();
});

const shippedCatalog = JSON.parse(readFileSync(new URL(
  '../../src/cygnus/publish/static/audio/manifest.json', import.meta.url,
)));
const originBase = 'https://cygnus-sky.pages.dev/live/';
const manifestUrl = 'static/audio/manifest.json';
const nocturnus = 'nocturnus-cygni';
const sirius = 'sirius-light-of-heaven';
const pleiades = 'pleiades-seven-sisters';
const betelgeuse = 'betelgeuse-dying-ember';
const astra = 'astra-zenith-throne';

function encodedScore(tag) {
  return { ok: true, arrayBuffer: async () => new TextEncoder().encode(tag).buffer };
}

function catalogPlayer(t, {
  initialState = 'running', storage = createFakeStorage(), fetchAudio = encodedScore,
  manifest = shippedCatalog, options = {},
} = {}) {
  const { FakeAudioContext, instances } = createFakeAudioContext({ initialState });
  let allowResume = initialState === 'running';
  const resume = FakeAudioContext.prototype.resume;
  FakeAudioContext.prototype.resume = async function () {
    if (!allowResume) throw new Error('NotAllowedError');
    return resume.call(this);
  };
  const fetched = [];
  const win = createEventTarget();
  const audio = createObservatoryAudio({
    originBase, manifestUrl, AudioContextCtor: FakeAudioContext, storage, win, doc: createEventTarget(),
    fetchFn: async (url, init) => {
      fetched.push({ url, init });
      if (url.endsWith('manifest.json')) return { ok: true, json: async () => manifest };
      return fetchAudio(url, init);
    },
    ...options,
  });
  t.after(() => audio.destroy());
  return { audio, instances, fetched, win, unlock: () => { allowResume = true; } };
}

test('loads the sibling catalogue while suspended and fetches soundtrack bytes only on unlock', async t => {
  const { audio, instances, fetched, win, unlock } = catalogPlayer(t, {
    initialState: 'suspended',
    storage: createFakeStorage({ 'cygnus.live.track': 'retired-track' }),
    options: { manifestUrl: null, audioBase: 'static/audio/cygnus-nocturne' },
  });
  audio.start();
  await settle();

  const catalogue = audio.getCatalog();
  assert.deepEqual(catalogue.groups, [
    { group_id: 'celestial_lore', label: 'Celestial Lore' },
    { group_id: 'frontier_deities', label: 'Frontier Deities' },
  ]);
  assert.equal(catalogue.tracks.length, 9);
  assert.equal(catalogue.activeTrackId, nocturnus);
  assert.equal(catalogue.tracks[0].midi, new URL('static/audio/cygnus-nocturne.mid', originBase).href);
  assert.equal(catalogue.tracks[0].musicxml, new URL('static/audio/cygnus-nocturne.musicxml', originBase).href);
  assert.deepEqual(fetched.map(({ url }) => url), [new URL(manifestUrl, originBase).href]);
  assert.equal(audio.getState().loaded, false);
  assert.equal(instances[0].sources.length, 0);

  unlock();
  win.dispatch('pointerdown');
  await settle();
  assert.equal(fetched.length, 2);
  assert.match(fetched[1].url, /cygnus-nocturne\.(ogg|m4a)$/);
  assert.equal(audio.getState().loaded, true);
  assert.equal(instances[0].sources.length, 1);
});

test('crossfades in 350 ms, releases the retiring source, and queues the latest choice during a fade', async t => {
  const { audio, instances, fetched } = catalogPlayer(t);
  audio.start();
  await settle();

  const ctx = instances[0];
  const first = ctx.sources[0];
  assert.equal(await audio.selectTrack(sirius), true);
  const second = ctx.sources[1];
  const end = ctx.currentTime + 0.35;
  assert.equal(first.stopTime, end);
  assert.deepEqual(first.connections[0].gain.calls.at(-1), ['lin', 0, end]);
  assert.deepEqual(second.connections[0].gain.calls.slice(-2), [['set', 0, ctx.currentTime], ['lin', 1, end]]);
  assert.equal(second.loop && second.started, true);
  assert.equal(audio.getCatalog().activeTrackId, sirius);

  const superseded = audio.selectTrack(pleiades);
  await settle();
  const supersededRequest = fetched.at(-1);
  const latest = audio.selectTrack(astra);
  await settle();
  assert.match(supersededRequest.url, /pleiades-seven-sisters\./);
  assert.equal(supersededRequest.init.signal.aborted, true);
  assert.equal(ctx.decoded.length, 2);
  assert.equal(ctx.sources.filter(source => source.buffer).length, 2);

  ctx.currentTime = end;
  first.end();
  assert.equal(await superseded, false);
  assert.equal(await latest, true);
  assert.equal(first.buffer, null);
  assert.deepEqual(first.connections, []);
  assert.equal(ctx.decoded.length, 3);
  assert.equal(ctx.sources.filter(source => source.buffer).length, 2);
  assert.equal(audio.getCatalog().activeTrackId, astra);

  ctx.currentTime += 0.35;
  second.end();
  assert.equal(second.buffer, null);
  assert.equal(ctx.sources.filter(source => source.buffer).length, 1);
});

test('aborts stale requests and ignores an obsolete response even if fetch resolves after abort', async t => {
  let resolveStale;
  let readStale = 0;
  const { audio, instances, fetched } = catalogPlayer(t, {
    fetchAudio: url => url.includes(sirius)
      ? new Promise(resolve => { resolveStale = resolve; })
      : encodedScore(url),
  });
  audio.start();
  await settle();

  const stale = audio.selectTrack(sirius);
  await settle();
  const staleRequest = fetched.at(-1);
  assert.match(staleRequest.url, /sirius-light-of-heaven\./);
  assert.equal(staleRequest.init.signal.aborted, false);
  assert.equal(await audio.selectTrack(betelgeuse), true);
  assert.equal(staleRequest.init.signal.aborted, true);

  resolveStale({ ok: true, arrayBuffer: async () => { readStale++; return new ArrayBuffer(0); } });
  assert.equal(await stale, false);
  assert.equal(readStale, 0);
  assert.equal(fetched.filter(({ url }) => url.includes(sirius)).length, 1);
  assert.equal(audio.getCatalog().activeTrackId, betelgeuse);
  assert.equal(instances[0].sources.length, 2);
});

test('serializes decoding when a newer track supersedes a decode already in progress', async t => {
  const { audio, instances } = catalogPlayer(t);
  audio.start();
  await settle();
  const ctx = instances[0];
  const decode = ctx.decodeAudioData.bind(ctx);
  let finishDecode;
  ctx.decodeAudioData = bytes => new Promise(resolve => { finishDecode = () => resolve(decode(bytes)); });
  const stale = audio.selectTrack(sirius);
  await settle();
  ctx.decodeAudioData = decode;

  const latest = audio.selectTrack(pleiades);
  await settle();
  assert.equal(ctx.decoded.length, 1);
  assert.equal(ctx.sources.length, 1);
  finishDecode();
  assert.equal(await stale, false);
  assert.equal(await latest, true);
  assert.equal(ctx.sources.length, 2);
  assert.match(ctx.sources.at(-1).buffer.tag, /pleiades-seven-sisters\./);
});

test('an explicit selection while muted persists without fetching soundtrack bytes until unmuted', async t => {
  const storage = createFakeStorage({ 'cygnus.live.audio': 'off' });
  const first = catalogPlayer(t, { initialState: 'suspended', storage });
  first.audio.start();
  await settle();
  assert.equal(first.instances.length, 0);
  assert.equal(first.fetched.length, 1);
  assert.equal(await first.audio.selectTrack(betelgeuse), true);
  assert.equal(first.instances.length, 0);
  assert.equal(first.fetched.length, 1);
  assert.equal(first.audio.getState().enabled, false);
  assert.deepEqual(storage.dump(), { 'cygnus.live.audio': 'off', 'cygnus.live.track': betelgeuse });
  first.audio.destroy();

  const second = catalogPlayer(t, { initialState: 'suspended', storage });
  second.audio.start();
  await settle();
  assert.equal(second.audio.getCatalog().activeTrackId, betelgeuse);
  assert.equal(second.fetched.length, 1);
  second.unlock();
  second.audio.toggle();
  await settle();
  assert.equal(second.fetched.length, 2);
  assert.match(second.fetched[1].url, /betelgeuse-dying-ember\./);
  assert.deepEqual(storage.dump(), { 'cygnus.live.audio': 'on', 'cygnus.live.track': betelgeuse });
  second.audio.toggle();
  assert.deepEqual(storage.dump(), { 'cygnus.live.audio': 'off', 'cygnus.live.track': betelgeuse });
});

test('retunes stages, verification tiers, and transit cues to the active track', async t => {
  const { audio, instances } = catalogPlayer(t);
  audio.start();
  await settle();
  const ctx = instances[0];
  const frequencies = from => ctx.oscillators.slice(from).map(osc => osc.frequency.calls[0][1]);
  audio.playStageStep(1);
  audio.playFramePing({ tier: 'T1' });
  const defaultPing = 587.33 * 1.25992;
  assert.deepEqual(frequencies(0), [587.33 * 1.12246, defaultPing, defaultPing * 1.49831]);

  assert.equal(await audio.selectTrack(betelgeuse), true);
  ctx.currentTime += 0.4;
  audio.playStageStep(1);
  audio.playFramePing({ tier: 'T1' });
  audio.playTransitDip(4200);
  ctx.currentTime += 0.2;
  audio.playFramePing({ tier: 'T4' });
  const emberPing = 523.25 * 1.18921;
  assert.deepEqual(frequencies(3), [
    523.25 * 1.05946, emberPing, emberPing * 1.49831, 523.25, 523.25 * 2, 523.25 * 2 * 1.49831,
  ]);
});

test('rejects cross-origin manifest, audio and score links and refuses fetch redirects', async t => {
  const blocked = catalogPlayer(t, { options: { manifestUrl: '//other.example/manifest.json' } });
  blocked.audio.start();
  await settle();
  assert.deepEqual(blocked.fetched, []);
  assert.equal(blocked.audio.getCatalog().activeTrackId, null);

  const [defaultTrack, otherTrack] = shippedCatalog.tracks;
  let redirectReads = 0;
  const { audio, fetched } = catalogPlayer(t, {
    options: { manifestUrl: '/catalogues/published/manifest.json' },
    manifest: {
      ...shippedCatalog,
      tracks: [
        defaultTrack,
        { ...otherTrack, base: '//other.example/score' },
        { ...otherTrack, id: 'foreign-midi', midi: 'https://other.example/score.mid' },
        { ...otherTrack, id: 'unsafe-xml', musicxml: 'blob:https://cygnus-sky.pages.dev/score' },
        { ...otherTrack, id: 'credentials', base: 'https://name@cygnus-sky.pages.dev/score' },
      ],
    },
    fetchAudio: url => url.endsWith('.ogg')
      ? { ...encodedScore('redirect'), url: 'https://other.example/foreign.ogg',
          arrayBuffer: async () => { redirectReads++; return new ArrayBuffer(0); } }
      : encodedScore(url),
  });
  audio.start();
  await settle();
  assert.equal(redirectReads, 0);
  assert.deepEqual(audio.getCatalog().tracks.map(track => track.id), [nocturnus]);
  for (const id of [sirius, 'foreign-midi', 'unsafe-xml', 'credentials', 'missing']) {
    assert.equal(await audio.selectTrack(id), false);
  }
  assert.deepEqual(fetched.map(({ url }) => new URL(url).pathname), [
    '/catalogues/published/manifest.json',
    '/catalogues/published/cygnus-nocturne.ogg',
    '/catalogues/published/cygnus-nocturne.m4a',
  ]);
  for (const { init } of fetched) {
    assert.equal(init.credentials, 'same-origin');
    assert.equal(init.mode, 'same-origin');
    assert.equal(init.redirect, 'error');
  }
});
