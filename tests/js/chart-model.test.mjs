// Run with:  node --test tests/js/chart-model.test.mjs
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { niceTicks, computeLayout, setValue, visibleIndices, formatValue } from '../../webapp/core/static/viewer/chart-model.js';

const spec = {
  chart_type: 'bar', title: 't',
  x: { field: 'Year', kind: 'temporal', values: ['2019', '2020', '2021', '2022'] },
  y: { label: 'Units' },
  series: [{ name: 'A', values: [10, 20, null, 40] }, { name: 'B', values: [5, 5, 5, 5] }],
};

test('niceTicks covers the range and includes zero', () => {
  const t = niceTicks(0, 123841);
  assert.ok(t.min <= 0 && t.max >= 123841);
  assert.ok(t.ticks.includes(0));
  const neg = niceTicks(-7, 12);
  assert.ok(neg.min <= -7 && neg.max >= 12 && neg.ticks.includes(0));
  assert.deepEqual(niceTicks(5, 5).min, 0);
});

test('bar layout: one bar per non-null value, heights proportional, inside the box', () => {
  const L = computeLayout(spec, {});
  assert.equal(L.bars.length, 7); // 3 + 4 (null skipped)
  const a = L.bars.filter((b) => b.series === 0);
  assert.ok(Math.abs(a[1].h / a[0].h - 2) < 1e-9);
  for (const b of L.bars) {
    assert.ok(b.x > -L.width / 2 && b.x < L.width / 2);
    assert.ok(b.y >= 0 && b.y + b.h <= L.height + 1e-9);
  }
  assert.notEqual(a[0].z, L.bars.find((b) => b.series === 1).z, 'series sit in separate depth rows');
});

test('negative values grow downwards from the zero line', () => {
  const L = computeLayout({ ...spec, series: [{ name: 'A', values: [-10, 10, 5, 0] }] }, {});
  const neg = L.bars[0], pos = L.bars[1];
  assert.ok(Math.abs(neg.y + neg.h - L.yAxis.zeroY) < 1e-9);
  assert.ok(Math.abs(pos.y - L.yAxis.zeroY) < 1e-9);
});

test('line layout keeps point order and skips gaps', () => {
  const L = computeLayout(spec, { chartType: 'line' });
  assert.equal(L.lines.length, 2);
  assert.deepEqual(L.lines[0].points.map((p) => p.point), [0, 1, 3]);
  assert.ok(L.lines[0].points[0].x < L.lines[0].points[1].x);
});

test('filters: hidden series/points and top-N', () => {
  const v = visibleIndices(spec, { hiddenSeries: new Set([1]), hiddenPoints: new Set([0]) });
  assert.deepEqual(v, { points: [1, 2, 3], series: [0] });
  assert.deepEqual(visibleIndices(spec, { topN: 2 }).points, [1, 3]);
  assert.equal(computeLayout(spec, { hiddenSeries: new Set([0, 1]) }).empty, true);
});

test('editing returns a new spec and leaves the original untouched', () => {
  const s2 = setValue(spec, 0, 2, 99);
  assert.equal(s2.series[0].values[2], 99);
  assert.equal(spec.series[0].values[2], null);
});

test('formatValue uses Indian grouping', () => {
  assert.equal(formatValue(123841), '1,23,841');
  assert.equal(formatValue(null), '–');
});
