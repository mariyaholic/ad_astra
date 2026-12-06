import assert from 'node:assert/strict';
import { createHash, generateKeyPairSync, sign } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { setImmediate as nextTurn } from 'node:timers/promises';
import test from 'node:test';
import {
  FIXED_TOPIC, FIXED_KEY_ID, PINNED_PUBKEY_SPKI_B64, MAX_ENVELOPE_BYTES,
  MAX_PENDING_VERIFY, MAX_LIVE_RING, base64ToBytes, bytesToBase64,
  base64urlToBytes, bytesToBase64url, verifySignedEnvelope, validateFrameBody,
  batchLaneKind, createLiveEngine, deduplicateTargets, parseDeepLink, formatDeepLink,
  TRIAGE_STAGE_COLUMN, TRIAGE_STAGE_LABEL,
} from '../../src/cygnus/publish/static/cygnus-live-engine.js';
import { buildTierFlows } from '../../src/cygnus/publish/static/cygnus-live-analytics.js';
import { createXoVoice } from '../../src/cygnus/publish/static/cygnus-live-xo.js';

const UTC = '2026-11-27T16:45:00Z';
const NOW = Date.parse(UTC);
const { publicKey, privateKey } = generateKeyPairSync('ed25519');
const pubkeySpkiB64 = publicKey.export({ type: 'spki', format: 'der' }).toString('base64');
const verifyOptions = { nowMs: NOW, pubkeySpkiB64 };

function utc(ms) {
  return new Date(ms).toISOString().slice(0, 19) + 'Z';
}

function batch(cycle) {
  return { cycle, finished_utc: UTC, elapsed_s: 450.5, counts: { T0: 1 } };
}

function target(cycle = 'cycle-1', slug = 'toi-5633-01') {
  const tic = slug === 'toi-5633-01' ? 119131709
    : Array.from(slug).reduce((id, char) => (31 * id + char.codePointAt(0)) % 1000000007, 1);
  return {
    slug, name: 'TOI-5633.01', tic, batch: cycle, ra_deg: 209.753998,
    dec_deg: -2.513436, frame: 'ICRS', epoch: 'J2015.5', tier: 'T2',
    disposition: 'closed', depth_ppm: 300, depth_err_ppm: 90, event_bjd: 2459723.18555,
    time_scale: 'BJD_TDB', tmag: 11.1586, period_days: null, loc: 'inconclusive',
    source_url: `https://exofop.ipac.caltech.edu/tess/target.php?id=${tic}`,
  };
}

const transition = (batch, from_tier, to_tier, disposition = null, utc = null) =>
  ({ batch, from_tier, to_tier, disposition, utc });

function worker() {
  return { lane: 0, target: 'TOI-5633.01', stage: 'fetch', ra_deg: 0, dec_deg: 90 };
}

function frame(seq = 1, overrides = {}) {
  const cycle = `cycle-${seq}`;
  return {
    run: 'v7', seq, utc: UTC, kind: 'heartbeat', expected_interval_s: 30,
    session: 'cygnus-v7', host: 'Colab CPU (2 vCPU)', processed_targets: seq,
    target_goal: 1000, n_batches: seq, spoc_sectors: 98, tier_totals: { T0: seq },
    current_cycle: cycle, workers: [], recent_batches: [batch(cycle)],
    ...overrides,
  };
}

function envelope(body, { kid = FIXED_KEY_ID, ...extra } = {}) {
  const payload = typeof body === 'string' ? body : JSON.stringify(body);
  const sig = sign(null, Buffer.from(payload, 'utf8'), privateKey).toString('base64url');
  return JSON.stringify({ schema: 'cygnus.live_frame/2', kid, payload, sig, ...extra });
}

function fakeClock() {
  let now = NOW;
  let nextId = 1;
  const timers = new Map();
  const add = (fn, delay, repeating) => {
    const id = nextId++;
    timers.set(id, { fn, due: now + delay, interval: repeating ? delay : null });
    return id;
  };
  return {
    nowFn: () => now,
    setTimeoutFn: (fn, delay) => add(fn, delay, false),
    clearTimeoutFn: (id) => timers.delete(id),
    setIntervalFn: (fn, delay) => add(fn, delay, true),
    clearIntervalFn: (id) => timers.delete(id),
    delay: () => Math.min(...Array.from(timers.values(), (timer) => timer.due - now)),
    size: () => timers.size,
    tick(ms) {
      const end = now + ms;
      while (true) {
        const next = [...timers].sort((a, b) => a[1].due - b[1].due)[0];
        if (!next || next[1].due > end) break;
        const [id, timer] = next;
        now = timer.due;
        if (timer.interval === null) timers.delete(id);
        else timer.due += timer.interval;
        timer.fn();
      }
      now = end;
    },
  };
}

function fakeEventSource(connections) {
  return class FakeEventSource {
    constructor(url) {
      this.url = url;
      this.closed = false;
      connections.push(this);
    }

    close() {
      this.closed = true;
    }

    emit(message) {
      this.onmessage({ data: JSON.stringify(message) });
    }

    send(raw, id) {
      this.emit({ event: 'message', topic: new URL(this.url).pathname.split('/')[1], id, message: raw });
    }

    sendDirect(seq, overrides = {}) {
      const body = frame(seq, { expected_interval_s: 2, ...overrides });
      this.onmessage({ data: envelope(body, { schema: 'cygnus.live_frame/3' }) });
    }
  };
}

function harness(t, options = {}) {
  const clock = fakeClock();
  const connections = [];
  const engine = createLiveEngine({
    ...clock, EventSourceCtor: fakeEventSource(connections), randomFn: () => 0, pubkeySpkiB64, ...options,
  });
  t.after(() => engine.destroy());
  return { engine, clock, connections };
}

async function until(predicate) {
  const deadline = Date.now() + 3000;
  while (!predicate()) {
    assert.ok(Date.now() < deadline, 'Timed out waiting for verification');
    await nextTurn();
  }
}

test('exports the fixed channel, pinned SPKI and strict base64 codecs', () => {
  assert.equal(FIXED_TOPIC, 'cygnus-astraea-live-v7-m98');
  assert.equal(FIXED_KEY_ID, 'cygnus-live-2026-11-27');
  assert.equal(PINNED_PUBKEY_SPKI_B64, 'MCowBQYDK2VwAyEAb5/bQEAnvnzHPS/oge7ib8Au7rX3jTVDiElduTtUFro=');
  assert.equal(MAX_ENVELOPE_BYTES, 3500);
  assert.equal(MAX_PENDING_VERIFY, 32);
  assert.equal(MAX_LIVE_RING, 512);
  const bytes = Uint8Array.of(0, 251, 255, 250);
  assert.equal(bytesToBase64(bytes), 'APv/+g==');
  assert.deepEqual(base64ToBytes('APv/+g=='), bytes);
  assert.equal(bytesToBase64url(bytes), 'APv_-g');
  assert.deepEqual(base64urlToBytes('APv_-g'), bytes);
  assert.throws(() => base64ToBytes('APv/+g'));
  assert.throws(() => base64urlToBytes('APv_-g=='));
  assert.throws(() => base64urlToBytes('APv_-h'));
});

test('recognizes the triage lane and all five bus registers in signed worker telemetry', async () => {
  const cycle = 't2-triage-v7-b01';
  assert.equal(batchLaneKind(cycle), 't2_triage');
  assert.equal(batchLaneKind('t1-recovery-v7-b03'), 't1_recovery');
  for (const other of ['sweep-1000-v7-b42', 't2-triage', 'idle', '', null]) {
    assert.equal(batchLaneKind(other), 'sweep');
  }
  assert.deepEqual(TRIAGE_STAGE_COLUMN, { triage_gate: 0, held_out: 1, prf_fit: 2, dispose: 3, deliver: 4 });
  assert.deepEqual(TRIAGE_STAGE_LABEL, {
    triage_gate: 'GATE', held_out: 'HELD-OUT', prf_fit: 'PRF FIT', dispose: 'DISPOSE', deliver: 'DELIVER', idle: 'IDLE',
  });
  const workers = [...Object.keys(TRIAGE_STAGE_COLUMN), 'idle'].map((stage, lane) => ({ ...worker(), lane, stage }));
  const recent_events = workers.map(row => ({ ...row, cycle, slug: null, tic: null, updated_utc: UTC }));
  const result = await verifySignedEnvelope(envelope(frame(1, {
    expected_interval_s: 2, workers, recent_events, current_cycle: cycle,
  }), { schema: 'cygnus.live_frame/3' }), verifyOptions);
  assert.deepEqual(result.body.workers, workers);
  assert.deepEqual(result.body.recent_events, recent_events);
});

test('validates optional target provenance without changing the legacy frame row shape', async () => {
  const cycle = 't2-triage-v7-b01';
  const move = transition(cycle, 'T2', 'closed', 'closed_ephemeris_drift', UTC);
  const row = { ...target(cycle), tier: 'closed', prior_tier: 'T2', transitions: [move] };
  const result = await verifySignedEnvelope(envelope(frame(1, {
    targets: [target(), { ...row, transitions: [{ ...move, file: '/private.log' }] }],
  })), verifyOptions);
  assert.deepEqual(result.body.targets, [target(), row]);
  const blank = { ...row, prior_tier: null, transitions: [transition(cycle, 'T2', 'T2')] };
  assert.deepEqual(validateFrameBody(frame(1, { targets: [blank] }), verifyOptions).body.targets, [blank]);

  for (const change of [
    { prior_tier: 'T4' }, { prior_tier: '<img src=x>' }, { transitions: {} },
    { transitions: Array(9).fill(move) }, { transitions: Array(1) },
    ...[
      { batch: '../../triage' }, { batch: 'private_key' }, { from_tier: 'T4' },
      { to_tier: '<script>' }, { disposition: '<img src=x>' }, { disposition: 'api_key_123' },
      { disposition: 'x'.repeat(65) }, { utc: '2026-11-31T00:00:00Z' }, { utc: 0 },
    ].map(fields => ({ transitions: [{ ...move, ...fields }] })),
  ]) {
    assert.deepEqual(validateFrameBody(frame(1, { targets: [{ ...row, ...change }] }), verifyOptions),
      { ok: false, reason: 'schema' }, JSON.stringify(change));
  }
});

test('deduplicates by TIC and slug fallback using lane, numeric batch, and input order', () => {
  const sweep = { ...target('sweep-1000-v7-b42'), tier: 'T1', disposition: null };
  const recoveryBatch = 't1-recovery-v7-b103';
  const triageBatch = 't2-triage-v7-b10';
  const recovered = transition(recoveryBatch, 'T1', 'T2', 'recovered_t2', UTC);
  const promoted = transition(triageBatch, 'T2', 'T3', 'promoted_t3', utc(NOW + 1000));
  const recovery = { ...sweep, batch: recoveryBatch, tier: 'T2', disposition: recovered.disposition };
  const triage = {
    ...sweep, batch: triageBatch, slug: 'new-target-alias', tier: 'T3', prior_tier: 'T1',
    disposition: promoted.disposition, transitions: [promoted, recovered, promoted],
  };
  const earlier = { ...triage, batch: 't2-triage-v7-b09', tier: 'T2', disposition: 'held_t2', transitions: [] };
  const oldWinner = { ...triage, name: 'Earlier revision' };
  const baseline = { ...sweep, slug: 'fallback', tic: null };
  const lateSweep = { ...baseline, batch: 'sweep-1000-v7-b102' };
  const third = { ...sweep, slug: triage.slug, tic: sweep.tic + 1, tier: 'T2' };
  const data = [oldWinner, earlier, recovery, sweep, lateSweep, baseline, third, triage];
  const results = deduplicateTargets(data);
  assert.equal(results.length, 3);
  assert.equal(new Set(results.filter(row => row.tic).map(row => row.tic)).size, 2);
  assert.deepEqual(results[0], {
    ...triage, prior_tier: 'T1', lane_kind: 't2_triage',
    seen_batches: [sweep.batch, recoveryBatch, earlier.batch, triageBatch],
    transitions: [recovered, transition(earlier.batch, 'T2', 'T2', earlier.disposition), promoted],
  });
  assert.deepEqual(results[1], {
    ...lateSweep, prior_tier: null, lane_kind: 'sweep', transitions: [], seen_batches: [baseline.batch, lateSweep.batch],
  });
  assert.equal(results[2].tic, third.tic);
  assert.deepEqual(deduplicateTargets(results), results);
  assert.deepEqual(deduplicateTargets([{ ...triage, prior_tier: undefined }])[0].transitions, [recovered, promoted]);
  assert.equal(deduplicateTargets([{ ...triage, prior_tier: undefined }])[0].prior_tier, 'T1');
  assert.equal(data[0].name, 'Earlier revision');
});

test('carries forward photometry from completed batches and preserves a winning measurement', () => {
  const sweep = { ...target('sweep-1000-v7-b102'), period_days: 4.2 };
  const donor = { ...sweep, batch: 't2-triage-v7-b17', depth_ppm: 950, depth_err_ppm: null,
    event_bjd: 2459724, tmag: null, period_days: null, source_url: null };
  const partial = { ...donor, batch: 't2-triage-v7-b18', depth_ppm: null, depth_err_ppm: 80, event_bjd: 2459725 };
  const held = { ...partial, batch: 't2-triage-v7-b19', disposition: 't2_held_inconclusive',
    event_bjd: 2459726, loc: undefined };
  const retry = { ...sweep, batch: 't2-triage-v7-b20', tier: 'incomplete', depth_ppm: 500, tmag: 12 };
  const rows = [partial, retry, held, sweep, donor].map(Object.freeze);
  const [winner] = deduplicateTargets(rows);
  assert.equal(winner.batch, held.batch);
  assert.equal(winner.disposition, held.disposition);
  assert.deepEqual([winner.depth_ppm, winner.depth_err_ppm, winner.event_bjd],
    [donor.depth_ppm, null, donor.event_bjd]);
  assert.deepEqual([winner.period_days, winner.tmag, winner.loc, winner.source_url],
    [sweep.period_days, sweep.tmag, donor.loc, sweep.source_url]);

  const measured = { ...held, depth_ppm: 0, depth_err_ppm: null };
  const [retained] = deduplicateTargets([...rows, measured]);
  assert.deepEqual([retained.depth_ppm, retained.depth_err_ppm, retained.event_bjd],
    [measured.depth_ppm, measured.depth_err_ppm, measured.event_bjd]);

  const donorNoEpoch = { ...donor, event_bjd: null };
  const [noCrossEpoch] = deduplicateTargets([sweep, donorNoEpoch, partial, held].map(Object.freeze));
  assert.deepEqual([noCrossEpoch.depth_ppm, noCrossEpoch.depth_err_ppm, noCrossEpoch.event_bjd],
    [donorNoEpoch.depth_ppm, null, null]);
});

test('verifies the exact UTF-8 payload before parsing and strips unknown fields', async () => {
  const body = frame(1, {
    host: 'Colab CPU (2 vCPU) · test',
    workers: [{ ...worker(), attachment: { url: 'https://example.test' }, path: '/tmp/worker' }],
    recent_batches: [{ ...batch('cycle-1'), actions: [{ action: 'http' }] }],
    targets: [{ ...target(), logs: 'private', action: 'open' }],
    files: ['/tmp/state.json'], actions: [{ action: 'http' }],
  });
  const raw = envelope(JSON.stringify(body, null, 2), { attachment: 'ignored' });
  const result = await verifySignedEnvelope(raw, verifyOptions);
  assert.equal(result.ok, true);
  assert.equal(result.body.host, body.host);
  assert.deepEqual(result.body.workers, [worker()]);
  assert.deepEqual(result.body.recent_batches, [batch('cycle-1')]);
  assert.deepEqual(result.body.targets, [target()]);
  assert.equal(Object.hasOwn(result.body, 'files'), false);
  assert.equal(Object.hasOwn(result.body, 'actions'), false);

  const tamperedBody = JSON.parse(raw);
  tamperedBody.payload = JSON.stringify(body);
  assert.deepEqual(await verifySignedEnvelope(JSON.stringify(tamperedBody), verifyOptions),
    { ok: false, reason: 'invalid_sig' });

  const tamperedSig = JSON.parse(raw);
  tamperedSig.sig = (tamperedSig.sig[0] === 'A' ? 'B' : 'A') + tamperedSig.sig.slice(1);
  assert.deepEqual(await verifySignedEnvelope(JSON.stringify(tamperedSig), verifyOptions),
    { ok: false, reason: 'invalid_sig' });

  tamperedSig.payload = '{';
  assert.equal((await verifySignedEnvelope(JSON.stringify(tamperedSig), verifyOptions)).reason, 'invalid_sig');
  assert.equal((await verifySignedEnvelope(envelope('{'), verifyOptions)).reason, 'schema');
  const malformedUtf8 = JSON.stringify(frame()).replace('Colab CPU (2 vCPU)', '\ud800');
  assert.equal((await verifySignedEnvelope(envelope(malformedUtf8), verifyOptions)).reason, 'schema');
  assert.equal((await verifySignedEnvelope(envelope(frame(), { kid: 'wrong' }), verifyOptions)).reason, 'schema');
  assert.equal((await verifySignedEnvelope(envelope(frame(), { kid: 'alternate' }),
    { ...verifyOptions, expectedKid: 'alternate' })).ok, true);
  assert.equal((await verifySignedEnvelope(envelope(frame(), { schema: 'cygnus.live_frame/1' }),
    verifyOptions)).reason, 'schema');
});

test('uses the byte ceiling and validates UTC freshness, coordinates, allowlists and caps', async () => {
  const fit = envelope(frame()).padEnd(3500);
  assert.equal((await verifySignedEnvelope(fit, verifyOptions)).ok, true);
  const oversized = envelope(frame(), { ignored: 'é'.repeat(1750) });
  assert.ok(oversized.length < MAX_ENVELOPE_BYTES);
  assert.ok(Buffer.byteLength(oversized) > MAX_ENVELOPE_BYTES);
  assert.equal((await verifySignedEnvelope(oversized, verifyOptions)).reason, 'oversized');

  for (const delta of [-3601000, 121000]) {
    const raw = envelope(frame(1, { utc: utc(NOW + delta) }));
    assert.equal((await verifySignedEnvelope(raw, verifyOptions)).reason, 'stale');
    assert.equal((await verifySignedEnvelope(raw, { ...verifyOptions, checkFreshness: false })).ok, true);
  }
  for (const delta of [-3600000, 120000]) {
    assert.equal((await verifySignedEnvelope(envelope(frame(1, { utc: utc(NOW + delta) })),
      verifyOptions)).ok, true);
  }
  for (const overrides of [
    { run: '../v7' }, { run: 'v7\n' }, { seq: 0 }, { utc: '2026-11-31T00:00:00Z' },
    { utc: '2026-11-27T16:45:00+00:00' }, { tier_totals: { T4: 1 } },
    { tier_totals: { T2: -1 } }, { host: 'x'.repeat(41) }, { host: 'private.example.test' },
    { expected_interval_s: 29 }, { targets: [{}] }, { workers: [{ ...worker(), stage: 'run' }] },
    { workers: [{ ...worker(), ra_deg: 360 }] }, { workers: [{ ...worker(), dec_deg: 90.1 }] },
    { targets: [{ ...target(), ra_deg: -0.01 }] }, { targets: [{ ...target(), dec_deg: -90.01 }] },
    { targets: [{ ...target(), dec_deg: '0' }] }, { targets: [{ ...target(), source_url: 'javascript:alert(1)' }] },
  ]) {
    assert.equal((await verifySignedEnvelope(envelope(frame(1, overrides)), verifyOptions)).reason,
      'schema', JSON.stringify(overrides));
  }
  assert.equal((await verifySignedEnvelope(envelope(JSON.stringify(frame(1, { workers: [worker()] }))
    .replace('"ra_deg":0', '"ra_deg":1e999')), verifyOptions)).reason, 'schema');
  assert.equal((await verifySignedEnvelope(envelope(frame(1, { workers: [{ ...worker(), dec_deg: -90 }] })),
    verifyOptions)).ok, true);

  const workers = Array.from({ length: 16 }, worker);
  const recent_batches = Array.from({ length: 8 }, (_, i) => batch(`cycle-${i}`));
  const targets = Array.from({ length: 20 }, () => target());
  assert.equal(validateFrameBody(frame(1, { workers, recent_batches, targets }), verifyOptions).ok, true);
  for (const [key, values] of Object.entries({ workers, recent_batches, targets })) {
    assert.equal(validateFrameBody(frame(1, { [key]: [...values, values[0]] }), verifyOptions).reason, 'schema');
  }
});

test('fails closed when WebCrypto or its Ed25519 support is unavailable', async (t) => {
  const raw = envelope(frame());
  await t.test('missing subtle', async (t) => {
    t.mock.getter(globalThis, 'crypto', () => undefined);
    assert.deepEqual(await verifySignedEnvelope(raw, verifyOptions), { ok: false, reason: 'crypto_unavailable' });
  });
  await t.test('unsupported Ed25519', async (t) => {
    t.mock.method(globalThis.crypto.subtle, 'importKey', async () => {
      throw new DOMException('Unsupported algorithm', 'NotSupportedError');
    });
    assert.deepEqual(await verifySignedEnvelope(raw, verifyOptions), { ok: false, reason: 'crypto_unavailable' });
  });
});

test('verifies v3 frames and keeps a bounded public stage event list', async () => {
  const schema = 'cygnus.live_frame/3';
  const recent = {
    ...worker(), slug: 'toi-5633-01', tic: 119131709, cycle: 'cycle-1', updated_utc: UTC,
  };
  const body = frame(1, { expected_interval_s: 2, recent_events: [{ ...recent, logs: '/private' }] });
  const verified = await verifySignedEnvelope(envelope(body, { schema }), verifyOptions);
  assert.equal(verified.ok, true);
  assert.deepEqual(verified.body.recent_events, [recent]);
  assert.equal((await verifySignedEnvelope(envelope(body), verifyOptions)).reason, 'schema');
  assert.equal(validateFrameBody(frame(1, { expected_interval_s: 1 }), { ...verifyOptions, schema }).reason, 'schema');
  assert.equal(validateFrameBody(frame(1, { expected_interval_s: 1800 }), { ...verifyOptions, schema }).ok, true);
  assert.equal(validateFrameBody({ ...body, recent_events: Array(16).fill(recent) }, { ...verifyOptions, schema }).ok, true);
  assert.equal(validateFrameBody({ ...body, recent_events: Array(17).fill(recent) }, { ...verifyOptions, schema }).reason, 'schema');
  assert.equal(validateFrameBody({ ...body, recent_events: [{ ...recent, updated_utc: 'yesterday' }] },
    { ...verifyOptions, schema }).reason, 'schema');
  for (const cycle of ['sweep-1000-v7-b105', 'cycle_1', 'cycle.1', 'cycle 1', 'cycle-1\n', 'x'.repeat(49)]) {
    const accepted = ['sweep-1000-v7-b105', 'cycle_1'].includes(cycle);
    for (const fields of [
      {current_cycle: cycle}, {recent_events: [{...recent, cycle}]},
      {recent_batches: [batch(cycle)]}, {targets: [target(cycle)]},
    ]) {
      assert.equal(validateFrameBody({...body, ...fields}, {...verifyOptions, schema}).ok, accepted, cycle);
    }
  }
  assert.equal(validateFrameBody({...body, current_cycle: ''}, {...verifyOptions, schema}).ok, true);
});

test('imports each verification key once across concurrent and later frames', async (t) => {
  const subtle = globalThis.crypto.subtle;
  const original = subtle.importKey.bind(subtle);
  const importer = t.mock.method(subtle, 'importKey', (...args) => original(...args));
  const results = await Promise.all([
    verifySignedEnvelope(envelope(frame()), verifyOptions),
    verifySignedEnvelope(envelope(frame(2, { expected_interval_s: 2 }), { schema: 'cygnus.live_frame/3' }), verifyOptions),
  ]);
  assert.ok(results.every((result) => result.ok));
  assert.equal((await verifySignedEnvelope(envelope(frame(3)), verifyOptions)).ok, true);
  assert.equal(importer.mock.callCount(), 1);
  assert.equal((await verifySignedEnvelope(envelope(frame()), {
    ...verifyOptions, pubkeySpkiB64: PINNED_PUBKEY_SPKI_B64,
  })).reason, 'invalid_sig');
  assert.equal(importer.mock.callCount(), 2);
});

test('accepts monotonic sequences per run and counts schema, freshness and replay drops', async (t) => {
  const { engine, connections } = harness(t);
  engine.start();
  const source = connections[0];
  source.send(envelope(frame(5)), 'valid-first');
  source.send(envelope(frame(5)), 'duplicate');
  source.send(envelope(frame(4)), 'older');
  source.send(envelope(frame(1, { run: 'v8' })), 'valid-other-run');
  source.send(envelope(frame(5)), 'per-run-duplicate');
  source.send(envelope(frame(6, { utc: utc(NOW - 3601000) })), 'expired');
  source.send(envelope(frame(6, { utc: utc(NOW + 121000) })), 'future');
  source.send(envelope(frame(6), { kid: 'wrong' }), 'wrong-key');
  source.send(envelope(frame(6)).padEnd(3501), 'oversized');
  const invalid = JSON.parse(envelope(frame(6)));
  invalid.payload += ' ';
  source.send(JSON.stringify(invalid), 'invalid-signature');
  source.send(envelope(frame(6)), 'valid-next');
  await until(() => engine.getState().stats.accepted === 3);
  const state = engine.getState();
  assert.equal(state.activeRun, 'v7');
  assert.equal(state.activeBatch, 'cycle-6');
  assert.equal(state.frameCount, 2);
  assert.deepEqual(state.stats, {
    accepted: 3, droppedReplay: 3, droppedSchema: 2, droppedStale: 2,
    droppedInvalidSig: 1, droppedOverflow: 0, reconnects: 0,
  });
});

test('bounds in-flight plus queued work and the live ring, then accepts later traffic', async (t) => {
  const { engine, connections } = harness(t);
  engine.start();
  const source = connections[0];
  for (let seq = 1; seq <= 40; seq++) source.send(envelope(frame(seq)), `id-${seq}`);
  assert.equal(engine.getState().stats.droppedOverflow, 8);
  await until(() => engine.getState().stats.accepted === MAX_PENDING_VERIFY);
  assert.equal(engine.getState().activeBatch, 'cycle-32');
  let sent = MAX_PENDING_VERIFY;
  for (let seq = 41; seq <= 536; seq += 16) {
    for (let i = seq; i < Math.min(seq + 16, 537); i++) {
      source.send(envelope(frame(i)), `id-${i}`);
      sent++;
    }
    await until(() => engine.getState().stats.accepted === sent);
  }
  assert.equal(engine.getState().stats.accepted, 528);
  assert.equal(engine.getState().frameCount, MAX_LIVE_RING);
  assert.equal(engine.getState().frameIndex, MAX_LIVE_RING - 1);
  assert.equal(engine.getState().activeBatch, 'cycle-536');
  engine.beginScrub();
  engine.scrubTo(0);
  engine.endScrub();
  assert.equal(engine.getState().activeBatch, 'cycle-17');
});

