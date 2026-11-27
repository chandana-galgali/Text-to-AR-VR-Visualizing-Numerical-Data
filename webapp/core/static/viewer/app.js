// Text-to-AR/VR viewer: desktop 3D, immersive VR, immersive AR (WebXR) and a
// webcam "camera AR" preview for laptops, all driven by one chart spec.
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { computeLayout, setValue, niceNumber, formatValue, PALETTE } from './chart-model.js';
import { ChartView } from './chart-view.js';
import { VRPanel } from './vr-panel.js';

const root = document.getElementById('viewer-root');
const ui = buildUI(root);

// ----------------------------------------------------------------------------- state
let spec = null;
let originalSpec = null;
const state = {
  chartType: 'bar', hiddenSeries: new Set(), hiddenPoints: new Set(), topN: 0, step: 1,
  selected: null, seriesCursor: -1, saving: false, mode: 'desktop',
};
const saveUrl = root.dataset.saveUrl || '';
const csrf = root.dataset.csrf || readCookie('csrftoken');

// ----------------------------------------------------------------------------- three.js
const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.setSize(ui.stage.clientWidth, ui.stage.clientHeight);
renderer.xr.enabled = true;
ui.stage.appendChild(renderer.domElement);

const scene = new THREE.Scene();
const BG = new THREE.Color(0x0b1120);
scene.background = BG;
scene.add(new THREE.HemisphereLight(0xffffff, 0x334155, 1.1));
const sun = new THREE.DirectionalLight(0xffffff, 1.6);
sun.position.set(1, 2, 1.5);
scene.add(sun);

const camera = new THREE.PerspectiveCamera(50, ui.stage.clientWidth / ui.stage.clientHeight, 0.01, 50);
const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;

const vrRoom = buildVrRoom();
scene.add(vrRoom);
vrRoom.visible = false;

const chart = new ChartView();
scene.add(chart.root);

const panel = new VRPanel(onPanelAction);
panel.mesh.visible = false;
scene.add(panel.mesh);

const raycaster = new THREE.Raycaster();
const tmpMat = new THREE.Matrix4();
const pointer = new THREE.Vector2();
const clock = new THREE.Clock();

function placeForDesktop() {
  chart.root.position.set(0, 0, 0);
  chart.root.rotation.set(0, 0, 0);
  chart.root.scale.setScalar(1);
  camera.position.set(0.15, 0.55, 1.55);
  controls.target.set(0, 0.33, 0);
  controls.update();
}

// ----------------------------------------------------------------------------- render
function render({ animate = false } = {}) {
  if (!spec) return;
  const layout = computeLayout(spec, state);
  chart.build(layout, { animate });
  syncSelection();
  updateDomPanel();
  panel.draw(panelState());
}

function syncSelection() {
  if (!state.selected) return;
  const m = chart.pickables.find((p) => p.userData.series === state.selected.series && p.userData.point === state.selected.point);
  if (m) { chart.select(m); state.selected = { ...m.userData }; } else { chart.select(null); state.selected = null; }
}

function panelState() {
  const visible = spec ? spec.series.map((_, i) => i).filter((i) => !state.hiddenSeries.has(i)) : [];
  let seriesLabel = 'Series: all';
  if (spec && spec.series.length > 1 && visible.length === 1) seriesLabel = `Only: ${spec.series[visible[0]].name}`;
  return { ...state, seriesLabel };
}

renderer.setAnimationLoop((time, frame) => {
  const dt = clock.getDelta();
  chart.tick(dt);
  if (renderer.xr.isPresenting) {
    if (state.mode === 'vr') updateVR(frame);
    if (state.mode === 'ar') updateAR(frame);
  } else {
    controls.update();
  }
  renderer.render(scene, camera);
});

window.addEventListener('resize', onResize);
new ResizeObserver(onResize).observe(ui.stage);
function onResize() {
  if (renderer.xr.isPresenting) return;
  const w = ui.stage.clientWidth, h = ui.stage.clientHeight;
  if (!w || !h) return;
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
  renderer.setSize(w, h);
}

