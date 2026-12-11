import assert from 'node:assert/strict';
import test from 'node:test';
import {
  WIKI_SECTIONS, createObservatoryWiki, filterWikiEntries,
} from '../../src/cygnus/publish/static/cygnus-live-wiki.js';
import {
  buildBreakdownBars, buildTierFlows, buildTierSeries, computeZoomRange, createAnalyticsModal,
} from '../../src/cygnus/publish/static/cygnus-live-analytics.js';

const TIERS = ['T0', 'T1', 'T2', 'T3', 'closed', 'incomplete'];
const utc = day => `2026-11-${String(day).padStart(2, '0')}T12:00:00Z`;
const batch = (cycle, day, counts, elapsed_s = 1800, extra = {}) =>
  ({ cycle, finished_utc: utc(day), counts, elapsed_s, ...extra });
const sweep = batch('sweep-1000-b2', 1, { T0: 8, T1: 5, T2: 3, closed: 2, incomplete: 1 });
const colab = batch('sweep-1000-b104', 3, { T0: 4, T1: 1, T2: 1, incomplete: 2 });
const r1 = batch('t1-recovery-b1', 4, { T0: 1, T2: 2, T3: 1, closed: 1, T1: 1, incomplete: 3 });
const triage = batch('t2-triage-b1', 7, { T3: 2, closed: 2, T2: 1, incomplete: 2 }, 3600);
const batches = [triage, colab, r1, sweep];
const totals = { T0: 13, T1: 1, T2: 2, T3: 3, closed: 5, incomplete: 3 };
const knownMove = { batch: r1.cycle, from_tier: 'T1', to_tier: 'T2', disposition: null, utc: utc(4) };
const prfMove = { batch: triage.cycle, from_tier: 'T2', to_tier: 'closed', disposition: 'closed_prf_blend', utc: utc(7) };

function link(graph, source, target) {
  return graph.links.find(row => row.source === source && row.target === target)?.count ?? 0;
}

function assertConserved(graph) {
  for (const { id, stage, count, percent } of graph.nodes) {
    const incoming = graph.links.filter(row => row.target === id).reduce((total, row) => total + row.count, 0);
    const outgoing = graph.links.filter(row => row.source === id).reduce((total, row) => total + row.count, 0);
    assert.ok(count >= 0 && percent >= 0 && percent <= 100, id);
    assert.equal(incoming, stage === 0 ? 0 : count, `incoming to ${id}`);
    assert.equal(outgoing, stage === 3 ? 0 : count, `outgoing from ${id}`);
  }
  assert.ok(graph.links.every(row => Number.isInteger(row.count) && row.count > 0 && row.percent > 0));
  assert.equal(graph.nodes[0].count, graph.recorded);
}

test('field guide covers all sections, tiers, panels, glossary entries, and publication links', () => {
  assert.deepEqual(WIKI_SECTIONS.map(section => section.id), ['tiers', 'instruments', 'glossary', 'pipeline']);
  assert.deepEqual(WIKI_SECTIONS.map(section => section.entries.length), [9, 6, 10, 5]);
  const entries = filterWikiEntries('');
  assert.equal(entries.length, 30);
  assert.equal(new Set(entries.map(entry => entry.id)).size, entries.length);
  assert.equal(entries.filter(entry => entry.sectionId === 'tiers').length, 9);
  assert.match(entries.find(entry => entry.id === 'flux').description, /1 ppt = 1,000 ppm = 0\.1%.*sqrt\(depth\) × R_star/);
  assert.match(entries.find(entry => entry.id === 'coordinates').description, /Gaia DR3 uses J2016\.0/);
  assert.match(entries.find(entry => entry.id === 'null').description, /0\/N.*1\/N/);
  assert.match(entries.find(entry => entry.id === 'prf').description, /UPDATED_2\.0.*9×9/);
  assert.match(entries.find(entry => entry.id === 'signature').description, /Ed25519.*pinned public key/);
});

test('field guide search folds case and accents, matches terms across fields, and scopes by section', () => {
  assert.deepEqual(filterWikiEntries('    LóMb-scargle   ', 'tiers').map(entry => entry.id), ['triage']);
  assert.deepEqual(filterWikiEntries(' BJD_TDB UTC ', 'glossary').map(entry => entry.id), ['time']);
  assert.deepEqual(filterWikiEntries('T2→T3 GATE', 'pipeline').map(entry => entry.id), ['follow-up']);
  assert.deepEqual(filterWikiEntries('Field Guide unknown'), []);
  assert.deepEqual(filterWikiEntries('', 'missing'), []);
  assert.ok(filterWikiEntries('pixel').some(entry => entry.sectionId === 'glossary'));
  assert.ok(filterWikiEntries('pixel').some(entry => entry.sectionId === 'tiers'));
  const [first] = filterWikiEntries('');
  first.description = 'edited result';
  assert.notEqual(filterWikiEntries('')[0].description, first.description);
});