test('holds the cursor during ingestion, replays at each speed, scrubs, and explicitly rejoins live', async (t) => {
  const { engine, clock, connections } = harness(t);
  engine.start();
  const source = connections[0];
  const firstUtc = utc(NOW - 10_000);
  source.send(envelope(frame(1, {
    utc: firstUtc, processed_targets: 12, target_goal: 200,
    workers: [worker(), { ...worker(), lane: 2 }], targets: [target()],
  })), 'id-1');
  await until(() => engine.getState().stats.accepted === 1);
  assert.equal(engine.getState().cursorMode, 'LIVE');
  engine.pause();
  engine.selectTarget('toi-5633-01');
  engine.filterWorker(2);
  for (let seq = 2; seq <= 4; seq++) source.send(envelope(frame(seq)), `id-${seq}`);
  await until(() => engine.getState().stats.accepted === 4);
  assert.equal(engine.getState().cursorMode, 'PAUSED');
  assert.equal(engine.getState().connState, 'FRESH');
  assert.equal(engine.getState().frameIndex, 0);
  assert.equal(engine.getState().activeBatch, 'cycle-1');
  assert.equal(engine.getState().activeUtc, firstUtc);
  assert.equal(engine.getState().processed, 12);
  assert.equal(engine.getState().goal, 200);
  assert.equal(engine.getState().activeTarget, 'toi-5633-01');
  assert.equal(engine.getState().selectedWorkerLane, 2);
  assert.deepEqual(engine.getState().workers.map((entry) => entry.lane), [0, 2]);
  assert.equal(engine.getState().frameCount, 4);
  engine.filterWorker(null);
  assert.equal(engine.getState().selectedWorkerLane, null);
  assert.equal(engine.getState().workers.length, 2);

  for (const speed of [1, 5, 20, 60]) {
    engine.setSpeed(speed);
    engine.playReplay();
    assert.equal(engine.getState().cursorMode, 'REPLAY');
    assert.equal(engine.getState().replaySpeed, speed);
    assert.equal(engine.getState().frameIndex, 0);
    clock.tick(1000 / speed - 1);
    assert.equal(engine.getState().frameIndex, 0);
    clock.tick(2);
    assert.equal(engine.getState().activeBatch, 'cycle-2');
    assert.equal(engine.getState().activeUtc, UTC);
    assert.equal(engine.getState().processed, 2);
    assert.equal(engine.getState().goal, 1000);
    clock.tick(2 * 1000 / speed);
    assert.equal(engine.getState().cursorMode, 'PAUSED');
    assert.equal(engine.getState().activeBatch, 'cycle-4');
  }

  engine.selectBatch('cycle-2');
  assert.equal(engine.getState().frameIndex, 1);
  engine.selectBatch(null);
  assert.equal(engine.getState().activeBatch, null);
  engine.beginScrub();
  engine.scrubTo(0);
  assert.equal(engine.getState().cursorMode, 'SCRUB');
  engine.endScrub();
  assert.equal(engine.getState().cursorMode, 'PAUSED');
  engine.stepFrame(1);
  assert.equal(engine.getState().activeBatch, 'cycle-2');

  source.send(envelope(frame(5)), 'id-5');
  await until(() => engine.getState().stats.accepted === 5);
  assert.equal(engine.getState().activeBatch, 'cycle-2');
  engine.goLive();
  assert.equal(engine.getState().cursorMode, 'LIVE');
  assert.equal(engine.getState().activeBatch, 'cycle-5');

  const snapshot = engine.getState();
  snapshot.stats.accepted = -1;
  snapshot.batches[0].counts.T0 = -1;
  snapshot.runs.length = 0;
  assert.equal(engine.getState().stats.accepted, 5);
  assert.equal(engine.getState().batches[0].counts.T0, 1);
  assert.equal(engine.getState().runs.length, 1);
});

test('extends active live playback and scrub timelines without moving the cursor', async (t) => {
  const { engine, clock, connections } = harness(t);
  engine.start();
  const source = connections[0];
  for (const seq of [1, 2]) source.send(envelope(frame(seq)), `id-${seq}`);
  await until(() => engine.getState().stats.accepted === 2);

  engine.playReplay();
  source.send(envelope(frame(3)), 'id-3');
  await until(() => engine.getState().stats.accepted === 3);
  assert.equal(engine.getState().cursorMode, 'REPLAY');
  assert.equal(engine.getState().frameCount, 3);
  assert.equal(engine.getState().frameIndex, 0);
  clock.tick(1000);
  assert.equal(engine.getState().cursorMode, 'REPLAY');
  assert.equal(engine.getState().activeBatch, 'cycle-2');
  clock.tick(1000);
  assert.equal(engine.getState().cursorMode, 'PAUSED');
  assert.equal(engine.getState().activeBatch, 'cycle-3');

  engine.beginScrub();
  engine.scrubTo(0);
  source.send(envelope(frame(4)), 'id-4');
  await until(() => engine.getState().stats.accepted === 4);
  assert.equal(engine.getState().cursorMode, 'SCRUB');
  assert.equal(engine.getState().frameCount, 4);
  assert.equal(engine.getState().frameIndex, 0);
  engine.scrubTo(3);
  assert.equal(engine.getState().activeBatch, 'cycle-4');
});

test('keeps only the current held frame when the live ring evicts its run', async (t) => {
  const { engine, connections } = harness(t);
  engine.start();
  const source = connections[0];
  for (const seq of [1, 2]) source.send(envelope(frame(seq)), `id-${seq}`);
  await until(() => engine.getState().stats.accepted === 2);
  engine.selectRun('v7');

  for (let start = 0; start < MAX_LIVE_RING; start += MAX_PENDING_VERIFY) {
    const end = Math.min(start + MAX_PENDING_VERIFY, MAX_LIVE_RING);
    for (let seq = start + 1; seq <= end; seq++) {
      source.send(envelope(frame(seq, { run: 'v8' })), `next-${seq}`);
    }
    await until(() => engine.getState().stats.accepted === end + 2);
  }
  assert.equal(engine.getState().activeRun, 'v7');
  assert.equal(engine.getState().frameCount, 1);
  assert.equal(engine.getState().frameIndex, 0);
  assert.equal(engine.getState().activeBatch, 'cycle-1');
  engine.stepFrame(1);
  assert.equal(engine.getState().activeBatch, 'cycle-1');
});

test('connection health depends on accepted frames and reconnects from the last accepted ntfy ID', async (t) => {
  const { engine, clock, connections } = harness(t, { randomFn: () => 0.5 });
  engine.start();
  engine.start();
  assert.equal(connections.length, 1);
  const source = connections[0];
  assert.equal(source.url, `https://ntfy.sh/${FIXED_TOPIC}/sse?since=30m`);
  assert.equal(engine.getState().connState, 'CONNECTING');
  source.onopen();
  assert.equal(engine.getState().connState, 'CONNECTING');
  source.send(envelope(frame()), 'ntfy-accepted');
  await until(() => engine.getState().connState === 'FRESH');
  assert.equal(engine.getState().lastVerifiedUtc, new Date(NOW).toISOString());
  assert.equal(engine.getState().expectedIntervalS, 30);

  clock.tick(59999);
  assert.equal(engine.getState().connState, 'FRESH');
  clock.tick(1);
  assert.equal(engine.getState().connState, 'STALE');
  source.onopen();
  source.emit({ event: 'keepalive', id: 'keepalive-id', message: envelope(frame(2)) });
  source.send(envelope(frame()), 'replayed-id');
  await until(() => engine.getState().stats.droppedReplay === 1);
  assert.equal(engine.getState().connState, 'STALE');

  engine.pause();
  source.onerror();
  assert.equal(engine.getState().connState, 'OFFLINE');
  assert.equal(engine.getState().cursorMode, 'PAUSED');
  assert.equal(source.closed, true);
  for (const [index, delay] of [2250, 4500, 9000, 18000, 36000, 60000, 60000].entries()) {
    assert.equal(clock.delay(), delay);
    clock.tick(delay - 1);
    assert.equal(connections.length, index + 1);
    clock.tick(1);
    const next = connections[index + 1];
    assert.equal(engine.getState().stats.reconnects, index + 1);
    assert.equal(new URL(next.url).searchParams.get('since'), 'ntfy-accepted');
    assert.equal(engine.getState().connState, 'CONNECTING');
    next.onopen();
    assert.equal(engine.getState().connState, 'CONNECTING');
    if (index < 6) next.onclose();
  }
  const current = connections.at(-1);
  current.send(envelope(frame(2, { utc: utc(clock.nowFn()), expected_interval_s: 45 })), 'ntfy-recovery');
  await until(() => engine.getState().connState === 'FRESH');
  assert.equal(engine.getState().expectedIntervalS, 45);
  assert.equal(engine.getState().activeBatch, 'cycle-1');
  current.onerror();
  assert.equal(clock.delay(), 2250);
  engine.destroy();
  assert.equal(clock.size(), 0);
  assert.equal(current.closed, true);
});

test('discarded in-flight frames cannot make a replacement connection fresh', async (t) => {
  const { engine, clock, connections } = harness(t);
  const subtle = globalThis.crypto.subtle;
  const verify = subtle.verify.bind(subtle);
  let startVerify;
  const verifying = new Promise((resolve) => { startVerify = resolve; });
  let finishVerify;
  const pending = new Promise((resolve) => { finishVerify = resolve; });
  t.mock.method(subtle, 'verify', async (...args) => {
    startVerify();
    await pending;
    return verify(...args);
  });

  engine.start();
  connections[0].send(envelope(frame()), 'old');
  await verifying;
  connections[0].onerror();
  clock.tick(2000);
  assert.equal(new URL(connections[1].url).searchParams.get('since'), '30m');
  connections[1].send(envelope(frame()), 'new');
  finishVerify();
  await until(() => engine.getState().stats.accepted === 1);
  assert.equal(engine.getState().connState, 'FRESH');
  connections[1].onerror();
  clock.tick(2000);
  assert.equal(new URL(connections[2].url).searchParams.get('since'), 'new');
});

test('direct SSE resumes using a verified cursor and measures freshness from signed UTC', async (t) => {
  const streamUrl = 'https://live.example.test/events';
  const { engine, clock, connections } = harness(t, { streamUrl, fetchFn: async () => new Response(null, { status: 404 }) });
  engine.start();
  const schema = 'cygnus.live_frame/3';
  assert.equal(connections[0].url, streamUrl);
  const send = (socket, body, version = schema) =>
    socket.onmessage({ data: envelope(body, { schema: version }), lastEventId: 'untrusted:9999' });
  send(connections[0], frame(1, { expected_interval_s: 2, utc: utc(NOW - 5000) }));
  await until(() => engine.getState().stats.accepted === 1);
  assert.equal(engine.getState().connState, 'STALE');
  assert.equal(engine.getState().lastVerifiedUtc, new Date(NOW - 5000).toISOString());

  connections[0].onerror();
  clock.tick(2000);
  assert.equal(new URL(connections[1].url).searchParams.get('since'), 'v7:1');
  send(connections[1], frame(2, { expected_interval_s: 2 }));
  await until(() => engine.getState().stats.accepted === 2);
  assert.equal(engine.getState().connState, 'FRESH');
  clock.tick(1999);
  assert.equal(engine.getState().connState, 'FRESH');
  clock.tick(1);
  assert.equal(engine.getState().connState, 'STALE');
  send(connections[1], frame(3, { utc: utc(clock.nowFn()) }), 'cygnus.live_frame/2');
  await until(() => engine.getState().stats.accepted === 3);
  assert.equal(engine.getState().connState, 'FRESH');
});

test('removes completed cycles from active cycles after an idle frame and catalog hydration', async (t) => {
  const cloud = batch('sweep-1000-v7-b09');
  const colab = batch('sweep-1000-v7-b101');
  const hydration = Promise.withResolvers();
  const { engine, connections } = harness(t, {
    streamUrl: 'https://offline.test/events',
    fetchFn: async () => Response.json(await hydration.promise),
  });
  engine.start();
  async function send(seq, overrides) {
    connections[0].sendDirect(seq, { n_batches: 0, processed_targets: 0, recent_batches: [], ...overrides });
    await until(() => engine.getState().stats.accepted === seq);
  }

  await send(1, { current_cycle: cloud.cycle, workers: [worker()] });
  await send(2, { current_cycle: colab.cycle, workers: [worker()] });
  assert.deepEqual(engine.getState().activeCycles, [cloud.cycle, colab.cycle]);

  await send(3, { current_cycle: 'idle', workers: [], n_batches: 1, processed_targets: 1, recent_batches: [cloud] });
  assert.deepEqual(engine.getState().batches, [cloud]);
  assert.deepEqual(engine.getState().activeCycles, [colab.cycle]);

  hydration.resolve({
    schema: 'cygnus.live_targets/1', run: 'v7', utc: UTC, n_batches: 2, batches: [cloud, colab], targets: [],
  });
  await until(() => engine.getState().batches.length === 2);
  assert.deepEqual(engine.getState().batches, [cloud, colab]);
  assert.deepEqual(engine.getState().activeCycles, []);
});

test('bounds live catalog JSON by Content-Length, text length and UTF-8 bytes before parsing', async (t) => {
  const limit = 2 * 1024 * 1024;
  const cycle = 'catalog-only';
  const row = target(cycle);
  const catalog = {
    schema: 'cygnus.live_targets/1', run: 'v7', utc: UTC, n_batches: 1, batches: [batch(cycle)], targets: [row],
  };
  const raw = JSON.stringify(catalog);
  const largeAscii = raw.padEnd(limit + 1);
  const largeUtf8 = JSON.stringify({ ...catalog, padding: 'é'.repeat(limit / 2) });
  assert.ok(largeUtf8.length < limit && Buffer.byteLength(largeUtf8) > limit);
  const responses = [
    new Response(raw, { headers: { 'Content-Length': String(limit + 1) } }),
    new Response(largeAscii),
    new Response(largeUtf8, { headers: { 'Content-Length': String(largeUtf8.length) } }),
    new Response(raw.padEnd(limit)),
  ];
  const readAdvertisedOversize = t.mock.method(responses[0], 'text');
  const parse = JSON.parse;
  const parsedOversize = [];
  t.mock.method(JSON, 'parse', (value, ...args) => {
    if (value === largeAscii || value === largeUtf8) parsedOversize.push(value.length);
    return parse(value, ...args);
  });

  const { engine, connections } = harness(t, {
    streamUrl: 'https://offline.test/events', fetchFn: async () => responses.shift(),
  });
  engine.start();
  for (let seq = 1; seq <= 3; seq++) {
    connections[0].sendDirect(seq);
    await until(() => engine.getState().stats.accepted === seq);
    await nextTurn();
    assert.deepEqual(engine.getState().targets, []);
  }
  assert.equal(readAdvertisedOversize.mock.callCount(), 0);
  assert.deepEqual(parsedOversize, []);
  connections[0].sendDirect(4);
  await until(() => engine.getState().targets.length === 1);
  assert.deepEqual(engine.getState().rawTargets, [row]);
  assert.deepEqual(engine.getState().targets, deduplicateTargets([row]));
});

test('validates catalog target membership and retries until the expected distinct batches are present', async (t) => {
  const batches = [batch('cycle-1'), batch('cycle-2'), batch('cycle-3')];
  const validTargets = [target('cycle-2', 'from-catalog'), target('cycle-1', 'from-known-batch')];
  let requests = 0;
  const { engine, clock, connections } = harness(t, {
    streamUrl: 'https://offline.test/events',
    fetchFn: async () => {
      const rows = ++requests === 1
        ? [batches[1], batches[2], batches[1], { ...batch('invalid-batch'), counts: { T4: 1 } }]
        : batches;
      return Response.json({
        schema: 'cygnus.live_targets/1', run: 'v7', utc: utc(clock.nowFn()),
        n_batches: rows.length, batches: rows, targets: [
          ...validTargets, target('invalid-batch', 'from-invalid-batch'), target('missing-batch', 'orphan'),
          { ...target('cycle-3', 'invalid-target'), dec_deg: 91 },
        ],
      });
    },
  });
  engine.start();
  const send = seq => connections[0].sendDirect(seq, {
    utc: utc(clock.nowFn()), kind: 'delta', current_cycle: 'cycle-1',
    recent_batches: [batches[0]], n_batches: 3, processed_targets: 3,
  });
  send(1);
  await until(() => engine.getState().targets.length > 0);
  assert.deepEqual(engine.getState().batches, batches);
  assert.deepEqual(engine.getState().targets, deduplicateTargets(validTargets));

  clock.tick(4999);
  send(2);
  await until(() => engine.getState().stats.accepted === 2);
  assert.equal(requests, 1);
  clock.tick(1);
  send(3);
  await until(() => engine.getState().stats.accepted === 3);
  assert.equal(requests, 2);
  await nextTurn();

  clock.tick(5000);
  send(4);
  await until(() => engine.getState().stats.accepted === 4);
  assert.equal(requests, 2);
  assert.deepEqual(engine.getState().targets, deduplicateTargets(validTargets));
});

test('merges catalog flows without recounting named transitions, and discards invalid flow summaries', async (t) => {
  const cycle = 't2-triage-v7-b01';
  const batches = [{ ...batch(cycle), counts: { T3: 1, T2: 1 } }];
  const move = transition(cycle, 'T2', 'T3', 'promoted_t3', UTC);
  const raw = { ...target(cycle), tier: 'T3', disposition: move.disposition };
  const hydrated = { ...raw, prior_tier: 'T2', transitions: [move] };
  const flows = {
    t1_to_t0: 0, t1_to_t2: 3, t1_to_t3: 0, t1_to_closed: 1,
    t2_to_t3: 1, t2_to_closed: 1, t2_held: 0,
    dispositions: { promoted_t3: 1, closed_ephemeris_drift: 1 },
  };
  const malformed = [
    { ...flows, t2_to_closed: -1 }, { ...flows, t1_to_t2: 1.5 },
    { ...flows, t1_to_t2: Number.MAX_SAFE_INTEGER + 1 }, { ...flows, t1_to_t2: '3' },
    { ...flows, dispositions: { '<img src=x>': 1 } }, { ...flows, dispositions: { api_key_123: 1 } },
    { ...flows, dispositions: { promoted_t3: -1 } }, { ...flows, dispositions: [] },
    { ...flows, dispositions: JSON.parse('{"__proto__": 1}') },
  ];
  const { engine, clock, connections } = harness(t, {
    streamUrl: 'https://offline.test/events',
    fetchFn: async () => Response.json({
      schema: 'cygnus.live_targets/1', run: 'v7', utc: utc(clock.nowFn()), n_batches: batches.length, batches,
      targets: [hydrated, { ...target(cycle, 'invalid'), transitions: [{ ...move, disposition: '<svg>' }] }],
      flows: malformed.length ? malformed.shift() : flows,
    }),
  });
  engine.start();
  const send = async (seq) => {
    connections[0].sendDirect(seq, {
      kind: 'delta', utc: utc(clock.nowFn()), current_cycle: cycle, n_batches: 1,
      processed_targets: 2, tier_totals: { T2: 1, T3: 1 }, recent_batches: batches, targets: [raw],
    });
    await until(() => engine.getState().stats.accepted === seq);
    await nextTurn();
  };
  const invalidCount = malformed.length;
  for (let seq = 1; seq <= invalidCount; seq++) {
    await send(seq);
    const state = engine.getState();
    assert.equal(state.targets.length, 1);
    assert.equal(state.tierFlows.t1_to_t2, 0);
    assert.equal(state.tierFlows.t2_to_closed, 0);
    assert.deepEqual(state.tierFlows.dispositions, { promoted_t3: 1 });
    clock.tick(5000);
  }
  await send(invalidCount + 1);
  const state = engine.getState();
  assert.deepEqual(state.rawTargets, [hydrated]);
  assert.deepEqual(state.targets[0].transitions, [move]);
  assert.deepEqual(state.tierFlows, { ...flows, t2_held: 1 });

  const nextCycle = 't2-triage-v7-b02';
  const promoted = { ...target(nextCycle, 'toi-late-target'), tier: 'T3', disposition: 'promoted_t3' };
  connections[0].sendDirect(invalidCount + 2, {
    kind: 'batch_done', utc: utc(clock.nowFn()), current_cycle: nextCycle, n_batches: 2, processed_targets: 3,
    tier_totals: { T2: 1, T3: 2 }, recent_batches: [...batches, { ...batch(nextCycle), counts: { T3: 1 } }],
    targets: [promoted],
  });
  await until(() => engine.getState().stats.accepted === invalidCount + 2);
  const updated = engine.getState().tierFlows;
  assert.equal(updated.t2_to_t3, 2);
  assert.equal(updated.dispositions.promoted_t3, 2);
  assert.equal(updated.t1_to_t2, flows.t1_to_t2);
});

test('catalog accepts slug-only targets and keeps the last eight transitions', async (t) => {
  const moves = Array.from({ length: 10 }, (_, i) =>
    transition(`t2-triage-v7-b${i + 1}`, 'T2', 'T2', 'held_t2', utc(NOW + i * 1000)));
  const cycle = moves.at(-1).batch;
  const batches = [{ ...batch(cycle), counts: { T2: 1 } }];
  const row = { ...target(cycle, 'slug-only'), tic: null, disposition: 'held_t2', source_url: null, transitions: moves };
  assert.equal(validateFrameBody(frame(1, { targets: [row] }), verifyOptions).ok, false);
  const { engine, connections } = harness(t, {
    streamUrl: 'https://offline.test/events',
    fetchFn: async () => Response.json({
      schema: 'cygnus.live_targets/1', run: 'v7', utc: UTC, n_batches: 1, batches, targets: [row],
    }),
  });
  engine.start();
  connections[0].sendDirect(1, { current_cycle: cycle, recent_batches: batches, targets: [] });
  await until(() => engine.getState().targets.length === 1);
  const [retained] = engine.getState().targets;
  assert.equal(retained.tic, null);
  assert.equal(retained.slug, row.slug);
  assert.deepEqual(retained.transitions, moves.slice(-8));
});

test('catalog reconstruction supplies photometry for earlier sweep and triage rows in ALL mode', async (t) => {
  const cycles = ['sweep-1000-v7-b102', 't2-triage-v7-b18', 't2-triage-v7-b19'];
  const history = cycles.map(cycle => ({ batch: cycle, tier: 'T2',
    disposition: cycle.startsWith('t2-triage') ? 't2_held_inconclusive' : null }));
  const batches = cycles.map(cycle => ({ ...batch(cycle), counts: { T2: 1 } }));
  const latest = { ...target(cycles.at(-1)), ...history.at(-1), period_days: 4.2, history };
  const { engine, connections } = harness(t, {
    streamUrl: 'https://offline.test/events',
    fetchFn: async () => Response.json({
      schema: 'cygnus.live_targets/1', run: 'v7', utc: UTC, n_batches: batches.length, batches, targets: [latest],
    }),
  });
  engine.start();
  connections[0].sendDirect(1, { current_cycle: latest.batch, n_batches: batches.length, recent_batches: batches });
  await until(() => engine.getState().rawTargets.length === history.length);

  for (const cell of history.slice(0, -1)) {
    const earlier = engine.getState().rawTargets.find(row => row.batch === cell.batch);
    assert.equal(earlier.disposition, cell.disposition);
    for (const field of ['depth_ppm', 'depth_err_ppm', 'event_bjd', 'period_days', 'tmag', 'loc', 'source_url']) {
      assert.equal(earlier[field], latest[field], field);
    }
    engine.selectTarget(earlier.slug, earlier.batch);
    assert.equal(engine.getState().activeTargetBatch, earlier.batch);
  }
});

test('catalog history uses completed photometry when a later incomplete row shares the history', async (t) => {
  const [sweep, finished, retry] = ['sweep-1000-v7-b01', 't2-triage-v7-b01', 't2-triage-v7-b02'];
  const history = [{ batch: sweep, tier: 'T2', disposition: null }];
  const completed = { ...target(finished), disposition: null, depth_ppm: 875, event_bjd: 2459723.25, history };
  const incomplete = {
    ...completed, batch: retry, tier: 'incomplete', disposition: 'incomplete_archive',
    depth_ppm: 100, event_bjd: null,
  };
  const batches = [sweep, finished, retry].map(cycle => batch(cycle));
  const { engine, connections } = harness(t, {
    streamUrl: 'https://offline.test/events',
    fetchFn: async () => Response.json({
      schema: 'cygnus.live_targets/1', run: 'v7', utc: UTC, n_batches: batches.length,
      batches, targets: [completed, incomplete],
    }),
  });
  engine.start();
  connections[0].sendDirect(1, { current_cycle: retry, n_batches: batches.length, recent_batches: batches });
  await until(() => engine.getState().rawTargets.length === 3);

  const rows = engine.getState().rawTargets;
  const earlier = rows.find(row => row.batch === sweep);
  assert.equal(earlier.depth_ppm, completed.depth_ppm);
  assert.equal(earlier.event_bjd, completed.event_bjd);
  assert.equal(rows.find(row => row.batch === retry).depth_ppm, incomplete.depth_ppm);
});

test('catalog reconstruction keeps eight display transitions and accounts for all forty batches', async (t) => {
  const history = Array.from({ length: 40 }, (_, i) => ({
    batch: `t2-triage-v7-b${i + 1}`, tier: 'T2', disposition: 'held_t2',
  }));
  const last = history.at(-1);
  Object.assign(last, { tier: 'closed', disposition: 'closed_ephemeris_drift' });
  const batches = history.map(({ batch: cycle, tier }, i) => ({
    ...batch(cycle), finished_utc: utc(NOW + i * 1000), counts: { [tier]: 1 },
  }));
  const row = { ...target(last.batch), tier: last.tier, disposition: last.disposition, history };
  const { engine, connections } = harness(t, {
    streamUrl: 'https://offline.test/events',
    fetchFn: async () => Response.json({
      schema: 'cygnus.live_targets/1', run: 'v7', utc: UTC, n_batches: batches.length, batches, targets: [row],
    }),
  });
  engine.start();
  connections[0].sendDirect(1, { current_cycle: last.batch, n_batches: batches.length,
    recent_batches: batches.slice(-1), targets: [] });
  await until(() => engine.getState().rawTargets.length === history.length);
  const { targets: [retained], tierFlows } = engine.getState();
  assert.deepEqual(retained.transitions.map(move => move.batch), history.slice(-8).map(row => row.batch));
  assert.deepEqual(retained.seen_batches, history.map(row => row.batch));
  assert.equal(tierFlows.t2_held, 0);
  assert.equal(tierFlows.t2_to_closed, 1);
});

test('Sankey replaces a named hold with its later closure within and after a catalog snapshot', async (t) => {
  const sweep = { ...batch('sweep-1000-v7-b01'), counts: { T2: 2 } };
  const hold = { ...batch('t2-triage-v7-b01'), finished_utc: utc(NOW + 1000), counts: { T2: 1 } };
  const close = { ...batch('t2-triage-v7-b02'), finished_utc: utc(NOW + 2000), counts: { closed: 1 } };
  const held = { ...target(hold.cycle), disposition: 'held_t2' };
  const closed = { ...held, batch: close.cycle, tier: 'closed', disposition: 'closed_ephemeris_drift' };
  let refreshed = false;
  const { engine, connections } = harness(t, {
    streamUrl: 'https://offline.test/events',
    fetchFn: async () => {
      const batches = refreshed ? [sweep, hold, close] : [sweep, hold];
      return Response.json({
        schema: 'cygnus.live_targets/1', run: 'v7', utc: refreshed ? close.finished_utc : hold.finished_utc,
        n_batches: batches.length, batches,
        targets: refreshed ? [{ ...closed, transitions: [transition(hold.cycle, 'T2', 'T2', held.disposition)] }] : [held],
        flows: refreshed
          ? { t2_to_closed: 1, t2_held: 0, dispositions: { [closed.disposition]: 1 } }
          : { t2_held: 1, dispositions: { [held.disposition]: 1 } },
      });
    },
  });
  const assertClosure = () => {
    const state = engine.getState();
    assert.equal(state.tierFlows.t2_held, 0);
    assert.equal(state.tierFlows.t2_to_closed, 1);
    assert.deepEqual(state.tierFlows.dispositions, { [closed.disposition]: 1 });
    const { nodes } = buildTierFlows(state);
    assert.deepEqual(nodes.filter(node => node.stage === 3 && node.count).map(node => [node.id, node.count]),
      [['final_T2', 1], ['final_closed', 1]]);
  };
  engine.start();
  const source = connections[0];
  source.sendDirect(1, { current_cycle: hold.cycle, n_batches: 2, processed_targets: 2,
    recent_batches: [hold], tier_totals: { T2: 2 }, targets: [] });
  await until(() => engine.getState().rawTargets.length === 1);
  assert.equal(engine.getState().tierFlows.t2_held, 1);
  source.sendDirect(2, { utc: close.finished_utc, current_cycle: close.cycle, n_batches: 3, processed_targets: 2,
    recent_batches: [close], tier_totals: { T2: 1, closed: 1 }, targets: [closed] });
  await until(() => engine.getState().stats.accepted === 2);
  assertClosure();

  refreshed = true;
  source.sendDirect(3, { utc: utc(NOW + 3000), current_cycle: close.cycle, n_batches: 3, processed_targets: 3,
    recent_batches: [close], tier_totals: { T2: 1, closed: 1 }, targets: [closed] });
  await until(() => engine.getState().rawTargets.some(row => row.transitions?.length));
  assertClosure();
});

