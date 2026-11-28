// Text-to-AR/VR viewer: desktop 3D, immersive VR, immersive AR (WebXR) and a
// webcam "camera AR" preview for laptops, all driven by one chart spec.
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { XRControllerModelFactory } from 'three/addons/webxr/XRControllerModelFactory.js';
import { computeLayout, setValue, niceNumber, formatValue, PALETTE } from './chart-model.js';
import { ChartView } from './chart-view.js';
import { VRPanel } from './vr-panel.js';
import { makeLabel, updateLabel } from './labels.js';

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
const BG = new THREE.Color(0x0f1424);          // deep navy stage
scene.background = BG;
scene.add(new THREE.HemisphereLight(0xdfe6ff, 0x1a2036, 1.15));
const sun = new THREE.DirectionalLight(0xffffff, 1.5);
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

// a round plinth under the chart on the desktop view
const plinth = new THREE.Mesh(new THREE.CylinderGeometry(0.95, 1.0, 0.04, 64),
  new THREE.MeshStandardMaterial({ color: 0x1b2339, roughness: 0.9 }));
plinth.position.set(0, -0.12, 0);  // well below the floor, so the category labels under the chart stay visible
scene.add(plinth);

const panel = new VRPanel(onPanelAction);
panel.mesh.visible = false;
scene.add(panel.mesh);

const raycaster = new THREE.Raycaster();
const tmpMat = new THREE.Matrix4();
const pointer = new THREE.Vector2();
const clock = new THREE.Clock();
const HINT_DESKTOP = 'Drag to turn the chart, scroll to zoom, click a bar or point to edit it';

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
  return { ...state, seriesLabel, showHelp, mode: state.mode };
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
  const hit = pickAt(e);
  if (!hit && camStream) { moveChartToScreenPoint(e); return; }  // webcam mode: click empty space = place chart there
  selectMesh(hit);
});

// Webcam mode has no surface tracking, so "the floor" is the plane the chart stands on (y = 0).
const groundPlane = new THREE.Plane(new THREE.Vector3(0, 1, 0), 0);
function moveChartToScreenPoint(e) {
  const r = renderer.domElement.getBoundingClientRect();
  pointer.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
  raycaster.setFromCamera(pointer, camera);
  const p = new THREE.Vector3();
  if (!raycaster.ray.intersectPlane(groundPlane, p)) { flash('Click lower down: the chart can only stand on the floor plane.'); return; }
  const shift = p.clone().sub(chart.root.position);
  chart.root.position.set(p.x, 0, p.z);
  camera.position.add(new THREE.Vector3(shift.x, 0, shift.z));
  controls.target.set(p.x, 0.33, p.z);
  controls.update();
}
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
  else if (id === 'rotl') chart.root.rotation.y += Math.PI / 12;
  else if (id === 'rotr') chart.root.rotation.y -= Math.PI / 12;
  else if (id === 'help') { clearTimeout(helpTimer); showHelp = !showHelp; setHelpVisible(showHelp); panel.draw(panelState()); }
  else if (id === 'exit') renderer.xr.getSession()?.end();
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
// Each controller gets: a pointer ray, its real 3D model (from the WebXR input
// profiles, i.e. the actual Quest/Index/... controller), and a floating help card
// saying what its buttons do. The card also shows the live thumbstick reading,
// which makes it obvious whether stick input is arriving.
const controllers = [];
const helpCards = [];
let grabbing = null;
let showHelp = true;
const modelFactory = new XRControllerModelFactory();
const HELP_TEXT = 'Trigger  select a bar / press panel buttons\nGrip  hold to grab and move the chart\nThumbstick  up/down zoom, left/right rotate';