test('tier series sorts signed batches and applies follow-up transfers without changing screened totals', () => {
  const points = buildTierSeries(batches);
  assert.deepEqual(points.map(point => point.cycle), [sweep.cycle, colab.cycle, r1.cycle, triage.cycle]);
  assert.deepEqual(points.map(point => point.index), [0, 1, 2, 3]);
  assert.deepEqual(points.map(point => point.hostKind), ['cloud', 'colab', 'cloud', 'cloud']);
  assert.deepEqual(points.map(point => point.laneKind), ['sweep', 'sweep', 't1_recovery', 't2_triage']);
  assert.deepEqual(points.map(point => point.deltaTotal), [18, 6, 0, 0]);
  assert.equal(points[0].utc, utc(1));
  assert.equal(points[0].ms, Date.parse(utc(1)));
  assert.equal(points[0].elapsed_s, 1800);
  assert.equal(points[0].findingsRateHr, 16);
  assert.equal(points[2].counts.incomplete, 3);
  assert.equal(points[2].cumulative.incomplete, 3);
  assert.deepEqual(points[3].cumulative, { ...totals, total: 24 });
});

test('tier series caps transfers and keeps held T2 and deferred T1 in their existing tiers', () => {
  const one = batch('sweep-1000-b1', 1, { T1: 1, T2: 1 }, 0);
  const capped = buildTierSeries([
    batch('t2-triage-b1', 1, { T3: 1, T2: 10, closed: 99 }),
    batch('t1-recovery-b1', 1, { T2: 1, closed: 4, T1: 5 }),
    one,
  ]);
  assert.equal(capped[0].findingsRateHr, null);
  assert.deepEqual(capped[2].cumulative, { T0: 0, T1: 0, T2: 0, T3: 1, closed: 1, incomplete: 0, total: 2 });
  const held = buildTierSeries([one, batch('t1-recovery-b1', 2, { T1: 1 }), batch('t2-triage-b1', 2, { T2: 1 })]);
  assert.deepEqual(held[2].cumulative, held[0].cumulative);
});

test('series filters completion windows and lanes after computing cumulative totals', () => {
  const older = batch('sweep-1000-b1', 1, { T1: 2 });
  const recent = batch('t1-recovery-b1', 14, { T2: 1 });
  const boundary = batch('sweep-1000-b7', 13, { T0: 1 });
  const rows = [recent, older, boundary, batch('sweep-1000-b4', 7, { T2: 1 })];
  assert.deepEqual(buildTierSeries(rows, { window: '24H' }).map(row => row.index), [2, 3]);
  assert.deepEqual(buildTierSeries(rows, { window: '7D' }).map(row => row.index), [1, 2, 3]);
  const [recovery] = buildTierSeries(rows, { window: '24h', laneFilter: 't1_recovery' });
  assert.equal(recovery.cumulative.T1, 1);
  assert.equal(recovery.cumulative.T2, 2);
  assert.equal(recovery.cumulative.total, 4);
  assert.deepEqual(buildTierSeries(rows, { laneFilter: 't2_triage' }), []);
});

test('series deduplicates run/cycle, ignores invalid timestamps, and accepts history aliases', () => {
  const rows = buildTierSeries([
    batch('sweep-1000-b2', 1, { T0: 99 }, 10, { run: 'a' }),
    batch('sweep-1000-b2', 2, { T0: 1, T1: -10, unknown: 50 }, 10, { run: 'a' }),
    { run: 'b', cycle: 'sweep-1000-b2', finishedUtc: utc(2), elapsedS: 8, hostKind: 'Colab', counts: { T0: 1 } },
    batch('sweep-1000-b10', 2, { T0: 1 }),
    { cycle: 'invalid-date', finished_utc: 'pending', counts: { T0: 100 } },
    null,
  ]);
  assert.deepEqual(rows.map(({ cycle, run }) => [cycle, run]), [
    ['sweep-1000-b2', 'a'], ['sweep-1000-b2', 'b'], ['sweep-1000-b10', ''],
  ]);
  assert.equal(rows[0].counts.T1, 0);
  assert.equal(rows[1].hostKind, 'colab');
  assert.equal(rows[2].cumulative.total, 3);
  assert.deepEqual(buildTierSeries(), []);
});