// ----------------------------------------------------------------------------- desktop picking
let downAt = null;
renderer.domElement.addEventListener('pointerdown', (e) => { downAt = [e.clientX, e.clientY]; });
renderer.domElement.addEventListener('pointermove', (e) => {
  if (renderer.xr.isPresenting) return;
  chart.setHover(pickAt(e));
});
renderer.domElement.addEventListener('pointerup', (e) => {
  if (renderer.xr.isPresenting || !downAt) return;
  const moved = Math.hypot(e.clientX - downAt[0], e.clientY - downAt[1]);
  downAt = null;
  if (moved > 5) return; // that was an orbit drag
  selectMesh(pickAt(e));
});
function pickAt(e) {
  const r = renderer.domElement.getBoundingClientRect();
  pointer.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
  raycaster.setFromCamera(pointer, camera);
  return raycaster.intersectObjects(chart.pickables, false)[0]?.object || null;
}
function selectMesh(mesh) {
  chart.select(mesh);
  state.selected = mesh ? { ...mesh.userData } : null;
  updateDomPanel();
  panel.draw(panelState());
  if (mesh) highlightRow(mesh.userData.point);
}

// ----------------------------------------------------------------------------- editing (shared)
function editSelected(delta) {
  if (!state.selected) { flash('Select a bar or point first'); return; }
  const { series, point } = state.selected;
  const cur = spec.series[series].values[point] ?? 0;
  const next = Number((cur + delta).toPrecision(12));
  spec = setValue(spec, series, point, next);
  state.selected.value = next;
  render();
}

function setChartType(t) {
  state.chartType = t;
  render({ animate: true });
}

function cycleSeries() {
  const n = spec.series.length;
  if (n < 2) { flash('Only one series'); return; }
  state.seriesCursor = (state.seriesCursor + 1) % (n + 1);
  state.hiddenSeries = new Set();
  if (state.seriesCursor < n) spec.series.forEach((_, i) => { if (i !== state.seriesCursor) state.hiddenSeries.add(i); });
  render({ animate: true });
}

function zoom(factor) {
  const s = THREE.MathUtils.clamp(chart.root.scale.x * factor, 0.1, 4);
  chart.root.scale.setScalar(s);
  if (!renderer.xr.isPresenting) { camera.position.lerp(controls.target, 1 - 1 / factor); controls.update(); }
}

function resetAll() {
  spec = structuredClone(originalSpec);
  state.hiddenSeries = new Set(); state.hiddenPoints = new Set(); state.topN = 0; state.seriesCursor = -1;
  state.selected = null; state.chartType = spec.chart_type === 'line' ? 'line' : 'bar';
  if (state.mode === 'desktop') placeForDesktop();
  render({ animate: true });
}

