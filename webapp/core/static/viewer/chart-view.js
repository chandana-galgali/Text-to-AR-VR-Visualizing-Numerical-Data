// Builds three.js objects from a computeLayout() result.
// The same ChartView is used on the desktop, in VR and in AR; only where
// its root group is placed (and how big it is) changes between modes.
import * as THREE from 'three';
import { makeLabel, updateLabel } from './labels.js';
import { formatValue } from './chart-model.js';

const tmpV = new THREE.Vector3();
const UP = new THREE.Vector3(0, 1, 0);

export class ChartView {
  constructor() {
    this.root = new THREE.Group();      // moved / scaled / grabbed as a whole
    this.root.name = 'chart-root';
    this.content = new THREE.Group();   // rebuilt on every data change
    this.root.add(this.content);
    this.pickables = [];
    this.hovered = null;
    this.selected = null;
    this.growT = 1;
    this.tooltip = makeLabel(' ', 0.045, { depthTest: false, renderOrder: 10, background: 'rgba(242,163,58,0.96)', color: '#2b1a00' });
    this.tooltip.visible = false;
    this.root.add(this.tooltip);
  }

  dispose() {
    this.content.traverse((o) => {
      if (o.geometry) o.geometry.dispose();
      if (o.material && !o.userData.sharedMaterial) {
        (Array.isArray(o.material) ? o.material : [o.material]).forEach((m) => m.dispose());
      }
    });
    this.root.remove(this.content);
    this.content = new THREE.Group();
    this.root.add(this.content);
    this.pickables = [];
    this.hovered = null;
  }

  build(L, { animate = true } = {}) {
    const prevSel = this.selected ? { ...this.selected.userData } : null;
    this.dispose();
    this.layout = L;
    this.selected = null;
    const g = this.content;
    if (L.empty) {
      const msg = makeLabel('Everything is filtered out. Use “Show hidden” to bring points back.', 0.045);
      msg.position.set(0, 0.35, 0);
      g.add(msg);
      return;
    }
    this._buildAxes(L, g);
    if (L.chartType === 'bar') this._buildBars(L, g);
    if (L.chartType === 'line') this._buildLines(L, g);
    this._buildTitles(L, g);
    this._buildLegend(L, g);
    this.growT = animate ? 0 : 1;
    if (prevSel) {
      const again = this.pickables.find((m) => m.userData.series === prevSel.series && m.userData.point === prevSel.point);
      if (again) this.select(again);
    }
  }

  // ------------------------------------------------------------------ parts
  _buildAxes(L, g) {
    const depth = Math.max(L.depth || 0.1, 0.1);
    const zBack = -depth / 2 - 0.02;
    const gridMat = new THREE.MeshBasicMaterial({ color: 0xa3acc4, transparent: true, opacity: 0.16 });
    const axisMat = new THREE.MeshBasicMaterial({ color: 0xb4bcd2 });
    for (const t of L.yTicks) {
      const line = new THREE.Mesh(new THREE.BoxGeometry(L.width + 0.04, 0.0025, 0.0025), t.value === 0 ? axisMat : gridMat);
      line.position.set(0, t.y, zBack);
      g.add(line);
      const lbl = makeLabel(t.label, 0.03, { anchorX: 1, background: null, color: '#a3acc4' });
      lbl.position.set(-L.width / 2 - 0.035, t.y, zBack);
      g.add(lbl);
    }
    const yAxis = new THREE.Mesh(new THREE.BoxGeometry(0.004, L.height, 0.004), axisMat);
    yAxis.position.set(-L.width / 2 - 0.02, L.height / 2, zBack);
    g.add(yAxis);
    const floor = new THREE.Mesh(new THREE.BoxGeometry(L.width + 0.08, 0.008, depth + 0.08),
      new THREE.MeshStandardMaterial({ color: 0x232c47, roughness: 0.85 }));
    floor.position.set(0, L.yAxis.zeroY - 0.006, 0);
    g.add(floor);
    const many = L.xLabels.length > 12;
    const every = Math.ceil(L.xLabels.length / 30);
    L.xLabels.forEach((xl, i) => {
      if (i % every) return;
      const lbl = makeLabel(many ? xl.text.slice(0, 8) : xl.text, many ? 0.022 : 0.03, { anchorY: 1, background: null, color: '#e8ecf5' });
      // in front of the floor's front edge, so neither the floor nor the desktop plinth hides it
      lbl.position.set(xl.x, Math.min(0, L.yAxis.zeroY) - 0.016 - (many && i % 2 ? 0.025 : 0), depth / 2 + 0.07);
      g.add(lbl);
    });
  }

  _buildBars(L, g) {
    for (const b of L.bars) {
      const mat = new THREE.MeshStandardMaterial({ color: b.color, roughness: 0.45, metalness: 0.05 });
      const mesh = new THREE.Mesh(new THREE.BoxGeometry(b.w, 1, b.d), mat);
      mesh.userData = { kind: 'bar', series: b.series, point: b.point, value: b.value, label: b.label, seriesName: b.seriesName,
        baseY: b.y, height: b.h, negative: b.value < 0, zeroY: L.yAxis.zeroY };
      mesh.position.set(b.x, b.y + b.h / 2, b.z);
      mesh.scale.y = b.h;
      g.add(mesh);
      this.pickables.push(mesh);
    }
  }