test('tier flow conserves screened, intermediate, and final balances including recovery-to-triage', () => {
  const targets = [{
    tic: 42, slug: 'toi-42', tier: 'closed', batch: triage.cycle, transitions: [knownMove, prfMove],
  }];
  const graph = buildTierFlows({ batches, targets, totals });
  assertConserved(graph);
  assert.equal(graph.screened, 24);
  assert.equal(graph.recorded, 27);
  assert.equal(link(graph, 'screened', 'incomplete'), 3);
  assert.equal(link(graph, 'T1', 'r1_recovery'), 5);
  assert.equal(link(graph, 'r1_recovery', 'final_T0'), 1);
  assert.equal(link(graph, 'r1_recovery', 't2_triage'), 1);
  assert.equal(link(graph, 'T2', 't2_triage'), 4);
  assert.equal(link(graph, 't2_triage', 'final_T3'), 2);
  assert.equal(link(graph, 't2_triage', 'final_closed'), 2);
  assert.equal(link(graph, 't2_triage', 'held'), 1);
  for (const [tier, count] of Object.entries(totals)) {
    const final = graph.nodes.find(node => node.id === `final_${tier}`).count;
    assert.equal(final + (tier === 'T2' ? link(graph, 't2_triage', 'held') : 0), count);
  }
  assert.deepEqual(buildTierFlows({ batches, targets, totals }), graph);
});

test('tier flow uses authoritative aggregates with partial history and caps inconsistent results', () => {
  const snapshot = {
    batches: [triage],
    totals: { T0: 4, T1: 0, T2: 1, T3: 1, closed: 1, incomplete: 2 },
    tierFlows: { t1_to_t0: 2, t1_to_t2: 1, t1_to_t3: 20, t2_to_t3: 80, t2_to_closed: 90, t2_held: 1 },
  };
  const graph = buildTierFlows(snapshot);
  assertConserved(graph);
  assert.equal(graph.screened, 7);
  assert.equal(link(graph, 'screened', 'T1'), 3);
  assert.equal(link(graph, 'r1_recovery', 'final_T0'), 2);
  assert.equal(link(graph, 'r1_recovery', 'final_T3'), 0);
  assert.equal(link(graph, 't2_triage', 'final_T3'), 1);
  assert.equal(link(graph, 't2_triage', 'final_closed'), 1);
  assert.equal(link(graph, 't2_triage', 'held'), 1);
  assertConserved(buildTierFlows());
  assert.deepEqual(buildTierFlows().links, []);
});

test('tier flow counts named retries once and fills batch-only outcomes without inferring a second sweep', () => {
  const rows = [
    batch('sweep-1000-b1', 1, { T1: 3 }),
    batch('t1-recovery-b1', 2, { T2: 1 }),
    batch('t1-recovery-b2', 3, { T3: 2 }),
  ];
  const targets = [
    { tic: 4, slug: 'tic-4', batch: rows[0].cycle, tier: 'T1' },
    { tic: 4, slug: 'tic-4', batch: rows[1].cycle, tier: 'T2' },
    { slug: 'tic-4', batch: rows[2].cycle, tier: 'T3' },
  ];
  const graph = buildTierFlows({ batches: rows, targets });
  assertConserved(graph);
  assert.equal(graph.screened, 3);
  assert.equal(link(graph, 'T1', 'r1_recovery'), 2);
  assert.equal(link(graph, 'r1_recovery', 'final_T3'), 2);
  assert.equal(link(graph, 'r1_recovery', 'final_T2'), 0);
  assert.equal(link(graph, 'T1', 'final_T1'), 1);
});

test('aggregate-only and target-only graphs retain recoveries, promotions, and explicit zeroes', () => {
  const graph = buildTierFlows({ tierFlows: { t1_to_t2: 2, t2_to_t3: 1, t2_held: 1 } });
  assertConserved(graph);
  assert.equal(graph.screened, 2);
  assert.equal(link(graph, 'r1_recovery', 't2_triage'), 2);
  assert.equal(link(graph, 't2_triage', 'final_T3'), 1);
  assert.equal(link(graph, 't2_triage', 'held'), 1);
  const targets = [{ tier: 'T3', tic: 1, batch: triage.cycle, prior_tier: 'T2' }];
  assert.equal(link(buildTierFlows({ targets }), 't2_triage', 'final_T3'), 1);
  assert.equal(link(buildTierFlows({ targets, tierFlows: { t2_to_t3: 0 } }), 't2_triage', 'final_T3'), 0);
});

test('flow conservation holds for small exhaustive input populations and conflicting aggregates', () => {
  for (let t1 = 0; t1 < 5; t1 += 1) {
    for (let t2 = 0; t2 < 5; t2 += 1) {
      for (let moved = 0; moved < 5; moved += 1) {
        const batchRows = [batch('sweep-b1', 1, { T1: t1, T2: t2 }), r1, triage];
        const tierFlows = { t1_to_t2: moved, t2_to_t3: moved, t2_held: moved + 1 };
        assertConserved(buildTierFlows({ batches: batchRows, tierFlows }));
        const result = buildTierFlows({ batches: batchRows, tierFlows, totals: { T1: t1, T2: t2, T3: moved } });
        assertConserved(result);
        assert.equal(result.screened, t1 + t2 + moved);
      }
    }
  }
});