async function save() {
  if (!saveUrl) { download(); flash('No server here: downloaded the JSON instead'); return; }
  state.saving = true; panel.draw(panelState());
  try {
    const res = await fetch(saveUrl, {
      method: 'PUT', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
      body: JSON.stringify({ title: spec.title, chart_type: state.chartType, x: spec.x, series: spec.series }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.error || res.statusText);
    originalSpec = structuredClone(spec);
    flash('Saved ✓');
  } catch (err) {
    flash('Save failed: ' + err.message);
  } finally {
    state.saving = false; panel.draw(panelState());
  }
}

function onPanelAction(id) {
  if (id === 'inc') editSelected(state.step);
  else if (id === 'dec') editSelected(-state.step);
  else if (id === 'step') { state.step = state.step >= 1000 * baseStep() ? baseStep() : state.step * 10; panel.draw(panelState()); }
  else if (id.startsWith('type:')) setChartType(id.slice(5));
  else if (id === 'series') cycleSeries();
  else if (id === 'hidepoint') {
    if (!state.selected) { flash('Select a point first'); return; }
    state.hiddenPoints.add(state.selected.point); state.selected = null; chart.select(null); render();
  } else if (id === 'showall') { state.hiddenPoints = new Set(); state.hiddenSeries = new Set(); state.seriesCursor = -1; state.topN = 0; render(); }
  else if (id === 'zoomin') zoom(1.2);
  else if (id === 'zoomout') zoom(1 / 1.2);
  else if (id === 'reset') resetAll();
  else if (id === 'save') save();
}

function baseStep() {
  const vals = spec.series.flatMap((s) => s.values).filter((v) => Number.isFinite(v));
  const max = vals.length ? Math.max(...vals.map(Math.abs)) : 10;
  return niceNumber(max / 50 || 1, true);
}

// ----------------------------------------------------------------------------- VR
const controllers = [];
let grabbing = null;
function setupControllers() {
  for (let i = 0; i < 2; i++) {
    const c = renderer.xr.getController(i);
    const geo = new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(0, 0, 0), new THREE.Vector3(0, 0, -1)]);
    const ray = new THREE.Line(geo, new THREE.LineBasicMaterial({ color: 0x93c5fd }));
    ray.scale.z = 3;
    ray.name = 'ray';
    c.add(ray);
    c.addEventListener('connected', (e) => { c.userData.inputSource = e.data; ray.visible = e.data.targetRayMode !== 'screen'; });
    c.addEventListener('disconnected', () => { c.userData.inputSource = null; });
    c.addEventListener('selectstart', () => onXRSelect(c));
    c.addEventListener('squeezestart', () => {
      if (state.mode !== 'vr') return;
      grabbing = c; c.attach(chart.root);
    });
    c.addEventListener('squeezeend', () => { if (grabbing === c) { scene.attach(chart.root); grabbing = null; } });
    scene.add(c);
    controllers.push(c);
  }
}
setupControllers();

function rayFrom(c) {
  tmpMat.identity().extractRotation(c.matrixWorld);
  raycaster.ray.origin.setFromMatrixPosition(c.matrixWorld);
  raycaster.ray.direction.set(0, 0, -1).applyMatrix4(tmpMat);
}

function intersectXR(c) {
  rayFrom(c);
  const targets = panel.mesh.visible ? [panel.mesh, ...chart.pickables] : chart.pickables;
  return raycaster.intersectObjects(targets, false)[0] || null;
}

function updateVR() {
  let hoverMesh = null;
  for (const c of controllers) {
    if (!c.userData.inputSource) continue;
    const hit = intersectXR(c);
    const ray = c.getObjectByName('ray');
    if (ray) ray.scale.z = hit ? hit.distance : 3;
    if (hit && hit.object === panel.mesh) panel.hover(hit.uv, panelState());
    else if (hit) hoverMesh = hit.object;
    // thumbsticks: up/down = zoom, left/right = rotate the chart
    const gp = c.userData.inputSource.gamepad;
    if (gp && gp.axes && gp.axes.length >= 2) {
      const ax = gp.axes.length >= 4 ? gp.axes[2] : gp.axes[0];
      const ay = gp.axes.length >= 4 ? gp.axes[3] : gp.axes[1];
      if (Math.abs(ay) > 0.25) chart.root.scale.setScalar(THREE.MathUtils.clamp(chart.root.scale.x * (1 - ay * 0.015), 0.2, 4));
      if (Math.abs(ax) > 0.25) chart.root.rotation.y -= ax * 0.03;
    }
  }
  chart.setHover(hoverMesh);
}

function onXRSelect(c) {
  const hit = intersectXR(c);
  if (hit && hit.object === panel.mesh) { panel.click(hit.uv); return; }
  if (hit) { selectMesh(hit.object); return; }
  // AR: tapping empty space while a surface is detected moves the chart onto that surface
  if (state.mode === 'ar' && reticle.visible) { placeOnReticle(); return; }
  selectMesh(null);
}

