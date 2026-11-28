import test from 'node:test';
import assert from 'node:assert/strict';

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
      node.stop = () => { node.stopped = true; };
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
  assert.equal(fetched.length, 1);
  assert.match(fetched[0], /^https:\/\/cygnus-sky\.pages\.dev\/live\/static\/audio\/cygnus-nocturne\.(ogg|m4a)$/);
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
  assert.equal(fetched.length, 2);
  assert.ok(fetched[0].endsWith('.ogg'));
  assert.ok(fetched[1].endsWith('.m4a'));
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