test('breakdowns combine authoritative tier counts, deduplicated dispositions, and lane workload', () => {
  const data = buildBreakdownBars({
    batches,
    tierTotals: totals,
    targets: [
      { tic: 42, tier: 'T2', batch: sweep.cycle, disposition: 'preliminary' },
      { tic: 42, tier: 'closed', batch: triage.cycle, disposition: 'closed_prf_blend' },
      { tic: 43, tier: 'T3', batch: triage.cycle, disposition: 'promoted_t3' },
      { tic: 44, tier: 'closed', batch: triage.cycle, disposition: 'CLOSED_SCATTERED_LIGHT' },
    ],
    tierFlows: { dispositions: { prf_blend: 3, promoted_t3: 1, archival_ceiling: 2, negative: -1 } },
  });
  assert.deepEqual(data.tiers.map(row => row.id), TIERS);
  assert.deepEqual(data.tiers.map(row => row.count), Object.values(totals));
  assert.equal(data.tiers[5].percent, 12.5);
  assert.ok(Math.abs(data.tiers.slice(0, -1).reduce((total, row) => total + row.percent, 0) - 100) < 1e-12);
  assert.deepEqual(data.dispositions.map(({ id, count }) => [id, count]), [
    ['prf_blend', 3], ['archival_ceiling', 2], ['promoted_t3', 1], ['scattered_light', 1],
  ]);
  assert.deepEqual(data.lanes.map(({ id, batches, targets, targetsPerHr }) => [id, batches, targets, targetsPerHr]), [
    ['cloud', 1, 18, 36], ['colab', 1, 6, 12], ['t1_recovery', 1, 6, 12], ['t2_triage', 1, 5, 5],
  ]);
  assert.deepEqual(buildBreakdownBars({ batches }).tiers.map(row => row.count), Object.values(totals));
  assert.deepEqual(buildBreakdownBars().dispositions, []);
  assert.ok(buildBreakdownBars().lanes.every(lane => lane.targetsPerHr === null));
});

test('zoom anchors wheel input, clamps pan without squeezing, and enforces a three-batch minimum', () => {
  const closeTo = (a, b) => assert.ok(Math.abs(a - b) < 1e-12, `${a} ≈ ${b}`);
  assert.deepEqual(computeZoomRange(0, 1, 0), { startFrac: 0, endFrac: 1 });
  assert.deepEqual(computeZoomRange(3, .4, .5), { startFrac: 0, endFrac: 1 });
  assert.deepEqual(computeZoomRange(10, -1, 4), { startFrac: 0, endFrac: 1 });
  assert.deepEqual(computeZoomRange(20, .6, .1), { startFrac: .1, endFrac: .6 });
  assert.deepEqual(computeZoomRange(20, .2, .4, { panDeltaFrac: -4 }), { startFrac: 0, endFrac: .2 });
  const right = computeZoomRange(20, .2, .4, { panDeltaFrac: 4 });
  closeTo(right.startFrac, .8);
  closeTo(right.endFrac, 1);
  const zoomed = computeZoomRange(50, .1, .9, { wheelDelta: -150, anchorFrac: .25 });
  closeTo(zoomed.startFrac + (zoomed.endFrac - zoomed.startFrac) * .25, .3);
  assert.ok(zoomed.endFrac - zoomed.startFrac < .8);
  const min = computeZoomRange(10, .8, .8, { wheelDelta: -100_000 });
  closeTo(min.endFrac - min.startFrac, .3);
  assert.deepEqual(computeZoomRange(10, .4, .6, { wheelDelta: 100_000 }), { startFrac: 0, endFrac: 1 });
  const customMin = computeZoomRange(20, .5, .5, { minWindow: 8 });
  closeTo(customMin.endFrac - customMin.startFrac, .4);
  assert.deepEqual(computeZoomRange(10, NaN, NaN, { anchorFrac: NaN, panDeltaFrac: Infinity }), { startFrac: 0, endFrac: 1 });
});

class Events {
  listeners = new Map();

  addEventListener(type, listener) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type).add(listener);
  }
  removeEventListener(type, listener) {
    this.listeners.get(type)?.delete(listener);
  }
  dispatch(type, data = {}) {
    const event = {
      type, target: this, defaultPrevented: false, propagationStopped: false,
      preventDefault() { this.defaultPrevented = true; },
      stopPropagation() { this.propagationStopped = true; },
      ...data,
    };
    for (let el = this; el; el = el.parentNode) {
      for (const listener of el.listeners.get(type) ?? []) listener(event);
      if (event.propagationStopped) break;
    }
    return event;
  }
}