test('a catalog refresh resolves a cached slug-only hold into the closing TIC', async (t) => {
  const sweep = { ...batch('sweep-1000-v7-b01'), counts: { T2: 2 } };
  const hold = { ...batch('t2-triage-v7-b01'), finished_utc: utc(NOW + 1000), counts: { T2: 1 } };
  const close = { ...batch('t2-triage-v7-b02'), finished_utc: utc(NOW + 2000), counts: { closed: 1 } };
  const held = { ...target(hold.cycle), tic: null, disposition: 'held_t2' };
  const closed = { ...target(close.cycle), tier: 'closed', disposition: 'closed_ephemeris_drift' };
  const history = [{ batch: hold.cycle, tier: held.tier, disposition: held.disposition }];
  let refreshed = false;
  const { engine, connections } = harness(t, {
    streamUrl: 'https://offline.test/events',
    fetchFn: async () => Response.json({
      schema: 'cygnus.live_targets/1', run: 'v7', utc: refreshed ? close.finished_utc : hold.finished_utc,
      n_batches: refreshed ? 3 : 2, batches: refreshed ? [sweep, hold, close] : [sweep, hold],
      targets: refreshed ? [{ ...closed, history }] : [held],
      flows: refreshed ? { t2_to_closed: 1, dispositions: { [closed.disposition]: 1 } }
        : { t2_held: 1, dispositions: { [held.disposition]: 1 } },
    }),
  });
  engine.start();
  const source = connections[0];
  source.sendDirect(1, { current_cycle: hold.cycle, n_batches: 2, processed_targets: 2,
    recent_batches: [hold], tier_totals: { T2: 2 }, targets: [] });
  await until(() => engine.getState().tierFlows.dispositions.held_t2 === 1);
  assert.equal(engine.getState().targets[0].tic, null);

  refreshed = true;
  source.sendDirect(2, { utc: close.finished_utc, current_cycle: close.cycle, n_batches: 3, processed_targets: 2,
    recent_batches: [close], tier_totals: { T2: 1, closed: 1 }, targets: [] });
  await until(() => engine.getState().targets.some(row => row.tier === 'closed'));
  const state = engine.getState();
  assert.deepEqual(state.rawTargets.map(row => [row.batch, row.tic]), [[hold.cycle, closed.tic], [close.cycle, closed.tic]]);
  assert.deepEqual(state.targets.map(row => [row.tic, row.tier]), [[closed.tic, 'closed']]);
  assert.equal(state.tierFlows.t2_held, 0);
  assert.deepEqual(state.tierFlows.dispositions, { [closed.disposition]: 1 });
  assert.equal(buildTierFlows(state).nodes.find(node => node.id === 't2_triage').count, 1);
});

test('uses the observatory data-stream-url when no streamUrl option is passed', (t) => {
  const streamUrl = 'https://live.example.test/events';
  Object.defineProperty(globalThis, 'document', {
    configurable: true, value: { querySelector: () => ({ dataset: { streamUrl } }) },
  });
  t.after(() => delete globalThis.document);
  const { engine, connections } = harness(t);
  engine.start();
  assert.equal(connections[0].url, streamUrl);
});

function addHistoryChunk(files, url, run, id, batches, targets) {
  const path = `${id}.json`;
  const raw = JSON.stringify({ schema: 'cygnus.live_history_chunk/1', run, batches, targets }) + '\n';
  files.set(new URL(path, url).href, raw);
  return {
    id, path, sha256: createHash('sha256').update(raw).digest('hex'),
    n_targets: targets.length, n_batches: batches.length,
  };
}

function historyFixture() {
  const files = new Map();
  const url = 'https://offline.test/history/manifest.json';
  const buildRun = (run, groups) => {
    let index = 0;
    const chunks = groups.map((cycles, chunkIndex) => {
      const targets = cycles.map((cycle) => ({ ...target(cycle, `toi-${cycle}`), action: 'ignored' }));
      const batches = cycles.map((cycle, i) => ({
        ...batch(cycle), index: ++index, finished_utc: utc(NOW + index * 1000), target_indices: [i],
      }));
      return addHistoryChunk(files, url, run, `${run}-00${chunkIndex + 1}`, batches, targets);
    });
    return {
      run, title: `Recorded ${run}`, total_targets: index, recorded_targets: index, n_batches: index,
      tier_totals: { T2: index }, chunks,
    };
  };
  const manifest = {
    schema: 'cygnus.live_history/1', generated_utc: UTC, default_run: 'v6',
    runs: [buildRun('v6', [['cycle-a', 'cycle-b'], ['cycle-c']]), buildRun('pre-v6', [['cycle-h']])],
  };
  files.set(url, JSON.stringify(manifest));
  return { url, files, fetchFn: async (path) => new Response(files.get(path), { status: files.has(path) ? 200 : 404 }) };
}

test('loading history before the first signed frame keeps the cursor live and publishes the archive options', async (t) => {
  const { url, fetchFn } = historyFixture();
  const { engine, connections } = harness(t, { fetchFn, historyUrl: url });
  const updates = [];
  engine.subscribe(state => updates.push(state));
  assert.equal(engine.getState().cursorMode, 'LIVE');
  engine.start();
  connections[0].onopen();
  await engine.loadHistory();
  const history = updates.at(-1);
  assert.equal(history.historyLoaded, true);
  assert.equal(history.connState, 'CONNECTING');
  assert.equal(history.cursorMode, 'LIVE');
  assert.equal(history.activeRun, null);
  assert.equal(history.autoHistory, false);
  assert.deepEqual(history.runs.map(({ run }) => run), ['v6', 'pre-v6']);

  connections[0].send(envelope(frame()), 'live-1');
  await until(() => engine.getState().stats.accepted === 1);
  await engine.loadHistory();
  const live = updates.at(-1);
  assert.equal(live.connState, 'FRESH');
  assert.equal(live.cursorMode, 'LIVE');
  assert.equal(live.activeRun, 'v7');
  assert.equal(live.activeBatch, 'cycle-1');
  assert.equal(live.autoHistory, false);
});

test('history already loaded when the stream fails falls back and follows the first verified frame after reconnect', async (t) => {
  const { url, fetchFn } = historyFixture();
  const { engine, clock, connections } = harness(t, { fetchFn, historyUrl: url });
  engine.start();
  await engine.loadHistory();
  connections[0].onerror();
  const fallback = engine.getState();
  assert.equal(fallback.connState, 'OFFLINE');
  assert.equal(fallback.cursorMode, 'PAUSED');
  assert.equal(fallback.activeRun, 'v6');
  assert.equal(fallback.usingHistory, true);
  assert.equal(fallback.autoHistory, true);

  clock.tick(2_000);
  const retry = connections[1];
  retry.onopen();
  assert.equal(engine.getState().connState, 'CONNECTING');
  assert.equal(engine.getState().autoHistory, true);
  retry.send(envelope(frame(1, { run: 'v6' })), 'live-1');
  await until(() => engine.getState().stats.accepted === 1);
  const live = engine.getState();
  assert.equal(live.cursorMode, 'LIVE');
  assert.equal(live.activeRun, 'v6');
  assert.equal(live.activeBatch, 'cycle-1');
  assert.equal(live.usingHistory, false);
  assert.equal(live.autoHistory, false);

  retry.onerror();
  assert.equal(engine.getState().activeBatch, 'cycle-1');
  assert.equal(engine.getState().cursorMode, 'LIVE');
});

test('a stream that times out without a verified run can fall back and then recover on the same connection', async (t) => {
  const { url, fetchFn } = historyFixture();
  const { engine, clock, connections } = harness(t, { fetchFn, historyUrl: url, streamUrl: 'https://offline.test/events' });
  engine.start();
  connections[0].onopen();
  await engine.loadHistory();
  clock.tick(3_999);
  assert.equal(engine.getState().cursorMode, 'LIVE');
  clock.tick(1);
  assert.equal(engine.getState().connState, 'STALE');
  assert.equal(engine.getState().activeRun, 'v6');
  assert.equal(engine.getState().autoHistory, true);

  connections[0].sendDirect(1, { utc: utc(clock.nowFn()) });
  await until(() => engine.getState().stats.accepted === 1);
  assert.equal(engine.getState().connState, 'FRESH');
  assert.equal(engine.getState().cursorMode, 'LIVE');
  assert.equal(engine.getState().activeRun, 'v7');
  assert.equal(engine.getState().autoHistory, false);
});

const archiveActions = [
  ['selecting the fallback run', engine => engine.selectRun('v6'), 'PAUSED', 'cycle-a'],
  ['playing replay', engine => engine.playReplay(), 'REPLAY', 'cycle-a'],
  ['scrubbing the archive', engine => {
    engine.beginScrub();
    engine.scrubTo(1);
    engine.endScrub();
  }, 'PAUSED', 'cycle-b'],
];

for (const [action, navigate, mode, batch] of archiveActions) {
  test(`${action} keeps the visitor in history when live frames return`, async (t) => {
    const { url, fetchFn } = historyFixture();
    const { engine, clock, connections } = harness(t, { fetchFn, historyUrl: url });
    engine.start();
    connections[0].onerror();
    await engine.loadHistory();
    assert.equal(engine.getState().autoHistory, true);

    clock.tick(2_000);
    navigate(engine);
    assert.equal(engine.getState().autoHistory, false);
    await engine.loadHistory();
    connections[1].send(envelope(frame()), 'live-1');
    await until(() => engine.getState().stats.accepted === 1);
    const selected = engine.getState();
    assert.equal(selected.connState, 'FRESH');
    assert.equal(selected.cursorMode, mode);
    assert.equal(selected.activeRun, 'v6');
    assert.equal(selected.activeBatch, batch);
    assert.equal(selected.usingHistory, true);
    assert.equal(selected.autoHistory, false);
  });
}

test('a replay action during connection prevents fallback while history loads', async (t) => {
  const { url, fetchFn } = historyFixture();
  const { engine, connections } = harness(t, { fetchFn, historyUrl: url });
  engine.start();
  const loading = engine.loadHistory();
  engine.playReplay();
  connections[0].onerror();
  await loading;
  const state = engine.getState();
  assert.equal(state.historyLoaded, true);
  assert.equal(state.cursorMode, 'PAUSED');
  assert.equal(state.activeRun, null);
  assert.equal(state.autoHistory, false);
});

test('verifies history SHA-256 and replays multiple chunks without any SSE connection', async (t) => {
  const { url, files, fetchFn } = historyFixture();
  const { engine, clock } = harness(t, { EventSourceCtor: null, fetchFn, historyUrl: url });
  engine.start();
  assert.equal(engine.getState().connState, 'OFFLINE');
  await engine.loadHistory();
  const state = engine.getState();
  assert.equal(state.historyLoaded, true);
  assert.equal(state.activeRun, 'v6');
  assert.equal(state.cursorMode, 'PAUSED');
  assert.equal(state.autoHistory, true);
  assert.equal(state.frameCount, 3);
  assert.deepEqual(state.runStats, {
    frameSeq: 1, totalFrames: 3, bufferedFrames: 3, verifiedTotal: 3, sessionVerified: 3, dropped: 0,
  });
  assert.equal(state.activeBatch, 'cycle-a');
  assert.equal(state.activeUtc, utc(NOW + 1000));
  assert.equal(state.goal, 3);
  assert.deepEqual(state.batches.map((entry) => entry.target_indices), [[0], [1], [2]]);
  assert.deepEqual(state.runs.map((entry) => entry.run), ['v6', 'pre-v6']);
  assert.deepEqual(state.tierTotals, { T0: 1 });
  assert.equal(state.processed, 1);
  assert.equal(state.completedBatches.length, 1);
  assert.equal(state.targets[0].tier, 'T2');
  assert.equal(state.targets[0].disposition, 'closed');
  assert.equal(Object.hasOwn(state.targets[0], 'action'), false);
  engine.playReplay();
  clock.tick(1000);
  assert.equal(engine.getState().activeBatch, 'cycle-b');
  assert.equal(engine.getState().activeUtc, utc(NOW + 2000));
  assert.deepEqual(engine.getState().tierTotals, { T0: 2 });
  assert.equal(engine.getState().processed, 2);
  assert.equal(engine.getState().runStats.frameSeq, 2);
  assert.equal(engine.getState().runStats.verifiedTotal, 3);
  clock.tick(1000);
  assert.equal(engine.getState().activeBatch, 'cycle-c');
  assert.deepEqual(engine.getState().tierTotals, { T0: 3 });
  assert.equal(engine.getState().processed, 3);
  assert.equal(engine.getState().connState, 'OFFLINE');
  assert.equal(engine.getState().cursorMode, 'PAUSED');
  engine.selectTarget('toi-cycle-c');
  assert.equal(engine.getState().activeTarget, 'toi-cycle-c');
  engine.selectRun('pre-v6');
  assert.equal(engine.getState().activeBatch, 'cycle-h');
  assert.equal(engine.getState().activeTarget, null);
  engine.playReplay();
  assert.equal(engine.getState().cursorMode, 'PAUSED');

  const chunkUrl = new URL('v6-002.json', url).href;
  files.set(chunkUrl, files.get(chunkUrl) + ' ');
  await assert.rejects(engine.loadHistory(), /SHA-256 mismatch for v6-002/);
  assert.equal(engine.getState().activeRun, 'pre-v6');
  assert.equal(engine.getState().historyLoaded, true);

  const fresh = harness(t, { EventSourceCtor: null, fetchFn, historyUrl: url }).engine;
  await assert.rejects(fresh.loadHistory(), /SHA-256 mismatch/);
  assert.equal(fresh.getState().historyLoaded, false);
  assert.deepEqual(fresh.getState().runs, []);
});

test('replay applies only the latest named outcome per lane and keeps anonymous outcomes', async (t) => {
  const { url, files, fetchFn } = historyFixture();
  const run = 'v6';
  const sweep = 'sweep-1000-v6-b01';
  const close1 = 't2-triage-v6-b01';
  const close2 = 't2-triage-v6-b02';
  const hold = 't2-triage-v6-b03';
  const targets = [
    { ...target(sweep), disposition: null },
    { ...target(close1), tier: 'closed', disposition: 'closed_ephemeris_drift' },
    { ...target(close2), tier: 'closed', disposition: 'closed_ephemeris_drift' },
    { ...target(hold), disposition: 'held_t2' },
  ];
  const counts = [{ T2: 4 }, { closed: 1 }, { closed: 2 }, { T2: 1 }];
  const batches = targets.map((row, index) => ({ ...batch(row.batch), index, target_indices: [index],
    finished_utc: utc(NOW + index * 1000), counts: counts[index] }));
  const manifest = JSON.parse(files.get(url));
  Object.assign(manifest.runs[0], { total_targets: 4, recorded_targets: targets.length, n_batches: batches.length,
    chunks: [addHistoryChunk(files, url, run, 'retry', batches, targets)] });
  files.set(url, JSON.stringify(manifest));
  const { engine } = harness(t, { fetchFn, historyUrl: url });
  await engine.loadHistory();
  engine.selectRun(run);
  assert.deepEqual(engine.getState().tierTotals, { T2: 4 });
  assert.equal(engine.getState().tierFlows.t2_to_closed, 0);

  engine.selectBatch(close1);
  assert.deepEqual(engine.getState().tierTotals, { T2: 3, closed: 1 });
  engine.selectBatch(close2);
  const retry = engine.getState();
  assert.deepEqual(retry.tierTotals, { T2: 2, closed: 2 });
  assert.equal(retry.tierFlows.t2_to_closed, 2);
  assert.equal(retry.processed, 4);

  engine.selectBatch(hold);
  const held = engine.getState();
  assert.deepEqual(held.tierTotals, { T2: 3, closed: 1 });
  assert.equal(held.tierFlows.t2_to_closed, 1);
  assert.equal(held.tierFlows.t2_held, 1);
  assert.equal(held.rollups.project.findings, 4);
  engine.selectBatch(close1);
  assert.deepEqual(engine.getState().tierTotals, { T2: 3, closed: 1 });
});

test('history series merges archived and live batches by run and cycle', async (t) => {
  const { url, fetchFn } = historyFixture();
  const { engine, connections } = harness(t, { fetchFn, historyUrl: url, nowFn: () => NOW });
  const series = () => engine.getState().rollups.historySeries;
  assert.deepEqual(series(), []);
  engine.start();
  await engine.loadHistory();
  assert.equal(series().length, 4);

  const updated = { ...batch('cycle-a'), elapsed_s: 0, counts: { T0: 2, T2: 1 } };
  const source = connections[0];
  source.send(envelope(frame(1, { run: 'v6', recent_batches: [updated] })), 'live-v6');
  source.send(envelope(frame(1, { run: 'v7', recent_batches: [batch('cycle-a')] })), 'live-v7');
  await until(() => engine.getState().stats.accepted === 2);

  assert.deepEqual(series().map(({ run, cycle }) => `${run}/${cycle}`), [
    'v6/cycle-a', 'v7/cycle-a', 'pre-v6/cycle-h', 'v6/cycle-b', 'v6/cycle-c',
  ]);
  assert.equal(series()[0].ratePerHr, null);
  assert.equal(series().at(-1).cumulativeTargets, 7);
  assert.equal(series().at(-1).cumulativeFindings, 1);
  assert.deepEqual(series().map(row => row.runCumulativeFindings), [1, 0, 0, 1, 1]);
});

test('keeps recovery visible with its own batch counts while rollups count each target and finding once', async (t) => {
  const { engine, connections } = harness(t, {
    streamUrl: 'https://offline.test/events', fetchFn: async () => new Response(null, { status: 404 }),
  });
  const sweep = { ...batch('sweep-1000-v7-b01'), counts: { T0: 1, T1: 2 } };
  const recovery = { ...batch('t1-recovery-v7-b01'), counts: { T2: 2 } };
  const nextSweep = { ...batch('sweep-1000-v7-b02'), finished_utc: utc(NOW + 1000), counts: { T3: 1 } };
  const recoveryWorker = { ...worker(), lane: 1 };
  engine.start();
  const source = connections[0];
  source.sendDirect(1, {
    current_cycle: sweep.cycle, workers: [worker(), recoveryWorker], recent_batches: [],
    recent_events: [{
      ...recoveryWorker, cycle: recovery.cycle, updated_utc: UTC, slug: 'toi-5633-01', tic: 119131709,
    }],
    processed_targets: 0, n_batches: 0,
  });
  await until(() => engine.getState().stats.accepted === 1);
  assert.deepEqual(engine.getState().activeCycles, [sweep.cycle, recovery.cycle]);

  source.sendDirect(2, {
    utc: nextSweep.finished_utc, current_cycle: 'idle', kind: 'batch_done',
    processed_targets: 4, n_batches: 3, tier_totals: { T0: 1, T2: 2, T3: 1 },
    recent_batches: [recovery, nextSweep, sweep], targets: [
      { ...target(sweep.cycle), tier: 'T1' }, target(recovery.cycle),
    ],
  });
  await until(() => engine.getState().stats.accepted === 2);
  const state = engine.getState();
  assert.deepEqual(state.activeCycles, []);
  assert.deepEqual(state.targets.map(row => row.batch), [recovery.cycle]);
  assert.deepEqual(state.rawTargets.map(row => row.batch), [sweep.cycle, recovery.cycle]);
  assert.equal(state.targets[0].prior_tier, 'T1');
  assert.equal(state.tierFlows.t1_to_t2, 2);
  const series = state.rollups.historySeries;
  assert.deepEqual(series.map(row => row.cycle), [sweep.cycle, recovery.cycle, nextSweep.cycle]);
  assert.equal(series[1].shard, 'recovery');
  assert.equal(series[1].targets, 2);
  assert.equal(series[1].findings, 2);
  assert.deepEqual(series.map(row => row.cumulativeTargets), [3, 3, 4]);
  assert.deepEqual(series.map(row => row.runCumulativeTargets), [3, 3, 4]);
  assert.deepEqual(series.map(row => row.cumulativeFindings), [2, 2, 3]);
  assert.deepEqual(series.map(row => row.runCumulativeFindings), [2, 2, 3]);
  assert.deepEqual(state.rollups.day, { targets: 4, findings: 3, batches: 3 });
  assert.deepEqual(state.rollups.week, { targets: 4, findings: 3, batches: 3 });
  assert.deepEqual(state.rollups.project, { targets: 4, findings: 3, batches: 3, runs: 1 });
});

test('triage updates the roster and tier flows while 24H, 7D, and project retain unique target totals', async (t) => {
  const { engine, connections } = harness(t, {
    streamUrl: 'https://offline.test/events', fetchFn: async () => new Response(null, { status: 404 }),
  });
  const sweep = { ...batch('sweep-1000-v7-b42'), counts: { T0: 2, T1: 1, T2: 2 } };
  const recovery = { ...batch('t1-recovery-v7-b01'), finished_utc: utc(NOW + 1000), counts: { T2: 1 } };
  const triage = { ...batch('t2-triage-v7-b01'), finished_utc: utc(NOW + 2000), counts: { T3: 1, closed: 1, T2: 1 } };
  const first = { ...target(sweep.cycle), tier: 'T1', disposition: null };
  const second = { ...target(sweep.cycle, 'toi-second'), tier: 'T2', disposition: null };
  const recovered = { ...first, batch: recovery.cycle, tier: 'T2', disposition: 'recovered_t2' };
  const promoted = { ...first, batch: triage.cycle, tier: 'T3', disposition: 'promoted_t3' };
  const closed = { ...second, batch: triage.cycle, tier: 'closed', disposition: 'closed_ephemeris_drift' };
  const triageWorker = { ...worker(), stage: 'held_out', lane: 2 };

  engine.start();
  const source = connections[0];
  source.sendDirect(1, {
    current_cycle: sweep.cycle, workers: [worker(), triageWorker],
    recent_events: [{ ...triageWorker, cycle: triage.cycle, updated_utc: UTC, slug: first.slug, tic: first.tic }],
    processed_targets: 5, n_batches: 1, tier_totals: { T0: 2, T1: 1, T2: 2 },
    recent_batches: [sweep], targets: [first, second],
  });
  await until(() => engine.getState().stats.accepted === 1);
  assert.deepEqual(engine.getState().activeCycles, [triage.cycle]);

  source.sendDirect(2, {
    utc: triage.finished_utc, current_cycle: 'idle', kind: 'batch_done', processed_targets: 5, n_batches: 3,
    tier_totals: { T0: 2, T2: 1, T3: 1, closed: 1 }, recent_batches: [triage, recovery, sweep],
    targets: [promoted, closed, recovered],
  });
  await until(() => engine.getState().stats.accepted === 2);
  const state = engine.getState();
  assert.deepEqual(state.activeCycles, []);
  assert.equal(state.processed, 5);
  assert.deepEqual(state.tierTotals, { T0: 2, T2: 1, T3: 1, closed: 1 });
  assert.deepEqual(state.targets.map(row => [row.tic, row.tier, row.prior_tier]), [
    [first.tic, 'T3', 'T1'], [second.tic, 'closed', 'T2'],
  ]);
  assert.deepEqual(state.targets[0].transitions, [
    transition(recovery.cycle, 'T1', 'T2', 'recovered_t2'), transition(triage.cycle, 'T2', 'T3', 'promoted_t3'),
  ]);
  assert.deepEqual(state.rawTargets, [first, second, recovered, promoted, closed]);
  assert.deepEqual(state.tierFlows, {
    t1_to_t0: 0, t1_to_t2: 1, t1_to_t3: 0, t1_to_closed: 0, t2_to_t3: 1, t2_to_closed: 1, t2_held: 1,
    dispositions: { recovered_t2: 1, promoted_t3: 1, closed_ephemeris_drift: 1 },
  });
  assert.deepEqual(state.rollups.historySeries.map(row => [row.lane_kind, row.targets, row.newTargets, row.cumulativeTargets]), [
    ['sweep', 5, 5, 5], ['t1_recovery', 1, 0, 5], ['t2_triage', 3, 0, 5],
  ]);
  assert.deepEqual(state.rollups.day, { targets: 5, findings: 3, batches: 3 });
  assert.deepEqual(state.rollups.week, { targets: 5, findings: 3, batches: 3 });
  assert.deepEqual(state.rollups.project, { targets: 5, findings: 2, batches: 3, runs: 1 });
});

test('rejects history when the SHA-256 digest is unavailable', async (t) => {
  const { url, fetchFn } = historyFixture();
  const { engine } = harness(t, { EventSourceCtor: null, fetchFn });
  engine.start();
  for (const crypto of [{}, { subtle: {} }]) {
    const mocked = t.mock.getter(globalThis, 'crypto', () => crypto);
    await assert.rejects(engine.loadHistory(url), { message: 'crypto_unavailable' });
    mocked.mock.restore();
    assert.equal(engine.getState().historyLoaded, false);
    assert.deepEqual(engine.getState().runs, []);
    assert.equal(engine.getState().activeRun, null);
  }
  assert.equal(engine.getState().connState, 'OFFLINE');
});

test('parses and formats the frozen hash contract without reading a query topic', (t) => {
  const data = { run: 'v6', batch: 'sweep-1000-v6-b12', target: 'toi-5633-01', mode: 'replay' };
  const hash = '#run=v6&batch=sweep-1000-v6-b12&target=toi-5633-01&mode=replay';
  assert.equal(formatDeepLink({ ...data, topic: 'evil' }), hash);
  assert.deepEqual(parseDeepLink(hash + '&topic=evil'), data);
  assert.deepEqual(parseDeepLink(new URL('https://example.test/live/?topic=evil' + hash).hash), data);
  assert.deepEqual(parseDeepLink('?topic=evil&run=v7'), { run: null, batch: null, target: null, mode: null });
  assert.deepEqual(parseDeepLink('#run=v7&run=v6&batch=..%2Fx&target=a%0A&mode=LIVE'),
    { run: null, batch: null, target: null, mode: null });
  assert.equal(formatDeepLink({ run: '../v6', batch: 'x&mode=replay', target: 'a/b', mode: 'live' }),
    '#mode=live');
  const { engine, connections } = harness(t);
  Object.defineProperty(globalThis, 'location', {
    configurable: true,
    value: new URL('https://example.test/live/?topic=evil'),
  });
  t.after(() => { delete globalThis.location; });
  engine.start();
  assert.equal(new URL(connections[0].url).pathname, `/${FIXED_TOPIC}/sse`);
});

function descendants(parent, matches) {
  return parent.children.flatMap(child => [
    ...(matches(child) ? [child] : []), ...descendants(child, matches),
  ]);
}

class Element extends EventTarget {
  children = [];
  dataset = {};
  style = { setProperty(name, value) { this[name] = value; } };
  text = '';
  attributes = new Map();
  parentNode = null;
  scrollLeft = 0;
  scrollTop = 0;
  clientLeft = 0;
  clientTop = 0;

  constructor(tag) {
    super();
    this.tag = tag;
  }

