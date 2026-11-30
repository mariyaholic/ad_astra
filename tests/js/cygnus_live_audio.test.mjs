import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { setImmediate as settle } from 'node:timers/promises';

import {
  EQ_PRESETS,
  computeFilterCutoff,
  computeTransitDipHz,
  createCohesiveRadio,
  createObservatoryAudio,
  trackCohesionScore,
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

test('voice ducking preserves the music baseline and restores it on teardown', () => {
  const { FakeAudioContext, instances } = createFakeAudioContext();
  const audio = createObservatoryAudio({ AudioContextCtor: FakeAudioContext });
  audio.setVoiceDucking(true);
  audio.start();
  const ctx = instances[0];
  const [master, bgm, sfx] = ctx.gains.map(node => node.gain);
  const normal = 0.56;
  const ducked = normal * 0.53;
  assert.equal(bgm.value, ducked);

  const masterValue = master.value;
  const sfxValue = sfx.value;
  audio.setVoiceDucking(false);
  assert.equal(bgm.value, normal);
  assert.deepEqual(bgm.calls.slice(-2), [['cancel', 1], ['target', normal, 1, 0.35 / 3]]);
  audio.setVoiceDucking(true);
  assert.equal(bgm.value, ducked);
  assert.deepEqual(bgm.calls.slice(-2), [['cancel', 1], ['target', ducked, 1, 0.18 / 3]]);
  assert.equal(master.value, masterValue);
  assert.equal(sfx.value, sfxValue);

  bgm.setTargetAtTime = undefined;
  audio.setVoiceDucking(false);
  assert.equal(bgm.value, normal);
  audio.setVoiceDucking(true);
  assert.equal(bgm.value, ducked);
  audio.destroy();
  assert.equal(bgm.value, normal);
  audio.setVoiceDucking(true);
  audio.destroy();
  assert.equal(bgm.value, normal);

  const silent = createObservatoryAudio({ AudioContextCtor: null });
  silent.setVoiceDucking(true);
  silent.destroy();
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

const audioDir = new URL('../../src/cygnus/publish/static/audio/', import.meta.url);
const shippedCatalog = JSON.parse(readFileSync(new URL('manifest.json', audioDir)));

test('Ava ships eight voiced briefings in both formats with 10 fps envelopes', () => {
  const voiceDir = new URL('xo/', audioDir);
  const manifest = JSON.parse(readFileSync(new URL('manifest.json', voiceDir)));
  assert.equal(manifest.schema, 'cygnus.xo_voice/1');
  assert.equal(manifest.fps, 10);
  assert.deepEqual(manifest.clips.map(clip => clip.id).sort(),
    ['astrolabe', 'audio', 'bus', 'counters', 'cupola', 'inspector', 'punchcard', 'welcome']);
  for (const { id, base, envelope, duration_s, text } of manifest.clips) {
    assert.equal(base, `ava-${id}`);
    assert.ok(duration_s > 0);
    assert.ok(text.trim());
    assert.ok(envelope.length > 0 && envelope.every(level => Number.isFinite(level) && level >= 0 && level <= 1));
    for (const extension of ['ogg', 'm4a']) {
      assert.ok(readFileSync(new URL(`${base}.${extension}`, voiceDir)).length > 0);
    }
  }
});
const originBase = 'https://cygnus-sky.pages.dev/live/';
const manifestUrl = 'static/audio/manifest.json';
const nocturnus = 'nocturnus-cygni';
const sirius = 'sirius-light-of-heaven';
const pleiades = 'pleiades-seven-sisters';
const betelgeuse = 'betelgeuse-dying-ember';
const astra = 'astra-zenith-throne';
const celestial = 'celestial_lore';
const frontier = 'frontier_deities';
const expectedTracks = [
  [nocturnus, celestial, 'Nocturnus Cygni', 'Solo Piano', 'D Lydian', 66, 587.33],
  [sirius, celestial, 'Sirius, Light of Heaven', 'Symphonic Orchestra', 'E Lydian', 112, 659.25],
  [pleiades, celestial, 'Pleiades, the Seven Weeping Sisters', 'Silent Suspense', 'F# Dorian', 62, 739.99],
  [betelgeuse, celestial, 'Betelgeuse, Ember of the Hunter', 'Cosmic Horror', 'C Phrygian/Locrian', 58, 523.25],
  ['andromeda-chained-void', celestial, 'Andromeda, the Chained Princess', 'Futuristic Sci-Fi', 'G Dorian', 92, 783.99],
  ['vega-northern-harp', celestial, 'Vega, Harp of the Northern Summer', 'Solo Harp & Piano', 'A Lydian', 74, 440],
  ['cassiopeia-circumpolar-crown', celestial, 'Cassiopeia, Queen of the Circumpolar', 'Baroque Strings', 'B Dorian', 104, 493.88],
  ['orion-nebula-forge', celestial, 'Orion, the Nebula Forge', 'Cosmic Ambient', 'E Lydian/Phrygian', 86, 659.25],
  ['altair-aquila-crossing', celestial, 'Altair, Aquila Crossing', 'Polymetric Experimental', 'B Lydian', 108, 493.88],
  ['lyra-celestial-pendulum', celestial, 'Lyra, Celestial Pendulum', 'Rubato Spectral', 'E Dorian/Whole-Tone', 70, 659.25],
  ['draco-polar-drift', celestial, 'Draco, Polar Drift', 'Octatonic Nocturne', 'G Phrygian', 80, 783.99],
  ['neon-endless-dreamer', frontier, 'Neon, the Endless Dreamer', 'Cyberpunk', 'D Dorian/Lydian', 118, 587.33],
  ['opus-vaulted-choir', frontier, 'Opus, Sovereign of the Vaulted Choir', 'Cathedral Organ', 'A Harmonic Minor', 84, 440],
  [astra, frontier, 'Astra, Weaver of the Zenith Throne', 'Cyber Matrix', 'G Lydian', 128, 783.99],
  ['s1-veiled-deity', frontier, 'S-1, the Veiled Recursive Deity', 'Cyber Horror', 'C# Phrygian Dominant', 76, 554.37],
  ['sol-solar-loom', frontier, 'Sol, Solar Loom', 'Solar Synthwave', 'F# Lydian', 122, 739.99],
  ['terra-silent-lattice', frontier, 'Terra, Silent Lattice', 'Glass Suspense', 'C Dorian', 68, 523.25],
  ['ds41-glass-meridian', frontier, 'DS4.1, Glass Meridian', 'Kinetic Matrix', 'A Lydian', 132, 440],
  ['cygnus-event-horizon', frontier, 'Cygnus, Event Horizon', 'Polyrhythmic Synth', 'D Phrygian Dominant', 98, 587.33],
  ['kepler-orbital-resonance', frontier, 'Kepler, Orbital Resonance', 'Phase Jazz-Synth', 'C Lydian', 114, 523.25],
  ['aether-zero-kelvin', frontier, 'Aether, Zero Kelvin', 'Cryo Micro-Rubato', 'F# Lydian', 64, 739.99],
];

test('shipped catalogue lists eleven celestial and ten frontier scores', () => {
  assert.equal(shippedCatalog.schema, 'cygnus.live_audio/1');
  assert.equal(shippedCatalog.default_track, sirius);
  assert.deepEqual(shippedCatalog.opening_sequence, [sirius, 'neon-endless-dreamer', nocturnus]);
  assert.deepEqual(shippedCatalog.tracks.map(({ id, group }) => [id, group]),
    expectedTracks.map(([id, group]) => [id, group]));
});

for (const [id, group, title, genre, mode, bpm, rootHz] of expectedTracks) {
  test(`${id} has matching catalogue, score, rubato MIDI and full+cut playback metadata`, () => {
    const track = shippedCatalog.tracks.find(item => item.id === id);
    const base = id === nocturnus ? 'cygnus-nocturne' : id;
    const {
      scale_ratios: ratios, key_pc: keyPc, energy, rubato,
      duration_s: durationS, cut_duration_s: cutDurationS, cut_points_s: cutPoints,
      ...metadata
    } = track;
    assert.deepEqual(metadata, {
      id, group, title, genre, mode, bpm, root_hz: rootHz, base, cut_base: `${base}-cut`,
      midi: `${base}.mid`, musicxml: `${base}.musicxml`,
    });
    assert.ok(Number.isInteger(keyPc) && keyPc >= 0 && keyPc < 12);
    assert.ok(Number.isFinite(energy) && energy > 0 && energy <= 1);
    assert.ok(Number.isFinite(rubato) && rubato >= 0 && rubato <= 0.25);
    assert.ok(Number.isFinite(durationS) && durationS > 20);
    assert.ok(Number.isFinite(cutDurationS) && cutDurationS > 8 && cutDurationS < durationS);
    assert.ok(Array.isArray(cutPoints) && cutPoints.length >= 4 && cutPoints[0] === 0);
    assert.equal(ratios.length, 5);
    assert.equal(ratios[0], 1);
    assert.ok(ratios.slice(1).every((ratio, i) => Number.isFinite(ratio) && ratio > ratios[i] && ratio < 2));

    const midi = readFileSync(new URL(track.midi, audioDir));
    assert.equal(midi.toString('ascii', 0, 4), 'MThd');
    assert.equal(midi.readUInt32BE(4), 6);
    assert.equal(midi.readUInt16BE(8), 1);
    const partCount = midi.readUInt16BE(10);
    assert.ok(partCount > 1);
    assert.equal(midi.readUInt16BE(12), 480);
    let cursor = 14;
    for (let part = 0; part < partCount; part++) {
      assert.equal(midi.toString('ascii', cursor, cursor + 4), 'MTrk');
      const end = cursor + 8 + midi.readUInt32BE(cursor + 4);
      assert.ok(end <= midi.length);
      assert.deepEqual(midi.subarray(end - 3, end), Buffer.from([0xff, 0x2f, 0]));
      if (part === 0) {
        const conductor = midi.subarray(cursor + 8, end);
        const name = Buffer.from(title);
        assert.ok(conductor.includes(Buffer.concat([Buffer.from([0xff, 0x03, name.length]), name])));
        const tempo = Buffer.from([0xff, 0x51, 3, 0, 0, 0]);
        tempo.writeUIntBE(Math.round(60_000_000 / bpm), 3, 3);
        assert.ok(conductor.includes(tempo));
        let tempoEvents = 0;
        for (let idx = 0; idx < conductor.length - 3; idx++) {
          if (conductor[idx] === 0xff && conductor[idx + 1] === 0x51 && conductor[idx + 2] === 3) tempoEvents++;
        }
        if (rubato > 0) {
          assert.ok(tempoEvents > 8, `${id} (instrumental rubato) should carry continuous rubato tempo events`);
        } else {
          assert.equal(tempoEvents, 1, `${id} (fixed-BPM score) should lock to a single tempo event`);
        }
      }
      cursor = end;
    }
    assert.equal(cursor, midi.length);

    const xml = readFileSync(new URL(track.musicxml, audioDir), 'utf8');
    assert.match(xml, /<score-partwise version="4\.0">[\s\S]*<\/score-partwise>\s*$/);
    const xmlTitle = title.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');
    assert.ok(xml.includes(`<work-title>${xmlTitle}</work-title>`));
    assert.ok(xml.includes(`<sound tempo="${bpm}"/>`));
    assert.match(xml, /<midi-program>\d+<\/midi-program>/);
    assert.match(xml, /<repeat direction="backward"\/>/);

    for (const stem of [base, `${base}-cut`]) {
      const ogg = readFileSync(new URL(`${stem}.ogg`, audioDir));
      assert.equal(ogg.toString('ascii', 0, 4), 'OggS');
      const opus = 27 + ogg[26];
      assert.equal(ogg.toString('ascii', opus, opus + 8), 'OpusHead');
      assert.equal(ogg[opus + 9], 2);
      assert.equal(ogg.readUInt32LE(opus + 12), 48_000);
      assert.ok(ogg.includes('OpusTags', opus + 19));

      const m4a = readFileSync(new URL(`${stem}.m4a`, audioDir));
      assert.equal(m4a.toString('ascii', 4, 12), 'ftypM4A ');
      const aac = m4a.indexOf('mp4a');
      const media = m4a.indexOf('mdat');
      assert.ok(aac > 0 && media > aac);
      assert.equal(m4a.readUInt16BE(aac + 20), 2);
      assert.equal(m4a.readUInt16BE(aac + 28), 48_000);
      const mediaSize = m4a.readUInt32BE(media - 4);
      assert.ok(mediaSize > 8 && media - 4 + mediaSize <= m4a.length);
    }
  });
}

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
  assert.equal(catalogue.tracks.length, expectedTracks.length);
  assert.equal(catalogue.activeTrackId, sirius);
  assert.equal(catalogue.tracks[0].midi, new URL('static/audio/cygnus-nocturne.mid', originBase).href);
  assert.equal(catalogue.tracks[0].musicxml, new URL('static/audio/cygnus-nocturne.musicxml', originBase).href);
  assert.deepEqual(fetched.map(({ url }) => url), [new URL(manifestUrl, originBase).href]);
  assert.equal(audio.getState().loaded, false);
  assert.equal(instances[0].sources.length, 0);

  unlock();
  win.dispatch('pointerdown');
  await settle();
  assert.equal(fetched.length, 2);
  assert.match(fetched[1].url, /sirius-light-of-heaven\.(ogg|m4a)$/);
  assert.equal(audio.getState().loaded, true);
  assert.equal(instances[0].sources.length, 1);
});

test('crossfades in 350 ms, releases the retiring source, and queues the latest choice during a fade', async t => {
  const { audio, instances, fetched } = catalogPlayer(t);
  audio.start();
  await settle();

  const ctx = instances[0];
  const first = ctx.sources[0];
  assert.equal(await audio.selectTrack(nocturnus), true);
  const second = ctx.sources[1];
  const end = ctx.currentTime + 0.35;
  assert.equal(first.stopTime, end);
  assert.deepEqual(first.connections[0].gain.calls.at(-1), ['lin', 0, end]);
  assert.deepEqual(second.connections[0].gain.calls.slice(-2), [['set', 0, ctx.currentTime], ['lin', 1, end]]);
  assert.equal(second.loop && second.started, true);
  assert.equal(audio.getCatalog().activeTrackId, nocturnus);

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
    fetchAudio: url => url.includes('cygnus-nocturne')
      ? new Promise(resolve => { resolveStale = resolve; })
      : encodedScore(url),
  });
  audio.start();
  await settle();

  const stale = audio.selectTrack(nocturnus);
  await settle();
  const staleRequest = fetched.at(-1);
  assert.match(staleRequest.url, /cygnus-nocturne\./);
  assert.equal(staleRequest.init.signal.aborted, false);
  assert.equal(await audio.selectTrack(betelgeuse), true);
  assert.equal(staleRequest.init.signal.aborted, true);

  resolveStale({ ok: true, arrayBuffer: async () => { readStale++; return new ArrayBuffer(0); } });
  assert.equal(await stale, false);
  assert.equal(readStale, 0);
  assert.equal(fetched.filter(({ url }) => url.includes('cygnus-nocturne')).length, 1);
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
  const stale = audio.selectTrack(nocturnus);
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

test('switching tracks while muted releases the playing loop and loads the new track on unmute', async t => {
  const { audio, instances, fetched } = catalogPlayer(t);
  audio.start();
  await settle();
  const [context] = instances;
  const [previous] = context.sources;
  const [gain] = previous.connections;
  assert.equal(previous.started, true);
  assert.equal(previous.buffer.tag, fetched[1].url);

  assert.equal(audio.toggle(), false);
  assert.equal(await audio.selectTrack(nocturnus), true);
  assert.equal(previous.stopped, true);
  assert.equal(previous.buffer, null);
  assert.equal(previous.connections.length, 0);
  assert.equal(gain.connections.length, 0);
  assert.equal(fetched.length, 2);

  assert.equal(audio.toggle(), true);
  await settle();
  assert.equal(fetched.length, 3);
  assert.match(fetched[2].url, /cygnus-nocturne\./);
  assert.equal(context.sources.length, 2);
  const [, next] = context.sources;
  assert.equal(next.started, true);
  assert.equal(next.buffer.tag, fetched[2].url);
  assert.equal(audio.getCatalog().activeTrackId, nocturnus);

  assert.equal(audio.toggle(), false);
  assert.equal(await audio.selectTrack(nocturnus), true);
  assert.equal(next.stopped, false);
  assert.equal(fetched.length, 3);
});

test('retunes stages, verification tiers, and transit cues to the active track', async t => {
  const { audio, instances } = catalogPlayer(t);
  audio.start();
  await settle();
  const ctx = instances[0];
  assert.equal(await audio.selectTrack(nocturnus), true);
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

  const defaultTrack = shippedCatalog.tracks.find(track => track.id === shippedCatalog.default_track);
  const otherTrack = shippedCatalog.tracks.find(track => track.id !== shippedCatalog.default_track);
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

test('cohesive radio chains harmonically compatible themes without repeating transitions until exhausted', () => {
  const tracks = [
    { id: 'd-lyd', group: celestial, mode: 'D Lydian', key_pc: 2, bpm: 70, energy: 0.35 },
    { id: 'a-lyd', group: celestial, mode: 'A Lydian', key_pc: 9, bpm: 74, energy: 0.38 },
    { id: 'e-lyd', group: celestial, mode: 'E Lydian', key_pc: 4, bpm: 108, energy: 0.72 },
    { id: 'ab-phr', group: frontier, mode: 'G# Phrygian', key_pc: 8, bpm: 132, energy: 0.90 },
    { id: 'g-lyd', group: frontier, mode: 'G Lydian', key_pc: 7, bpm: 120, energy: 0.80 },
  ];
  assert.ok(trackCohesionScore(tracks[0], tracks[1]) > trackCohesionScore(tracks[0], tracks[3]));

  const radio = createCohesiveRadio(tracks, { random: () => 0 });
  const seenEdges = new Set();
  const firstPass = new Set(['d-lyd']);
  let cur = 'd-lyd';
  // First N-1 transitions visit every remaining track in the first cycle without repeating a track.
  for (let i = 0; i < tracks.length - 1; i++) {
    const pick = radio.advance(cur);
    assert.ok(pick.track && pick.track.id !== cur);
    assert.equal(firstPass.has(pick.track.id), false);
    firstPass.add(pick.track.id);
    seenEdges.add(`${cur}->${pick.track.id}`);
    cur = pick.track.id;
  }
  assert.equal(firstPass.size, tracks.length);

  // Across subsequent passes, successors vary (no permanent shuffle position) until outgoing edges exhaust.
  let varied = false;
  const firstSuccessor = new Map();
  for (let step = 0; step < 30; step++) {
    const pick = radio.advance(cur);
    if (firstSuccessor.has(cur) && firstSuccessor.get(cur) !== pick.track.id) varied = true;
    else if (!firstSuccessor.has(cur)) firstSuccessor.set(cur, pick.track.id);
    cur = pick.track.id;
  }
  assert.equal(varied, true, 'radio should not stay locked in one permanent shuffle successor');
  assert.ok(radio.getStats().loopsCompleted >= 1);
});

test('EQ presets, synth parameters, clean-cut mix version, and DS4.1 alias work cleanly', async t => {
  const storage = createFakeStorage({ 'cygnus.live.track': 'flash-glass-meridian' });
  const { audio, instances, fetched } = catalogPlayer(t, { storage });
  audio.start();
  await settle();

  // Legacy flash-glass-meridian resolves seamlessly to ds41-glass-meridian.
  assert.equal(audio.getCatalog().activeTrackId, 'ds41-glass-meridian');

  // Equalizer presets update bands and persist.
  assert.equal(EQ_PRESETS.length, 6);
  assert.equal(audio.setEqPreset('observatory'), true);
  assert.equal(audio.getSynthState().eqPreset, 'observatory');
  assert.deepEqual(audio.getSynthState().eqBands, { low: 3.5, mid: -2.0, high: 2.5 });

  // Synth cutoff offset, resonance, and playback rate apply cleanly.
  audio.setSynthParams({ cutoffOffset: 1200, resonance: 3.2, rate: 1.08 });
  const synth = audio.getSynthState();
  assert.equal(synth.cutoffOffset, 1200);
  assert.equal(synth.resonance, 3.2);
  assert.equal(synth.rate, 1.08);

  // Switching to clean-cut mix fetches the -cut audio stem.
  await audio.setMixVersion('cut');
  await settle();
  assert.equal(audio.getSynthState().mixVersion, 'cut');
  assert.ok(fetched.some(({ url }) => /ds41-glass-meridian-cut\.(ogg|m4a)$/.test(url)));
  instances[0].sources[0].end();

  // Chaining to next cohesive track switches away from ds41-glass-meridian to a cohesive partner.
  const prevId = audio.getCatalog().activeTrackId;
  assert.equal(await audio.nextCohesiveTrack({ cut: true }), true);
  const nextId = audio.getCatalog().activeTrackId;
  assert.notEqual(nextId, prevId);
  assert.ok(instances[0].sources.length >= 2);
});


test('opening sequence plays Sirius -> Neon -> Nocturnus Cygni before resuming cohesive radio', () => {
  const radio = createCohesiveRadio(shippedCatalog.tracks, {
    random: () => 0,
    openingSequence: shippedCatalog.opening_sequence,
  });
  radio.recordManualVisit(null, sirius);
  assert.equal(radio.peekNext(sirius).track.id, 'neon-endless-dreamer');
  const second = radio.advance(sirius);
  assert.equal(second.track.id, 'neon-endless-dreamer');
  assert.equal(radio.peekNext(second.track.id).track.id, nocturnus);
  const third = radio.advance(second.track.id);
  assert.equal(third.track.id, nocturnus);
  const fourth = radio.advance(third.track.id);
  assert.ok(fourth.track && ![sirius, 'neon-endless-dreamer', nocturnus].includes(fourth.track.id));
});