class Element extends Events {
  constructor(doc, tag, svg = false) {
    super();
    this.ownerDocument = doc;
    this.tagName = svg ? tag : tag.toUpperCase();
    this.namespaceURI = svg ? 'http://www.w3.org/2000/svg' : 'http://www.w3.org/1999/xhtml';
    this.attributes = new Map();
    this.children = [];
    this.parentNode = null;
    this.hidden = false;
    this.disabled = false;
    this.tabIndex = ['BUTTON', 'INPUT', 'A'].includes(this.tagName) ? 0 : -1;
    this.style = new Map();
    this.style.setProperty = (key, value) => this.style.set(key, value);
    this.value = '';
    this.ownText = '';
    this.open = false;
    this.draws = [];
    this.capture = null;
  }

  set innerHTML(value) { assert.fail(`Unsafe HTML assignment: ${value}`); }
  setAttribute(key, value) {
    assert.notEqual(key, 'style');
    this.attributes.set(key, String(value));
    if (key === 'tabindex') this.tabIndex = Number(value);
    if (key === 'open') this.open = true;
  }
  getAttribute(key) { return this.attributes.get(key) ?? null; }
  removeAttribute(key) {
    this.attributes.delete(key);
    if (key === 'open') this.open = false;
  }
  get firstChild() { return this.children[0]; }
  get textContent() { return this.ownText + this.children.map(child => child.textContent).join(''); }
  set textContent(value) {
    this.replaceChildren();
    this.ownText = String(value);
  }
  get isConnected() { return this.ownerDocument.body.contains(this); }
  append(...children) {
    for (const child of children) {
      child.remove();
      child.parentNode = this;
      this.children.push(child);
    }
  }
  replaceChildren(...children) {
    for (const child of [...this.children]) child.remove();
    this.ownText = '';
    this.append(...children);
  }
  remove() {
    if (this.parentNode) this.parentNode.children = this.parentNode.children.filter(child => child !== this);
    this.parentNode = null;
  }
  contains(child) { return this === child || this.children.some(el => el.contains(child)); }
  focus() { this.ownerDocument.activeElement = this; }
  showModal() { this.open = true; }
  close() { this.open = false; }
  match(selector) {
    if (selector === '[hidden]') return this.hidden;
    if (selector === '[tabindex]') return this.tabIndex >= 0;
    if (selector === 'a[href]') return this.tagName === 'A' && this.attributes.has('href');
    if (selector.startsWith('[')) return this.attributes.has(selector.slice(1, -1));
    return this.tagName === selector.toUpperCase();
  }
  closest(selector) {
    if (this.match(selector)) return this;
    return this.parentNode?.closest(selector) ?? null;
  }
  querySelectorAll(selectors) {
    const list = selectors.split(',').map(selector => selector.trim());
    return flatten(this).slice(1).filter(child => list.some(selector => child.match(selector)));
  }
  setPointerCapture(id) { this.capture = id; }
  hasPointerCapture(id) { return this.capture === id; }
  releasePointerCapture() { this.capture = null; }
  getBoundingClientRect() { return { left: 0, width: 800, height: this.className === 'cl-analytics-brush' ? 34 : 340 }; }
  getContext() {
    const operations = ['setTransform', 'clearRect', 'fillText', 'beginPath', 'moveTo', 'lineTo', 'stroke',
      'save', 'rect', 'clip', 'fillRect', 'closePath', 'fill', 'restore', 'setLineDash'];
    return Object.fromEntries(operations.map(op => [op, (...args) => {
      assert.ok(args.filter(arg => typeof arg === 'number').every(Number.isFinite), op);
      this.draws.push([op, ...args]);
    }]));
  }
}

const flatten = root => [root, ...root.children.flatMap(flatten)];
const withText = (root, tag, text) => flatten(root).find(item => item.tagName === tag && item.textContent === text);
const byClass = (root, name) => flatten(root).find(item => item.className?.split(' ').includes(name));
const byAttribute = (root, name, value) => flatten(root).find(item => item.getAttribute(name) === value);

function mockDOM(reduced = true) {
  const win = new Events();
  const motion = new Events();
  motion.matches = reduced;
  const frames = new Map();
  let frameId = 0;
  let time = 0;
  win.devicePixelRatio = 2;
  win.matchMedia = query => {
    assert.equal(query, '(prefers-reduced-motion: reduce)');
    return motion;
  };
  win.requestAnimationFrame = callback => {
    frames.set(++frameId, callback);
    return frameId;
  };
  win.cancelAnimationFrame = id => frames.delete(id);
  const tick = delta => {
    time += delta;
    for (const [id, callback] of [...frames]) {
      if (frames.delete(id)) callback(time);
    }
  };
  const doc = { defaultView: win, location: { href: 'https://example.test/live/' } };
  doc.createElement = tag => new Element(doc, tag);
  doc.createElementNS = (namespace, tag) => {
    assert.equal(namespace, 'http://www.w3.org/2000/svg');
    return new Element(doc, tag, true);
  };
  doc.body = new Element(doc, 'body');
  const trigger = doc.createElement('button');
  doc.body.append(trigger);
  trigger.focus();
  return { doc, trigger, win, motion, frames, tick };
}