  get parentElement() { return this.parentNode; }
  get ownerDocument() { return document; }
  get tagName() { return this.tag.toUpperCase(); }
  get firstChild() { return this.children[0]; }
  get childElementCount() { return this.children.length; }
  get firstElementChild() { return this.children[0]; }
  get lastElementChild() { return this.children.at(-1); }
  get isConnected() { return this.connected || Boolean(this.parentNode?.isConnected); }
  get clientWidth() { return this.getBoundingClientRect().width; }
  get clientHeight() { return this.getBoundingClientRect().height; }
  get textContent() { return this.children.length ? this.children.map(child => child.textContent).join('') : this.text; }
  set textContent(value) { this.replaceChildren(); this.text = String(value); }
  get className() { return this.getAttribute('class') ?? ''; }
  set className(value) { this.setAttribute('class', value); }
  get title() { return this.getAttribute('title') ?? ''; }
  set title(value) { this.setAttribute('title', value); }

  getAttribute(name) { return this.attributes.get(name); }
  hasAttribute(name) { return this.attributes.has(name); }
  setAttribute(name, value) {
    this.attributes.set(name, String(value));
    if (name === 'hidden') this.hidden = true;
  }
  removeAttribute(name) { this.attributes.delete(name); }
  hasClass(name) { return this.getAttribute('class')?.split(' ').includes(name); }
  matches(selector) {
    return selector.split(', ').some(part => part.startsWith('.') ? this.hasClass(part.slice(1)) : this.tag === part);
  }
  focus() { document.activeElement = this; }
  contains(el) { return Boolean(el && (this === el || this.contains(el.parentNode))); }

  append(...children) {
    for (const child of children) {
      if (child instanceof Element) this.insertBefore(child, null);
    }
  }

  insertBefore(child, before) {
    child.remove();
    this.children.splice(before ? this.children.indexOf(before) : this.children.length, 0, child);
    child.parentNode = this;
  }

  remove() {
    if (!this.parentNode) return;
    this.parentNode.children.splice(this.parentNode.children.indexOf(this), 1);
    this.parentNode = null;
  }

  replaceChildren(...children) {
    for (const child of [...this.children]) child.remove();
    this.append(...children);
  }

  querySelector(selector) {
    assert.equal(selector, '.cl-punch-cell[aria-pressed="true"]');
    return descendants(this, el => el.hasClass('cl-punch-cell') && el.getAttribute('aria-pressed') === 'true')[0];
  }

  getBoundingClientRect() {
    if (this.hasClass('cl-backdrop')) {
      const { innerWidth: width, innerHeight: height } = window;
      return { width, height, left: 0, top: 0, bottom: height, right: width };
    }
    const parent = this.parentNode;
    const lane = parent?.hasClass('cl-lane');
    const small = this.matches('.cl-punch-cell, .cl-batch-button, .cl-register');
    const sky = parent?.matches('.cl-sky, .cl-silhouette');
    const matrix = this.matches('.cl-card-scroll, .cl-punch-grid, .cl-lane') || this.hasClass('cl-layer');
    const width = small ? 24 : sky || matrix ? 320 : this.tag === 'canvas' ? 96 : 0;
    const height = small || this.hasClass('cl-lane') ? 24 : sky ? 320 : matrix ? 120 : width ? 26 : 0;
    const left = lane ? 60 + 30 * parent.children.indexOf(this) : small ?
      24 * Math.max(0, parent.children.indexOf(this)) : 0;
    return { width, height, left, top: 0, bottom: height, right: left + width };
  }

  getContext() {
    const methods = ['setTransform', 'fillRect', 'beginPath', 'arc', 'stroke', 'moveTo', 'lineTo', 'fillText',
      'save', 'restore', 'fill', 'strokeRect', 'clearRect', 'drawImage', 'rect', 'clip', 'setLineDash', 'closePath'];
    const context = Object.fromEntries(methods.map(name => [name, () => {}]));
    if (this.parentNode?.hasClass('cl-sky')) {
      this.arcs = [];
      context.arc = (x, y, radius) => this.arcs.push({x, y, radius});
    }
    return context;
  }
}

async function mountConsole(t, {
  compact = false, fullUrl = '/live/', hash = '', fetchFn, reduced = false,
  audioManifest, audioUrl, AudioCtor, AudioContextCtor, direct = false, streamClock, initialTiers,
} = {}) {
  const root = new Element('div');
  root.connected = true;
  if (compact) Object.assign(root.dataset, { mode: 'compact', fullUrl });
  if (direct) root.dataset.streamUrl = 'https://offline.test/events';
  if (audioManifest) root.dataset.audioManifest = audioManifest;
  else if (fetchFn) root.dataset.historyUrl = historyFixture().url;
  if (audioUrl) root.dataset.audioUrl = audioUrl;
  const window = new EventTarget();
  const clock = fakeClock();
  const intervalClock = fakeClock();
  const media = Object.assign(new EventTarget(), { matches: reduced });
  const location = new URL('https://offline.test/live/' + hash);
  const storage = new Map();
  const paints = new Map();
  let nextPaint = 0;
  let resize;
  Object.assign(window, {
    Audio: AudioCtor,
    innerWidth: 1024, innerHeight: 768, devicePixelRatio: 1,
    location, history: { replaceState: (_state, _title, hash) => { location.hash = hash; } },
    localStorage: { getItem: key => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value) },
    matchMedia: () => media, setTimeout: clock.setTimeoutFn, clearTimeout: clock.clearTimeoutFn,
    setInterval: intervalClock.setIntervalFn, clearInterval: intervalClock.clearIntervalFn,
    requestAnimationFrame(callback) {
      paints.set(++nextPaint, callback);
      return nextPaint;
    },
    cancelAnimationFrame: id => paints.delete(id),
  });
  const connections = [];
  const globals = {
    window,
    document: Object.assign(new EventTarget(), {
      baseURI: location.href, location, hidden: false, defaultView: window, body: root, createElement: tag => new Element(tag),
      createElementNS: (_namespace, tag) => new Element(tag), querySelectorAll: () => [],
    }),
    EventSource: fakeEventSource(connections),
    ResizeObserver: class {
      constructor(callback) { resize = callback; }
      observe() {}
      disconnect() {}
    },
    MutationObserver: class { observe() {} disconnect() {} },
    getComputedStyle: () => ({ getPropertyValue: () => '' }),
    reportError: error => { throw error; },
  };
  if (fetchFn) globals.fetch = fetchFn;
  else if (direct) globals.fetch = async () => new Response(null, {status: 404});
  if (AudioContextCtor) globals.AudioContext = AudioContextCtor;
  const originals = new Map();
  for (const [key, value] of Object.entries(globals)) {
    originals.set(key, Object.getOwnPropertyDescriptor(globalThis, key));
    Object.defineProperty(globalThis, key, { configurable: true, writable: true, value });
  }
  let destroy;
  t.after(() => {
    if (root.childElementCount) destroy?.();
    for (const [key, original] of originals) {
      if (original) Object.defineProperty(globalThis, key, original);
      else delete globalThis[key];
    }
  });
  const importKey = crypto.subtle.importKey.bind(crypto.subtle);
  t.mock.method(crypto.subtle, 'importKey', (format, _pinnedKey, ...args) =>
    importKey(format, base64ToBytes(pubkeySpkiB64), ...args));
  const { mountLiveDiagrams } = await import('../../src/cygnus/publish/static/cygnus-live-diagrams.js');
  const engine = streamClock && createLiveEngine({
    ...streamClock, nowFn: Date.now, randomFn: () => 0,
    historyUrl: root.dataset.historyUrl, streamUrl: root.dataset.streamUrl,
  });
  destroy = mountLiveDiagrams(root, initialTiers ? { engine, initialTiers } : { engine });

  function draw() {
    const callbacks = [...paints.values()];
    paints.clear();
    for (const callback of callbacks) callback(performance.now());
  }

  function byClass(name) { return descendants(root, el => el.hasClass(name)); }
  let lastSentMs = 0;
  async function send(seq, overrides = {}) {
    lastSentMs = Math.max(lastSentMs + 1000, Date.now());
    const body = frame(seq, { utc: utc(lastSentMs), ...overrides });
    if (direct) connections.at(-1).sendDirect(seq, body);
    else connections.at(-1).send(envelope(body), `id-${seq}`);
    const expected = `Last verified ${new Date(body.utc).toISOString()}`;
    await until(() => {
      draw();
      return byClass('cl-badge').some(el => el.title === expected);
    });
  }

  return { window, clock, connections, paints, draw, byClass, send, destroy, resize, intervalClock, storage, engine };
}

async function waitForArchiveOption(byClass, draw) {
  await until(() => {
    draw();
    return byClass('cl-run')[0].firstElementChild.children.some(option => option.value === 'v6' && !option.disabled);
  });
}

function punchCardViewport(t, byClass) {
  const [scroll] = byClass('cl-card-scroll');
  const [grid] = byClass('cl-punch-grid');
  const layer = scroll.parentNode.firstElementChild;
  const rect = (left, top, width, height) => ({ left, top, width, height, right: left + width, bottom: top + height });
  const bounds = rect(23.75, 50.375, 185, 94);
  const columnWidth = 34.4;
  const rowHeight = 24.6;
  const writes = [];
  Object.assign(scroll, { clientLeft: 16, clientTop: 2 });
  t.mock.getter(scroll, 'clientWidth', () => 168);
  t.mock.getter(scroll, 'clientHeight', () => 90);
  t.mock.method(scroll, 'getBoundingClientRect', () => bounds);
  t.mock.method(layer, 'getBoundingClientRect', () => bounds);
  for (const axis of ['scrollLeft', 'scrollTop']) {
    let offset = 0;
    Object.defineProperty(scroll, axis, {
      get: () => offset,
      set(value) { writes.push([axis, value]); offset = value; },
    });
  }
  const controls = grid.children.flatMap(column => [column.firstElementChild, ...column.lastElementChild.children]);
  for (const control of controls) {
    const header = control.hasClass('cl-batch-button');
    const column = header ? control.parentNode : control.parentNode.parentNode;
    t.mock.method(control, 'getBoundingClientRect', () => {
      const col = grid.children.indexOf(column);
      const row = header ? 0 : control.parentNode.children.indexOf(control) + 1;
      const left = bounds.left + scroll.clientLeft + 3 + col * columnWidth - scroll.scrollLeft;
      const top = bounds.top + scroll.clientTop + row * rowHeight - (header ? 0 : scroll.scrollTop);
      return rect(left, top, columnWidth, rowHeight);
    });
    t.mock.method(control, 'focus', options => {
      if (!options?.preventScroll) {
        scroll.scrollLeft = Math.round(scroll.scrollLeft);
        scroll.scrollTop = Math.round(scroll.scrollTop);
      }
      if (document.activeElement === control) return;
      document.activeElement?.dispatchEvent(new Event('blur'));
      document.activeElement = control;
      control.dispatchEvent(new Event('focus'));
    });
  }
  return { scroll, grid, layer, columnWidth, writes };
}

function dispatchTargetedEvent(listenerTarget, target, type, properties) {
  const event = Object.assign(new Event(type, { cancelable: true }), properties);
  Object.defineProperty(event, 'target', { value: target });
  listenerTarget.dispatchEvent(event);
  return event;
}

function punchCardClick(grid, control) {
  const down = dispatchTargetedEvent(grid, control, 'pointerdown', { isPrimary: true, button: 0 });
  if (!down.defaultPrevented) control.focus();
  control.dispatchEvent(new Event('click'));
  assert.equal(document.activeElement, control);
  assert.equal(down.defaultPrevented, true);
}

test('full observatory mounts one backdrop, resizes it and removes it on destroy', async (t) => {
  const { window, byClass, draw, destroy, paints } = await mountConsole(t, { reduced: true });
  const [backdrop] = byClass('cl-backdrop');
  assert.equal(byClass('cl-backdrop').length, 1);
  assert.equal(backdrop.tag, 'canvas');
  assert.equal(backdrop.getAttribute('aria-hidden'), 'true');
  assert.equal(backdrop.parentNode.firstElementChild, backdrop);
  draw();
  assert.deepEqual([backdrop.width, backdrop.height], [1024, 768]);
  Object.assign(window, { innerWidth: 480, innerHeight: 600, devicePixelRatio: 2 });
  window.dispatchEvent(new Event('resize'));
  draw();
  assert.deepEqual([backdrop.width, backdrop.height], [720, 900]);
  destroy();
  assert.equal(backdrop.isConnected, false);
  window.dispatchEvent(new Event('resize'));
  assert.equal(paints.size, 0);
});

test('full observatory uses Latin panel headings with bilingual accessible names', async (t) => {
  const { byClass } = await mountConsole(t, { reduced: true });
  const sections = byClass('cl-panel');
  assert.ok(sections.every(section => section.tag === 'section' &&
    section.firstElementChild.hasClass('cl-panel-head') && section.firstElementChild.firstElementChild.tag === 'h2'));
  assert.deepEqual(sections.map(section => [
    section.firstElementChild.firstElementChild.textContent, section.getAttribute('aria-label'),
  ]), [
    ['Sphaera Caelestis', 'Sphaera Caelestis — Celestial Astrolabe'],
    ['Organon Sonorum', 'Organon Sonorum — Observatory Audio Synthesizer & Radio'],
    ['Transitus Lucis', 'Transitus Lucis — Transit Simulator'],
    ['Tabula Stellarum', 'Tabula Stellarum — Batch Punch Card'],
    ['Ductus Sidereus', 'Ductus Sidereus — ASCII Instrument Bus'],
  ]);
});

test('Transitus Lucis keeps measurements on one line and exposes their full values', async (t) => {
  const css = readFileSync(new URL('../../src/cygnus/publish/static/cygnus-live.css', import.meta.url), 'utf8');
  const measurements = css.match(/^\.cl-measurement dd\s*\{([^}]+)\}/m)[1];
  for (const rule of [
    'white-space: nowrap;', 'overflow: hidden;', 'text-overflow: ellipsis;',
    'line-height: 1.35;', 'min-block-size: 1.35em;',
  ]) assert.ok(measurements.includes(rule), rule);
  assert.match(css, /\.cl-hero-deck\s*\{[^}]*align-items:\s*start;/);

  const {byClass, send} = await mountConsole(t, {reduced: true});
  await send(1, {targets: [target()]});
  const fields = byClass('cl-measurement');
  const coords = fields.find(cell => cell.firstElementChild.textContent === 'Coordinates').lastElementChild;
  assert.equal(coords.textContent, 'RA 209.754° · Dec -2.513° · ICRS J2015.5');
  for (const field of fields) {
    const dd = field.lastElementChild;
    assert.equal(dd.getAttribute('title'), dd.textContent);
  }
});

test('Transitus Lucis keeps both model captions in one footer with full titles', async (t) => {
  const css = readFileSync(new URL('../../src/cygnus/publish/static/cygnus-live.css', import.meta.url), 'utf8');
  const footer = css.match(/^\.cl-inspector-foot\s*\{([^}]+)\}/m)[1];
  assert.match(footer, /display: flex; align-items: baseline;/);
  assert.match(footer, /white-space: nowrap; overflow: hidden;/);
  assert.match(css, /\.cl-inspector-foot\[hidden\]\s*\{\s*display:\s*none;/);
  const {byClass, draw, send} = await mountConsole(t, {reduced: true});
  draw();
  const [foot] = byClass('cl-inspector-foot');
  const [caption, starModel] = foot.children;
  assert.equal(foot.parentElement.className, 'cl-inspector-readout');
  assert.ok(foot.parentElement.parentElement.hasClass('cl-inspector'));
  assert.equal(byClass('cl-measurements')[0].parentElement, foot.parentElement);
  assert.equal(caption, byClass('cl-caption').find(item => item.parentElement === foot));
  assert.equal(starModel, byClass('cl-star-model')[0]);
  assert.equal(caption.textContent, 'NO TARGET');
  assert.equal(starModel.hidden, true);

  await send(1, {targets: [{...target(), disposition: null, tmag: 11.5, period_days: 10.75}]});
  assert.equal(caption.hidden, false);
  assert.equal(starModel.hidden, false);
  assert.equal(foot.hidden, false);
  assert.equal(caption.textContent, '√δ DISK MODEL');
  assert.equal(starModel.textContent, 'Visual star model · K-type · Indicative companion');
  assert.equal(starModel.title, starModel.textContent);
  assert.equal(foot.title, `${caption.textContent} · ${starModel.textContent}`);

  await send(2, {targets: [{...target(), disposition: 'closed_gap_artifact', tmag: 11.5}]});
  assert.equal(caption.hidden, true);
  assert.equal(starModel.hidden, false);
  assert.equal(foot.title, starModel.textContent);
});

test('batch history opens from the cadence, switches metrics, and zooms on verified batches', async (t) => {
  const {byClass, send, window} = await mountConsole(t, {reduced: true});
  const click = control => control.dispatchEvent(new Event('click'));
  const find = (group, label) => byClass(group).find(control => control.textContent === label);
  const now = Date.now();
  const recentBatches = Array.from({length: 14}, (_, index) => ({
    cycle: `cycle-${index + 1}`,
    finished_utc: utc(now - ([8 * 24, 2 * 24][index] ?? 14 - index) * 3_600_000),
    elapsed_s: 1800,
    counts: {T0: index + 1, T2: 1},
  }));
  await send(1, {n_batches: 7, recent_batches: recentBatches.slice(0, 7).reverse()});
  await send(2, {n_batches: 14, recent_batches: recentBatches.slice(7).reverse()});
  const [bar] = byClass('cl-history-bar');
  const [zoom] = byClass('cl-history-zoom');
  const [rate] = byClass('cl-cadence-item');
  assert.equal(bar.tag, 'button');
  assert.match(bar.children.find(el => el.tag === 'svg').firstElementChild.getAttribute('d'), /^M0 /);
  assert.equal(zoom.hidden, true);
  assert.equal(rate.tag, 'button');
  click(rate);
  assert.equal(zoom.hidden, false);
  assert.equal(rate.getAttribute('aria-expanded'), 'true');
  assert.equal(find('cl-history-metric', 'FINDINGS/HR').getAttribute('aria-pressed'), 'true');
  assert.equal(find('cl-history-range', 'ALL').getAttribute('aria-pressed'), 'true');
  const markers = () => byClass('cl-history-point');
  assert.deepEqual(markers().map(el => el.dataset.key), recentBatches.map(batch => `v7/${batch.cycle}`));
  click(markers()[0]);
  assert.equal(byClass('cl-history-detail')[0].textContent,
    `cycle-1 · ${recentBatches[0].finished_utc} · 2 targets · 1 findings · 2/hr · Cumulative 2 targets / 1 findings`);

  const path = () => byClass('cl-history-chart')[0].firstElementChild.children.find(el => el.tag === 'path').getAttribute('d');
  const paths = new Set();
  for (const label of ['PROCESSED', 'FINDINGS/HR', '24H', '7D', 'PROJECT']) {
    click(find('cl-history-metric', label));
    assert.deepEqual(byClass('cl-history-metric').filter(el => el.getAttribute('aria-pressed') === 'true')
      .map(el => el.textContent), [label]);
    paths.add(path());
  }
  assert.equal(paths.size, 5);
  for (const [range, count] of [['LAST 10', 10], ['24H', 12], ['7D', 13], ['ALL', 14], ['LAST 10', 10]]) {
    const control = find('cl-history-range', range);
    click(control);
    assert.equal(control.getAttribute('aria-pressed'), 'true');
    assert.equal(markers().length, count);
  }
  const [heading, , ranges] = zoom.children;
  click(ranges.children.at(-2));
  assert.ok(markers().length < 10);
  click(ranges.children.at(-1));
  assert.equal(markers().length, 10);
  assert.equal(heading.lastElementChild.textContent, '×');
  click(heading.lastElementChild);
  assert.equal(zoom.hidden, true);
  assert.equal(rate.getAttribute('aria-expanded'), 'false');
  assert.equal(document.activeElement, rate);
  for (const opener of [bar, byClass('cl-processed-history')[0]]) {
    click(opener);
    assert.equal(zoom.hidden, false);
    assert.equal(find('cl-history-metric', 'PROCESSED').getAttribute('aria-pressed'), 'true');
    window.dispatchEvent(Object.assign(new Event('keydown', {cancelable: true}), {key: 'Escape'}));
    assert.equal(zoom.hidden, true);
    assert.equal(document.activeElement, opener);
  }
});

test('batch history disables zoom for empty, single-point and same-time plots', async (t) => {
  const { byClass, send } = await mountConsole(t, { reduced: true });
  const click = control => control.dispatchEvent(new Event('click'));
  click(byClass('cl-history-bar')[0]);
  const [zoom] = byClass('cl-history-zoom');
  const [chart] = byClass('cl-history-chart');
  const [detail] = byClass('cl-history-detail');
  const zoomIn = descendants(zoom, el => el.getAttribute('aria-label') === 'Zoom in on selected batch')[0];
  const markers = () => byClass('cl-history-point');
  assert.equal(chart.hidden, true);
  assert.equal(detail.textContent, 'No completed batches in this range.');
  assert.deepEqual(markers(), []);
  assert.equal(zoomIn.disabled, true);

  const first = { ...batch('cycle-1'), elapsed_s: 0, counts: { T2: 1 } };
  await send(1, { recent_batches: [first] });
  assert.equal(markers().length, 1);
  assert.equal(zoomIn.disabled, true);
  const rate = byClass('cl-history-metric').find(el => el.textContent === 'FINDINGS/HR');
  click(rate);
  assert.equal(chart.hidden, true);
  assert.equal(detail.textContent, 'No batch rates available in this range.');
  assert.deepEqual(markers(), []);

  const second = batch('cycle-2');
  await send(2, { recent_batches: [second] });
  assert.equal(rate.getAttribute('aria-pressed'), 'true');
  assert.deepEqual(markers().map(el => el.dataset.key), [`v7/${second.cycle}`]);
  click(byClass('cl-history-metric').find(el => el.textContent === 'PROCESSED'));
  assert.equal(markers().length, 2);
  assert.ok(markers().every(el => el.style.left === '50%'));
  assert.equal(zoomIn.disabled, true);
});

test('renders R1 for T1 recovery in the punch card and history with its own batch delta', async (t) => {
  const { byClass, send } = await mountConsole(t, { reduced: true });
  const sweep = { ...batch('sweep-1000-v7-b01'), counts: { T0: 2, T1: 1 } };
  const recovery = { ...batch('t1-recovery-v7-b01'), counts: { T2: 1 } };
  await send(1, {
    processed_targets: 3, target_goal: 10, n_batches: 2, tier_totals: { T0: 2, T2: 1 },
    current_cycle: recovery.cycle, recent_batches: [sweep, recovery],
  });
  const [sweepHeader, recoveryHeader] = byClass('cl-batch-button');
  assert.equal(sweepHeader.textContent, '01');
  assert.equal(recoveryHeader.textContent, 'R1');
  assert.equal(recoveryHeader.dataset.shard, 'recovery');
  assert.equal(recoveryHeader.getAttribute('aria-label'), `T1 recovery batch 1 · ${recovery.cycle}`);

  byClass('cl-history-bar')[0].dispatchEvent(new Event('click'));
  const [sweepPoint, recoveryPoint] = byClass('cl-history-point');
  assert.equal(recoveryPoint.dataset.shard, 'recovery');
  assert.equal(recoveryPoint.style.top, sweepPoint.style.top);
  recoveryPoint.dispatchEvent(new Event('pointerenter'));
  const [tooltip] = byClass('cl-history-tooltip');
  assert.equal(tooltip.hidden, false);
  assert.match(tooltip.textContent, /^\[R1\].*PROCESSED · 3 tgt.*3 \/ 10 · 30%.*\+1 tgt · \+1 findings$/);

  for (const metric of ['24H', '7D']) {
    const metricBtn = byClass('cl-history-metric').find(el => el.textContent === metric);
    assert.ok(metricBtn, `missing ${metric} metric button`);
    metricBtn.dispatchEvent(new Event('click'));
    const [sPt, rPt] = byClass('cl-history-point');
    assert.equal(rPt.style.top, sPt.style.top, `${metric} chart should not double-count recovery findings`);
    rPt.dispatchEvent(new Event('pointerenter'));
    assert.match(tooltip.textContent, new RegExp(`${metric} · 1\\b`));
  }
});

test('unique punch cards debit superseded sweep and recovery cells and preserve their raw history', async (t) => {
  const { byClass, draw, send } = await mountConsole(t, { reduced: true, direct: true });
  const now = Date.now();
  const sweep = { ...batch('sweep-1000-v7-b42'), finished_utc: utc(now - 30_000), counts: { T0: 1, T1: 2 } };
  const recovery = { ...batch('t1-recovery-v7-b01'), finished_utc: utc(now - 20_000), counts: { T2: 1 } };
  const triage = { ...batch('t2-triage-v7-b01'), finished_utc: utc(now - 10_000), counts: { T3: 1 } };
  const original = { ...target(sweep.cycle), tier: 'T1', disposition: null };
  const recovered = { ...original, batch: recovery.cycle, tier: 'T2' };
  const promoted = { ...recovered, batch: triage.cycle, tier: 'T3', disposition: 'promoted_t3' };
  const recoveryWorker = { ...worker(), lane: 1, stage: 'deliver', target: null };
  await send(1, {
    processed_targets: 3, n_batches: 3, tier_totals: { T0: 1, T1: 1, T3: 1 },
    current_cycle: triage.cycle, recent_batches: [sweep, recovery, triage],
    targets: [original, recovered, promoted],
    workers: [{ ...worker(), stage: 'prf_fit' }, recoveryWorker],
    recent_events: [{ ...recoveryWorker, cycle: recovery.cycle, updated_utc: recovery.finished_utc, slug: null, tic: null }],
  });
  const click = control => {
    control.dispatchEvent(new Event('click'));
    draw();
  };
  const [unique, all] = byClass('cl-punch-mode')[0].children;
  assert.equal(unique.getAttribute('aria-pressed'), 'true');
  assert.deepEqual(byClass('cl-batch-button').map(header => header.textContent), ['42', 'R1', 'TR01']);
  assert.match(byClass('cl-batch-button')[2].title, /T2→T3 triage/);
  assert.deepEqual(byClass('cl-punch-summary').map(cell => cell.dataset.outcome), ['T1', 'T0']);
  const [promotedCell] = byClass('cl-punch-cell');
  assert.equal(byClass('cl-punch-cell').length, 1);
  assert.equal(promotedCell.dataset.lane, 't2_triage');
  assert.equal(promotedCell.dataset.upgraded, 'true');
  assert.match(promotedCell.getAttribute('aria-label'), /T1 → T2 \/ T2 → T3 · promoted_t3/);
  click(promotedCell);
  assert.equal(byClass('cl-target-transitions')[0].textContent, 'T1 → T2 / T2 → T3 · promoted_t3');

  const [triageLane, recoveryLane] = byClass('cl-lane');
  assert.equal(triageLane.dataset.laneKind, 't2_triage');
  assert.equal(recoveryLane.dataset.laneKind, 't1_recovery');
  assert.deepEqual(byClass('cl-lane-badge').map(badge => badge.textContent), ['T2→T3', 'R1']);
  assert.match(triageLane.title, /PRF FIT/);
  assert.deepEqual(triageLane.children.slice(1).map(cell => cell.dataset.current),
    ['false', 'false', 'true', 'false', 'false']);

  click(all);
  assert.equal(all.getAttribute('aria-pressed'), 'true');
  const rawCells = byClass('cl-punch-cell');
  assert.deepEqual(rawCells.map(cell => cell.dataset.outcome), ['T1', 'T2', 'T3']);
  assert.equal(rawCells[1].dataset.lane, 't1_recovery');
  assert.equal(rawCells[1].dataset.upgraded, 'true');
  click(rawCells[1]);
  assert.equal(byClass('cl-target-transitions')[0].textContent, 'T1 → T2');
  click(unique);
  assert.equal(byClass('cl-punch-cell').length, 1);
  assert.match(byClass('cl-target-transitions')[0].textContent, /T2 → T3/);

  click(byClass('cl-history-bar')[0]);
  for (const metric of ['24H', '7D']) {
    click(byClass('cl-history-metric').find(el => el.textContent === metric));
    const [sweepPoint, recoveryPoint, triagePoint] = byClass('cl-history-point');
    assert.equal(triagePoint.dataset.shard, 'triage');
    for (const point of [recoveryPoint, triagePoint]) assert.equal(point.style.top, sweepPoint.style.top);
    assert.match(triagePoint.getAttribute('aria-label'), new RegExp(`${metric} · 2 findings`));
  }
});