async function enterVR() {
  if (!navigator.xr) return xrHelp('vr');
  if (!(await navigator.xr.isSessionSupported('immersive-vr').catch(() => false))) return xrHelp('vr');
  const session = await navigator.xr.requestSession('immersive-vr', { optionalFeatures: ['local-floor', 'bounded-floor'] });
  state.mode = 'vr';
  renderer.xr.setReferenceSpaceType('local-floor');
  await renderer.xr.setSession(session);
  scene.background = BG;
  vrRoom.visible = true;
  chart.root.position.set(0, 0.85, -1.25);
  chart.root.rotation.set(0, 0, 0);
  chart.root.scale.setScalar(1);
  panel.mesh.visible = true;
  panel.mesh.position.set(-1.0, 1.15, -0.95);
  panel.mesh.rotation.set(-0.15, 0.65, 0);
  panel.draw(panelState());
  session.addEventListener('end', exitXR);
}

// ----------------------------------------------------------------------------- AR
// The chart is shown immediately, floating ~1 m in front of you, so AR always
// shows something even when the device/emulator never reports a surface.
// If surface detection (hit-test) works, a cyan ring appears on the surface:
// tap empty space to drop the chart onto it.
let hitTestSource = null;
let arNeedsPlacement = false;
const reticle = new THREE.Mesh(new THREE.RingGeometry(0.06, 0.08, 32).rotateX(-Math.PI / 2),
  new THREE.MeshBasicMaterial({ color: 0x22d3ee }));
reticle.matrixAutoUpdate = false;
reticle.visible = false;
scene.add(reticle);

async function enterAR() {
  if (!navigator.xr) return xrHelp('ar');
  if (!(await navigator.xr.isSessionSupported('immersive-ar').catch(() => false))) return xrHelp('ar');
  const session = await navigator.xr.requestSession('immersive-ar', {
    optionalFeatures: ['hit-test', 'dom-overlay', 'local-floor'], domOverlay: { root: ui.arOverlay },
  });
  state.mode = 'ar';
  renderer.xr.setReferenceSpaceType('local');
  await renderer.xr.setSession(session);
  scene.background = null;
  vrRoom.visible = false;
  chart.root.visible = true;
  arNeedsPlacement = true;          // done on the first frame, when the camera pose is known
  ui.arOverlay.hidden = false;
  session.addEventListener('end', exitXR);
  hitTestSource = null;
  try {
    const viewerSpace = await session.requestReferenceSpace('viewer');
    hitTestSource = await session.requestHitTestSource({ space: viewerSpace });
    ui.arHint.textContent = 'The chart floats in front of you. When a cyan ring appears on a surface, tap empty space to put the chart there.';
  } catch {
    ui.arHint.textContent = 'The chart floats in front of you (this device has no surface detection).';
  }
}

function updateAR(frame) {
  if (arNeedsPlacement) { placeInFront(); arNeedsPlacement = false; }
  reticle.visible = false;
  if (frame && hitTestSource) {
    const results = frame.getHitTestResults(hitTestSource);
    if (results.length) {
      const pose = results[0].getPose(renderer.xr.getReferenceSpace());
      if (pose) { reticle.visible = true; reticle.matrix.fromArray(pose.transform.matrix); }
    }
  }
  updateVR(); // hover / thumbstick logic works for AR controllers and screen taps too
}

function facePlayer(p) {
  const cp = new THREE.Vector3().setFromMatrixPosition(renderer.xr.getCamera().matrixWorld);
  chart.root.rotation.set(0, Math.atan2(cp.x - p.x, cp.z - p.z), 0);
}

function placeInFront() {
  const cam = renderer.xr.getCamera();
  const cp = new THREE.Vector3().setFromMatrixPosition(cam.matrixWorld);
  const fwd = new THREE.Vector3(0, 0, -1).applyQuaternion(new THREE.Quaternion().setFromRotationMatrix(cam.matrixWorld));
  fwd.y = 0;
  if (fwd.lengthSq() < 1e-6) fwd.set(0, 0, -1);
  fwd.normalize();
  const p = cp.clone().addScaledVector(fwd, 1.0);
  p.y = cp.y - 0.45;                // a little below eye level
  chart.root.position.copy(p);
  chart.root.scale.setScalar(0.5);  // ~60 cm wide
  facePlayer(p);
  placePanelBeside();
}