test('wiki modal opens accessible sections, searches across tabs, and restores focus on dismissal', () => {
  const { doc, trigger } = mockDOM();
  let closed = 0;
  const ui = createObservatoryWiki(doc.body, { onClose: () => closed++ });
  assert.equal(ui.isOpen(), false);
  assert.equal(ui.el.hidden, true);
  assert.equal(ui.el.getAttribute('role'), 'dialog');
  assert.equal(ui.el.getAttribute('aria-modal'), 'true');
  assert.ok(flatten(ui.el).some(node => node.id === ui.el.getAttribute('aria-labelledby')));
  ui.open('glossary');
  assert.equal(ui.isOpen(), true);
  assert.equal(ui.el.open, true);
  const search = doc.activeElement;
  assert.equal(search.type, 'search');
  assert.match(ui.el.textContent, /Empirical Null/);
  search.value = 'pixel';
  search.dispatch('input');
  const tabList = byAttribute(ui.el, 'role', 'tablist');
  const total = filterWikiEntries('pixel').length;
  assert.ok(withText(tabList, 'BUTTON', `All results (${total})`));
  assert.equal(byClass(ui.el, 'cl-wiki-status').textContent, `${total} matches`);
  const count = filterWikiEntries('pixel', 'glossary').length;
  const glossary = withText(tabList, 'BUTTON', `Astronomy & Metrics (${count})`);
  glossary.dispatch('click');
  assert.equal(glossary.getAttribute('aria-selected'), 'true');
  assert.equal(byClass(ui.el, 'cl-wiki-status').textContent, `${count} matches`);
  ui.setSearch('<img src=x onerror=alert(1)>');
  assert.equal(byClass(ui.el, 'cl-wiki-status').textContent, '0 matches');
  assert.ok(!flatten(ui.el).some(item => item.tagName === 'IMG'));
  assert.ok(search.dispatch('keydown', { key: 'Escape' }).defaultPrevented);
  assert.equal(ui.isOpen(), false);
  assert.equal(doc.activeElement, trigger);
  assert.equal(closed, 1);
  ui.close();
  ui.open();
  ui.destroy();
  assert.equal(doc.activeElement, trigger);
  assert.equal(closed, 1);
  assert.equal(ui.el.isConnected, false);
});

test('wiki tab keyboard navigation, pipeline SVG, same-origin routes, and focus trap', () => {
  const { doc } = mockDOM();
  const ui = createObservatoryWiki(doc.body, {
    methodsUrl: 'https://example.test/methods/new?ref=live#gate',
    candidatesUrl: 'javascript:alert(1)',
  });
  ui.open();
  const tiers = withText(ui.el, 'BUTTON', 'Tiers & Lifecycle');
  tiers.focus();
  assert.ok(tiers.dispatch('keydown', { key: 'End' }).defaultPrevented);
  assert.equal(doc.activeElement.textContent, 'Pipeline & Funnel');
  assert.ok(flatten(ui.el).some(node => node.tagName === 'svg' && node.namespaceURI.endsWith('/svg')));
  assert.equal(withText(ui.el, 'A', 'Full Methods & Publication Policy').getAttribute('href'), '/methods/new?ref=live#gate');
  const last = withText(ui.el, 'A', 'Published Candidate Dossiers');
  assert.equal(last.getAttribute('href'), '/candidates/');
  last.focus();
  assert.ok(last.dispatch('keydown', { key: 'Tab' }).defaultPrevented);
  assert.equal(doc.activeElement.textContent, '×');
  assert.ok(doc.activeElement.dispatch('keydown', { key: 'Tab', shiftKey: true }).defaultPrevented);
  assert.equal(doc.activeElement, last);
  ui.el.dispatch('cancel');
  assert.equal(ui.isOpen(), false);
});

const manyBatches = Array.from({ length: 12 }, (_, i) =>
  batch(`sweep-1000-b${i + 1}`, i + 1, { T0: i + 1, T1: 1, T2: 1 }));

