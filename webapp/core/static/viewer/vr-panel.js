// A floating control panel for VR, drawn on a canvas and hit-tested with the
// controller ray (uv coordinates -> button). It lets you edit the selected
// value, switch between bar and line, filter series, zoom and save without leaving VR.
import * as THREE from 'three';
import { formatValue } from './chart-model.js';

const W = 1024, H = 640;

export class VRPanel {
  constructor(onAction) {
    this.onAction = onAction;
    this.canvas = document.createElement('canvas');
    this.canvas.width = W; this.canvas.height = H;
    this.ctx = this.canvas.getContext('2d');
    this.texture = new THREE.CanvasTexture(this.canvas);
    this.texture.colorSpace = THREE.SRGBColorSpace;
    this.mesh = new THREE.Mesh(new THREE.PlaneGeometry(0.64, 0.4),
      new THREE.MeshBasicMaterial({ map: this.texture, transparent: true, side: THREE.DoubleSide }));
    this.mesh.name = 'vr-panel';
    this.mesh.userData.isPanel = true;
    this.hoverId = null;
    this.buttons = [];
    this.status = '';
  }

  layoutButtons(state) {
    const b = [];
    const row = (y, items) => {
      const gap = 16, w = (W - 48 - gap * (items.length - 1)) / items.length;
      items.forEach((it, i) => b.push({ ...it, x: 24 + i * (w + gap), y, w, h: 84 }));
    };
    row(190, [{ id: 'dec', label: `− ${formatValue(state.step)}` }, { id: 'step', label: `step ×10` },
      { id: 'inc', label: `+ ${formatValue(state.step)}` }]);
    row(296, [{ id: 'type:bar', label: 'Bar', on: state.chartType === 'bar' },
      { id: 'type:line', label: 'Line', on: state.chartType === 'line' }]);
    row(402, [{ id: 'series', label: state.seriesLabel || 'Series: all' }, { id: 'hidepoint', label: 'Hide point' },
      { id: 'showall', label: 'Show all' }]);
    row(508, [{ id: 'zoomout', label: 'Zoom −' }, { id: 'zoomin', label: 'Zoom +' }, { id: 'reset', label: 'Reset' },
      { id: 'save', label: state.saving ? 'Saving…' : 'Save' }]);
    this.buttons = b;
  }

  draw(state) {
    this.layoutButtons(state);
    const c = this.ctx;
    c.clearRect(0, 0, W, H);
    c.fillStyle = 'rgba(15,23,42,0.92)';
    roundRect(c, 0, 0, W, H, 36); c.fill();
    c.strokeStyle = 'rgba(148,163,184,0.5)'; c.lineWidth = 4; roundRect(c, 2, 2, W - 4, H - 4, 34); c.stroke();
    c.fillStyle = '#f8fafc'; c.font = '600 44px Inter, Arial, sans-serif'; c.textBaseline = 'middle';
    const sel = state.selected;
    c.fillText(sel ? clip(`${sel.label}`, 30) : 'Point at a bar or a point', 32, 60);
    c.font = '38px Inter, Arial, sans-serif'; c.fillStyle = '#93c5fd';
    c.fillText(sel ? clip(`${sel.seriesName}: ${formatValue(sel.value)}`, 40) : 'and pull the trigger to select it', 32, 120);
    if (this.status) { c.fillStyle = '#fbbf24'; c.font = '30px Inter, Arial'; c.textAlign = 'right'; c.fillText(clip(this.status, 30), W - 32, 60); c.textAlign = 'left'; }
    for (const btn of this.buttons) {
      const hover = this.hoverId === btn.id;
      c.fillStyle = btn.disabled ? 'rgba(51,65,85,0.5)' : btn.on ? '#4f46e5' : hover ? '#334155' : '#1e293b';
      roundRect(c, btn.x, btn.y, btn.w, btn.h, 18); c.fill();
      c.strokeStyle = hover ? '#a5b4fc' : 'rgba(148,163,184,0.4)'; c.lineWidth = 3; roundRect(c, btn.x, btn.y, btn.w, btn.h, 18); c.stroke();
      c.fillStyle = btn.disabled ? '#64748b' : '#f1f5f9'; c.font = '600 34px Inter, Arial, sans-serif'; c.textAlign = 'center';
      c.fillText(clip(btn.label, 16), btn.x + btn.w / 2, btn.y + btn.h / 2 + 2);
      c.textAlign = 'left';
    }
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