test('an incomplete retry stays in ALL without replacing a completed T2 or creating a transition', async (t) => {
  const { byClass, draw, send } = await mountConsole(t, { reduced: true, direct: true });
  const now = Date.now();
  const sweep = { ...batch('sweep-1000-v7-b01'), finished_utc: utc(now - 20_000), counts: { T2: 1 } };
  const retry = { ...batch('t2-triage-v7-b01'), finished_utc: utc(now - 10_000), counts: { incomplete: 1 } };
  const completed = { ...target(sweep.cycle), disposition: null };
  const incomplete = { ...completed, batch: retry.cycle, tier: 'incomplete', disposition: 'incomplete' };
  await send(1, { current_cycle: retry.cycle, n_batches: 2, tier_totals: { T2: 1 },
    recent_batches: [sweep, retry], targets: [completed, incomplete] });
  const [winner] = deduplicateTargets([completed, incomplete]);
  assert.equal(winner.batch, sweep.cycle);
  assert.deepEqual(winner.transitions, []);
  assert.deepEqual(winner.seen_batches, [sweep.cycle, retry.cycle]);
  assert.deepEqual(byClass('cl-punch-cell').map(cell => cell.dataset.outcome), ['T2']);
  assert.equal(byClass('cl-punch-summary').length, 0);

  byClass('cl-punch-mode')[0].children[1].dispatchEvent(new Event('click'));
  draw();
  const cells = byClass('cl-punch-cell');
  assert.deepEqual(cells.map(cell => cell.dataset.outcome), ['T2', 'incomplete']);
  assert.doesNotMatch(cells[1].getAttribute('aria-label'), /T2 → incomplete/);
});

test('signed updates retain a completed T2 and a failed retry of the same batch and slug', async (t) => {
  const { byClass, draw, send } = await mountConsole(t, { reduced: true });
  const sweep = { ...batch('sweep-1000-v7-b01'), counts: { T2: 1 } };
  const completed = { ...target(sweep.cycle), disposition: null };
  const incomplete = { ...completed, tier: 'incomplete', disposition: 'incomplete' };
  const common = { current_cycle: sweep.cycle, n_batches: 1, tier_totals: { T2: 1 } };
  await send(1, { ...common, recent_batches: [sweep], targets: [completed] });
  await send(2, { ...common, recent_batches: [{ ...sweep, counts: { T2: 1, incomplete: 1 } }], targets: [incomplete] });
  const cells = () => byClass('cl-punch-cell');
  assert.deepEqual(cells().map(cell => cell.dataset.outcome), ['T2']);
  assert.equal(byClass('cl-punch-summary').length, 0);

  const [unique, all] = byClass('cl-punch-mode')[0].children;
  all.dispatchEvent(new Event('click'));
  draw();
  const [completeCell, failedCell] = cells();
  assert.deepEqual(cells().map(cell => cell.dataset.outcome), ['T2', 'incomplete']);
  assert.notEqual(completeCell.dataset.key, failedCell.dataset.key);
  failedCell.dispatchEvent(new Event('click'));
  draw();
  assert.equal(failedCell.getAttribute('aria-pressed'), 'true');
  assert.equal(completeCell.getAttribute('aria-pressed'), 'false');
  unique.dispatchEvent(new Event('click'));
  draw();
  assert.deepEqual(cells().map(cell => cell.dataset.outcome), ['T2']);
});

test('catalog history restores the named sweep cell in ALL and debits it in UNIQUE', async (t) => {
  const now = Date.now();
  const sweep = { ...batch('sweep-1000-v7-b01'), finished_utc: utc(now - 20_000), counts: { T0: 1, T1: 1 } };
  const triage = { ...batch('t2-triage-v7-b01'), finished_utc: utc(now - 10_000), counts: { T3: 1 } };
  const winner = { ...target(triage.cycle), tier: 'T3', disposition: 'promoted_t3', history: [
    { batch: sweep.cycle, tier: 'T1', disposition: null },
    { batch: triage.cycle, tier: 'T3', disposition: 'promoted_t3' },
  ] };
  const { byClass, draw, send, window } = await mountConsole(t, {
    reduced: true, direct: true,
    fetchFn: async url => new URL(url).pathname === '/targets' ? Response.json({
      schema: 'cygnus.live_targets/1', run: 'v7', utc: utc(now), n_batches: 2,
      batches: [sweep, triage], targets: [winner],
    }) : new Response(null, { status: 404 }),
  });
  await send(1, { current_cycle: triage.cycle, n_batches: 2, tier_totals: { T0: 1, T3: 1 },
    recent_batches: [triage], targets: [] });
  await until(() => { draw(); return byClass('cl-punch-cell').length === 1; });
  assert.deepEqual(byClass('cl-punch-summary').map(cell => cell.dataset.outcome), ['T0']);

  byClass('cl-punch-mode')[0].children[1].dispatchEvent(new Event('click'));
  draw();
  const [historical, current] = byClass('cl-punch-cell');
  assert.equal(historical.dataset.outcome, 'T1');
  assert.match(historical.getAttribute('aria-label'), /TOI-5633\.01 · TIC 119131709 · T1/);
  historical.dispatchEvent(new Event('click'));
  draw();
  assert.equal(historical.getAttribute('aria-pressed'), 'true');
  assert.deepEqual(parseDeepLink(window.location.hash), {
    run: 'v7', batch: sweep.cycle, target: winner.slug, mode: 'live',
  });
  assert.equal(current.dataset.outcome, 'T3');
  assert.deepEqual(byClass('cl-punch-summary').map(cell => cell.dataset.outcome), ['T0']);
});

test('UNIQUE debits the originating sweep T2 from catalog history despite an incomplete sweep retry', async (t) => {
  const now = Date.now();
  const sweep = { ...batch('sweep-1000-v7-b01'), finished_utc: utc(now - 20_000),
    counts: { T0: 1, T2: 2, incomplete: 1 } };
  const triage = { ...batch('t2-triage-v7-b01'), finished_utc: utc(now - 10_000), counts: { closed: 1 } };
  const retry = { ...target(sweep.cycle), tier: 'incomplete', disposition: 'incomplete' };
  const closed = { ...retry, slug: 'toi-triage-alias', batch: triage.cycle, tier: 'closed',
    disposition: 'closed_ephemeris_drift', history: [{ batch: sweep.cycle, tier: 'T2', disposition: null }] };
  const { byClass, draw, send } = await mountConsole(t, {
    reduced: true, direct: true,
    fetchFn: async url => new URL(url).pathname === '/targets' ? Response.json({
      schema: 'cygnus.live_targets/1', run: 'v7', utc: utc(now), n_batches: 2,
      batches: [sweep, triage], targets: [closed],
    }) : new Response(null, { status: 404 }),
  });
  await send(1, { current_cycle: triage.cycle, n_batches: 2, recent_batches: [sweep, triage], targets: [retry] });
  await until(() => { draw(); return byClass('cl-punch-cell').some(cell => cell.dataset.outcome === 'closed'); });
  assert.deepEqual(byClass('cl-punch-cell').map(cell => cell.dataset.outcome), ['closed']);
  assert.deepEqual(byClass('cl-punch-summary').map(cell => cell.dataset.outcome), ['T2', 'T0']);

  byClass('cl-punch-mode')[0].children[1].dispatchEvent(new Event('click'));
  draw();
  assert.deepEqual(byClass('cl-punch-cell').map(cell => cell.dataset.outcome), ['T2', 'incomplete', 'closed']);
  assert.deepEqual(byClass('cl-punch-summary').map(cell => cell.dataset.outcome), ['T2', 'T0']);
});

test('full console opens its field guide and routes analytics selections back to both instruments', async (t) => {
  const { byClass, draw, send, window, destroy } = await mountConsole(t, { reduced: true });
  const click = control => {
    control.dispatchEvent(new Event('click'));
    draw();
  };
  const [wikiButton] = byClass('cl-wiki-toggle');
  click(byClass('cl-xo-begin')[0]);
  assert.equal(wikiButton.getAttribute('aria-label'), 'Open Observatory Wiki & Field Guide');
  assert.strictEqual(wikiButton.parentNode.children.at(-2), byClass('cl-xo-toggle')[0]);
  for (const tag of ['input', 'textarea', 'select']) {
    dispatchTargetedEvent(window, document.createElement(tag), 'keydown', { key: 'w' });
  }
  dispatchTargetedEvent(window, wikiButton, 'keydown', { key: 'w', ctrlKey: true });
  assert.equal(byClass('cl-wiki').length, 0);
  wikiButton.focus();
  dispatchTargetedEvent(window, wikiButton, 'keydown', { key: 'W' });
  const [wiki] = byClass('cl-wiki');
  assert.equal(wiki.hidden, false);
  assert.strictEqual(document.activeElement, byClass('cl-wiki-search')[0]);
  const [wikiTabs] = byClass('cl-wiki-tabs');
  click(wikiTabs.children.find(tab => tab.textContent === 'Pipeline & Funnel'));
  assert.deepEqual(descendants(wiki, el => el.tag === 'a').map(link => link.getAttribute('href')),
    ['/methods/', '/candidates/']);
  click(byClass('cl-wiki-close')[0]);
  assert.equal(wiki.hidden, true);
  assert.strictEqual(document.activeElement, wikiButton);

  const first = { ...batch('sweep-1000-v7-b01'), finished_utc: utc(Date.now() - 20_000), counts: { T0: 1, T2: 1 } };
  const second = { ...batch('t2-triage-v7-b01'), finished_utc: utc(Date.now() - 10_000), counts: { T3: 1 } };
  const candidate = { ...target(first.cycle), disposition: null };
  const baseline = { ...target(first.cycle, 'baseline'), tier: 'T0', disposition: null };
  await send(1, { current_cycle: first.cycle, recent_batches: [first], targets: [candidate, baseline],
    processed_targets: 2, tier_totals: { T0: 1, T2: 1 } });
  click(byClass('cl-analytics-open')[0]);
  const [analytics] = byClass('cl-analytics');
  assert.equal(analytics.hidden, false);
  assert.match(byClass('cl-analytics-zoom-status')[0].textContent, /of 1$/);
  await send(2, { current_cycle: second.cycle, recent_batches: [second],
    targets: [{ ...candidate, batch: second.cycle, tier: 'T3', disposition: 'promoted_t3' }],
    processed_targets: 2, tier_totals: { T0: 1, T3: 1 } });
  assert.match(byClass('cl-analytics-zoom-status')[0].textContent, /of 2$/);
  const [chart] = byClass('cl-analytics-canvas');
  dispatchTargetedEvent(chart, chart, 'keydown', { key: 'Enter' });
  draw();
  assert.equal(analytics.hidden, true);
  const [firstHeader] = byClass('cl-batch-button');
  assert.equal(firstHeader.getAttribute('aria-pressed'), 'true');
  assert.strictEqual(document.activeElement, firstHeader);

  click(byClass('cl-history-bar')[0]);
  const [, historyExpand] = byClass('cl-analytics-open');
  click(historyExpand);
  assert.equal(analytics.hidden, false);
  const selectTier = descendants(byClass('cl-analytics-bars')[0], el => el.tag === 'button' && el.textContent === 'T0')[0];
  click(selectTier);
  assert.equal(analytics.hidden, true);
  assert.strictEqual(document.activeElement, historyExpand);
  assert.deepEqual(byClass('cl-punch-cell').map(cell => cell.dataset.outcome), ['T0']);
  assert.equal(byClass('cl-sky-select')[0].lastElementChild.children.length, 1);
  destroy();
  assert.equal(byClass('cl-wiki').length, 0);
  assert.equal(byClass('cl-analytics').length, 0);
});

test('the briefing, Wiki, Analytics, and pending or mounted Cupola share one overlay guard', async (t) => {
  const { byClass, window } = await mountConsole(t, { reduced: true, direct: true });
  const click = control => control.dispatchEvent(new Event('click'));
  const [welcome] = byClass('cl-xo-welcome');
  const [wikiButton] = byClass('cl-wiki-toggle');
  const [analyticsButton] = byClass('cl-analytics-open');
  const [cupolaButton] = byClass('cl-cupola-toggle');
  const shortcut = () => dispatchTargetedEvent(window, document.activeElement, 'keydown', { key: 'w' });

  assert.equal(welcome.hidden, false);
  assert.equal(shortcut().defaultPrevented, false);
  for (const button of [wikiButton, analyticsButton, cupolaButton]) click(button);
  assert.equal(byClass('cl-wiki').length + byClass('cl-analytics').length, 0);
  assert.equal(cupolaButton.getAttribute('aria-pressed'), 'false');

  click(byClass('cl-xo-begin')[0]);
  click(cupolaButton);
  assert.equal(cupolaButton.getAttribute('aria-pressed'), 'true');
  assert.equal(byClass('cl-cupola').length, 0);
  for (const button of [wikiButton, analyticsButton, byClass('cl-xo-toggle')[0]]) click(button);
  await until(() => byClass('cl-cupola').length === 1);
  assert.equal(welcome.hidden, true);
  assert.equal(byClass('cl-wiki').length + byClass('cl-analytics').length, 0);
  click(wikiButton);
  assert.equal(byClass('cl-wiki').length, 0);
  click(cupolaButton);
  assert.equal(byClass('cl-cupola').length, 0);

  click(cupolaButton);
  click(cupolaButton);
  assert.equal(shortcut().defaultPrevented, true);
  await nextTurn();
  assert.equal(byClass('cl-wiki')[0].hidden, false);
  assert.equal(byClass('cl-cupola').length, 0);
  click(analyticsButton);
  assert.equal(byClass('cl-analytics').length, 0);
  click(byClass('cl-wiki-close')[0]);
  click(analyticsButton);
  assert.equal(byClass('cl-analytics')[0].hidden, false);
});

test('contextual XO help blocks the Wiki shortcut and the Analytics and Cupola controls', async (t) => {
  const { byClass, window } = await mountConsole(t, { reduced: true });
  const click = control => control.dispatchEvent(new Event('click'));
  const shortcut = () => dispatchTargetedEvent(window, document.activeElement, 'keydown', { key: 'w' });
  click(byClass('cl-xo-begin')[0]);
  const [help] = byClass('cl-xo-help-btn');
  const [popover] = byClass('cl-xo-popover');
  const [cupola] = byClass('cl-cupola-toggle');
  click(help);
  assert.equal(popover.hidden, false);
  assert.equal(shortcut().defaultPrevented, false);
  click(byClass('cl-analytics-open')[0]);
  click(cupola);
  assert.equal(byClass('cl-wiki').length, 0);
  assert.equal(byClass('cl-analytics').length, 0);
  assert.equal(cupola.getAttribute('aria-pressed'), 'false');

  const [dismiss] = byClass('cl-xo-popover-close');
  dismiss.focus();
  click(dismiss);
  assert.equal(popover.hidden, true);
  assert.ok(document.activeElement === help, 'closing help restores its trigger focus');
  assert.equal(shortcut().defaultPrevented, true);
  assert.equal(byClass('cl-wiki')[0].hidden, false);
});

test('batch history snaps pointer and keyboard highlights to shard points and shows progress marks', async (t) => {
  const { byClass, send } = await mountConsole(t, { reduced: true });
  const click = control => control.dispatchEvent(new Event('click'));
  const now = Date.now();
  const batches = ['09', '101', '10'].map((suffix, index) => ({
    cycle: `sweep-1000-v7-b${suffix}`,
    finished_utc: utc(now - (3 - index) * 3_600_000),
    elapsed_s: 1800,
    counts: { T0: 17, T2: 3 },
  }));
  await send(1, { processed_targets: 60, target_goal: 100, n_batches: 3, recent_batches: batches });
  const [bar] = byClass('cl-history-bar');
  assert.match(bar.getAttribute('aria-label'), /60 \/ 100 · 60% · 3 batches$/);
  assert.equal(byClass('cl-history-preview-summary')[0].textContent, '60 / 100 · 60% · 3 batches');
  click(bar);

  const [chart] = byClass('cl-history-chart');
  const [stage] = byClass('cl-history-stage');
  const [tooltip] = byClass('cl-history-tooltip');
  const [crosshair] = byClass('cl-history-crosshair');
  const [ring] = byClass('cl-history-active-ring');
  const [goal] = byClass('cl-history-goal-line');
  const svg = chart.firstElementChild;
  t.mock.method(svg, 'getBoundingClientRect', () => ({ left: 20, width: 320, height: 120 }));
  const markers = byClass('cl-history-point');
  assert.deepEqual(markers.map(el => el.dataset.shard), ['cloud', 'colab', 'cloud']);
  assert.equal(markers[1].dataset.milestone, 'true');
  assert.equal(markers[2].dataset.peak, 'true');
  assert.equal(stage.contains(tooltip), true);
  assert.equal(tooltip.hidden, true);
  assert.equal(crosshair.getAttribute('visibility'), 'hidden');
  assert.deepEqual(byClass('cl-history-axis-y').map(el => el.textContent), ['100', '50', '0']);
  assert.deepEqual(byClass('cl-history-gridline').map(el => el.getAttribute('y1')), ['0', '50', '100']);
  assert.deepEqual(byClass('cl-history-axis-x').map(el => [el.textContent.slice(0, 4), el.dateTime]),
    [['[09]', batches[0].finished_utc], ['[C1]', batches[1].finished_utc], ['[10]', batches[2].finished_utc]]);
  assert.equal(goal.getAttribute('visibility'), 'visible');
  assert.equal(goal.getAttribute('y1'), '0');
  assert.equal(byClass('cl-history-goal-label')[0].textContent, 'GOAL · 100 tgt');
  assert.match(byClass('cl-history-summary')[0].textContent, /60 \/ 100 · 60%$/);

  markers[0].dispatchEvent(new Event('pointerenter'));
  assert.equal(tooltip.hidden, false);
  assert.equal(crosshair.getAttribute('visibility'), 'visible');
  assert.equal(crosshair.getAttribute('x1'), '0');
  assert.match(tooltip.textContent, /^\[09\].*UTC.*PROCESSED · 20 tgt.*20 \/ 100 · 20%.*\+20 tgt · \+3 findings$/);
  markers[0].dispatchEvent(new Event('pointerleave'));
  assert.equal(tooltip.hidden, true);

  svg.dispatchEvent(Object.assign(new Event('pointermove'), { clientX: 176 }));
  assert.equal(crosshair.getAttribute('x1'), '50');
  assert.equal(crosshair.getAttribute('x2'), '50');
  assert.equal(ring.getAttribute('visibility'), 'visible');
  assert.equal(ring.getAttribute('cx'), '50');
  assert.equal(ring.getAttribute('cy'), '60');
  assert.match(tooltip.textContent, /^\[C1\].*PROCESSED · 40 tgt.*40 \/ 100 · 40%/);
  svg.dispatchEvent(new Event('pointerleave'));
  assert.equal(tooltip.hidden, true);
  assert.equal(ring.getAttribute('visibility'), 'hidden');

  markers[1].focus();
  markers[1].dispatchEvent(new Event('focus'));
  assert.equal(tooltip.hidden, false);
  assert.equal(tooltip.children[1].dateTime, batches[1].finished_utc);
  assert.match(markers[1].getAttribute('aria-label'), /40 \/ 100 · 40%/);
  markers[1].dispatchEvent(new Event('blur'));
  assert.equal(tooltip.hidden, true);

  const metric = label => byClass('cl-history-metric').find(el => el.textContent === label);
  click(metric('FINDINGS/HR'));
  assert.equal(goal.getAttribute('visibility'), 'hidden');
  assert.equal(byClass('cl-history-summary')[0].hidden, true);
  markers[1].dispatchEvent(new Event('pointerenter'));
  assert.match(tooltip.textContent, /FINDINGS\/HR · 6 findings\/hr/);
  click(metric('PROJECT'));
  assert.equal(goal.getAttribute('visibility'), 'visible');
  assert.match(tooltip.textContent, /PROJECT · 6 findings.*40 \/ 100 · 40%/);
  chart.dispatchEvent(new Event('pointerleave'));
  assert.equal(tooltip.hidden, true);

  await send(2, { processed_targets: 80, target_goal: 100, n_batches: 4, recent_batches: batches });
  assert.equal(byClass('cl-history-preview-summary')[0].textContent, '80 / 100 · 80% · 4 batches');
  assert.match(byClass('cl-history-summary')[0].textContent, /80 \/ 100 · 80%$/);
  markers[2].dispatchEvent(new Event('pointerenter'));
  assert.match(tooltip.textContent, /60 \/ 100 · 60%/);
});

test('Astrolabe tier buttons filter plotted radar and globe targets even while pinned', async (t) => {
  const {byClass, draw, send} = await mountConsole(t, {reduced: true});
  await send(1, {targets: [
    {...target('cycle-1', 'null-source'), name: 'Null source', tier: 'T0', disposition: null},
    {...target('cycle-1', 'candidate'), name: 'Candidate', disposition: 'T2', ra_deg: 60, dec_deg: 20},
    {...target('cycle-1', 'closed-source'), name: 'Closed source', ra_deg: 120, dec_deg: 10},
  ]});
  const [filters] = byClass('cl-tier-filters');
  const [sky] = byClass('cl-sky');
  const [picker] = byClass('cl-sky-select');
  const [plate] = sky.children;
  const plotted = () => picker.lastElementChild.children.map(option => option.value.split('/').at(-1));
  const dots = () => plate.arcs.filter(({radius}) => radius === 2.8).length;
  const filter = tier => filters.children.find(button => button.getAttribute('data-tier') === tier);
  const toggle = tier => {
    filter(tier).dispatchEvent(new Event('click'));
    draw();
  };
  assert.deepEqual(plotted(), ['null-source', 'candidate', 'closed-source']);
  assert.equal(dots(), 3);
  picker.value = 'cycle-1/candidate';
  picker.dispatchEvent(new Event('change'));
  draw();
  assert.equal(dots(), 2);
  toggle('T2');
  assert.equal(filter('T2').getAttribute('aria-pressed'), 'false');
  assert.equal(filter('ALL').getAttribute('aria-pressed'), 'false');
  assert.deepEqual(plotted(), ['null-source', 'closed-source']);
  assert.equal(dots(), 2);
  assert.equal(byClass('cl-inspector')[0].children[2].children[1].textContent, 'Candidate');

  const modeSwitch = sky.parentNode.firstElementChild.children[1].firstElementChild;
  const globeBtn = modeSwitch.children[1];
  globeBtn.dispatchEvent(new Event('click'));
  draw();
  assert.equal(globeBtn.textContent, '3D GLOBE');
  assert.equal(globeBtn.getAttribute('aria-pressed'), 'true');
  toggle('closed');
  assert.deepEqual(plotted(), ['null-source']);
  assert.equal(dots(), 1);
  for (const tier of ['T0', 'T1', 'T3']) toggle(tier);
  assert.ok(filters.children.every(button => button.getAttribute('aria-pressed') === 'false'));
  assert.equal(dots(), 0);
  assert.equal(picker.disabled, true);
  toggle('ALL');
  assert.ok(filters.children.every(button => button.getAttribute('aria-pressed') === 'true'));
  assert.deepEqual(plotted(), ['null-source', 'candidate', 'closed-source']);
});

test('the page opens with null and closed targets hidden until ALL is pressed', async (t) => {
  const { OPEN_TIERS } = await import('../../src/cygnus/publish/static/cygnus-live-diagrams.js');
  assert.deepEqual(OPEN_TIERS, ['T1', 'T2', 'T3']);
  const {byClass, draw, send} = await mountConsole(t, {reduced: true, initialTiers: OPEN_TIERS});
  await send(1, {targets: [
    {...target('cycle-1', 'null-source'), name: 'Null source', tier: 'T0', disposition: null},
    {...target('cycle-1', 'candidate'), name: 'Candidate', disposition: 'T2', ra_deg: 60, dec_deg: 20},
    {...target('cycle-1', 'closed-source'), name: 'Closed source', ra_deg: 120, dec_deg: 10},
  ]});
  draw();
  const [filters] = byClass('cl-tier-filters');
  const [picker] = byClass('cl-sky-select');
  const pressed = () => Object.fromEntries(filters.children.map(button =>
    [button.getAttribute('data-tier'), button.getAttribute('aria-pressed')]));
  const plotted = () => picker.lastElementChild.children.map(option => option.value.split('/').at(-1));
  assert.deepEqual(pressed(), {ALL: 'false', T0: 'false', T1: 'true', T2: 'true', T3: 'true', closed: 'false'});
  assert.deepEqual(plotted(), ['candidate']);
  filters.children.find(button => button.getAttribute('data-tier') === 'ALL').dispatchEvent(new Event('click'));
  draw();
  assert.ok(Object.values(pressed()).every(state => state === 'true'));
  assert.deepEqual(plotted(), ['null-source', 'candidate', 'closed-source']);
});

test('soundtrack options use track titles without genre suffixes or tooltips', async (t) => {
  const manifest = new URL('../../src/cygnus/publish/static/audio/manifest.json', import.meta.url);
  const catalogue = JSON.parse(readFileSync(manifest, 'utf8'));
  const {byClass} = await mountConsole(t, {
    reduced: true, audioManifest: '/static/audio/manifest.json',
    fetchFn: async url => new URL(url).pathname === '/static/audio/manifest.json'
      ? new Response(JSON.stringify(catalogue)) : new Response(null, {status: 404}),
  });
  const [select] = byClass('cl-track-select');
  await until(() => !select.hidden);
  const options = descendants(select, el => el.tag === 'option');
  assert.equal(options.length, catalogue.tracks.length);
  for (const option of options) {
    const track = catalogue.tracks.find(item => item.id === option.getAttribute('value'));
    assert.equal(option.textContent, track.title);
    assert.doesNotMatch(option.textContent, /\[[^\]]+\]$/);
    assert.equal(option.title, '');
  }
});

