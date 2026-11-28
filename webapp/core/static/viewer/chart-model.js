// Pure chart layout: turns a chart spec + view state into positioned primitives.
// No three.js / DOM here, so the maths can be unit-tested with Node
// (see tests/js/chart-model.test.mjs). Units are metres in "chart space":
// X runs left->right across `width`, Y up from 0 to `height`, Z towards the viewer.

// Series colours tuned for the dark navy stage (periwinkle first, marigold second).
export const PALETTE = [
  '#8EA2FF', '#F2A33A', '#3CC3A0', '#FF7A8A', '#5BC0EB',
  '#C3A6FF', '#E6C15A', '#7FD48A', '#A3ACC4', '#FF9F6B',
];

export function niceNumber(range, round) {
  if (!(range > 0)) return 1;
  const exp = Math.floor(Math.log10(range));
  const f = range / 10 ** exp;
  let nf;
  if (round) nf = f < 1.5 ? 1 : f < 3 ? 2 : f < 7 ? 5 : 10;
  else nf = f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10;
  return nf * 10 ** exp;
}

// "Nice" axis ticks that always include 0 when the data straddles or touches it.
export function niceTicks(min, max, count = 5) {
  if (!Number.isFinite(min) || !Number.isFinite(max)) return { min: 0, max: 1, step: 0.2, ticks: [0, 0.2, 0.4, 0.6, 0.8, 1] };
  if (min === max) { if (min === 0) { max = 1; } else if (min > 0) { min = 0; } else { max = 0; } }
  const range = niceNumber(max - min, false);
  const step = niceNumber(range / Math.max(count - 1, 1), true);
  const lo = Math.floor(min / step) * step;
  const hi = Math.ceil(max / step) * step;
  const ticks = [];
  for (let v = lo; v <= hi + step / 2; v += step) ticks.push(Number(v.toPrecision(12)));
  return { min: lo, max: hi, step, ticks };
}

export function formatValue(v) {
  if (v === null || v === undefined || Number.isNaN(v)) return '–';
  const abs = Math.abs(v);
  const opts = { maximumFractionDigits: abs >= 100 ? 0 : abs >= 1 ? 2 : 4 };
  try { return v.toLocaleString('en-IN', opts); } catch { return String(Math.round(v * 100) / 100); }
}

export function shortLabel(s, n = 14) {
  s = String(s ?? '');
  return s.length > n ? s.slice(0, n - 1) + '…' : s;
}

// Visible series/points after filters. Returns index arrays into the spec.
export function visibleIndices(spec, state = {}) {
  const hiddenS = state.hiddenSeries || new Set();
  const hiddenP = state.hiddenPoints || new Set();
  let points = spec.x.values.map((_, i) => i).filter((i) => !hiddenP.has(i));
  const series = spec.series.map((_, i) => i).filter((i) => !hiddenS.has(i));
  if (state.topN && state.topN > 0 && series.length && points.length > state.topN) {
    const s0 = spec.series[series[0]].values;
    const ranked = [...points].sort((a, b) => (s0[b] ?? -Infinity) - (s0[a] ?? -Infinity)).slice(0, state.topN);
    const keep = new Set(ranked);
    points = points.filter((i) => keep.has(i));
  }
  return { points, series };
}

export function computeLayout(spec, state = {}) {
  const chartType = state.chartType || spec.chart_type || 'bar';
  const width = state.width ?? 1.2;
  const height = state.height ?? 0.7;
  const { points, series } = visibleIndices(spec, state);
  const out = {
    chartType, width, height, points, series, bars: [], lines: [],
    xLabels: [], yTicks: [], legend: [], title: spec.title || '', yLabel: spec.y?.label || '',
    xLabel: spec.x?.label || spec.x?.field || '', empty: points.length === 0 || series.length === 0,
  };
  out.legend = series.map((s) => ({ name: spec.series[s].name, color: PALETTE[s % PALETTE.length], series: s }));
  if (out.empty) return out;

  const vals = [];
  for (const s of series) for (const p of points) { const v = spec.series[s].values[p]; if (v !== null && v !== undefined && Number.isFinite(v)) vals.push(v); }
  const dataMin = vals.length ? Math.min(0, ...vals) : 0;
  const dataMax = vals.length ? Math.max(0, ...vals) : 1;
  const axis = niceTicks(dataMin, dataMax, 6);
  const yScale = (v) => ((v - axis.min) / (axis.max - axis.min || 1)) * height;
  const y0 = yScale(0);
  out.yAxis = { min: axis.min, max: axis.max, zeroY: y0 };
  out.yTicks = axis.ticks.map((t) => ({ value: t, y: yScale(t), label: formatValue(t) }));

  const n = points.length;
  const slot = width / n;
  const rowDepth = Math.min(0.12, 0.5 / Math.max(series.length, 1));
  const zOf = (k) => (series.length === 1 ? 0 : (k - (series.length - 1) / 2) * rowDepth * 1.4);
  out.depth = series.length === 1 ? rowDepth : rowDepth * 1.4 * (series.length - 1) + rowDepth;
  points.forEach((p, i) => {
    out.xLabels.push({ text: shortLabel(spec.x.values[p]), full: String(spec.x.values[p]), x: -width / 2 + slot * (i + 0.5), point: p });
  });

  if (chartType === 'bar') {
    const bw = Math.min(slot * 0.7, 0.12);
    series.forEach((s, k) => {
      points.forEach((p, i) => {
        const v = spec.series[s].values[p];
        if (v === null || v === undefined || !Number.isFinite(v)) return;
        const top = yScale(v);
        out.bars.push({
          series: s, point: p, value: v, label: String(spec.x.values[p]), seriesName: spec.series[s].name,
          x: -width / 2 + slot * (i + 0.5), z: zOf(k), w: bw, d: Math.min(rowDepth * 0.8, bw),
          y: Math.min(top, y0), h: Math.max(Math.abs(top - y0), 0.002), color: PALETTE[s % PALETTE.length],
        });
      });
    });
  } else {
    series.forEach((s, k) => {
      const pts = [];
      points.forEach((p, i) => {
        const v = spec.series[s].values[p];
        if (v === null || v === undefined || !Number.isFinite(v)) return;
        pts.push({ x: -width / 2 + slot * (i + 0.5), y: yScale(v), z: zOf(k), value: v, point: p, series: s,
          label: String(spec.x.values[p]), seriesName: spec.series[s].name });
      });
      out.lines.push({ series: s, name: spec.series[s].name, color: PALETTE[s % PALETTE.length], points: pts });
    });
  }
  return out;
}

// Immutable-ish edit helper used by both the 2D table and the VR panel.
export function setValue(spec, series, point, value) {
  const copy = { ...spec, series: spec.series.map((s, i) => (i === series ? { ...s, values: s.values.map((v, j) => (j === point ? value : v)) } : s)) };
  return copy;
}