test('reduced-motion analytics opens, updates views, zooms, calls callbacks, and cleans up', () => {
  const { doc, trigger, frames, win, motion } = mockDOM();
  const selected = [];
  const tiers = [];
  let closed = 0;
  const ui = createAnalyticsModal(doc.body, {
    onSelectBatch: (...args) => selected.push(args),
    onSelectTier: tier => tiers.push(tier),
    onClose: () => closed++,
  });
  assert.equal(ui.isOpen(), false);
  ui.update({ batches: manyBatches });
  ui.open();
  assert.equal(ui.isOpen(), true);
  assert.equal(ui.el.getAttribute('aria-modal'), 'true');
  assert.equal(doc.activeElement.getAttribute('aria-label'), 'Close observatory analytics');
  assert.equal(frames.size, 0);
  const timeline = byClass(ui.el, 'cl-analytics-timeline');
  const chart = byClass(ui.el, 'cl-analytics-canvas');
  assert.equal(chart.width, 1600);
  assert.equal(chart.height, 680);
  assert.ok(chart.draws.some(([op, ...args]) => op === 'setTransform' && args[0] === 2));
  const status = byClass(ui.el, 'cl-analytics-zoom-status');
  assert.equal(status.textContent, 'Batches 1–12 of 12');
  ui.setView('timeline');
  assert.equal(byClass(ui.el, 'cl-analytics-flow').hidden, true);
  assert.equal(timeline.hidden, false);
  assert.equal(withText(ui.el, 'BUTTON', 'Timeline Zoom').getAttribute('aria-pressed'), 'true');
  ui.setZoom(.25, .75);
  assert.equal(status.textContent, 'Batches 4–9 of 12');
  chart.dispatch('keydown', { key: 'ArrowRight' });
  chart.dispatch('keydown', { key: 'Enter' });
  assert.equal(selected[0][0], 'sweep-1000-b4');
  assert.equal(selected[0][1].cumulative.total, 18);
  assert.match(byClass(ui.el, 'cl-analytics-tooltip').textContent, /SWEEP.*2026-11-04.*\nBatch.*\nCumulative/s);
  ui.resetZoom();
  assert.equal(status.textContent, 'Batches 1–12 of 12');
  withText(ui.el, 'BUTTON', '24H').dispatch('click');
  assert.equal(status.textContent, 'Batches 1–2 of 2');
  withText(ui.el, 'BUTTON', 'T1 Recovery').dispatch('click');
  assert.equal(status.textContent, 'No batches in this range.');
  withText(ui.el, 'BUTTON', 'ALL').dispatch('click');
  withText(ui.el, 'BUTTON', 'All Lanes').dispatch('click');
  const legend = byClass(ui.el, 'cl-analytics-legend');
  const tier = withText(legend, 'BUTTON', 'T1');
  tier.dispatch('click');
  assert.equal(tier.getAttribute('aria-pressed'), 'false');
  for (const label of ['Stacked Bars', 'Yield Rate', 'Stacked Area']) {
    const mode = withText(ui.el, 'BUTTON', label);
    mode.dispatch('click');
    assert.equal(mode.getAttribute('aria-pressed'), 'true');
  }
  withText(ui.el, 'BUTTON', 'Tier Flow').dispatch('click');
  const node = byAttribute(ui.el, 'data-flow-key', 'T1');
  node.dispatch('pointerenter');
  assert.match(byClass(ui.el, 'cl-analytics-flow').textContent, /T1 · 12 · .*of records/);
  node.dispatch('keydown', { key: 'Enter' });
  assert.deepEqual(tiers, ['T1']);
  assert.ok(flatten(ui.el).filter(item => item.tagName === 'circle').every(item => item.getAttribute('visibility') === 'hidden'));
  ui.setView('breakdowns');
  const panel = byClass(ui.el, 'cl-analytics-breakdowns');
  withText(panel, 'BUTTON', 'T2').dispatch('click');
  assert.deepEqual(tiers, ['T1', 'T2']);
  assert.ok(flatten(panel).some(item => Number.parseFloat(item.style.get('width')) > 0));
  ui.update({ batches });
  ui.setView('overview');
  assert.equal(status.textContent, 'Batches 1–4 of 4');
  ui.el.dispatch('keydown', { key: 'Escape' });
  assert.equal(ui.isOpen(), false);
  assert.equal(doc.activeElement, trigger);
  assert.equal(closed, 1);
  ui.destroy();
  assert.equal(ui.el.isConnected, false);
  assert.equal(win.listeners.get('resize').size, 0);
  assert.equal(motion.listeners.get('change').size, 0);
});