test('Ava Crescentia welcome can be dismissed and reopened, and each deck panel has XO help', async (t) => {
  const {byClass, storage, destroy} = await mountConsole(t, {reduced: true});
  const click = node => node.dispatchEvent(new Event('click'));
  const [welcome] = byClass('cl-xo-welcome');
  const [xo] = byClass('cl-xo-toggle');
  const assertPortrait = parent => {
    const [avatar] = descendants(parent, el => el.tag === 'img' && el.hasClass('cl-xo-avatar'));
    assert.match(avatar.src, /\/img\/ava-xo-px\.png$/);
    assert.equal(avatar.width, 104);
    assert.equal(avatar.height, 104);
    assert.equal(avatar.alt, 'Ava Crescentia, Executive Officer');
  };
  assert.equal(welcome.hidden, false);
  assert.match(welcome.textContent, /Ava Crescentia/);
  assert.match(welcome.textContent, /Ko-fi/);
  const [welcomeKofi] = descendants(welcome, el => el.hasClass('cl-xo-kofi'));
  assert.equal(welcomeKofi.getAttribute('href'), 'https://ko-fi.com/O5O5YFZ0W');
  assertPortrait(welcome);
  click(byClass('cl-xo-begin')[0]);
  assert.equal(welcome.hidden, true);
  assert.equal(storage.size, 0);
  xo.focus();
  click(xo);
  assert.equal(welcome.hidden, false);
  document.dispatchEvent(Object.assign(new Event('keydown', {cancelable: true}), {key: 'Escape'}));
  assert.equal(welcome.hidden, true);
  assert.equal(document.activeElement, xo);

  const [consoleEl] = byClass('cl-console');
  const helps = byClass('cl-xo-help-btn');
  const popovers = byClass('cl-xo-popover');
  assert.equal(helps.length, 6);
  assert.deepEqual(helps.map(el => el.parentNode.firstElementChild.textContent), [
    'Sphaera Caelestis', 'Organon Sonorum', 'Transitus Lucis', 'Sweep Telemetry', 'Tabula Stellarum', 'Ductus Sidereus',
  ]);
  for (const help of helps) {
    const card = popovers.find(popover => popover.id === help.getAttribute('aria-controls'));
    assert.equal(card.hidden, true);
    click(help);
    assert.equal(help.getAttribute('aria-expanded'), 'true');
    assert.equal(card.hidden, false);
    assert.match(card.textContent, /Ava Crescentia/);
    assertPortrait(card);
    if (help === helps[0]) {
      consoleEl.dispatchEvent(Object.assign(new Event('keydown', {cancelable: true}), {key: 'Escape'}));
    } else {
      click(descendants(card, el => el.hasClass('cl-xo-popover-close'))[0]);
    }
    assert.equal(card.hidden, true);
    assert.equal(help.getAttribute('aria-expanded'), 'false');
    assert.equal(document.activeElement, help);
  }
  destroy();
  assert.equal(welcome.isConnected, false);
  assert.ok(helps.every(el => !el.isConnected));
});

test('Ava voice buttons play a shared briefing stream and restore music when a card closes', async t => {
  const players = [];
  const gains = [];
  const voiceRequests = [];
  class Audio {
    currentTime = 0;
    paused = true;
    constructor() { players.push(this); }
    canPlayType(type) { return type === 'audio/ogg; codecs="vorbis"' ? 'probably' : ''; }
    async play() { this.paused = false; }
    pause() { this.paused = true; }
  }
  class AudioContext {
    state = 'running';
    currentTime = 1;
    createGain() {
      const gain = { value: 1, setTargetAtTime(value) { this.value = value; } };
      gains.push(gain);
      return { gain, connect() {} };
    }
    createBiquadFilter() { return { frequency: {}, Q: {}, connect() {} }; }
  }
  const { byClass, intervalClock, destroy } = await mountConsole(t, {
    reduced: true, AudioCtor: Audio, AudioContextCtor: AudioContext,
    audioUrl: '/observatory/static/audio/cygnus-nocturne',
    audioManifest: '/observatory/static/audio/manifest.json',
    fetchFn: async url => {
      if (!url.includes('/audio/xo/')) return { ok: false };
      voiceRequests.push(url);
      return { ok: true, json: async () => ({ schema: 'cygnus.xo_voice/1', clips: [{
        id: 'welcome', envelope: [0.2, 0.8],
      }] }) };
    },
  });
  const click = control => control.dispatchEvent(new Event('click'));
  const [welcome] = byClass('cl-xo-welcome');
  const [voiceButton] = byClass('cl-xo-speak-btn');
  const [portrait] = byClass('cl-xo-portrait');
  const [avatar] = byClass('cl-xo-avatar');
  const [, bgm] = gains;
  const normalGain = bgm.value;
  const initialIntervals = intervalClock.size();
  assert.equal(avatar.src, 'https://offline.test/observatory/static/img/ava-xo-px.png');
  assert.equal(voiceButton.textContent, 'Voice Briefing');
  assert.equal(voiceButton.getAttribute('aria-pressed'), 'false');
  await nextTurn();
  assert.equal(players.length, 0);
  assert.deepEqual(voiceRequests, []);

  click(voiceButton);
  const [briefing] = players;
  const lateEnd = briefing.onended;
  assert.equal(briefing.src, 'https://offline.test/observatory/static/audio/xo/ava-welcome.ogg');
  assert.equal(briefing.paused, false);
  await nextTurn();
  assert.equal(bgm.value, normalGain * 0.53);
  assert.equal(voiceButton.textContent, 'Stop Voice');
  assert.equal(voiceButton.getAttribute('aria-pressed'), 'true');
  assert.equal(portrait.dataset.speaking, 'true');
  briefing.currentTime = 0.1;
  intervalClock.tick(100);
  assert.equal(portrait.style['--cl-xo-level'], '0.8');

  click(byClass('cl-xo-begin')[0]);
  assert.equal(welcome.hidden, true);
  assert.equal(briefing.paused, true);
  assert.equal(bgm.value, normalGain);
  assert.equal(portrait.dataset.speaking, 'false');
  assert.equal(portrait.style['--cl-xo-level'], '0');
  assert.equal(voiceButton.getAttribute('aria-pressed'), 'false');
  assert.equal(intervalClock.size(), initialIntervals);

  const [help] = byClass('cl-xo-help-btn');
  const [popover] = byClass('cl-xo-popover');
  const [panelVoice] = descendants(popover, el => el.hasClass('cl-xo-speak-btn'));
  click(help);
  assert.equal(panelVoice.textContent, 'Voice');
  click(panelVoice);
  await nextTurn();
  const panelClip = players[1];
  assert.match(panelClip.src, /\/audio\/xo\/ava-astrolabe\.ogg$/);
  assert.equal(panelVoice.textContent, 'Stop');
  assert.equal(bgm.value, normalGain * 0.53);
  lateEnd();
  assert.equal(bgm.value, normalGain * 0.53);
  assert.deepEqual(voiceRequests, ['https://offline.test/observatory/static/audio/xo/manifest.json']);
  click(panelVoice);
  assert.equal(panelClip.paused, true);
  assert.equal(bgm.value, normalGain);
  click(panelVoice);
  await nextTurn();
  click(descendants(popover, el => el.hasClass('cl-xo-popover-close'))[0]);
  assert.equal(popover.hidden, true);
  assert.equal(players[2].paused, true);
  assert.equal(panelVoice.getAttribute('aria-pressed'), 'false');
  assert.equal(bgm.value, normalGain);
  destroy();
  assert.equal(intervalClock.size(), 0);
});

test('Ava falls back to browser speech on media rejection and stops stale playback', async () => {
  const clock = fakeClock();
  const players = [];
  const utterances = [];
  const ducks = [];
  const states = [];
  let requests = 0;
  let cancellations = 0;
  const voice = createXoVoice({
    voiceBase: '/static/audio/xo/', audio: { setVoiceDucking: active => ducks.push(active) },
    win: {
      location: new URL('https://offline.test/live/'),
      fetch: async () => { requests++; throw new Error('Unavailable'); },
      setInterval: clock.setIntervalFn, clearInterval: clock.clearIntervalFn,
      Audio: class {
        constructor() { players.push(this); }
        canPlayType() { return ''; }
        async play() {
          if (!this.src.endsWith('ava-inspector.m4a')) throw new Error('Playback rejected');
        }
        pause() { this.paused = true; }
      },
      SpeechSynthesisUtterance: class { constructor(text) { this.text = text; } },
      speechSynthesis: {
        speak(utterance) { utterances.push(utterance); },
        cancel() { cancellations++; },
      },
    },
  });
  voice.speak('welcome', 'Welcome', state => states.push(state));
  voice.speak('cupola', 'ICRS UTC BJD T0 T1 T2 T3 T4 ppm XO 3D 2D.', state => states.push(state));
  await nextTurn();
  assert.equal(requests, 1);
  assert.equal(players.length, 2);
  assert.ok(players.every(player => player.paused && player.src.endsWith('.m4a')));
  assert.equal(utterances.length, 1);
  const [speech] = utterances;
  assert.equal(speech.text, 'I C R S U T C B J D T zero T one T two T three T four parts per million X O three D two D.');
  assert.ok(voice.isSpeaking('cupola'));
  speech.onstart();
  clock.tick(100);
  assert.deepEqual(ducks, [true]);
  assert.equal(states.at(-1).speaking, true);
  assert.ok(states.at(-1).level > 0);
  const lateSpeechEnd = speech.onend;
  voice.speak('inspector', 'Inspect the record', state => states.push(state));
  await nextTurn();
  lateSpeechEnd();
  assert.ok(voice.isSpeaking('inspector'));
  assert.deepEqual(ducks, [true, false, true]);

  const inspector = players[2];
  const lateMediaEnd = inspector.onended;
  inspector.onerror();
  assert.equal(inspector.paused, true);
  assert.deepEqual(states.at(-1), { speaking: false, level: 0 });
  assert.deepEqual(ducks, [true, false, true, false]);
  const fallback = utterances[1];
  fallback.onstart();
  lateMediaEnd();
  assert.ok(voice.isSpeaking('inspector'));
  voice.destroy();
  assert.equal(cancellations, 2);
  assert.equal(voice.isSpeaking('inspector'), false);
  assert.equal(clock.size(), 0);
  assert.deepEqual(ducks, [true, false, true, false, true, false]);
  assert.deepEqual(states.at(-1), { speaking: false, level: 0 });
});

test('Ava rejects cross-origin voice URLs and clip IDs with path separators', async () => {
  const attempts = [];
  const win = {
    location: new URL('https://offline.test/live/'),
    fetch: async url => { attempts.push(url); },
    Audio: class { constructor() { attempts.push('Audio'); } },
  };
  const foreign = createXoVoice({ voiceBase: 'https://elsewhere.test/voice/', win });
  foreign.speak('welcome');
  const local = createXoVoice({ voiceBase: '/voice/', win });
  local.speak('../welcome');
  await nextTurn();
  assert.deepEqual(attempts, []);
  assert.equal(foreign.isSpeaking('welcome'), false);
  assert.equal(local.isSpeaking('../welcome'), false);
});

test('deck help cards are mutually exclusive and dismiss on outside pointerdown without taking focus', async (t) => {
  const { byClass } = await mountConsole(t, { reduced: true });
  const click = control => control.dispatchEvent(new Event('click'));
  click(byClass('cl-xo-begin')[0]);
  const [first, second] = byClass('cl-xo-help-btn');
  const [firstCard, secondCard] = byClass('cl-xo-popover');
  const [outside] = byClass('cl-history-bar');
  click(first);
  assert.equal(firstCard.hidden, false);
  click(second);
  assert.equal(firstCard.hidden, true);
  assert.equal(first.getAttribute('aria-expanded'), 'false');
  assert.equal(secondCard.hidden, false);

  const pointerdown = target => dispatchTargetedEvent(document, target, 'pointerdown', { button: 0 });
  pointerdown(secondCard.firstElementChild);
  pointerdown(second);
  assert.equal(secondCard.hidden, false);
  outside.focus();
  assert.equal(pointerdown(outside).defaultPrevented, false);
  assert.equal(secondCard.hidden, true);
  assert.equal(second.getAttribute('aria-expanded'), 'false');
  assert.ok(document.activeElement === outside);
});

test('Escape dismisses deck help before the open welcome briefing', async (t) => {
  const { byClass } = await mountConsole(t, { reduced: true });
  const [deck] = byClass('cl-console');
  const [welcome] = byClass('cl-xo-welcome');
  const [help] = byClass('cl-xo-help-btn');
  const [popover] = byClass('cl-xo-popover');
  help.dispatchEvent(new Event('click'));
  assert.equal(welcome.hidden, false);
  assert.equal(popover.hidden, false);

  const escape = () => {
    const event = dispatchTargetedEvent(deck, document.activeElement, 'keydown', { key: 'Escape' });
    if (!event.cancelBubble) document.dispatchEvent(event);
    return event;
  };
  assert.equal(escape().defaultPrevented, true);
  assert.equal(popover.hidden, true);
  assert.equal(welcome.hidden, false);
  assert.ok(document.activeElement === help);
  assert.equal(escape().defaultPrevented, true);
  assert.equal(welcome.hidden, true);
});

test('XO welcome briefing opens on every fresh mount even when localStorage records prior dismissal', async (t) => {
  await t.test('first visit dismisses and writes localStorage', async (st) => {
    const first = await mountConsole(st, { reduced: true });
    const [welcome1] = first.byClass('cl-xo-welcome');
    assert.equal(welcome1.hidden, false);
    first.window.localStorage.setItem('cygnus.live.xo.welcomed.v1', '1');
    first.byClass('cl-xo-welcome-close')[0].dispatchEvent(new Event('click'));
    assert.equal(welcome1.hidden, true);
  });
  await t.test('fresh mount still opens welcome briefing', async (st) => {
    const second = await mountConsole(st, { reduced: true });
    const [welcome2] = second.byClass('cl-xo-welcome');
    assert.equal(welcome2.hidden, false);
  });
});

test('signed frame progress controls the astrolabe rim and telemetry readout', async (t) => {
  const { byClass, send } = await mountConsole(t, { reduced: true });
  const [sky] = byClass('cl-sky');
  const plate = sky.firstElementChild;
  const ctx = plate.getContext();
  const arcs = [];
  ctx.arc = (...args) => arcs.push(args);
  t.mock.method(plate, 'getContext', () => ctx);
  await send(1, { processed_targets: 30, target_goal: 100, tier_totals: { T0: 15, T2: 5 } });
  const [track, progress] = arcs.filter(([, , radius]) => radius === 160 * 0.79 - 5 + 13).slice(-2);
  const span = ([, , , start, end]) => end - start;
  assert.ok(Math.abs(span(progress) / span(track) - 0.3) < 1e-9);
  assert.equal(byClass('cl-stat')[0].lastElementChild.textContent, '30 / 100');
});

test('telemetry rocker switches channel and retains separate replay playback controls', async (t) => {
  const { window, byClass, draw, send } = await mountConsole(t);
  await send(1);
  await send(2);
  const [rocker] = byClass('cl-mode-switch');
  const [live, replay] = rocker.children;
  const [play] = byClass('cl-play');
  const click = control => {
    control.dispatchEvent(new Event('click'));
    draw();
  };
  assert.equal(rocker, byClass('cl-badge')[0]);
  assert.equal(rocker.getAttribute('role'), 'group');
  assert.equal(rocker.getAttribute('aria-label'), 'Telemetry channel');
  assert.deepEqual(rocker.children.map(tab => tab.textContent), ['LIVE', 'REPLAY']);
  assert.equal(live.getAttribute('aria-pressed'), 'true');
  assert.equal(play.textContent, '❚❚');
  assert.equal(play.getAttribute('aria-label'), 'Pause replay');
  assert.equal(byClass('cl-badge')[1].textContent, 'FRESH');
  assert.equal(byClass('cl-signature')[0].textContent, '· ED25519');

  click(replay);
  assert.equal(rocker.dataset.mode, 'replay');
  assert.equal(live.getAttribute('aria-pressed'), 'false');
  assert.equal(replay.getAttribute('aria-pressed'), 'true');
  assert.equal(play.textContent, '▶');
  assert.equal(play.getAttribute('aria-label'), 'Play replay');
  assert.equal(parseDeepLink(window.location.hash).mode, 'replay');
  click(play);
  assert.equal(play.textContent, '❚❚');
  assert.equal(rocker.dataset.mode, 'replay');
  click(live);
  assert.equal(rocker.dataset.mode, 'live');
  assert.equal(replay.getAttribute('aria-pressed'), 'false');
  assert.equal(parseDeepLink(window.location.hash).mode, 'live');
});

test('full observatory uses terse idle and target readouts without a target drawer', async (t) => {
  const { byClass, draw, send } = await mountConsole(t);
  draw();
  const [inspector] = byClass('cl-inspector');
  const caption = descendants(inspector, el => el.hasClass('cl-caption'))[0];
  const [picker] = byClass('cl-sky-select');
  const [preview] = byClass('cl-preview');
  assert.equal(byClass('cl-targets').length, 0);
  assert.equal(caption.textContent, 'NO TARGET');
  assert.equal(preview.textContent, '—');
  assert.equal(picker.getAttribute('aria-label'), 'Sky target');
  assert.equal(picker.firstElementChild.textContent, 'TARGET // —');
  assert.equal(byClass('cl-coordinates')[0].textContent, 'ICRS J2015.5');
  const busCaption = byClass('cl-caption').find(el => el.textContent === 'NO ACTIVE WORKERS');
  assert.equal(busCaption.hidden, false);

  const record = { ...target(), name: 'TOI-234.01', tic: 12423815, tier: 'T2', depth_ppm: 800 };
  await send(1, { targets: [record] });
  const [cell] = byClass('cl-punch-cell');
  cell.dispatchEvent(new Event('pointerenter'));
  draw();
  assert.equal(preview.textContent, 'TOI-234.01 · TIC 12423815 · T2');
  assert.equal(caption.textContent, '√δ DISK MODEL');
  cell.dispatchEvent(new Event('click'));
  cell.dispatchEvent(new Event('pointerleave'));
  draw();
  assert.equal(preview.textContent, 'TOI-234.01 · TIC 12423815 · T2');
  await send(2, { targets: [{ ...record, depth_ppm: -17082.8 }] });
  assert.equal(caption.textContent, 'POSITIVE DEPTH REQUIRED');
});

test('resolves a replay hash when its live batch and target arrive in separate frames', async (t) => {
  const { fetchFn } = historyFixture();
  const { byClass, draw, send } = await mountConsole(t, {
    hash: '#run=v7&batch=cycle-2&target=toi-5633-01&mode=replay', fetchFn,
  });
  await waitForArchiveOption(byClass, draw);
  assert.equal(byClass('cl-badge')[0].dataset.mode, 'live');
  await send(1);
  await send(2, { targets: [target('cycle-1')] });
  assert.equal(byClass('cl-badge')[0].dataset.mode, 'live');
  await send(3, { current_cycle: 'cycle-2', targets: [target('cycle-2')] });
  assert.equal(byClass('cl-run')[0].firstElementChild.value, 'v7');
  assert.equal(byClass('cl-badge')[0].dataset.mode, 'replay');
  const cells = byClass('cl-punch-cell');
  assert.equal(cells.find(cell => cell.dataset.key === 'cycle-2/toi-5633-01').getAttribute('aria-pressed'), 'true');
  assert.equal(cells.some(cell => cell.dataset.key === 'cycle-1/toi-5633-01'), false);
  assert.equal(byClass('cl-batch-button').find(button => button.title === 'cycle-2').getAttribute('aria-pressed'), 'true');
  assert.equal(byClass('cl-rail-batch').find(button => button.dataset.key === 'cycle-2').getAttribute('aria-pressed'), 'true');
  assert.equal(byClass('cl-ledger-clear-batch')[0].hidden, false);
});

test('a pending run link makes the matching automatic fallback an explicit archive selection', async (t) => {
  const { url, fetchFn } = historyFixture();
  const manifest = Promise.withResolvers();
  const streamClock = fakeClock();
  const { byClass, connections, draw, send } = await mountConsole(t, {
    hash: '#run=v6', streamClock, fetchFn: path => path === url ? manifest.promise : fetchFn(path),
  });
  connections[0].onerror();
  manifest.resolve(await fetchFn(url));
  await waitForArchiveOption(byClass, draw);
  assert.equal(byClass('cl-badge')[0].dataset.mode, 'replay');
  streamClock.tick(2_000);
  await send(1);
  assert.equal(byClass('cl-run')[0].firstElementChild.value, 'v6');
  assert.equal(byClass('cl-badge')[0].dataset.mode, 'replay');
});

test('a batch-only hash selects its archive while connecting and survives the first live frame', async (t) => {
  const { fetchFn } = historyFixture();
  const { byClass, draw, send } = await mountConsole(t, { hash: '#batch=cycle-b', fetchFn });
  const batchButton = () => byClass('cl-batch-button').find(button => button.title === 'cycle-b');
  await until(() => { draw(); return batchButton()?.getAttribute('aria-pressed') === 'true'; });
  await send(1);
  assert.equal(byClass('cl-badge')[0].dataset.mode, 'replay');
  assert.equal(byClass('cl-run')[0].firstElementChild.value, 'v6');
  assert.equal(batchButton().getAttribute('aria-pressed'), 'true');
});

test('a batch-only hash selects its archive after a verified live frame wins the loading race', async (t) => {
  const { url, fetchFn } = historyFixture();
  const manifest = Promise.withResolvers();
  const { byClass, draw, send } = await mountConsole(t, {
    hash: '#batch=cycle-b', fetchFn: path => path === url ? manifest.promise : fetchFn(path),
  });
  const mode = () => byClass('cl-badge')[0].dataset.mode;
  const run = () => byClass('cl-run')[0].firstElementChild.value;
  await send(1);
  assert.equal(mode(), 'live');
  assert.equal(run(), 'v7');
  manifest.resolve(await fetchFn(url));
  await waitForArchiveOption(byClass, draw);
  await send(2);
  assert.equal(mode(), 'replay');
  assert.equal(run(), 'v6');
  assert.equal(byClass('cl-batch-button').find(button => button.title === 'cycle-b').getAttribute('aria-pressed'), 'true');
});

test('a mode-only replay hash pauses the default archive on its first batch', async (t) => {
  const { url, files, fetchFn } = historyFixture();
  const manifest = JSON.parse(files.get(url));
  manifest.default_run = 'pre-v6';
  files.set(url, JSON.stringify(manifest));
  const { byClass, draw, send } = await mountConsole(t, { hash: '#mode=replay', fetchFn });
  await waitForArchiveOption(byClass, draw);
  await send(1);
  assert.equal(byClass('cl-badge')[0].dataset.mode, 'replay');
  assert.equal(byClass('cl-run')[0].firstElementChild.value, 'pre-v6');
  assert.equal(byClass('cl-batch-button').find(button => button.title === 'cycle-h').getAttribute('aria-pressed'), 'true');
});

test('a batch hash opened after fallback holds the selected archive when the stream returns', async (t) => {
  const { fetchFn } = historyFixture();
  const streamClock = fakeClock();
  const { byClass, connections, draw, send, window } = await mountConsole(t, { fetchFn, streamClock });
  connections[0].onerror();
  await waitForArchiveOption(byClass, draw);
  assert.equal(byClass('cl-badge')[0].dataset.mode, 'replay');
  window.location.hash = '#batch=cycle-a';
  window.dispatchEvent(new Event('hashchange'));
  streamClock.tick(2_000);
  await send(1);
  assert.equal(byClass('cl-badge')[0].dataset.mode, 'replay');
  assert.equal(byClass('cl-run')[0].firstElementChild.value, 'v6');
  assert.equal(byClass('cl-batch-button').find(button => button.title === 'cycle-a').getAttribute('aria-pressed'), 'true');
});

test('the run selector opens an archive while the live stream has no frames', async (t) => {
  const { fetchFn } = historyFixture();
  const { byClass, draw, send } = await mountConsole(t, { fetchFn });
  await waitForArchiveOption(byClass, draw);
  const select = byClass('cl-run')[0].firstElementChild;
  assert.equal(select.value, 'v7');
  assert.ok(!select.disabled);
  select.value = 'pre-v6';
  select.dispatchEvent(new Event('change'));
  await send(1);
  assert.equal(select.value, 'pre-v6');
  assert.equal(byClass('cl-badge')[0].dataset.mode, 'replay');
});

test('resolves a target-only hash after replay history takes more than 15 seconds to load', async (t) => {
  const { url, fetchFn } = historyFixture();
  const history = Promise.withResolvers();
  const { byClass, clock, draw, send } = await mountConsole(t, {
    hash: '#target=toi-cycle-h',
    fetchFn: async path => {
      if (path === url) await history.promise;
      return fetchFn(path);
    },
  });
  clock.tick(16_000);
  await send(1);
  history.resolve();
  await until(() => {
    draw();
    return byClass('cl-run')[0].firstElementChild.value === 'pre-v6';
  });
  const [cell] = byClass('cl-punch-cell');
  assert.equal(cell.dataset.key, 'cycle-h/toi-cycle-h');
  assert.equal(cell.getAttribute('aria-pressed'), 'true');
});

test('starts an unmatched target-only hash timeout after history settles', async (t) => {
  const history = Promise.withResolvers();
  const { byClass, clock, send } = await mountConsole(t, {
    hash: '#target=toi-later', fetchFn: () => history.promise,
  });
  assert.equal(clock.size(), 0);
  clock.tick(16_000);
  history.resolve(new Response(null, { status: 404 }));
  await until(() => clock.delay() === 15_000);
  clock.tick(15_000);
  await send(1, { targets: [target('cycle-1', 'toi-later')] });
  assert.equal(byClass('cl-punch-cell')[0].getAttribute('aria-pressed'), 'false');
});

test('keeps live hashes pending through history rejection and waits for their target', async (t) => {
  const { byClass, draw, send } = await mountConsole(t, {
    hash: '#run=v7&batch=cycle-2&target=toi-5633-01&mode=live',
    fetchFn: async () => { throw new Error('History unavailable'); },
  });
  await nextTurn();
  draw();
  assert.equal(byClass('cl-badge')[0].dataset.mode, 'live');
  await send(1);
  await send(2);
  await send(3, { current_cycle: 'cycle-2', targets: [target('cycle-2')] });
  assert.equal(byClass('cl-badge')[0].dataset.mode, 'live');
  assert.equal(byClass('cl-punch-cell')[0].getAttribute('aria-pressed'), 'true');
});

test('a failed history load leaves the cursor live while the requested run is absent', async (t) => {
  const { byClass, send } = await mountConsole(t, {
    hash: '#run=v6&mode=replay', fetchFn: async () => new Response(null, { status: 404 }),
  });
  await nextTurn();
  await send(1, { targets: [target()] });
  assert.equal(byClass('cl-badge')[0].dataset.mode, 'live');
  assert.equal(byClass('cl-run')[0].firstElementChild.value, 'v7');
  assert.equal(byClass('cl-punch-cell').length, 1);
  await send(2, { run: 'v6' });
  assert.equal(byClass('cl-run')[0].firstElementChild.value, 'v6');
  assert.equal(byClass('cl-badge')[0].dataset.mode, 'replay');
});

test('worker navigation cancels a pending hash and keeps all lanes in the bus and astrolabe', async (t) => {
  const { byClass, draw, paints, send } = await mountConsole(t, {
    hash: '#run=v7&target=toi-later&mode=replay',
  });
  const workers = [worker(), { ...worker(), lane: 2 }];
  await send(1, { workers, targets: [target()] });
  byClass('cl-lane')[0].dispatchEvent(new Event('click'));
  draw();
  assert.deepEqual(byClass('cl-lane').map(lane => lane.getAttribute('aria-pressed')), ['true', 'false']);
  workers[1].stage = 'screen';
  await send(2, { workers, targets: [target('cycle-2', 'toi-later')] });
  assert.equal(byClass('cl-badge')[0].dataset.mode, 'live');
  assert.equal(byClass('cl-punch-cell')[0].getAttribute('aria-pressed'), 'false');
  assert.equal(paints.size, 1, 'The stage change on lane 2 schedules astrolabe animation');
});

test('expires an unmatched live hash after 15 seconds of waiting for its target', async (t) => {
  const { byClass, clock, send } = await mountConsole(t, { hash: '#run=v7&target=toi-later&mode=replay' });
  await send(1);
  assert.equal(clock.delay(), 15_000);
  clock.tick(15_000);
  await send(2, { targets: [target('cycle-2', 'toi-later')] });
  assert.equal(byClass('cl-punch-cell')[0].getAttribute('aria-pressed'), 'false');
  assert.equal(byClass('cl-badge')[0].dataset.mode, 'live');
});

test('expires a pending hash for an absent run after 15 seconds instead of applying late frames', async (t) => {
  const { byClass, clock, send } = await mountConsole(t, { hash: '#run=v7&target=toi-later&mode=replay' });
  assert.equal(clock.delay(), 15_000);
  clock.tick(60_000);
  await send(1, { targets: [target('cycle-1', 'toi-later')] });
  assert.equal(byClass('cl-punch-cell')[0].getAttribute('aria-pressed'), 'false');
  assert.equal(byClass('cl-badge')[0].dataset.mode, 'live');
});