function placeOnReticle() {
  const p = new THREE.Vector3().setFromMatrixPosition(reticle.matrix);
  chart.root.position.copy(p);
  chart.root.scale.setScalar(0.4);  // ~48 cm wide on a table
  facePlayer(p);
  placePanelBeside();
  ui.arHint.textContent = 'Placed. Tap a bar or point to inspect it; use the buttons to edit, or tap another surface to move it.';
}

// 3D control panel to the left of the chart (useful with headset/emulator controllers in AR)
function placePanelBeside() {
  const left = new THREE.Vector3(-0.75 * chart.root.scale.x / 0.5, 0.35 * chart.root.scale.x / 0.5, 0.15)
    .applyEuler(chart.root.rotation).add(chart.root.position);
  panel.mesh.position.copy(left);
  panel.mesh.rotation.set(0, chart.root.rotation.y + 0.5, 0);
  panel.mesh.scale.setScalar(chart.root.scale.x / 0.5 * 0.8);
  panel.mesh.visible = true;
  panel.draw(panelState());
}

function exitXR() {
  state.mode = 'desktop';
  hitTestSource = null;
  arNeedsPlacement = false;
  panel.mesh.scale.setScalar(1);
  reticle.visible = false;
  chart.root.visible = true;
  vrRoom.visible = false;
  panel.mesh.visible = false;
  ui.arOverlay.hidden = true;
  if (grabbing) { scene.attach(chart.root); grabbing = null; }
  scene.background = camStream ? null : BG;
  placeForDesktop();
  onResize();
}

// ----------------------------------------------------------------------------- camera AR (laptop webcam)
let camStream = null;
async function toggleCameraAR() {
  if (camStream) {
    camStream.getTracks().forEach((t) => t.stop());
    camStream = null;
    ui.video.hidden = true;
    scene.background = BG;
    ui.btnCam.textContent = '📷 Camera AR';
    return;
  }
  if (!navigator.mediaDevices?.getUserMedia) { flash('This browser cannot open the camera'); return; }
  try {
    camStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' }, audio: false });
  } catch (err) {
    flash('Camera not available: ' + err.message);
    return;
  }
  ui.video.srcObject = camStream;
  ui.video.hidden = false;
  await ui.video.play().catch(() => {});
  scene.background = null;
  ui.btnCam.textContent = '✕ Stop camera';
  flash('Camera AR: the chart is drawn over your webcam feed (no surface tracking). Drag to rotate, scroll to zoom.');
}

// ----------------------------------------------------------------------------- VR room
function buildVrRoom() {
  const g = new THREE.Group();
  const grid = new THREE.GridHelper(12, 24, 0x334155, 0x1e293b);
  g.add(grid);
  const table = new THREE.Mesh(new THREE.CylinderGeometry(0.85, 0.85, 0.04, 48), new THREE.MeshStandardMaterial({ color: 0x1f2937, roughness: 0.8 }));
  table.position.set(0, 0.8, -1.25);
  g.add(table);
  return g;
}

