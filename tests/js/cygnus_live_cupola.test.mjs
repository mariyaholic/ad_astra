import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import {
  bvToRgb, createCupolaState, cupolaMarkers, icrsToUnitVector, loadSkyCatalogue, parseSkyCatalogue,
} from '../../src/cygnus/publish/static/cygnus-live-cupola.js';

test('Cupola preserves batch identities and treats active scans as separate markers', () => {
  const target = { slug: 'toi-427-01', name: 'TOI-427.01', ra_deg: 64, dec_deg: -17 };
  const cloud = { ...target, batch: 'sweep-1000-v7-b14' };
  const colab = { ...target, batch: 'sweep-1000-v7-b102' };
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
  assert.ok(camera.getState().fov < 95 && camera.getState().fov > 18);
  camera.step(0, true);
  assert.equal(camera.getState().raDeg, 5);
  assert.ok(camera.getState().decDeg > -90 && camera.getState().decDeg < -89);
  assert.equal(camera.getState().fov, 18);
  camera.flyTo(NaN, 0);
  camera.setFov(Infinity);
  assert.equal(camera.step(1), false);
  camera.reset();
  camera.step(0, true);
  assert.deepEqual(camera.getState(), createCupolaState().getState());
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