test('history run with the same ID does not consume a mode=live deep link', async (t) => {
  const { fetchFn } = historyFixture();
  const { byClass, draw, send } = await mountConsole(t, {
    fetchFn,
    hash: '#run=v6&batch=cycle-live&target=toi-live&mode=live',
  });
  await waitForArchiveOption(byClass, draw);
  assert.equal(byClass('cl-badge')[0].dataset.mode, 'live');
  assert.equal(byClass('cl-punch-cell').length, 0);
  await send(1, { run: 'v6', current_cycle: 'cycle-live', targets: [target('cycle-live', 'toi-live')] });
  assert.equal(byClass('cl-badge')[0].dataset.mode, 'live');
  assert.equal(byClass('cl-punch-cell')[0].getAttribute('aria-pressed'), 'true');
  const select = byClass('cl-run')[0].firstElementChild;
  assert.equal(select.value, 'v6:live');
  select.value = 'v6';
  select.dispatchEvent(new Event('change'));
  draw();
  assert.equal(byClass('cl-badge')[0].dataset.mode, 'replay');
  assert.equal(byClass('cl-punch-cell').length, 3);
});

test('compact offline history previews follow the recovered live stream and use the current mode in cell URLs', async (t) => {
  const { fetchFn } = historyFixture();
  const streamClock = fakeClock();
  const { byClass, connections, draw, send } = await mountConsole(t, { compact: true, fetchFn, streamClock });
  assert.equal(connections.length, 1);
  assert.equal(byClass('cl-backdrop').length, 0);
  connections[0].onerror();
  await until(() => { draw(); return byClass('cl-punch-cell').length === 3; });
  const link = () => parseDeepLink(new URL(byClass('cl-punch-cell')[0].href).hash);
  assert.deepEqual(link(), { run: 'v6', batch: 'cycle-a', target: 'toi-cycle-a', mode: 'replay' });
  streamClock.tick(2_000);
  await send(1, { targets: [target()] });
  assert.deepEqual(link(), { run: 'v7', batch: 'cycle-1', target: 'toi-5633-01', mode: 'live' });
  await send(2, { targets: [target('cycle-2')] });
  assert.equal(link().batch, 'cycle-2');
  assert.equal(connections.length, 2);
  assert.equal(connections[1].closed, false);
});

test('compact history loading after the first signed frame keeps the strip live', async (t) => {
  const { url, fetchFn } = historyFixture();
  const manifest = Promise.withResolvers();
  const { byClass, draw, paints, send } = await mountConsole(t, {
    compact: true, fetchFn: path => path === url ? manifest.promise : fetchFn(path),
  });
  await send(1, { targets: [target()] });
  manifest.resolve(await fetchFn(url));
  await until(() => paints.size > 0);
  draw();
  assert.equal(byClass('cl-punch-cell').length, 1);
  assert.equal(parseDeepLink(new URL(byClass('cl-punch-cell')[0].href).hash).mode, 'live');
});

test('a compact preview selection keeps the selected history visible when live frames arrive', async (t) => {
  const { fetchFn } = historyFixture();
  const streamClock = fakeClock();
  const { byClass, connections, draw, send } = await mountConsole(t, { compact: true, fullUrl: null, fetchFn, streamClock });
  connections[0].onerror();
  await until(() => { draw(); return byClass('cl-punch-cell').length === 3; });
  byClass('cl-punch-cell')[0].dispatchEvent(new Event('click'));
  streamClock.tick(2_000);
  await send(1, { targets: [target()] });
  assert.equal(byClass('cl-punch-cell').length, 3);
  assert.equal(byClass('cl-punch-cell')[0].getAttribute('aria-pressed'), 'true');
});

test('history rejection and queued UI notifications schedule no paint after destroy', async (t) => {
  const history = Promise.withResolvers();
  const { byClass, destroy, paints, resize } = await mountConsole(t, { fetchFn: () => history.promise });
  const scroller = byClass('cl-card-scroll')[0];
  const note = byClass('cl-caption')[0];
  assert.equal(paints.size, 1);
  destroy();
  scroller.dispatchEvent(new Event('scroll'));
  resize();
  history.reject(new Error('History unavailable'));
  await nextTurn();
  assert.equal(paints.size, 0);
  assert.equal(note.hidden, true);
});

test('the observatory paints static control changes in reduced motion and resumes on visibility', async (t) => {
  const { byClass, draw, paints, destroy, intervalClock } = await mountConsole(t, { reduced: true });
  draw();
  assert.equal(paints.size, 0);
  const radarMode = descendants(byClass('cl-hero-deck')[0], el => el.textContent === '2D RADAR')[0];
  const globeMode = descendants(byClass('cl-hero-deck')[0], el => el.textContent === '3D GLOBE')[0];
  const transitMode = descendants(byClass('cl-inspector')[0], el => el.textContent === 'HYBRID')[0];
  globeMode.dispatchEvent(new Event('click'));
  transitMode.dispatchEvent(new Event('click'));
  draw();
  assert.equal(globeMode.textContent, '3D GLOBE');
  assert.equal(globeMode.getAttribute('aria-pressed'), 'true');
  assert.equal(radarMode.getAttribute('aria-pressed'), 'false');
  assert.equal(transitMode.textContent, 'ASCII 3D');
  assert.equal(paints.size, 0);

  document.hidden = true;
  document.dispatchEvent(new Event('visibilitychange'));
  intervalClock.tick(1000);
  assert.equal(paints.size, 0);
  document.hidden = false;
  document.dispatchEvent(new Event('visibilitychange'));
  assert.equal(paints.size, 1);
  destroy();
  assert.equal(paints.size, 0);
  assert.equal(intervalClock.size(), 0);
});

test('full observatory opens live while history loads and punches live batch counts when target rows are absent', async (t) => {
  const { fetchFn } = historyFixture();
  const { byClass, draw, send } = await mountConsole(t, { fetchFn });
  await waitForArchiveOption(byClass, draw);
  assert.equal(byClass('cl-badge')[0].dataset.mode, 'live');
  assert.equal(byClass('cl-run')[0].firstElementChild.value, 'v7');
  await send(1, {
    n_batches: 1,
    processed_targets: 5,
    tier_totals: { T0: 4, T2: 1 },
    current_cycle: 'sweep-1000-v7-b02',
    recent_batches: [{
      cycle: 'sweep-1000-v7-b01',
      finished_utc: '2026-11-28T12:15:00Z',
      counts: { T0: 4, T2: 1 },
      elapsed_s: 210,
    }],
    workers: [worker()],
    targets: [],
  });
  draw();
  assert.equal(byClass('cl-badge')[0].dataset.mode, 'live');
  assert.equal(byClass('cl-run')[0].firstElementChild.value, 'v7');
  assert.deepEqual(byClass('cl-batch-button').map(b => b.textContent), ['01', '02']);
  assert.deepEqual(byClass('cl-punch-summary').map(c => c.dataset.outcome), ['T2', 'T0', 'T0', 'T0', 'T0']);
});

test('unchanged heartbeats refresh liveness without incrementing frameCount or stats.accepted, and selecting a recent batch holds the cursor', async (t) => {
  const { engine, clock, connections } = harness(t, { streamUrl: 'https://live.example.test/events' });
  engine.start();
  const send = (body) => connections[0].onmessage({ data: envelope(body, { schema: 'cygnus.live_frame/3' }) });
  const base = {
    expected_interval_s: 2,
    processed_targets: 5,
    n_batches: 1,
    tier_totals: { T0: 4, T2: 1 },
    current_cycle: 'sweep-1000-v7-b02',
    recent_batches: [batch('sweep-1000-v7-b01')],
    workers: [{ lane: 0, target: null, stage: 'deliver', ra_deg: null, dec_deg: null }],
  };
  send(frame(1420, { ...base, utc: utc(NOW) }));
  await until(() => engine.getState().stats.accepted === 1);
  assert.equal(engine.getState().frameCount, 1);
  assert.deepEqual(engine.getState().runStats, {
    frameSeq: 1420, totalFrames: 1420, bufferedFrames: 1, verifiedTotal: 1420, sessionVerified: 1, dropped: 0,
  });

  clock.tick(2000);
  send(frame(1421, { ...base, utc: utc(NOW + 2000) }));
  await until(() => engine.getState().lastVerifiedUtc === new Date(NOW + 2000).toISOString());
  assert.equal(engine.getState().connState, 'FRESH');
  assert.equal(engine.getState().frameCount, 1);
  assert.equal(engine.getState().stats.accepted, 1);
  assert.deepEqual(engine.getState().runStats, {
    frameSeq: 1421, totalFrames: 1421, bufferedFrames: 1, verifiedTotal: 1421, sessionVerified: 1, dropped: 0,
  });

  engine.selectBatch('sweep-1000-v7-b01');
  assert.equal(engine.getState().cursorMode, 'PAUSED');
  assert.equal(engine.getState().activeBatch, 'sweep-1000-v7-b01');

  clock.tick(2000);
  send(frame(1422, {
    ...base,
    kind: 'delta',
    processed_targets: 10,
    n_batches: 2,
    current_cycle: 'sweep-1000-v7-b03',
    utc: utc(NOW + 4000),
  }));
  await until(() => engine.getState().stats.accepted === 2);
  assert.equal(engine.getState().frameCount, 2);
  assert.equal(engine.getState().cursorMode, 'PAUSED');
  assert.equal(engine.getState().activeBatch, 'sweep-1000-v7-b01');
  assert.deepEqual(engine.getState().runStats, {
    frameSeq: 1420, totalFrames: 1422, bufferedFrames: 2, verifiedTotal: 1422, sessionVerified: 2, dropped: 0,
  });

  send(frame(12, { ...base, run: 'v8', utc: utc(NOW + 4000) }));
  await until(() => engine.getState().stats.accepted === 3);
  engine.goLive();
  assert.equal(engine.getState().activeRun, 'v8');
  assert.equal(engine.getState().runStats.totalFrames, 12);
  engine.selectRun('v7');
  assert.equal(engine.getState().runStats.totalFrames, 1422);
  send(frame(1421, { ...base, utc: utc(NOW + 4000) }));
  await until(() => engine.getState().runStats.dropped === 1);
  assert.equal(engine.getState().runStats.verifiedTotal, 1422);
});

test('toolbar and verification totals show signed run counts, buffered scrubs, and verified archives', async (t) => {
  const { fetchFn } = historyFixture();
  const { byClass, connections, draw, send } = await mountConsole(t, { fetchFn, reduced: true });
  const [readout] = byClass('cl-frame');
  const slider = byClass('cl-track')[0].lastElementChild;
  const cell = byClass('cl-stat').find(el => el.firstElementChild.textContent === 'VERIFIED / DROPPED');
  const counts = cell.lastElementChild;
  const assertReadout = (label, max) => {
    assert.equal(readout.textContent, label);
    assert.equal(slider.getAttribute('aria-valuetext'), label);
    assert.equal(slider.max, max);
  };
  const assertCounts = (visible, text) => {
    assert.equal(counts.firstElementChild.textContent, visible);
    assert.equal(counts.lastElementChild.textContent, text);
    assert.equal(counts.title, text);
  };
  await waitForArchiveOption(byClass, draw);

  const base = {
    processed_targets: 20, n_batches: 1, tier_totals: { T0: 20 },
    current_cycle: 'sweep-1000-v7-b09', recent_batches: [batch('sweep-1000-v7-b09')],
  };
  await send(1420, base);
  assertReadout('FRAME 1,420 / 1,420', '0');
  assertCounts('1,420 / 0', '1,420 verified across run · 1 this session · 0 dropped');
  await send(1421, base);
  assertReadout('FRAME 1,421 / 1,421', '0');
  assertCounts('1,421 / 0', '1,421 verified across run · 1 this session · 0 dropped');

  await send(1422, { ...base, processed_targets: 21 });
  slider.value = '0';
  slider.dispatchEvent(new Event('input'));
  slider.dispatchEvent(new Event('change'));
  draw();
  assertReadout('FRAME 1,420 / 1,422', '1');
  assertCounts('1,422 / 0', '1,422 verified across run · 2 this session · 0 dropped');

  connections[0].send(envelope(frame(1422, { ...base, utc: utc(Date.now()) })), 'duplicate');
  await until(() => {
    draw();
    return counts.title.endsWith('· 1 dropped');
  });
  assertCounts('1,422 / 1', '1,422 verified across run · 2 this session · 1 dropped');
  const select = byClass('cl-run')[0].firstElementChild;
  select.value = 'v6';
  select.dispatchEvent(new Event('change'));
  draw();
  assertReadout('FRAME 1 / 3', '2');
  assertCounts('3 / 0', '3 verified across run · 3 archived batches · 0 dropped');
  byClass('cl-history-bar')[0].dispatchEvent(new Event('click'));
  assert.equal(byClass('cl-history-point').length, 3);
  assert.match(byClass('cl-history-summary')[0].textContent, /3 \/ 3 · 100%$/);
});

test('computes findings/hr and 24h, 7d, and project rollups from verified batches and history', async (t) => {
  const { fetchFn } = historyFixture();
  const { byClass, draw, send } = await mountConsole(t, { fetchFn });
  await waitForArchiveOption(byClass, draw);
  const nowMs = Date.now();
  const fmtUtc = (ms) => new Date(ms).toISOString().replace(/\.\d{3}Z$/, 'Z');
  const recentUtc = fmtUtc(nowMs - 60_000);
  const twoDaysAgoUtc = fmtUtc(nowMs - 2 * 86_400_000);
  await send(1, {
    utc: recentUtc,
    processed_targets: 10,
    n_batches: 2,
    tier_totals: { T0: 7, T2: 3 },
    current_cycle: 'sweep-1000-v7-b03',
    recent_batches: [
      {
        cycle: 'sweep-1000-v7-b01',
        finished_utc: twoDaysAgoUtc,
        counts: { T0: 3, T2: 2 },
        elapsed_s: 1800,
      },
      {
        cycle: 'sweep-1000-v7-b02',
        finished_utc: recentUtc,
        counts: { T0: 4, T2: 1 },
        elapsed_s: 1800,
      },
    ],
    workers: [],
    targets: [],
  });
  draw();
  const values = byClass('cl-cadence-value').map(el => el.textContent);
  assert.equal(values[0], '3.0/hr');
  assert.equal(values[1], '1 · 5 tgt');
  assert.match(values[2], /^3 · (?:10|14) tgt$/);
  assert.equal(values[3], '7 · 14 tgt');
});

test('accumulates verified live target coordinates across recent batches while preserving summary cells for older batches', async (t) => {
  const { byClass, draw, send } = await mountConsole(t);
  await send(1, {
    processed_targets: 10,
    n_batches: 2,
    tier_totals: { T0: 8, T2: 2 },
    current_cycle: 'sweep-1000-v7-b02',
    recent_batches: [
      { cycle: 'sweep-1000-v7-b01', finished_utc: UTC, counts: { T0: 1, T2: 1 }, elapsed_s: 300 },
      { cycle: 'sweep-1000-v7-b02', finished_utc: UTC, counts: { T2: 1 }, elapsed_s: 300 },
    ],
    targets: [target('sweep-1000-v7-b02', 'toi-b02-01')],
  });
  await send(2, {
    processed_targets: 15,
    n_batches: 3,
    tier_totals: { T0: 12, T2: 3 },
    current_cycle: 'sweep-1000-v7-b03',
    recent_batches: [
      { cycle: 'sweep-1000-v7-b01', finished_utc: UTC, counts: { T0: 1, T2: 1 }, elapsed_s: 300 },
      { cycle: 'sweep-1000-v7-b02', finished_utc: UTC, counts: { T2: 1 }, elapsed_s: 300 },
      { cycle: 'sweep-1000-v7-b03', finished_utc: UTC, counts: { T2: 1 }, elapsed_s: 300 },
    ],
    targets: [target('sweep-1000-v7-b03', 'toi-b03-01')],
  });
  draw();
  assert.equal(byClass('cl-punch-summary').length, 2);
  assert.equal(byClass('cl-punch-cell').length, 2);
  const choices = byClass('cl-sky-select')[0].children[1];
  // In LIVE mode, all accumulated verified targets remain visible on the radar
  assert.equal(choices.children.length, 2);
  // Clicking a specific batch header holds on that batch and filters the radar to it
  byClass('cl-batch-button')[1].dispatchEvent(new Event('click'));
  draw();
  assert.equal(choices.children.length, 1);
});

test('formats Colab shard headers as C1/C2, fills remaining cells in partial named batches, keeps radar populated during in-progress cycle, and clarifies Ductus Sidereus', async (t) => {
  const { byClass, draw, send } = await mountConsole(t);
  await send(1, {
    processed_targets: 25,
    n_batches: 2,
    tier_totals: { T0: 19, T1: 1, T2: 4, closed: 1 },
    current_cycle: 'sweep-1000-v7-b15',
    recent_batches: [
      { cycle: 'sweep-1000-v7-b14', finished_utc: UTC, counts: { T0: 4, T2: 1 }, elapsed_s: 300 },
      { cycle: 'sweep-1000-v7-b102', finished_utc: UTC, counts: { T0: 15, T1: 1, T2: 3, closed: 1 }, elapsed_s: 730 },
    ],
    targets: [
      { ...target('sweep-1000-v7-b102', 'toi-7200-01'), tier: 'T0', disposition: null },
      { ...target('sweep-1000-v7-b102', 'toi-7485-01'), tier: 'T0', disposition: null },
    ],
    workers: [
      { lane: 0, target: null, stage: 'deliver', ra_deg: null, dec_deg: null },
      { lane: 1, target: 'TOI-427.01', stage: 'screen', ra_deg: 64.657, dec_deg: -17.42 },
    ],
  });
  draw();
  // Cloud shard 14 -> '14', Colab shard 102 -> 'C2', in-progress Cloud 15 -> '15'
  assert.deepEqual(byClass('cl-batch-button').map(b => b.textContent), ['14', 'C2', '15']);
  assert.equal(byClass('cl-batch-button')[1].dataset.shard, 'colab');
  // b14 (5 summary) + b102 (2 named + 18 summary = 20 total) => 25 marked cells total, zero unmarked
  assert.equal(byClass('cl-punch-cell').length, 2);
  assert.equal(byClass('cl-punch-summary').length, 23);
  // Radar keeps both b102 verified targets visible even while current_cycle is in-progress b15
  assert.equal(byClass('cl-sky-select')[0].children[1].children.length, 2);
  // Ductus Sidereus explains active lanes with stage detail and coordinates
  const lanes = byClass('cl-lane-label');
  assert.equal(lanes[0].children[0].textContent, 'L00 · DELIVER');
  assert.match(lanes[0].children[1].textContent, /capsule/i);
  assert.equal(lanes[1].children[0].textContent, 'L01 · SCREEN');
  assert.match(lanes[1].children[1].textContent, /TOI-427\.01.*64\.7°.*-17\.4°/);
});

test('Tabula Stellarum shares pipeline, outcome, batch and target filters across its views', async (t) => {
  const {byClass, draw, send, window} = await mountConsole(t, {reduced: true});
  const sweep = 'sweep-1000-v7-b25';
  const colab = 'sweep-1000-v7-b170';
  const recovery = 't1-recovery-v7-b16';
  const triage19 = 't2-triage-v7-b19';
  const triage20 = 't2-triage-v7-b20';
  const click = control => {
    control.dispatchEvent(new Event('click'));
    draw();
  };
  const input = (control, value, type = 'input') => {
    control.value = value;
    control.dispatchEvent(new Event(type));
    draw();
  };
  const make = (cycle, id, tier, disposition, depth_ppm, tmag) => ({
    ...target(cycle, `toi-${id}-01`), name: `TOI-${id}.01`, tic: id * 100, tier, disposition, depth_ppm, tmag,
  });
  const rows = () => byClass('cl-ledger-row');
  const names = () => rows().map(row => row.firstElementChild.textContent);
  const segment = key => byClass('cl-outcome-segment').find(control => control.dataset.key === key);
  const chip = key => byClass('cl-outcome-chip').find(control => control.dataset.key === key);
  const rail = () => byClass('cl-rail-batch');
  const modelData = [
    make(sweep, 25, 'T0', null, 5_000, 14),
    make(colab, 70, 'T3', null, 200, 12),
    make(recovery, 16, 'T2', null, 1200, 9),
    make(triage19, 191, 'T2', 't2_held_inconclusive', 650, 10),
    make(triage19, 192, 'closed', 'closed_gap_artifact', 100, 13),
    make(triage20, 201, 'T2', 't2_archival_ceiling', 800, 12),
    make(triage20, 202, 'T2', 't2_archival_ceiling', 600, 8),
    make(triage20, 203, 'closed', 'closed_scattered_light', 920, null),
    make(triage20, 204, 'closed', 'closed_nonpositive_depth', -20, 13),
    make(triage20, 205, 'closed', 'closed_known_ephemeris', 40, 13),
  ];
  await send(1, {
    current_cycle: triage20,
    recent_batches: [
      {...batch(sweep), counts: {T0: 1}}, {...batch(colab), counts: {T3: 1}},
      {...batch(recovery), counts: {T2: 1}}, {...batch(triage19), counts: {T2: 1, closed: 1}},
      {...batch(triage20), counts: {T2: 2, closed: 3}},
    ].map((entry, index) => ({...entry, finished_utc: utc(NOW + index * 1000)})),
    targets: modelData.slice(0, 5),
  });
  await send(2, {current_cycle: triage20, recent_batches: [], targets: modelData.slice(5)});
  const [deck] = byClass('cl-ledger-deck');
  const [scroll] = byClass('cl-card-scroll');
  const layer = scroll.parentElement.firstElementChild;
  const canvasReads = t.mock.method(layer, 'getBoundingClientRect');
  const [ledger, matrix] = byClass('cl-punch-view')[0].children;
  assert.deepEqual([ledger.textContent, matrix.textContent], ['LEDGER', 'MATRIX']);
  assert.equal(ledger.getAttribute('aria-pressed'), 'true');
  assert.equal(deck.hidden, false);
  assert.equal(scroll.hidden, true);
  assert.equal(layer.hidden, true);
  scroll.dispatchEvent(new Event('scroll'));
  draw();
  assert.equal(canvasReads.mock.callCount(), 0);
  assert.equal(rail()[1].getAttribute('aria-pressed'), 'true');
  click(rail()[0]);
  assert.equal(byClass('cl-punch-cell').length, rows().length);
  assert.deepEqual(rail().slice(1).map(control => control.firstElementChild.firstElementChild.textContent),
    ['T20', 'T19', 'R16', 'C70', '25']);
  assert.equal(rail()[0].textContent, 'ALL BATCHES');
  assert.match(rail()[1].firstElementChild.textContent, /◈0◆2×3/);
  assert.equal(rail()[1].lastElementChild.children[0].style['--cl-share'], 2);
  assert.equal(names()[0], 'TOI-70.01');
  assert.deepEqual(byClass('cl-outcome-segment').map(control => control.dataset.key), ['T3', 'T2', 'closed', 'T0']);

  const [all, triage, r1, sweepTab] = byClass('cl-pipeline-tabs')[0].children;
  assert.deepEqual([all, triage, r1, sweepTab].map(control => control.textContent),
    ['ALL', 'T2 TRIAGE', 'R1 RECOVERY', 'SWEEP']);
  click(triage);
  assert.equal(triage.getAttribute('aria-pressed'), 'true');
  assert.deepEqual(rail().map(control => control.dataset.key), ['', triage20, triage19]);
  assert.equal(rows().length, 7);
  assert.deepEqual(byClass('cl-outcome-segment').map(control => control.dataset.key), [
    't2_archival_ceiling', 't2_held_inconclusive', 'closed_gap_artifact', 'closed_scattered_light',
    'closed_nonpositive_depth', 'other_closed',
  ]);
  const ceiling = segment('t2_archival_ceiling');
  assert.match(ceiling.title, /2 · 28\.6%$/);
  assert.equal(ceiling.style['--cl-share'], 2);
  click(ceiling);
  assert.deepEqual(names(), ['TOI-201.01', 'TOI-202.01']);
  assert.equal(chip('t2_archival_ceiling').getAttribute('aria-pressed'), 'true');
  assert.deepEqual(byClass('cl-batch-button').map(control => control.textContent), ['TR20']);
  click(chip('closed_gap_artifact'));
  assert.deepEqual(names(), ['TOI-192.01']);
  assert.equal(segment('closed_gap_artifact').getAttribute('aria-pressed'), 'true');
  click(chip('closed_gap_artifact'));

  const [search] = byClass('cl-ledger-search');
  const [sort] = byClass('cl-ledger-sort');
  const [batchRail] = byClass('cl-batch-rail');
  assert.ok(dispatchTargetedEvent(batchRail, rail()[0], 'keydown', {key: 'ArrowDown'}).defaultPrevented);
  assert.equal(document.activeElement, rail()[1]);
  click(rail()[2]);
  assert.equal(rail()[2].getAttribute('aria-pressed'), 'true');
  assert.equal(parseDeepLink(window.location.hash).batch, triage19);
  assert.match(search.getAttribute('aria-label'), /in T19$/);
  assert.deepEqual(names(), ['TOI-191.01', 'TOI-192.01']);
  input(search, 'TIC 20200 archival');
  assert.deepEqual(names(), []);
  click(rail()[0]);
  assert.equal(rail()[0].getAttribute('aria-pressed'), 'true');
  assert.equal(triage.getAttribute('aria-pressed'), 'true');
  assert.match(search.getAttribute('aria-label'), /in T2 TRIAGE$/);
  assert.deepEqual(names(), ['TOI-202.01']);
  input(search, 'T20');
  assert.equal(rows().length, 5);
  input(search, '');
  input(sort, 'depth', 'change');
  assert.equal(names()[0], 'TOI-203.01');
  assert.equal(rows()[0].children[4].lastElementChild.style['--cl-depth'], '100%');
  input(sort, 'tmag', 'change');
  assert.equal(names()[0], 'TOI-202.01');
  assert.equal(names().at(-1), 'TOI-203.01');
  input(sort, 'priority', 'change');
  assert.deepEqual(names().slice(0, 3), ['TOI-201.01', 'TOI-202.01', 'TOI-191.01']);

  click(rail()[1]);
  const [first, second] = rows();
  assert.ok(dispatchTargetedEvent(first.parentElement, first, 'keydown', {key: 'ArrowDown'}).defaultPrevented);
  assert.equal(document.activeElement, second);
  second.dispatchEvent(new Event('pointerenter'));
  draw();
  const [source] = byClass('cl-target-source');
  assert.equal(source.dataset.selection, 'hover');
  click(second);
  assert.equal(second.getAttribute('aria-selected'), 'true');
  assert.equal(second.hasClass('is-selected'), true);
  assert.equal(first.getAttribute('aria-selected'), 'false');
  assert.equal(source.dataset.selection, 'pinned');
  assert.equal(byClass('cl-inspector-title-row')[0].firstElementChild.textContent, 'TOI-202.01');
  const pinnedCell = byClass('cl-punch-cell').find(control => control.getAttribute('aria-pressed') === 'true');
  click(matrix);
  assert.equal(matrix.getAttribute('aria-pressed'), 'true');
  assert.equal(deck.hidden, true);
  assert.equal(scroll.hidden, false);
  assert.equal(layer.hidden, false);
  assert.ok(canvasReads.mock.callCount() > 0);
  assert.equal(byClass('cl-punch-cell').find(control => control.getAttribute('aria-pressed') === 'true'), pinnedCell);
  assert.deepEqual(byClass('cl-batch-button').map(control => control.textContent), ['TR20']);
  click(ledger);
  assert.equal(rail()[1].getAttribute('aria-pressed'), 'true');
  assert.equal(second.getAttribute('aria-selected'), 'true');
  assert.equal(source.dataset.selection, 'pinned');

  const [hideT0] = byClass('cl-ledger-hide-t0');
  click(all);
  click(hideT0);
  assert.equal(hideT0.getAttribute('aria-pressed'), 'true');
  assert.equal(names().includes('TOI-25.01'), false);
  assert.equal(byClass('cl-punch-cell').some(cell => cell.dataset.outcome === 'T0'), false);
  click(sweepTab);
  assert.deepEqual(names(), ['TOI-70.01']);
  assert.deepEqual(byClass('cl-outcome-segment').map(control => control.dataset.key), ['T3', 'T0']);
  click(r1);
  assert.deepEqual(names(), ['TOI-16.01']);
  click(byClass('cl-tier-filters')[0].children.find(control => control.getAttribute('data-tier') === 'T2'));
  assert.deepEqual(names(), []);
  assert.equal(byClass('cl-punch-cell').length, 0);
});