function setupControllers() {
  for (let i = 0; i < 2; i++) {
    const c = renderer.xr.getController(i);
    const geo = new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(0, 0, 0), new THREE.Vector3(0, 0, -1)]);
    const ray = new THREE.Line(geo, new THREE.LineBasicMaterial({ color: 0xf2a33a }));
    ray.scale.z = 3;
    ray.name = 'ray';
    c.add(ray);
    c.addEventListener('connected', (e) => {
      c.userData.inputSource = e.data;
      ray.visible = e.data.targetRayMode !== 'screen';
      grip.visible = e.data.targetRayMode === 'tracked-pointer';
    });
    c.addEventListener('disconnected', () => { c.userData.inputSource = null; });
    c.addEventListener('selectstart', () => onXRSelect(c));
    c.addEventListener('squeezestart', () => {
      if (state.mode === 'desktop') return;
      grabbing = c; c.attach(chart.root);
    });
    c.addEventListener('squeezeend', () => { if (grabbing === c) { scene.attach(chart.root); grabbing = null; } });
    scene.add(c);
    controllers.push(c);

    const grip = renderer.xr.getControllerGrip(i);
    try { grip.add(modelFactory.createControllerModel(grip)); } catch { /* model is optional */ }
    const card = makeLabel(HELP_TEXT, 0.034, { depthTest: false, renderOrder: 12, fontSize: 40,
      background: 'rgba(21,32,59,0.92)', color: '#ffffff' });
    card.position.set(0, 0.08, -0.02);
    card.userData.isHelp = true;
    grip.add(card);
    helpCards.push(card);
    scene.add(grip);
  }
}
setupControllers();

function setHelpVisible(on) { helpCards.forEach((h) => { h.visible = on; }); }
// Help cards show for the first 20 seconds of a session, then get out of the way.
let helpTimer = null;
function showHelpBriefly() {
  showHelp = true;
  setHelpVisible(true);
  clearTimeout(helpTimer);
  helpTimer = setTimeout(() => { showHelp = false; setHelpVisible(false); panel.draw(panelState()); }, 20000);
}

// Thumbstick axes differ between devices: xr-standard puts the stick on axes 2/3,
// some controllers (and some emulators) on 0/1. Use whichever pair is moving.
function readStick(gp) {
  const a = gp?.axes || [];
  const hi = [a[2] || 0, a[3] || 0];
  const lo = [a[0] || 0, a[1] || 0];
  return Math.abs(hi[0]) + Math.abs(hi[1]) >= Math.abs(lo[0]) + Math.abs(lo[1]) ? hi : lo;
}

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
    if (gp) {
      const [ax, ay] = readStick(gp);
      if (Math.abs(ay) > 0.15) chart.root.scale.setScalar(THREE.MathUtils.clamp(chart.root.scale.x * (1 - ay * 0.02), 0.15, 4));
      if (Math.abs(ax) > 0.15) chart.root.rotation.y -= ax * 0.035;
      const i = controllers.indexOf(c);
      if (helpCards[i]?.visible && (Math.abs(ax) > 0.05 || Math.abs(ay) > 0.05) !== !!helpCards[i].userData.moving) {
        helpCards[i].userData.moving = Math.abs(ax) > 0.05 || Math.abs(ay) > 0.05;
        updateLabel(helpCards[i], helpCards[i].userData.moving ? `${HELP_TEXT}\nStick is moving` : HELP_TEXT, 0.034,
          { depthTest: false, fontSize: 40, background: 'rgba(21,32,59,0.92)', color: '#ffffff' });
      }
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
  plinth.visible = false;
  showHelpBriefly();
  chart.root.position.set(0, 0.85, -1.25);
  chart.root.rotation.set(0, 0, 0);
  chart.root.scale.setScalar(1);
  panel.mesh.visible = true;
  panel.mesh.position.set(-1.0, 1.15, -0.95);
  panel.mesh.rotation.set(-0.15, 0.65, 0);
  panel.draw(panelState());
  session.addEventListener('end', exitXR);
  document.body.classList.add('in-xr');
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
  plinth.visible = false;
  showHelpBriefly();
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
  plinth.visible = !camStream;
  panel.mesh.visible = false;
  ui.arOverlay.hidden = true;
  document.body.classList.remove('in-xr');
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
    plinth.visible = true;
    ui.btnCam.textContent = 'Show over my webcam';
    ui.hint.textContent = HINT_DESKTOP;
    placeForDesktop();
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
  plinth.visible = false;
  ui.btnCam.textContent = 'Stop webcam';
  ui.hint.textContent = 'Click anywhere on the picture to move the chart there. Drag to turn it, scroll to resize.';
  flash('Webcam view: the chart is drawn over your camera picture. It does not track surfaces; use a phone for real AR.');
}