// ----------------------------------------------------------------------------- DOM UI
function buildUI(el) {
  el.innerHTML = `
  <div class="v-stage" id="v-stage"><video id="v-video" class="v-video" playsinline muted hidden></video></div>
  <aside class="v-side">
    <input class="v-title" id="v-title" aria-label="Chart title">
    <div class="v-xr">
      <button id="v-vr" class="v-btn v-primary">🥽 Enter VR</button>
      <button id="v-ar" class="v-btn v-primary">📱 Enter AR</button>
      <button id="v-cam" class="v-btn">📷 Camera AR</button>
    </div>
    <p class="v-xr-note" id="v-xr-note"></p>
    <div class="v-row"><span class="v-lbl">Chart</span>
      <div class="v-seg" id="v-types"><button data-t="bar">Bar</button><button data-t="line">Line</button></div></div>
    <div class="v-row"><span class="v-lbl">Show</span>
      <select id="v-top"><option value="0">all points</option><option value="5">top 5</option><option value="10">top 10</option><option value="15">top 15</option></select>
      <button id="v-showall" class="v-btn v-small">Show all</button></div>
    <div class="v-row v-series" id="v-series"></div>
    <div class="v-sel" id="v-sel">Click a bar or point to inspect and edit it.</div>
    <div class="v-row"><button id="v-dec" class="v-btn">−</button><input id="v-step" type="number" step="any" class="v-step" title="step">
      <button id="v-inc" class="v-btn">+</button></div>
    <details class="v-why" id="v-why"><summary>Why this chart?</summary><div id="v-why-body"></div></details>
    <details class="v-data" open><summary>Data (editable)</summary><div class="v-table-wrap"><table id="v-table"></table></div></details>
    <div class="v-row v-actions"><button id="v-save" class="v-btn v-primary">💾 Save</button><button id="v-dl" class="v-btn">⬇ JSON</button>
      <button id="v-reset" class="v-btn">↺ Reset</button></div>
    <p class="v-flash" id="v-flash" role="status"></p>
  </aside>
  <div id="v-ar-overlay" class="v-ar-overlay" hidden>
    <p id="v-ar-hint" class="v-ar-hint"></p>
    <div class="v-ar-bar">
      <button data-a="dec">−</button><button data-a="inc">+</button><button data-a="type:bar">Bar</button>
      <button data-a="type:line">Line</button><button data-a="move">Move</button>
      <button data-a="exit">Exit</button>
    </div>
  </div>`;
  const $ = (id) => el.querySelector('#' + id);
  return {
    stage: $('v-stage'), video: $('v-video'), title: $('v-title'), btnVR: $('v-vr'), btnAR: $('v-ar'), btnCam: $('v-cam'),
    xrNote: $('v-xr-note'), types: $('v-types'), top: $('v-top'), showAll: $('v-showall'), series: $('v-series'),
    sel: $('v-sel'), dec: $('v-dec'), inc: $('v-inc'), step: $('v-step'), whyBody: $('v-why-body'), table: $('v-table'),
    save: $('v-save'), dl: $('v-dl'), reset: $('v-reset'), flash: $('v-flash'), arOverlay: $('v-ar-overlay'), arHint: $('v-ar-hint'),
  };
}

function wireUI() {
  ui.btnVR.onclick = () => enterVR().catch((e) => flash('Could not start VR: ' + e.message));
  ui.btnAR.onclick = () => enterAR().catch((e) => flash('Could not start AR: ' + e.message));
  ui.btnCam.onclick = toggleCameraAR;
  ui.types.querySelectorAll('button').forEach((b) => { b.onclick = () => setChartType(b.dataset.t); });
  ui.top.onchange = () => { state.topN = Number(ui.top.value); render({ animate: true }); };
  ui.showAll.onclick = () => onPanelAction('showall');
  ui.inc.onclick = () => editSelected(state.step);
  ui.dec.onclick = () => editSelected(-state.step);
  ui.step.onchange = () => { const v = Math.abs(Number(ui.step.value)); if (v > 0) state.step = v; panel.draw(panelState()); };
  ui.title.onchange = () => { spec.title = ui.title.value; render(); };
  ui.save.onclick = save;
  ui.dl.onclick = download;
  ui.reset.onclick = resetAll;
  ui.arOverlay.addEventListener('beforexrselect', (e) => e.preventDefault()); // taps on buttons are not "select"
  ui.arOverlay.querySelectorAll('button').forEach((b) => {
    b.onclick = () => {
      const a = b.dataset.a;
      if (a === 'exit') renderer.xr.getSession()?.end();
      else if (a === 'move') { placeInFront(); ui.arHint.textContent = 'Moved in front of you. Tap a surface ring to drop it there.'; }
      else onPanelAction(a);
    };
  });
  checkXRSupport();
}