test('Analytics repaints a Matrix batch revealed by clearing filters without scrolling', async (t) => {
  const {byClass, draw, send} = await mountConsole(t, {reduced: true});
  const click = control => { control.dispatchEvent(new Event('click')); draw(); };
  click(byClass('cl-xo-begin')[0]);
  const first = 'sweep-1000-v7-b01';
  const second = 't2-triage-v7-b02';
  await send(1, {
    current_cycle: second,
    recent_batches: [batch(first), {...batch(second), finished_utc: utc(NOW + 1000)}],
    targets: [{...target(first), disposition: null}, target(second, 'toi-2345-01')],
  });
  click(byClass('cl-punch-view')[0].lastElementChild);
  click(byClass('cl-pipeline-tabs')[0].children[1]);
  assert.deepEqual(byClass('cl-batch-button').map(header => header.parentElement.dataset.key), [second]);

  const [scroll] = byClass('cl-card-scroll');
  const layer = scroll.parentElement.firstElementChild;
  const rect = Element.prototype.getBoundingClientRect;
  t.mock.method(Element.prototype, 'getBoundingClientRect', function () {
    const bounds = rect.call(this);
    return this.hasClass('cl-punch-cell') ? {...bounds, top: 24, bottom: 48} : bounds;
  });
  const ctx = layer.getContext();
  const paints = t.mock.method(ctx, 'fillText');
  t.mock.method(layer, 'getContext', () => ctx);
  click(byClass('cl-analytics-open')[0]);
  const [chart] = byClass('cl-analytics-canvas');
  dispatchTargetedEvent(chart, chart, 'keydown', {key: 'Enter'});
  const header = byClass('cl-batch-button').find(control => control.title === first);
  assert.equal(document.activeElement, header);
  assert.deepEqual([scroll.scrollLeft, scroll.scrollTop], [0, 0]);
  draw();
  const glyph = header.parentElement.lastElementChild.firstElementChild.textContent;
  assert.ok(paints.mock.calls.some(({arguments: [text]}) => text === glyph));
  assert.equal(header.getAttribute('aria-pressed'), 'true');

  const diagrams = readFileSync(new URL('../../src/cygnus/publish/static/cygnus-live-diagrams.js', import.meta.url), 'utf8');
  assert.match(diagrams, /if \(!findHeader\(\)\) \{\s*ledger\.resetFilters\(\);\s*update\(view\.model, false\);\s*view\.requestPaint\(\);/);
});

test('Tabula Stellarum returns to All when an archive run has no batches for the selected pipeline', async (t) => {
  const {byClass, draw, engine, send} = await mountConsole(t, {
    reduced: true, fetchFn: historyFixture().fetchFn, streamClock: fakeClock(),
  });
  await waitForArchiveOption(byClass, draw);
  const select = byClass('cl-run')[0].firstElementChild;
  const [all, triage] = byClass('cl-pipeline-tabs')[0].children;
  const cycle = 't2-triage-v7-b01';
  await send(1, {current_cycle: cycle, recent_batches: [batch(cycle)], targets: [target(cycle)]});

  for (const run of ['v6', 'pre-v6']) {
    select.value = 'v7';
    select.dispatchEvent(new Event('change'));
    draw();
    triage.dispatchEvent(new Event('click'));
    draw();
    assert.equal(triage.getAttribute('aria-pressed'), 'true');
    select.value = run;
    select.dispatchEvent(new Event('change'));
    if (run === 'pre-v6') engine.selectBatch(null);
    draw();
    assert.equal(all.getAttribute('aria-pressed'), 'true');
    assert.ok(byClass('cl-ledger-row').length > 0);
    assert.ok(byClass('cl-batch-button').length > 0);
    assert.ok(byClass('cl-outcome-chip').length > 0);
  }
});

test('Ledger and Matrix synchronize batch selection and clearing with the engine, URL and Astrolabe', async (t) => {
  const {byClass, draw, engine, send, window} = await mountConsole(t, {reduced: true, streamClock: fakeClock()});
  const click = control => { control.dispatchEvent(new Event('click')); draw(); };
  const sweep = 'sweep-1000-v7-b01';
  const triage = 't2-triage-v7-b02';
  const row = (cycle, slug) => ({...target(cycle, slug), disposition: null});
  await send(1, {
    current_cycle: sweep, recent_batches: [batch(sweep), batch(triage)],
    targets: [row(sweep, 'toi-100-01'), row(triage, 'toi-200-01')],
  });
  await send(2, {current_cycle: '', recent_batches: []});

  const [all, triageTab, , sweepTab] = byClass('cl-pipeline-tabs')[0].children;
  const rail = cycle => byClass('cl-rail-batch').find(control => control.dataset.key === (cycle ?? ''));
  const [clear] = byClass('cl-ledger-clear-batch');
  const assertBatch = cycle => {
    assert.equal(engine.getSnapshot().activeBatch, cycle);
    assert.equal(parseDeepLink(window.location.hash).batch ?? null, cycle);
    assert.equal(rail(cycle).getAttribute('aria-pressed'), 'true');
    assert.equal(clear.hidden, cycle === null);
    const active = byClass('cl-batch-button').filter(header => header.getAttribute('aria-pressed') === 'true');
    assert.deepEqual(active.map(header => header.parentElement.dataset.key), cycle ? [cycle] : []);
    assert.equal(byClass('cl-sky-select')[0].lastElementChild.children.length, cycle ? 1 : 2);
    assert.equal(byClass('cl-ledger-row').length, cycle ? 1 : 2);
  };

  click(rail(sweep));
  assertBatch(sweep);
  click(byClass('cl-ledger-row')[0]);
  assert.equal(parseDeepLink(window.location.hash).target, 'toi-100-01');
  // Switching to Matrix and toggling the pinned batch off (or selecting another batch) clears the stale pin and URL.
  click(byClass('cl-punch-view')[0].lastElementChild);
  click(byClass('cl-batch-button').find(header => header.parentElement.dataset.key === sweep));
  assertBatch(null);
  assert.equal(parseDeepLink(window.location.hash).target, null);
  click(byClass('cl-batch-button').find(header => header.parentElement.dataset.key === sweep));
  click(byClass('cl-punch-cell').find(cell => cell.dataset.key === `${sweep}/toi-100-01`));
  assert.equal(parseDeepLink(window.location.hash).target, 'toi-100-01');
  click(byClass('cl-batch-button').find(header => header.parentElement.dataset.key === triage));
  assertBatch(triage);
  assert.equal(parseDeepLink(window.location.hash).target, null);
  click(clear);
  assertBatch(null);

  click(sweepTab);
  engine.selectBatch(triage);
  draw();
  assert.equal(all.getAttribute('aria-pressed'), 'true');
  assert.equal(rail(triage).getAttribute('aria-pressed'), 'true');
  assert.equal(triageTab.getAttribute('aria-pressed'), 'false');
  click(byClass('cl-mode-switch')[0].firstElementChild);
  assertBatch(null);
});

test('Outcome chips cap summary counts to materialized Matrix cells', async (t) => {
  const {byClass, draw, send} = await mountConsole(t, {reduced: true});
  await send(1, {
    current_cycle: 'cycle-1',
    recent_batches: [{...batch('cycle-1'), counts: {T2: 1000, T0: 1}}],
    targets: [],
  });
  draw();
  assert.equal(byClass('cl-outcome-chip').find(chip => chip.dataset.key === 'T0'), undefined);
  assert.equal(byClass('cl-outcome-chip').find(chip => chip.dataset.key === 'T2')?.textContent, 'T2 1,000');
});

test('T0 outcome controls and Hide T0 keep the Ledger and Matrix filters compatible', async (t) => {
  const {byClass, draw, send} = await mountConsole(t, {reduced: true});
  const click = control => { control.dispatchEvent(new Event('click')); draw(); };
  await send(1, {targets: [
    {...target('cycle-1', 'baseline'), tier: 'T0', disposition: null},
    {...target(), disposition: null},
  ]});
  const [hide] = byClass('cl-ledger-hide-t0');
  const segment = byClass('cl-outcome-segment').find(control => control.dataset.key === 'T0');
  const chip = byClass('cl-outcome-chip').find(control => control.dataset.key === 'T0');
  const outcomes = () => byClass('cl-ledger-row').map(row => row.dataset.outcome);
  click(hide);
  assert.deepEqual(outcomes(), ['T2']);
  click(segment);
  assert.equal(hide.getAttribute('aria-pressed'), 'false');
  assert.equal(chip.getAttribute('aria-pressed'), 'true');
  assert.deepEqual(outcomes(), ['T0']);
  click(hide);
  assert.equal(segment.getAttribute('aria-pressed'), 'false');
  assert.equal(chip.getAttribute('aria-pressed'), 'false');
  assert.deepEqual(outcomes(), ['T2']);
  click(chip);
  assert.equal(hide.getAttribute('aria-pressed'), 'false');
  assert.deepEqual(byClass('cl-punch-cell').map(cell => cell.dataset.outcome), ['T0']);
});

test('Astrolabe tier changes update named and summary counts in the Ledger and batch rail', async (t) => {
  const {byClass, draw, send} = await mountConsole(t, {reduced: true});
  const click = control => { control.dispatchEvent(new Event('click')); draw(); };
  await send(1, {
    recent_batches: [{...batch('cycle-1'), counts: {T0: 3, T2: 2}}],
    targets: [
      {...target('cycle-1', 'baseline'), tier: 'T0', disposition: null},
      {...target(), disposition: null},
    ],
  });
  const tiers = byClass('cl-tier-filters')[0].children;
  const [all, t0] = tiers;
  const chip = key => byClass('cl-outcome-chip').find(control => control.dataset.key === key);
  const batchControl = byClass('cl-rail-batch')[1];
  click(chip('T0'));
  assert.equal(chip('T0').getAttribute('aria-pressed'), 'true');
  click(t0);
  assert.deepEqual(byClass('cl-outcome-chip').map(control => control.textContent), ['T2 2']);
  assert.deepEqual(byClass('cl-outcome-segment').map(control => control.style['--cl-share']), [2]);
  assert.deepEqual(batchControl.lastElementChild.children.map(bar => bar.getAttribute('data-outcome')), ['T2']);
  assert.match(batchControl.title, /T0 0/);
  click(chip('T2'));
  assert.deepEqual(byClass('cl-ledger-row').map(row => row.dataset.outcome), ['T2']);
  assert.deepEqual(byClass('cl-punch-summary').map(cell => cell.dataset.outcome), ['T2']);
  click(all);
  assert.equal(chip('T0').textContent, 'T0 3');
  assert.match(batchControl.title, /T0 3/);
});

test('Tabula Stellarum keeps interleaved Cloud and Colab columns in place during selection', async (t) => {
  const { byClass, draw, send } = await mountConsole(t, { reduced: true });
  const cycles = ['09', '10', '101', '11', '12', '102', '13', '14', '15'].map(id => `sweep-1000-v7-b${id}`);
  const completed = cycles.slice(0, 6).map((cycle, index) => ({
    ...batch(cycle), finished_utc: utc(NOW + index * 1000), counts: { T2: 2 },
  }));
  const targets = cycles.slice(0, -1).map(cycle => target(cycle, `toi-${cycle}`));
  await send(1, {
    current_cycle: cycles.at(-1), workers: [worker()], recent_batches: completed.reverse(),
  });
  await send(2, { current_cycle: cycles.at(-1), recent_batches: [], targets: targets.slice(0, 4) });
  await send(3, { current_cycle: cycles.at(-1), recent_batches: [], targets: targets.slice(4) });
  byClass('cl-punch-view')[0].lastElementChild.dispatchEvent(new Event('click'));
  draw();
  const headers = byClass('cl-batch-button');
  const labels = ['09', '10', 'C1', '11', '12', 'C2', '13', '14', '15'];
  assert.deepEqual(headers.map(header => header.textContent), labels);
  const { scroll, grid, columnWidth, writes } = punchCardViewport(t, byClass);
  const insert = t.mock.method(grid, 'insertBefore');

  for (const [index, header] of headers.entries()) {
    const column = header.parentNode;
    scroll.scrollLeft = Math.max(0, 3 + (index + 1) * columnWidth - scroll.clientWidth - .75);
    scroll.dispatchEvent(new Event('scroll'));
    writes.length = 0;
    const left = header.getBoundingClientRect().left;
    for (const control of [header, ...column.lastElementChild.children, header]) {
      const pressed = control !== header || header.getAttribute('aria-pressed') !== 'true';
      punchCardClick(grid, control);
      draw();
      assert.equal(control.getAttribute('aria-pressed'), String(pressed));
      assert.deepEqual(byClass('cl-batch-button').map(button => button.textContent), labels);
      assert.equal(grid.children[index].firstElementChild, header);
      assert.equal(header.getBoundingClientRect().left, left);
      assert.deepEqual(writes, []);
    }
  }
  assert.equal(insert.mock.callCount(), 0);

  scroll.scrollLeft = 0;
  writes.length = 0;
  assert.equal(dispatchTargetedEvent(grid, headers[3], 'keydown', { key: 'ArrowRight' }).defaultPrevented, true);
  assert.equal(document.activeElement, headers[4]);
  assert.deepEqual(writes.map(([axis]) => axis), ['scrollLeft']);
  assert.ok(scroll.scrollLeft > 1);
});

test('Tabula Stellarum keeps the sticky seam still through hover, pointer focus and arrow focus', async (t) => {
  const { byClass, draw, send, paints, window } = await mountConsole(t, { reduced: true });
  const namedBatch = 'sweep-1000-v7-b09';
  const summaryBatch = 'sweep-1000-v7-b101';
  const name = 'TOI-5633.01 with a long public display name for the narrow punch card';
  await send(1, {
    current_cycle: namedBatch,
    recent_batches: [batch(namedBatch), { ...batch(summaryBatch), counts: { T0: 8 } }],
    targets: [{ ...target(namedBatch), name }],
  });
  byClass('cl-punch-view')[0].lastElementChild.dispatchEvent(new Event('click'));
  draw();
  const [header, summaryHeader] = byClass('cl-batch-button');
  const [cell] = byClass('cl-punch-cell');
  const [summary] = byClass('cl-punch-summary');
  const [preview] = byClass('cl-preview');
  const { scroll, grid, layer, writes } = punchCardViewport(t, byClass);
  const ctx = layer.getContext();
  const clips = t.mock.method(ctx, 'rect');
  t.mock.method(layer, 'getContext', () => ctx);
  window.devicePixelRatio = 1.25;
  scroll.scrollTop = .75;
  writes.length = 0;
  byClass('cl-mode-switch')[0].lastElementChild.dispatchEvent(new Event('click'));
  draw();
  assert.equal(preview.textContent, '—');
  const seam = header.getBoundingClientRect().bottom;
  assert.equal(seam - cell.getBoundingClientRect().top, .75);
  const reads = scroll.getBoundingClientRect.mock;
  const geometryReads = reads.callCount();

  for (let input = 0; input < 8; input += 1) {
    cell.dispatchEvent(new Event('pointerenter'));
    draw();
    assert.ok(preview.textContent.startsWith(name));
    assert.equal(preview.title, preview.textContent);
    cell.dispatchEvent(new Event('pointerleave'));
    header.dispatchEvent(new Event('pointerenter'));
    draw();
    assert.equal(preview.textContent, '—');
    assert.deepEqual(writes, []);
  }
  assert.equal(reads.callCount(), geometryReads);

  for (const [head, row] of [[header, cell], [summaryHeader, summary]]) {
    for (const control of [head, row, head, row]) {
      punchCardClick(grid, control);
      draw();
      assert.equal(scroll.scrollTop, .75);
      assert.equal(head.getBoundingClientRect().bottom, seam);
      assert.deepEqual(writes, []);
    }
    assert.equal(dispatchTargetedEvent(grid, row, 'keydown', { key: 'ArrowUp' }).defaultPrevented, true);
    assert.equal(document.activeElement, head);
    assert.equal(dispatchTargetedEvent(grid, head, 'keydown', { key: 'ArrowDown' }).defaultPrevented, true);
    assert.equal(document.activeElement, row);
    draw();
    assert.deepEqual(writes, []);
  }

  scroll.scrollTop = 4;
  writes.length = 0;
  const beforeScroll = reads.callCount();
  scroll.dispatchEvent(new Event('scroll'));
  scroll.dispatchEvent(new Event('scroll'));
  assert.equal(reads.callCount(), beforeScroll);
  assert.equal(paints.size, 1);
  draw();
  assert.equal(reads.callCount(), beforeScroll + 1);
  const [, clipTop] = clips.mock.calls.at(-1).arguments;
  const layerBounds = layer.getBoundingClientRect();
  const sy = layer.height / layerBounds.height;
  assert.equal(clipTop, Math.ceil((seam - layerBounds.top) * sy) / sy);
  assert.deepEqual(writes, []);

  scroll.scrollTop = 2;
  scroll.scrollLeft = 7;
  writes.length = 0;
  punchCardClick(grid, cell);
  draw();
  assert.equal(scroll.scrollTop, 2);
  assert.equal(scroll.scrollLeft, 7);
  assert.deepEqual(writes, []);

  // Unpinning and externally reselecting the same clipped cell before the next paint still reveals it.
  const [follow] = byClass('cl-follow');
  const nextBtn = byClass('cl-step')[0].lastElementChild;
  assert.ok(follow && nextBtn);
  follow.dispatchEvent(new Event('click'));
  nextBtn.dispatchEvent(new Event('click'));
  draw();
  assert.equal(scroll.scrollTop, 0);
  assert.equal(scroll.scrollLeft, 3);

  scroll.scrollTop = 4;
  scroll.scrollLeft = 0;
  writes.length = 0;
  dispatchTargetedEvent(grid, summaryHeader, 'keydown', { key: 'ArrowDown' });
  assert.equal(document.activeElement, summary);
  assert.deepEqual(writes, [['scrollTop', 0]]);
});

test('Tabula Stellarum remeasures its clip and canvas when DPR changes between paints', async (t) => {
  const { byClass, draw, send, window, intervalClock } = await mountConsole(t, { reduced: true });
  window.devicePixelRatio = 1.25;
  await send(1);
  byClass('cl-punch-view')[0].lastElementChild.dispatchEvent(new Event('click'));
  draw();
  const { scroll, layer } = punchCardViewport(t, byClass);
  const [header] = byClass('cl-batch-button');
  const ctx = layer.getContext();
  const clips = t.mock.method(ctx, 'rect');
  const transforms = t.mock.method(ctx, 'setTransform');
  t.mock.method(layer, 'getContext', () => ctx);
  const bounds = layer.getBoundingClientRect();
  const seam = header.getBoundingClientRect().bottom - bounds.top;
  scroll.dispatchEvent(new Event('scroll'));
  draw();
  const reads = layer.getBoundingClientRect.mock;
  const initialReads = reads.callCount();
  const initialClipTop = clips.mock.calls.at(-1).arguments[1];

  window.devicePixelRatio = 3;
  intervalClock.tick(1000);
  draw();
  assert.equal(reads.callCount(), initialReads + 1);
  assert.deepEqual([layer.width, layer.height], [bounds.width * 2, bounds.height * 2]);
  assert.deepEqual(transforms.mock.calls.at(-1).arguments, [2, 0, 0, 2, 0, 0]);
  const clipTop = clips.mock.calls.at(-1).arguments[1];
  assert.equal(clipTop, Math.ceil(seam * 2) / 2);
  assert.notEqual(clipTop, initialClipTop);

  window.devicePixelRatio = 4;
  intervalClock.tick(1000);
  draw();
  assert.equal(reads.callCount(), initialReads + 1);
});

test('Tabula Stellarum reserves fixed preview and sticky header dimensions in the stylesheet', () => {
  const css = readFileSync(new URL('../../src/cygnus/publish/static/cygnus-live.css', import.meta.url), 'utf8');
  const preview = css.match(/^\.cl-preview\s*\{([^}]+)\}/m)[1];
  assert.match(preview, /block-size: 1\.5em;/);
  assert.match(preview, /line-height: 1\.5;/);
  assert.match(preview, /white-space: nowrap;/);
  assert.match(preview, /text-overflow: ellipsis;/);
  const scroll = css.match(/^\.cl-card-scroll\s*\{([^}]+)\}/m)[1];
  assert.match(scroll, /padding: 0 3px 3px;/);
  assert.match(scroll, /scroll-padding-top: var\(--cl-cell-height\);/);
  const controls = css.match(/^\.cl-console \.cl-punch-cell,.*\.cl-batch-button\s*\{([^}]+)\}/m)[1];
  assert.match(controls, /box-sizing: border-box;/);
  assert.match(controls, /height: var\(--cl-cell-height\);/);
  const header = css.match(/^\.cl-console \.cl-batch-button\s*\{([^}]+)\}/m)[1];
  assert.match(header, /position: sticky;/);
  assert.match(header, /top: 0;/);
  assert.match(header, /z-index: 2;/);
});

test('epoch-ms seq watermarks from live_stream serve are not displayed as frame or verification counts', async (t) => {
  const { byClass, draw, send } = await mountConsole(t, { reduced: true });
  await send(1_795_958_606_233, {
    processed_targets: 480,
    tier_totals: { T0: 480 },
    current_cycle: 'sweep-1000-v7-b24',
    n_batches: 24,
    recent_batches: [batch('sweep-1000-v7-b24')],
  });
  draw();
  const [readout] = byClass('cl-frame');
  assert.equal(readout.textContent, 'FRAME 24 / 24');
  const cell = byClass('cl-stat').find(el => el.firstElementChild.textContent === 'VERIFIED / DROPPED');
  assert.equal(cell.lastElementChild.firstElementChild.textContent, '24 / 0');
});

test('Sphaera Caelestis exposes segmented 2D/3D switch, container wheel zoom in both modes, and RESET', async (t) => {
  const { byClass, draw } = await mountConsole(t, { reduced: true });
  draw();
  const [sky] = byClass('cl-sky');
  const [modeSwitch] = byClass('cl-sky-mode-switch');
  const [radarBtn, globeBtn] = modeSwitch.children;
  const [zoomGroup] = byClass('cl-sky-zoom');
  const [zoomOutBtn, zoomInBtn, resetBtn] = zoomGroup.children;
  const [hint] = byClass('cl-sky-hint');

  assert.equal(radarBtn.textContent, '2D RADAR');
  assert.equal(globeBtn.textContent, '3D GLOBE');
  assert.equal(radarBtn.getAttribute('aria-pressed'), 'true');
  assert.equal(globeBtn.getAttribute('aria-pressed'), 'false');
  assert.equal(zoomOutBtn.disabled, true);
  assert.equal(resetBtn.textContent, 'RESET');

  // Wheel zoom inside container in 2D Radar mode prevents page scroll and zooms in
  let prevented = false;
  const wheelIn = new Event('wheel');
  wheelIn.deltaY = -120;
  wheelIn.preventDefault = () => { prevented = true; };
  sky.dispatchEvent(wheelIn);
  draw();
  assert.equal(prevented, true);
  assert.equal(zoomOutBtn.disabled, false);
  assert.match(hint.textContent, /× · Scroll to zoom · Drag to rotate/);

  // Switch to 3D Globe and zoom further via + button and wheel
  globeBtn.dispatchEvent(new Event('click'));
  zoomInBtn.dispatchEvent(new Event('click'));
  draw();
  assert.equal(modeSwitch.dataset.view, 'globe');
  assert.equal(globeBtn.getAttribute('aria-pressed'), 'true');
  assert.equal(radarBtn.getAttribute('aria-pressed'), 'false');
  assert.match(hint.textContent, /× · Scroll to zoom · Drag to orbit/);

  // Reset restores 1.0x zoom cleanly
  resetBtn.dispatchEvent(new Event('click'));
  draw();
  assert.equal(zoomOutBtn.disabled, true);
  assert.equal(hint.textContent, 'Scroll to zoom · Drag to orbit');
});

test('Organon Sonorum synthesizer and EQ controls sit below Sphaera Caelestis and Ko-fi badge occupies top-right toolbar', async (t) => {
  const manifest = new URL('../../src/cygnus/publish/static/audio/manifest.json', import.meta.url);
  const catalogue = JSON.parse(readFileSync(manifest, 'utf8'));
  const { byClass, draw } = await mountConsole(t, {
    reduced: true, audioManifest: '/static/audio/manifest.json',
    fetchFn: async url => new URL(url).pathname === '/static/audio/manifest.json'
      ? new Response(JSON.stringify(catalogue)) : new Response(null, { status: 404 }),
  });
  const [select] = byClass('cl-track-select');
  await until(() => !select.hidden);
  draw();

  // Left hero column stacks Sphaera Caelestis directly above Organon Sonorum (above Sweep Telemetry).
  const [heroLeft] = byClass('cl-hero-left');
  assert.equal(heroLeft.children.length, 2);
  assert.equal(heroLeft.children[0].firstElementChild.firstElementChild.textContent, 'Sphaera Caelestis');
  assert.equal(heroLeft.children[1].firstElementChild.firstElementChild.textContent, 'Organon Sonorum');

  // Top-right toolbar health area holds the Ko-fi badge and no longer holds audio controls.
  const [health] = byClass('cl-health');
  assert.equal(descendants(health, el => el.hasClass('cl-audio-toggle')).length, 0);
  assert.equal(descendants(health, el => el.hasClass('cl-track-select')).length, 0);
  const [kofi] = descendants(health, el => el.hasClass('cl-kofi-link'));
  assert.equal(kofi.getAttribute('href'), 'https://ko-fi.com/O5O5YFZ0W');
  assert.equal(kofi.getAttribute('target'), '_blank');
  assert.match(kofi.textContent, /KO-FI · SUPPORT/);
  const [kofiIcon] = descendants(kofi, el => el.tag === 'img');
  assert.match(kofiIcon.getAttribute('src'), /^data:image\/svg\+xml,/);

  // Compact Organon Sonorum uses an EQ preset dropdown with no sliders or DJ mix toggles.
  const [synthPanel] = byClass('cl-synth');
  assert.equal(descendants(synthPanel, el => el.tag === 'input' && el.getAttribute('type') === 'range').length, 0);
  assert.equal(descendants(synthPanel, el => el.hasClass('cl-mix-switch')).length, 0);
  const [eqSelect] = byClass('cl-eq-select');
  assert.equal(descendants(eqSelect, el => el.tag === 'option').length, 6);
  eqSelect.value = 'warm';
  eqSelect.dispatchEvent(new Event('change'));
  assert.equal(eqSelect.value, 'warm');
  const [radioBtn] = byClass('cl-radio-toggle');
  assert.equal(radioBtn.getAttribute('aria-pressed'), 'true');
  radioBtn.dispatchEvent(new Event('click'));
  assert.equal(radioBtn.getAttribute('aria-pressed'), 'false');
});