// ----------------------------------------------------------------------------- VR room
function buildVrRoom() {
  const g = new THREE.Group();
  const floor = new THREE.Mesh(new THREE.CircleGeometry(8, 64).rotateX(-Math.PI / 2),
    new THREE.MeshStandardMaterial({ color: 0x141b2e, roughness: 1 }));
  g.add(floor);
  const grid = new THREE.GridHelper(16, 32, 0x3a4566, 0x232c47);
  grid.position.y = 0.002;
  g.add(grid);
  const table = new THREE.Mesh(new THREE.CylinderGeometry(0.85, 0.9, 0.8, 64), new THREE.MeshStandardMaterial({ color: 0x1f2840, roughness: 0.9 }));
  table.position.set(0, 0.4, -1.25);
  g.add(table);
  return g;
}

// ----------------------------------------------------------------------------- DOM UI
function buildUI(el) {
  const back = el.dataset.backUrl || '';
  el.innerHTML = `
  <div class="v-stage" id="v-stage">
    <video id="v-video" class="v-video" playsinline muted hidden></video>
    <p class="v-hint" id="v-hint">Drag to turn the chart, scroll to zoom, click a bar or point to edit it</p>
  </div>
  <aside class="v-side" aria-label="Chart controls">
    <header class="v-head">
      ${back ? `<a class="v-back" href="${back}">New chart</a>` : ''}
      <input class="v-title" id="v-title" aria-label="Chart title" spellcheck="false">
      <p class="v-sub" id="v-sub"></p>
    </header>

    <section class="v-enter" aria-label="Open in VR or AR">
      <button id="v-vr" class="v-go"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 8.5A2.5 2.5 0 0 1 5.5 6h13A2.5 2.5 0 0 1 21 8.5v6a2.5 2.5 0 0 1-2.5 2.5h-3.2l-1.9-2.4a1.8 1.8 0 0 0-2.8 0L8.7 17H5.5A2.5 2.5 0 0 1 3 14.5z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/><circle cx="8" cy="11.5" r="1.6" fill="currentColor"/><circle cx="16" cy="11.5" r="1.6" fill="currentColor"/></svg>Enter VR</button>
      <button id="v-ar" class="v-go"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="6" y="2.5" width="12" height="19" rx="2.5" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M9.5 9l2.5-1.4L14.5 9v3L12 13.4 9.5 12z" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/></svg>Enter AR</button>
      <button id="v-cam" class="v-ghost">Show over my webcam</button>
      <p class="v-xr-note" id="v-xr-note"></p>
    </section>

    <section class="v-sel" aria-live="polite">
      <div id="v-sel-body" class="v-sel-body"></div>
      <div class="v-stepper">
        <button id="v-dec" class="v-round" aria-label="Decrease value">−</button>
        <label class="v-step"><span>by</span><input id="v-step" type="number" step="any" min="0" inputmode="decimal" aria-label="Step size"></label>
        <button id="v-inc" class="v-round" aria-label="Increase value">+</button>
      </div>
    </section>

    <section class="v-group">
      <div class="v-field"><span>Chart</span>
        <div class="v-seg" id="v-types" role="group" aria-label="Chart type"><button data-t="bar">Bar</button><button data-t="line">Line</button></div></div>
      <div class="v-field"><span>Show</span>
        <select id="v-top" aria-label="How many points"><option value="0">All points</option><option value="5">Top 5</option><option value="10">Top 10</option><option value="15">Top 15</option></select>
        <button id="v-showall" class="v-link">Show hidden</button></div>
      <div class="v-series" id="v-series"></div>
    </section>

    <details class="v-fold" open><summary>Data</summary><div class="v-table-wrap"><table id="v-table"></table></div></details>
    <details class="v-fold"><summary>Why this chart</summary><div id="v-why-body" class="v-why"></div></details>

    <footer class="v-actions">
      <button id="v-save" class="v-solid">Save changes</button>
      <button id="v-dl" class="v-ghost">Download JSON</button>
      <button id="v-reset" class="v-ghost">Reset</button>
    </footer>
    <p class="v-flash" id="v-flash" role="status"></p>
  </aside>
  <div id="v-ar-overlay" class="v-ar-overlay" hidden>
    <div class="v-ar-top"><p id="v-ar-hint" class="v-ar-hint"></p><button data-a="exit" class="v-exit">Exit AR</button></div>
    <div class="v-ar-bar">
      <button data-a="dec">−</button><button data-a="inc">+</button>
      <button data-a="type:bar">Bar</button><button data-a="type:line">Line</button>
      <button data-a="rotl">⟲</button><button data-a="rotr">⟳</button><button data-a="move">Bring here</button>
    </div>
  </div>`;
  const $ = (id) => el.querySelector('#' + id);
  return {
    stage: $('v-stage'), video: $('v-video'), hint: $('v-hint'), title: $('v-title'), sub: $('v-sub'),
    btnVR: $('v-vr'), btnAR: $('v-ar'), btnCam: $('v-cam'), xrNote: $('v-xr-note'), types: $('v-types'), top: $('v-top'),
    showAll: $('v-showall'), series: $('v-series'), selBody: $('v-sel-body'), dec: $('v-dec'), inc: $('v-inc'),
    step: $('v-step'), whyBody: $('v-why-body'), table: $('v-table'), save: $('v-save'), dl: $('v-dl'),
    reset: $('v-reset'), flash: $('v-flash'), arOverlay: $('v-ar-overlay'), arHint: $('v-ar-hint'),
  };
}