test('timeline supports wheel zoom, main drag selection, panning, and mini brush handles', () => {
  const { doc } = mockDOM();
  const picked = [];
  const ui = createAnalyticsModal(doc.body, { onSelectBatch: cycle => picked.push(cycle) });
  ui.open({ batches: manyBatches });
  ui.setView('timeline');
  const chart = byClass(ui.el, 'cl-analytics-canvas');
  const brush = byClass(ui.el, 'cl-analytics-brush');
  const status = byClass(ui.el, 'cl-analytics-zoom-status');
  const pointer = (canvas, type, fraction, extra = {}) => canvas.dispatch(type,
    { pointerId: 1, button: 0, clientX: 58 + 726 * fraction, ...extra });
  assert.ok(chart.dispatch('wheel', { deltaY: -180, deltaMode: 0, clientX: 421 }).defaultPrevented);
  assert.notEqual(status.textContent, 'Batches 1–12 of 12');
  ui.resetZoom();
  pointer(chart, 'pointerdown', .25);
  pointer(chart, 'pointermove', .75);
  pointer(chart, 'pointerup', .75);
  assert.equal(status.textContent, 'Batches 4–9 of 12');
  pointer(chart, 'pointerdown', .5);
  pointer(chart, 'pointermove', .25);
  pointer(chart, 'pointerup', .25);
  assert.notEqual(status.textContent, 'Batches 4–9 of 12');
  ui.setZoom(.25, .75);
  pointer(brush, 'pointerdown', .25);
  pointer(brush, 'pointermove', .5);
  pointer(brush, 'pointerup', .5);
  assert.equal(status.textContent, 'Batches 7–9 of 12');
  pointer(chart, 'pointerdown', .5);
  pointer(chart, 'pointerup', .5);
  assert.deepEqual(picked, ['sweep-1000-b8']);
  assert.equal(chart.capture, null);
  ui.close();
});

test('motion-enabled analytics animates widths and pulses, then applies reduced motion immediately', () => {
  const { doc, frames, tick, motion } = mockDOM(false);
  const ui = createAnalyticsModal(doc.body);
  ui.open({ batches: manyBatches });
  assert.equal(frames.size, 1);
  tick(0);
  const bar = flatten(ui.el).find(item => item.className === 'cl-analytics-bar');
  assert.equal(bar.style.get('width'), '0%');
  tick(180);
  const middle = Number.parseFloat(bar.style.get('width'));
  assert.ok(middle > 0);
  tick(180);
  assert.ok(Number.parseFloat(bar.style.get('width')) > middle);
  const pulse = flatten(ui.el).find(item => item.tagName === 'circle');
  assert.equal(pulse.getAttribute('visibility'), 'visible');
  const before = pulse.getAttribute('cx');
  tick(200);
  assert.notEqual(pulse.getAttribute('cx'), before);
  motion.matches = true;
  motion.dispatch('change');
  assert.equal(frames.size, 0);
  assert.equal(pulse.getAttribute('visibility'), 'hidden');
  motion.matches = false;
  motion.dispatch('change');
  assert.equal(frames.size, 1);
  ui.close();
  assert.equal(frames.size, 0);
  ui.destroy();
});

test('v3 triage closures retain their scientific labels in live analytics', () => {
  const names = {
    closed_no_defining_event: 'No defining event', closed_brightening_artifact: 'Measured brightening',
    closed_failed_localization: 'Off-target localization', closed_known_ephemeris: 'Known transit ephemeris',
    closed_artifact_guard: 'Discovery artifact', closed_nonpositive_depth: 'Nonpositive depth',
  };
  const { dispositions } = buildBreakdownBars({ tierFlows: {
    dispositions: Object.fromEntries(Object.keys(names).map(key => [key, 1])),
  } });
  assert.deepEqual(Object.fromEntries(dispositions.map(row => [row.id, row.label])), names);
});

test('t2_archival_ceiling and t2_held_inconclusive render cleanly in live analytics dispositions', () => {
  const { dispositions } = buildBreakdownBars({ tierFlows: {
    dispositions: { t2_archival_ceiling: 3, t2_held_inconclusive: 2 },
  } });
  const mapped = Object.fromEntries(dispositions.map(row => [row.id, [row.label, row.count]]));
  assert.equal(mapped.archival_ceiling[0], 'Archival ceiling');
  assert.equal(mapped.archival_ceiling[1], 3);
  assert.equal(mapped.t2_held_inconclusive[0], 'Held inconclusive');
  assert.equal(mapped.t2_held_inconclusive[1], 2);
});

test('promoted_t3_weekly keeps its own label beside strict promotions', () => {
  const { dispositions } = buildBreakdownBars({ tierFlows: {
    dispositions: { promoted_t3: 1, promoted_t3_weekly: 3 },
  } });
  const mapped = Object.fromEntries(dispositions.map(row => [row.id, [row.label, row.count]]));
  assert.deepEqual(mapped.promoted_t3, ['Promoted to T3', 1]);
  assert.deepEqual(mapped.promoted_t3_weekly, ['Promoted to T3 (weekly rank)', 3]);
});