async function checkXRSupport() {
  const notes = [];
  const vr = navigator.xr ? await navigator.xr.isSessionSupported('immersive-vr').catch(() => false) : false;
  const ar = navigator.xr ? await navigator.xr.isSessionSupported('immersive-ar').catch(() => false) : false;
  ui.btnVR.classList.toggle('v-muted', !vr);
  ui.btnAR.classList.toggle('v-muted', !ar);
  if (!window.isSecureContext) notes.push('WebXR needs https:// or localhost.');
  if (!vr && !ar) notes.push('No headset/AR phone detected. On a laptop, install the free “Immersive Web Emulator” Chrome extension to try VR and AR, or use 📷 Camera AR.');
  else if (!ar) notes.push('AR needs Chrome on an ARCore Android phone (or the emulator).');
  ui.xrNote.textContent = notes.join(' ');
}

function xrHelp(kind) {
  flash(kind === 'vr'
    ? 'VR not available here. Use a WebXR headset browser (Quest), or Chrome + “Immersive Web Emulator” extension on a laptop.'
    : 'AR not available here. Open this page in Chrome on an ARCore Android phone (https or localhost), or use 📷 Camera AR.');
}

function updateDomPanel() {
  if (!spec) return;
  ui.title.value = spec.title || '';
  ui.types.querySelectorAll('button').forEach((b) => b.classList.toggle('on', b.dataset.t === state.chartType));
  ui.step.value = state.step;
  ui.top.value = String(state.topN || 0);
  // series toggles
  ui.series.innerHTML = '';
  if (spec.series.length > 1) {
    spec.series.forEach((s, i) => {
      const lab = document.createElement('label');
      lab.className = 'v-chip';
      lab.innerHTML = `<input type="checkbox" ${state.hiddenSeries.has(i) ? '' : 'checked'}><i style="background:${PALETTE[i % PALETTE.length]}"></i>${escapeHtml(s.name)}`;
      lab.querySelector('input').onchange = (e) => {
        if (e.target.checked) state.hiddenSeries.delete(i); else state.hiddenSeries.add(i);
        render({ animate: true });
      };
      ui.series.appendChild(lab);
    });
  }
  const sel = state.selected;
  ui.sel.innerHTML = sel
    ? `<b>${escapeHtml(sel.label)}</b> · ${escapeHtml(sel.seriesName)}<br><span class="v-big">${formatValue(sel.value)}</span>`
    : 'Click a bar or point to inspect and edit it.';
  renderTable();
  renderWhy();
}

function renderTable() {
  const t = ui.table;
  const head = `<tr><th></th><th>${escapeHtml(spec.x.label || spec.x.field)}</th>${spec.series.map((s) => `<th>${escapeHtml(s.name)}</th>`).join('')}</tr>`;
  const rows = spec.x.values.map((x, p) => `<tr data-p="${p}" class="${state.hiddenPoints.has(p) ? 'off' : ''}">
    <td><input type="checkbox" data-hide="${p}" ${state.hiddenPoints.has(p) ? '' : 'checked'} title="show/hide"></td>
    <td>${escapeHtml(x)}</td>${spec.series.map((s, si) => `<td><input type="number" step="any" data-s="${si}" data-p="${p}" value="${s.values[p] ?? ''}"></td>`).join('')}</tr>`).join('');
  t.innerHTML = head + rows;
  t.querySelectorAll('input[type=number]').forEach((inp) => {
    inp.onchange = () => {
      const v = inp.value === '' ? null : Number(inp.value);
      if (v !== null && !Number.isFinite(v)) return;
      spec = setValue(spec, Number(inp.dataset.s), Number(inp.dataset.p), v);
      render();
    };
  });
  t.querySelectorAll('input[data-hide]').forEach((cb) => {
    cb.onchange = () => {
      const p = Number(cb.dataset.hide);
      if (cb.checked) state.hiddenPoints.delete(p); else state.hiddenPoints.add(p);
      render({ animate: true });
    };
  });
}