function wireUI() {
  ui.btnVR.onclick = () => enterVR().catch((e) => flash('Could not start VR: ' + e.message));
  ui.btnAR.onclick = () => enterAR().then(() => document.body.classList.add('in-xr')).catch((e) => flash('Could not start AR: ' + e.message));
  ui.btnCam.onclick = toggleCameraAR;
  ui.types.querySelectorAll('button').forEach((b) => { b.onclick = () => setChartType(b.dataset.t); });
  ui.top.onchange = () => { state.topN = Number(ui.top.value); render({ animate: true }); };
  ui.showAll.onclick = () => onPanelAction('showall');
  ui.inc.onclick = () => editSelected(state.step);
  ui.dec.onclick = () => editSelected(-state.step);
  ui.step.onchange = () => { const v = Math.abs(Number(ui.step.value)); if (v > 0) state.step = v; panel.draw(panelState()); };
  // the mouse wheel over the step box changes the step by powers of ten
  ui.step.addEventListener('wheel', (e) => {
    e.preventDefault();
    state.step = e.deltaY < 0 ? state.step * 10 : Math.max(state.step / 10, 1e-6);
    state.step = Number(state.step.toPrecision(6));
    ui.step.value = state.step;
  }, { passive: false });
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
  const vr = navigator.xr ? await navigator.xr.isSessionSupported('immersive-vr').catch(() => false) : false;
  const ar = navigator.xr ? await navigator.xr.isSessionSupported('immersive-ar').catch(() => false) : false;
  ui.btnVR.classList.toggle('is-unavailable', !vr);
  ui.btnAR.classList.toggle('is-unavailable', !ar);
  let note = '';
  if (!window.isSecureContext) note = 'VR and AR need an https:// address or localhost.';
  else if (!vr && !ar) note = 'No headset or AR phone found. On a laptop, add the free Immersive Web Emulator extension to Chrome, then open DevTools → WebXR.';
  else if (!ar) note = 'AR needs Chrome on an ARCore Android phone, or the emulator.';
  ui.xrNote.textContent = note;
}

function xrHelp(kind) {
  flash(kind === 'vr'
    ? 'VR isn’t available in this browser. Use a Quest browser, or Chrome with the Immersive Web Emulator extension.'
    : 'AR isn’t available here. Open this page in Chrome on an ARCore Android phone, or use the webcam view.');
}

