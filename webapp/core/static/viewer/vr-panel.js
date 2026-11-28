// The floating control panel inside VR/AR, drawn on a canvas and hit-tested
// with the controller ray (uv -> button). Edit the selected value, switch
// bar/line, filter, rotate, zoom, save, show controller help, and leave VR.
import * as THREE from 'three';
import { formatValue } from './chart-model.js';

const W = 1024, H = 860;
const C = { paper: '#1b2339', porcelain: '#131a2d', ink: '#e8ecf5', ink2: '#b4bcd2', ink3: '#7f89a5', line: '#2b3552',
  indigo: '#8ea2ff', indigoSoft: '#26305a', red: '#e5534b', marigold: '#f2a33a', solid: '#3a4ba8' };
const FONT = 'Manrope, "Segoe UI", Arial, sans-serif';

export class VRPanel {
  constructor(onAction) {
    this.onAction = onAction;
    this.canvas = document.createElement('canvas');
    this.canvas.width = W; this.canvas.height = H;
    this.ctx = this.canvas.getContext('2d');
    this.texture = new THREE.CanvasTexture(this.canvas);
    this.texture.colorSpace = THREE.SRGBColorSpace;
    this.mesh = new THREE.Mesh(new THREE.PlaneGeometry(0.62, 0.62 * H / W),
      new THREE.MeshBasicMaterial({ map: this.texture, transparent: true, side: THREE.DoubleSide }));
    this.mesh.name = 'vr-panel';
    this.mesh.userData.isPanel = true;
    this.hoverId = null;
    this.buttons = [];
    this.status = '';
  }

  layoutButtons(state) {
    const b = [];
    const row = (y, items, h = 92) => {
      const gap = 14, w = (W - 56 - gap * (items.length - 1)) / items.length;
      items.forEach((it, i) => b.push({ ...it, x: 28 + i * (w + gap), y, w, h }));
    };
    const exitLabel = state.mode === 'ar' ? 'Exit AR' : 'Exit VR';
    b.push({ id: 'exit', label: exitLabel, kind: 'exit', x: W - 28 - 230, y: 28, w: 230, h: 92 });
    row(232, [{ id: 'dec', label: `− ${formatValue(state.step)}`, kind: 'big' }, { id: 'step', label: 'Step ×10' },
      { id: 'inc', label: `+ ${formatValue(state.step)}`, kind: 'big' }]);
    row(344, [{ id: 'type:bar', label: 'Bar', on: state.chartType === 'bar' },
      { id: 'type:line', label: 'Line', on: state.chartType === 'line' },
      { id: 'help', label: state.showHelp ? 'Hide help' : 'Controller help', on: state.showHelp }]);
    row(456, [{ id: 'series', label: state.seriesLabel || 'All series' }, { id: 'hidepoint', label: 'Hide point' },
      { id: 'showall', label: 'Show hidden' }]);
    row(568, [{ id: 'rotl', label: '⟲ Turn' }, { id: 'rotr', label: 'Turn ⟳' }, { id: 'zoomout', label: 'Smaller' },
      { id: 'zoomin', label: 'Bigger' }]);
    row(680, [{ id: 'reset', label: 'Reset' }, { id: 'save', label: state.saving ? 'Saving…' : 'Save changes', kind: 'solid' }]);
    this.buttons = b;
  }

  draw(state) {
    this.layoutButtons(state);
    const c = this.ctx;
    c.clearRect(0, 0, W, H);
    c.fillStyle = C.porcelain;
    roundRect(c, 0, 0, W, H, 40); c.fill();
    c.strokeStyle = C.line; c.lineWidth = 4; roundRect(c, 2, 2, W - 4, H - 4, 38); c.stroke();
    c.textBaseline = 'middle'; c.textAlign = 'left';
    const sel = state.selected;
    c.fillStyle = C.ink3; c.font = `600 30px ${FONT}`;
    c.fillText(sel ? clip(sel.label, 34) : 'Nothing selected', 36, 62);
    c.fillStyle = sel ? '#ffffff' : C.ink2; c.font = `700 ${sel ? 64 : 34}px ${FONT}`;
    c.fillText(sel ? clip(formatValue(sel.value), 16) : 'Point at a bar, pull the trigger', 36, sel ? 140 : 132);
    if (sel && sel.seriesName) { c.fillStyle = C.ink3; c.font = `500 28px ${FONT}`; c.fillText(clip(sel.seriesName, 40), 36, 196); }
    if (this.status) { c.fillStyle = C.marigold; c.font = `600 26px ${FONT}`; c.textAlign = 'right'; c.fillText(clip(this.status, 44), W - 36, 196); c.textAlign = 'left'; }
    for (const btn of this.buttons) {
      const hover = this.hoverId === btn.id;
      let bg = C.paper, fg = C.ink, border = C.line;
      if (btn.kind === 'exit') { bg = hover ? '#b8372f' : C.red; fg = '#fff'; border = bg; }
      else if (btn.kind === 'solid') { bg = hover ? '#4658c2' : C.solid; fg = '#fff'; border = bg; }
      else if (btn.on) { bg = C.indigoSoft; fg = C.indigo; border = C.indigo; }
      else if (hover) { border = C.indigo; fg = C.indigo; }
      if (btn.disabled) { fg = C.ink3; }
      c.fillStyle = bg; roundRect(c, btn.x, btn.y, btn.w, btn.h, 22); c.fill();
      c.strokeStyle = border; c.lineWidth = hover ? 5 : 3; roundRect(c, btn.x, btn.y, btn.w, btn.h, 22); c.stroke();
      c.fillStyle = fg; c.font = `${btn.kind === 'exit' || btn.kind === 'big' ? 800 : 700} ${btn.kind === 'big' ? 40 : 32}px ${FONT}`;
      c.textAlign = 'center'; c.fillText(clip(btn.label, 16), btn.x + btn.w / 2, btn.y + btn.h / 2 + 2); c.textAlign = 'left';
    }
    c.fillStyle = C.ink3; c.font = `500 24px ${FONT}`;
    c.fillText('Trigger: press a button or select a bar.  Grip: grab the chart.  Stick: zoom and turn.', 36, H - 48);
    this.texture.needsUpdate = true;
  }

  buttonAt(uv) {
    if (!uv) return null;
    const x = uv.x * W, y = (1 - uv.y) * H;
    return this.buttons.find((b) => x >= b.x && x <= b.x + b.w && y >= b.y && y <= b.y + b.h && !b.disabled) || null;
  }

  hover(uv, state) {
    const id = this.buttonAt(uv)?.id || null;
    if (id !== this.hoverId) { this.hoverId = id; this.draw(state); }
  }

  click(uv) {
    const btn = this.buttonAt(uv);
    if (btn) this.onAction(btn.id);
    return !!btn;
  }
}

function clip(s, n) { s = String(s); return s.length > n ? s.slice(0, n - 1) + '…' : s; }
function roundRect(c, x, y, w, h, r) {
  c.beginPath(); c.moveTo(x + r, y); c.lineTo(x + w - r, y); c.quadraticCurveTo(x + w, y, x + w, y + r);
  c.lineTo(x + w, y + h - r); c.quadraticCurveTo(x + w, y + h, x + w - r, y + h); c.lineTo(x + r, y + h);
  c.quadraticCurveTo(x, y + h, x, y + h - r); c.lineTo(x, y + r); c.quadraticCurveTo(x, y, x + r, y); c.closePath();
}