  _buildLines(L, g) {
    for (const line of L.lines) {
      const color = new THREE.Color(line.color);
      const tubeMat = new THREE.MeshStandardMaterial({ color, roughness: 0.4 });
      for (let i = 1; i < line.points.length; i++) {
        const a = line.points[i - 1], b = line.points[i];
        const va = new THREE.Vector3(a.x, a.y, a.z), vb = new THREE.Vector3(b.x, b.y, b.z);
        const len = va.distanceTo(vb);
        const seg = new THREE.Mesh(new THREE.CylinderGeometry(0.006, 0.006, len, 10), tubeMat);
        seg.position.copy(va).add(vb).multiplyScalar(0.5);
        seg.quaternion.setFromUnitVectors(UP, tmpV.copy(vb).sub(va).normalize());
        seg.userData.sharedMaterial = i > 1;
        seg.userData.kind = 'segment';
        g.add(seg);
      }
      for (const p of line.points) {
        const dot = new THREE.Mesh(new THREE.SphereGeometry(0.016, 18, 12), new THREE.MeshStandardMaterial({ color, roughness: 0.3 }));
        dot.position.set(p.x, p.y, p.z);
        dot.userData = { kind: 'point', series: p.series, point: p.point, value: p.value, label: p.label, seriesName: p.seriesName };
        g.add(dot);
        this.pickables.push(dot);
        // drop line to the axis helps reading values in 3D
        const drop = new THREE.Mesh(new THREE.BoxGeometry(0.0015, Math.abs(p.y - L.yAxis.zeroY), 0.0015),
          new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.35 }));
        drop.position.set(p.x, (p.y + L.yAxis.zeroY) / 2, p.z);
        g.add(drop);
      }
    }
  }

  _buildTitles(L, g) {
    if (L.title) {
      const t = makeLabel(L.title.length > 70 ? L.title.slice(0, 69) + '…' : L.title, 0.05, { bold: true, background: null, color: '#ffffff' });
      t.position.set(0, L.height + 0.1, 0);
      g.add(t);
    }
    if (L.yLabel) {
      const y = makeLabel(`↑ ${L.yLabel}`, 0.032, { anchorX: 0, background: null, color: '#8ea2ff' });
      y.position.set(-L.width / 2 - 0.02, L.height + 0.035, 0);
      g.add(y);
    }
    if (L.xLabel) {
      const x = makeLabel(`${L.xLabel} →`, 0.032, { anchorX: 1, background: null, color: '#8ea2ff' });
      x.position.set(L.width / 2 + 0.05, Math.min(0, L.yAxis.zeroY) - 0.016, (L.depth || 0.1) / 2 + 0.07);
      x.center.set(0, 1);  // just right of the last category label, on the same row
      g.add(x);
    }
  }

  _buildLegend(L, g) {
    if (L.legend.length < 2) return;
    const x0 = L.width / 2 + 0.08;
    L.legend.slice(0, 10).forEach((item, i) => {
      const y = L.height - i * 0.055;
      const sw = new THREE.Mesh(new THREE.BoxGeometry(0.03, 0.03, 0.01), new THREE.MeshBasicMaterial({ color: item.color }));
      sw.position.set(x0, y, 0);
      g.add(sw);
      const lbl = makeLabel(item.name.length > 26 ? item.name.slice(0, 25) + '…' : item.name, 0.03, { anchorX: 0, background: null });
      lbl.position.set(x0 + 0.03, y, 0);
      g.add(lbl);
    });
  }

  // ------------------------------------------------------------------ interaction
  setHover(mesh) {
    if (this.hovered === mesh) return;
    if (this.hovered && this.hovered !== this.selected) this._tint(this.hovered, 0x000000);
    this.hovered = mesh;
    if (mesh) {
      if (mesh !== this.selected) this._tint(mesh, 0x333333);
      this._showTooltip(mesh);
    } else if (this.selected) {
      this._showTooltip(this.selected);
    } else {
      this.tooltip.visible = false;
    }
  }

  select(mesh) {
    if (this.selected && this.selected !== mesh) this._tint(this.selected, 0x000000);
    this.selected = mesh;
    if (mesh) {
      this._tint(mesh, 0x666666);
      this._showTooltip(mesh);
    } else if (!this.hovered) {
      this.tooltip.visible = false;
    }
  }

  _tint(mesh, hex) {
    if (mesh.material && mesh.material.emissive) mesh.material.emissive.setHex(hex);
  }

  _showTooltip(mesh) {
    const u = mesh.userData;
    const series = this.layout && this.layout.legend.length > 1 ? `${u.seriesName}\n` : '';
    updateLabel(this.tooltip, `${series}${u.label}: ${formatValue(u.value)}`, 0.045,
      { depthTest: false, background: 'rgba(242,163,58,0.96)', color: '#2b1a00' });
    mesh.getWorldPosition(tmpV);
    this.root.worldToLocal(tmpV);
    const top = u.kind === 'bar' ? u.baseY + u.height : tmpV.y;
    this.tooltip.position.set(tmpV.x, Math.max(top, tmpV.y) + 0.07, tmpV.z + 0.05);
    this.tooltip.visible = true;
  }

  // grow-in animation for bars; call every frame
  tick(dt) {
    if (this.growT >= 1) return;
    this.growT = Math.min(1, this.growT + dt * 2.2);
    const k = 1 - (1 - this.growT) ** 3;
    for (const m of this.pickables) {
      const u = m.userData;
      if (u.kind === 'bar') {
        const h = Math.max(u.height * k, 0.0005);
        m.scale.y = h;
        m.position.y = u.negative ? u.zeroY - h / 2 : u.zeroY + h / 2;
      } else if (u.kind === 'point') {
        m.scale.setScalar(Math.max(k, 0.01));
      }
    }
  }
}
