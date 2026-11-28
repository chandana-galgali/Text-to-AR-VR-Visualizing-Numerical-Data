// Text rendering for 3D: canvas -> texture -> sprite. Sprites always face the
// viewer, which keeps labels readable from any angle in VR and AR.
import * as THREE from 'three';

const cache = new Map();

export function textTexture(text, { fontSize = 48, color = '#e8ecf5', background = 'rgba(23,30,51,0.88)', padding = 18, bold = false } = {}) {
  const key = [text, fontSize, color, background, padding, bold].join('|');
  if (cache.has(key)) return cache.get(key);
  const canvas = document.createElement('canvas');
  const ctx = canvas.getContext('2d');
  const font = `${bold ? '700 ' : '500 '}${fontSize}px Manrope, "Segoe UI", Arial, sans-serif`;
  ctx.font = font;
  const lines = String(text).split('\n');
  const w = Math.ceil(Math.max(...lines.map((l) => ctx.measureText(l).width)) + padding * 2);
  const lineH = Math.ceil(fontSize * 1.25);
  const h = lineH * lines.length + padding * 2;
  canvas.width = Math.max(2, w);
  canvas.height = Math.max(2, h);
  ctx.font = font;
  if (background) {
    ctx.fillStyle = background;
    const r = Math.min(18, h / 2);
    ctx.beginPath();
    ctx.moveTo(r, 0); ctx.lineTo(canvas.width - r, 0); ctx.quadraticCurveTo(canvas.width, 0, canvas.width, r);
    ctx.lineTo(canvas.width, canvas.height - r); ctx.quadraticCurveTo(canvas.width, canvas.height, canvas.width - r, canvas.height);
    ctx.lineTo(r, canvas.height); ctx.quadraticCurveTo(0, canvas.height, 0, canvas.height - r);
    ctx.lineTo(0, r); ctx.quadraticCurveTo(0, 0, r, 0); ctx.fill();
  }
  ctx.fillStyle = color;
  ctx.textBaseline = 'middle';
  ctx.textAlign = 'center';
  lines.forEach((l, i) => ctx.fillText(l, canvas.width / 2, padding + lineH * (i + 0.5)));
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 4;
  const entry = { texture: tex, aspect: canvas.width / canvas.height };
  if (cache.size > 600) cache.clear();
  cache.set(key, entry);
  return entry;
}

// height: world-space height of the label in metres
export function makeLabel(text, height = 0.035, opts = {}) {
  const { texture, aspect } = textTexture(text, opts);
  const mat = new THREE.SpriteMaterial({ map: texture, transparent: true, depthWrite: false, depthTest: opts.depthTest ?? true });
  const sprite = new THREE.Sprite(mat);
  sprite.scale.set(height * aspect, height, 1);
  sprite.center.set(opts.anchorX ?? 0.5, opts.anchorY ?? 0.5);
  sprite.renderOrder = opts.renderOrder ?? 2;
  sprite.userData.isLabel = true;
  return sprite;
}

export function updateLabel(sprite, text, height = 0.035, opts = {}) {
  const { texture, aspect } = textTexture(text, opts);
  sprite.material.map = texture;
  sprite.material.needsUpdate = true;
  sprite.scale.set(height * aspect, height, 1);
}