function updateDomPanel() {
  if (!spec) return;
  if (document.activeElement !== ui.title) ui.title.value = spec.title || '';
  const n = spec.x.values.length;
  ui.sub.textContent = `${spec.x.label || spec.x.field} on X, ${n} ${n === 1 ? 'point' : 'points'}, ${spec.series.length} ${spec.series.length === 1 ? 'series' : 'series'}`;
  ui.types.querySelectorAll('button').forEach((b) => {
    b.classList.toggle('on', b.dataset.t === state.chartType);
    b.setAttribute('aria-pressed', String(b.dataset.t === state.chartType));
  });
  if (document.activeElement !== ui.step) ui.step.value = state.step;
  ui.top.value = String(state.topN || 0);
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
  ui.selBody.innerHTML = sel
    ? `<span class="v-sel-label">${escapeHtml(sel.label)}${spec.series.length > 1 ? `<em>${escapeHtml(sel.seriesName)}</em>` : ''}</span>
       <strong class="v-big">${formatValue(sel.value)}</strong><span class="v-unit">${escapeHtml(spec.y?.label || '')}</span>`
    : '<span class="v-sel-empty">Click a bar or point to see and change its value.</span>';
  ui.dec.disabled = ui.inc.disabled = !sel;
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
  if (row) {
    row.classList.add('hl');
    // scroll only the table box, never the whole side panel
    const wrap = ui.table.parentElement;
    const top = row.offsetTop - wrap.clientHeight / 2 + row.clientHeight / 2;
    wrap.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
  }
}

function renderWhy() {
  const r = spec.recommendation || {};
  const ex = spec.extraction || {};
  const scoreRows = r.scores ? Object.entries(r.scores).sort((a, b) => b[1] - a[1]).map(([k, v]) =>
    `<div class="v-score"><span>${k === 'bar' ? 'Bar' : 'Line'}</span><i><b style="width:${(v * 100).toFixed(0)}%"></b></i><em>${(v * 100).toFixed(0)}%</em></div>`).join('') : '';
  const reasons = (r.reasons || []).map((x) => `<li>${escapeHtml(x)}</li>`).join('');
  const nb = (r.neighbors || []).map((n) => `<li><span class="v-tag v-tag-${escapeHtml(n.chart_type)}">${escapeHtml(n.chart_type)}</span>
      <span class="v-nb-text">${escapeHtml(n.summary)}</span><span class="v-nb-sim" title="similarity">${Math.round(n.similarity * 100)}%</span></li>`).join('');
  const notes = (spec.axis_notes || []).map((w) => `<li>${escapeHtml(w)}</li>`).join('');
  const warn = (ex.warnings || []).map((w) => `<li>${escapeHtml(w)}</li>`).join('');
  const how = { llm: 'the language model', rules: 'the offline rule-based reader', json: 'your pasted table', table: 'a table' }[ex.method] || ex.method;
  ui.whyBody.innerHTML = `
    ${scoreRows ? `<div class="v-scores">${scoreRows}</div>` : ''}
    ${reasons ? `<ul class="v-reasons">${reasons}</ul>` : '<p>This chart was loaded from a file, so there is no recommendation to explain.</p>'}
    ${nb ? `<h4>Most similar government charts</h4><ol class="v-nb">${nb}</ol>` : ''}
    ${notes ? `<h4>How the axes were chosen</h4><ul>${notes}</ul>` : ''}
    ${ex.method ? `<h4>Where the table came from</h4><p>Read by ${escapeHtml(how)}${ex.grounding !== undefined ? `; ${(ex.grounding * 100).toFixed(0)}% of its numbers appear in your text` : ''}.</p>` : ''}
    ${warn ? `<ul class="v-warn">${warn}</ul>` : ''}`;
}

let flashTimer = null;
function flash(msg) {
  ui.flash.textContent = msg;
  ui.flash.classList.toggle('show', !!msg);
  if (ui.arHint && state.mode === 'ar') ui.arHint.textContent = msg;
  panel.status = msg;
  if (spec) panel.draw(panelState());
  clearTimeout(flashTimer);
  flashTimer = setTimeout(() => { ui.flash.textContent = ''; ui.flash.classList.remove('show'); panel.status = ''; if (spec) panel.draw(panelState()); }, 5000);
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
  // canvas labels should use the page font; don't wait more than 1.5 s for it
  await Promise.race([document.fonts?.ready, new Promise((r) => setTimeout(r, 1500))]).catch(() => {});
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