function highlightRow(p) {
  ui.table.querySelectorAll('tr.hl').forEach((r) => r.classList.remove('hl'));
  const row = ui.table.querySelector(`tr[data-p="${p}"]`);
  if (row) { row.classList.add('hl'); row.scrollIntoView({ block: 'nearest' }); }
}

function renderWhy() {
  const r = spec.recommendation || {};
  const reasons = (r.reasons || []).map((x) => `<li>${escapeHtml(x)}</li>`).join('');
  const scores = r.scores ? Object.entries(r.scores).map(([k, v]) => `${k} ${(v * 100).toFixed(0)}%`).join(' · ') : '';
  const nb = (r.neighbors || []).map((n) => `<li><code>${escapeHtml(n.chart_type)}</code> ${escapeHtml(n.summary)} <small>(sim ${n.similarity})</small></li>`).join('');
  const ex = spec.extraction || {};
  const warn = (ex.warnings || []).map((w) => `<li>${escapeHtml(w)}</li>`).join('');
  const notes = (spec.axis_notes || []).map((w) => `<li>${escapeHtml(w)}</li>`).join('');
  ui.whyBody.innerHTML = `
    ${scores ? `<p><b>Scores:</b> ${scores}</p>` : ''}
    ${reasons ? `<ul>${reasons}</ul>` : '<p>No recommendation details (spec was loaded from a file).</p>'}
    ${nb ? `<p><b>Retrieved OGD examples</b></p><ol class="v-nb">${nb}</ol>` : ''}
    ${notes ? `<p><b>Axis mapping</b></p><ul>${notes}</ul>` : ''}
    ${ex.method ? `<p><b>Extraction:</b> ${escapeHtml(ex.method)}${ex.grounding !== undefined ? ` · ${(ex.grounding * 100).toFixed(0)}% of numbers found in your text` : ''}</p>` : ''}
    ${warn ? `<ul class="v-warn">${warn}</ul>` : ''}`;
}

let flashTimer = null;
function flash(msg) {
  ui.flash.textContent = msg;
  if (ui.arHint && state.mode === 'ar') ui.arHint.textContent = msg;
  panel.status = msg;
  if (spec) panel.draw(panelState());
  clearTimeout(flashTimer);
  flashTimer = setTimeout(() => { ui.flash.textContent = ''; panel.status = ''; if (spec) panel.draw(panelState()); }, 5000);
}

function download() {
  const blob = new Blob([JSON.stringify({ ...spec, chart_type: state.chartType }, null, 2)], { type: 'application/json' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = (spec.title || 'chart').replace(/[^a-z0-9]+/gi, '-').toLowerCase() + '.json';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

function escapeHtml(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
function readCookie(name) {
  return document.cookie.split('; ').find((r) => r.startsWith(name + '='))?.split('=')[1] || '';
}

// ----------------------------------------------------------------------------- boot
async function loadSpec() {
  const inline = document.getElementById('spec-data');
  if (inline) return JSON.parse(inline.textContent);
  const url = new URLSearchParams(location.search).get('spec') || root.dataset.specUrl;
  if (!url) throw new Error('no chart spec given');
  const res = await fetch(url);
  if (!res.ok) throw new Error(`could not load ${url} (${res.status})`);
  return res.json();
}

async function boot() {
  wireUI();
  placeForDesktop();
  try {
    spec = await loadSpec();
  } catch (err) {
    flash('Could not load chart: ' + err.message);
    return;
  }
  originalSpec = structuredClone(spec);
  state.chartType = spec.chart_type === 'line' ? 'line' : 'bar';
  state.step = baseStep();
  render({ animate: true });
  window.__viewer = { get spec() { return spec; }, state, chart, panel, setChartType, editSelected, selectMesh, render, enterAR, enterVR, renderer };
}

boot();
