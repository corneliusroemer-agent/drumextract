// Static (GitHub Pages) shell: demo list, in-browser processing of the visitor's own song, player view,
// edits kept in IndexedDB. No server API.
import { createPlayer } from './player.js';
import * as mc from './proc/modelcache.js';
import { deviceInfo } from './proc/device.js';
import { isolation } from './proc/isolation.js';
import { gridFrom, midiBytes, asciiTab, musicxml } from './proc/export.js';

const $ = id => document.getElementById(id);
const fmtDur = s => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, '0')}`;
const fmtSec = ms => `${(ms / 1000).toFixed(1)} s`;
const getJSON = async (url, init) => { const r = await fetch(url, init); if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`); return r.json(); };
const q = new URLSearchParams(location.search);

// ---- tiny IndexedDB key/value store (edits per song) ----
const idb = (() => {
  let dbp = null;
  const open = () => dbp || (dbp = new Promise((res, rej) => {
    const rq = indexedDB.open('drumextract', 1);
    rq.onupgradeneeded = () => rq.result.createObjectStore('kv');
    rq.onsuccess = () => res(rq.result); rq.onerror = () => rej(rq.error);
  }));
  const tx = async (mode, fn) => { const db = await open(); return new Promise((res, rej) => {
    const t = db.transaction('kv', mode), r = fn(t.objectStore('kv')); t.oncomplete = () => res(r?.result); t.onerror = () => rej(t.error); }); };
  return { get: k => tx('readonly', s => s.get(k)).catch(() => undefined), set: (k, v) => tx('readwrite', s => s.put(v, k)).catch(() => {}),
           del: k => tx('readwrite', s => s.delete(k)).catch(() => {}) };
})();

let demos = [], player = null, current = null, local = null, settings = null;


async function home() {
  document.body.dataset.view = 'home';
  for (const s of ['home', 'job']) $(s).hidden = s !== 'home';
  if (!demos.length) demos = await getJSON('demos/index.json');
  const edited = await Promise.all(demos.map(d => idb.get(`edits:demo:${d.slug}`)));
  $('demos').replaceChildren(...demos.map((d, i) => {
    const a = document.createElement('a');
    a.className = 'demo'; a.href = `#demo/${d.slug}`; a.dataset.slug = d.slug;
    a.innerHTML = `<span class="demo-play" aria-hidden="true">${PLAY_SVG}</span><span class="demo-body"><b></b>
      <span class="demo-meta num">${fmtDur(d.duration)} · ${d.bpm.toFixed(0)} BPM${edited[i] ? ' · <span class="edited">edited</span>' : ''}</span>
      <span class="demo-credit"></span></span>`;
    a.querySelector('b').textContent = d.name;
    a.querySelector('.demo-credit').textContent = `${d.artist} · ${d.license}`;
    a.addEventListener('click', () => { autoplay = true; });
    return a;
  }));
}
const PLAY_SVG = '<svg viewBox="0 0 20 20"><path d="M6 3.8v12.4a.8.8 0 0 0 1.2.7l10-6.2a.8.8 0 0 0 0-1.4l-10-6.2A.8.8 0 0 0 6 3.8z"/></svg>';
// a demo opened by a click starts playing as soon as it is loaded (the click is the user gesture audio needs)
let autoplay = false;
$('cta-demo').addEventListener('click', async () => {
  if (!demos.length) demos = await getJSON('demos/index.json');
  autoplay = true; location.hash = `#demo/${demos[0].slug}`;
});
$('cta-own').addEventListener('click', () => { $('own').scrollIntoView({ behavior: 'smooth', block: 'start' }); setTimeout(() => $('drop').focus({ preventScroll: true }), 400); });

// ---- song view (demo or own song) ----
// spec: {key, title, meta: [nodes], badge?, about: [[label, text | node]], stems: {drums, no_drums, mix} (URLs or AudioBuffers),
//        auto, grids, analysis}
const node = (tag, text, attrs = {}) => { const e = document.createElement(tag); e.textContent = text; Object.assign(e, attrs); return e; };
const isTouch = matchMedia('(pointer: coarse)').matches;
function scoreHint() {
  const p = node('div', ''); p.className = 'scorehint';
  const legend = document.createElement('span'); legend.className = 'legend';
  for (const [k, n] of [['cy', 'Cymbal'], ['hh', 'Hi-hat'], ['tt', 'Toms'], ['sd', 'Snare'], ['bd', 'Kick']]) {
    const i = node('span', n); i.className = `lg lg-${k}`; legend.append(i);
  }
  const tips = document.createElement('span'); tips.className = 'tips';
  tips.innerHTML = isTouch
    ? 'Tap a cell to add or remove a hit · tap the bar numbers to seek · long-press and drag them to loop, drag the edges to change it'
    : 'Click a cell to add or remove a hit · click the bar numbers or the waveform to seek · drag across them to loop, drag the edges to change it'
      + '<span class="keys"><kbd>Space</kbd> play <kbd>T</kbd> swap <kbd>L</kbd> loop <kbd>[</kbd><kbd>]</kbd> move loop</span>';
  p.append(legend, tips);
  return p;
}
async function openSong(spec) {
  document.body.dataset.view = 'job';
  for (const s of ['home', 'job']) $(s).hidden = s !== 'job';
  current = spec;
  $('job-title').textContent = spec.title;
  $('job-badge').hidden = !spec.badge; $('job-badge').textContent = spec.badge || '';
  const [saved, sv] = await Promise.all([idb.get(spec.key), idb.get('settings:' + spec.key)]);
  settings = { resolution: 16, tempo_factor: 1, meter: 0, phase: 0, nudge: 0, ...(sv || {}) };
  setControls();
  setGridPanel(!isDefault(settings));
  const g = currentGrid();
  showGrid(g);
  $('reset-hits').hidden = !saved;
  $('player').replaceChildren();
  player = await createPlayer($('player'), {
    stems: spec.stems, hits: saved || spec.auto, cells: g.cells, beforeScore: scoreHint(),
    onSave: hits => { $('reset-hits').hidden = false; return idb.set(spec.key, hits.map(({ t, lane, vel }) => ({ t, lane, vel }))); },
  });
  window.player = player;
  document.body.dataset.ready = '1';
  if (autoplay) { autoplay = false; player.engine.play(); }
}

async function openDemo(slug) {
  if (!demos.length) demos = await getJSON('demos/index.json');
  const d = demos.find(x => x.slug === slug);
  if (!d) { location.hash = ''; return; }
  const base = `demos/${slug}/`;
  const [auto, grids, analysis] = await Promise.all([getJSON(base + 'hits.json'), getJSON(base + 'grids.json'), getJSON(base + 'analysis.json')]);
  const artist = node('a', d.artist, { href: d.page });
  return openSong({
    key: `edits:demo:${slug}`, title: d.name, meta: [artist, ` · ${fmtDur(d.duration)}`], hits: auto.length,
    about: [['Song', node('span', '')], ['Drum transcription', d.transcriber], ['Beat tracking', d.beats], ['Processing', 'Precomputed for this demo']],
    credit: [node('a', `"${d.name}" by ${d.artist}`, { href: d.page }), ' · ', node('a', d.license, { href: d.license_url || '#' })],
    stems: { drums: base + 'drums.ogg', no_drums: base + 'no_drums.ogg', mix: base + 'original.ogg' },
    auto, grids, analysis,
  });
}

// user-facing beat tracker name
const beatLabel = src => {
  const base = String(src || '').split(/[:+]/)[0];
  return (base.startsWith('js fallback') ? 'estimated in the browser (onset autocorrelation)' : base) + (/\+ov/.test(src || '') ? ', adjusted' : '');
};
function showGrid(g) {
  const s = g.summary;
  $('grid-summary').textContent = `≈${s.median_bpm} BPM · ${s.meter}/4`;
  $('job-info').replaceChildren(...current.meta, ` · ${Math.round(s.median_bpm)} BPM · ${s.meter}/4 · ${current.hits} hits`);
  const dl = $('about-body');
  dl.replaceChildren();
  const rows = [...current.about.filter(([k]) => k !== 'Song'), ['Grid', `${s.median_bpm} BPM, ${s.meter}/4, first downbeat at ${s.first_downbeat.toFixed(2)} s`], ['Beats from', beatLabel(s.source)]];
  if (current.credit) rows.unshift(['Song', current.credit]);
  for (const [k, v] of rows) { const dd = document.createElement('dd'); dd.append(...(Array.isArray(v) ? v : [v])); dl.append(node('dt', k), dd); }
}
function setGridPanel(open) { $('gridctl').hidden = !open; $('fixgrid-btn').setAttribute('aria-expanded', String(open)); }
$('fixgrid-btn').addEventListener('click', () => setGridPanel($('gridctl').hidden));
document.addEventListener('click', e => { const m = $('exportmenu'); if (m.open && !m.contains(e.target)) m.open = false; });
// grid settings: precomputed grids for the defaults, gridFrom (same code as the Python app) otherwise
const isDefault = s => s.tempo_factor === 1 && !s.meter && !s.phase && !s.nudge;
function currentGrid() {
  return isDefault(settings) && current.grids?.[settings.resolution] ? current.grids[settings.resolution] : gridFrom(current.analysis, settings);
}
function setControls() {
  $('s-res').value = settings.resolution; $('s-tf').value = settings.tempo_factor; $('s-meter').value = settings.meter;
  $('s-ph').textContent = settings.phase > 0 ? `+${settings.phase}` : settings.phase; $('s-nudge').value = Math.round(settings.nudge * 1000);
}
function applySettings(patch) {
  if (!current) return;
  Object.assign(settings, patch);
  setControls();
  const g = currentGrid();
  showGrid(g); player?.setGrid(g.cells);   // score only; audio keeps playing
  idb.set('settings:' + current.key, { ...settings });
}
$('s-res').addEventListener('change', e => applySettings({ resolution: Number(e.target.value) }));
$('s-tf').addEventListener('change', e => applySettings({ tempo_factor: Number(e.target.value) }));
$('s-meter').addEventListener('change', e => applySettings({ meter: Number(e.target.value) }));
$('s-ph-').addEventListener('click', () => applySettings({ phase: Math.max(-7, settings.phase - 1) }));
$('s-ph+').addEventListener('click', () => applySettings({ phase: Math.min(7, settings.phase + 1) }));
$('s-nudge').addEventListener('change', e => applySettings({ nudge: Math.max(-0.5, Math.min(0.5, Number(e.target.value) / 1000)) }));
function download(data, name, type) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([data], { type })); a.download = name;
  document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
document.querySelectorAll('[data-exp]').forEach(b => b.addEventListener('click', () => {
  $('exportmenu').open = false;
  if (!current || !player) return;
  const hits = player.hits, a = current.analysis, name = current.title.replace(/[^\w.-]+/g, '_');
  const kind = b.dataset.exp;
  if (kind === 'mid') download(midiBytes(hits, a, settings), `${name}.mid`, 'audio/midi');
  else if (kind === 'qmid') download(midiBytes(hits, a, settings, { quantize: true }), `${name}_quantized.mid`, 'audio/midi');
  else if (kind === 'tab') download(asciiTab(hits, a, settings), `${name}_tab.txt`, 'text/plain');
  else download(musicxml(hits, a, settings, current.title), `${name}.musicxml`, 'application/vnd.recordare.musicxml+xml');
}));
$('reset-hits').onclick = async () => {
  if (!current || !confirm('Discard your edits for this song?')) return;
  await idb.del(current.key); player?.setHits(current.auto); $('reset-hits').hidden = true;
};

// ---- own song: device check, model status, decode, worker pipeline ----
// rough seconds of processing per audio minute (Apple M-series, Chrome: WebGPU 6, WASM 8 threads 22,
// 1 thread 100; slower machines take longer, so these are rounded up)
const PER_MIN = { webgpu: 10, wasm: 40, wasm1: 120 };
let cfg = null, manifest = null, dev = null, picked = null, worker = null, workerBackend = null;

function backendGuess() {
  const want = q.get('backend') || $('backend').value;
  if (want === 'webgpu' || (want === 'auto' && dev?.webgpu)) return 'webgpu';
  return dev?.isolated ? 'wasm' : 'wasm1';
}
const backendLabel = (b, threads) => b === 'webgpu' ? 'WebGPU (GPU)' : `WASM (CPU, ${threads} thread${threads === 1 ? '' : 's'})`;

async function initOwn() {
  if (q.get('backend')) $('backend').value = q.get('backend');
  try {
    cfg = await getJSON('config.json', { cache: 'no-cache' }).catch(() => ({}));
    // config.json paths are relative to the page (absolute URLs, e.g. Hugging Face, pass through)
    const abs = u => new URL(u, location.href).href;
    cfg.modelBase = abs(cfg.modelBase || 'models/');
    cfg.fileBases = Object.fromEntries(Object.entries(cfg.fileBases || {}).map(([k, v]) => [k, abs(v)]));
    manifest = await mc.loadManifest('models/manifest.json', { modelBase: cfg.modelBase, fileBases: cfg.fileBases || {} });
  } catch (e) { $('models').textContent = 'Model unavailable'; $('mchip').title = e.message; $('mchip').dataset.state = 'error'; pf.state = 'error'; }
  dev = await deviceInfo();
  const iso = isolation({ maxThreads: Math.min(navigator.hardwareConcurrency || 4, 8) });
  dev.threads = iso.threads;
  $('dev').textContent = `This browser: ${dev.webgpu ? 'GPU (WebGPU)' : 'CPU only'} · ${iso.isolated ? `${iso.threads} threads` : 'single-threaded'}`;
  $('dev').title = iso.isolated ? '' : `WASM single-threaded: ${iso.reason}`;
  $('phone-note').hidden = !phoneLike();
  await showModelStatus();
  schedulePrefetch();
}

// ---- model prefetch: download in the background when the connection is probably unmetered ----
// pf.state: 'checking' | 'ready' | 'downloading' | 'lazy' (download on start) | 'cancelled' | 'error'
const pf = { state: 'checking', done: 0, total: 0, reason: '', ctrl: null, promise: null, listeners: new Set(), quotaLow: false };
window.dxPrefetch = pf;   // for tests
const CANCEL_KEY = 'drumextract-prefetch-cancelled';

// Phone vs desktop from the viewport: narrow, or portrait with a touch pointer, counts as a phone
// (no eager model download; processing offered with a warning). Thresholds in CSS px.
const PHONE_MAX_WIDTH = 768, PORTRAIT_MAX_ASPECT = 1;
function phoneLike() {
  const w = window.innerWidth, h = window.innerHeight, coarse = matchMedia('(pointer: coarse)').matches;
  return !!dev?.mobile || w < PHONE_MAX_WIDTH || (coarse && w / h < PORTRAIT_MAX_ASPECT);
}

// Unmetered-connection and capable-device heuristics. Returns '' when prefetching is OK, else the reason.
function prefetchBlocker() {
  if (q.get('prefetch') === '0') return 'disabled by ?prefetch=0';
  if (localStorage.getItem(CANCEL_KEY)) return 'you cancelled it earlier';
  const c = navigator.connection;
  if (c?.saveData) return 'data saver is on';
  if (c?.type === 'cellular') return 'cellular connection';
  if (c?.effectiveType && c.effectiveType !== '4g') return `slow connection (${c.effectiveType})`;
  if (phoneLike()) return 'phone-sized screen';
  if (!dev?.webgpu && dev?.memoryGB != null && dev.memoryGB < 4) return 'low-memory device';
  if (pf.quotaLow) return 'too little free storage';
  return '';
}

let lastStats = null;
function renderInfo() {
  if (!dev) return;
  const a = dev.adapter, mb = n => mc.formatBytes(n);
  const used = lastStats ? lastStats.backend : backendGuess();
  const backend = used === 'webgpu' ? 'WebGPU' : (lastStats ? lastStats.numThreads > 1 : dev.isolated) ? 'WASM threaded' : 'WASM single-threaded';
  const model = pf.state === 'ready' ? `cached (${mb(pf.total)})` : pf.state === 'downloading' ? `downloading ${Math.floor(100 * pf.done / pf.total)}% of ${mb(pf.total)}` : `not downloaded (${mb(pf.total)})`;
  const lines = [
    `Backend: ${backend}${lastStats ? ' (last run)' : ' (expected)'}`,
    `GPU: ${dev.webgpu && a ? [a.vendor, a.architecture, a.description, a.device].filter(Boolean).join(' · ') || 'WebGPU adapter (no details exposed)' : 'no WebGPU adapter'}`,
    `CPU threads for WASM: ${dev.threads} of ${dev.cores}`,
    `crossOriginIsolated: ${window.crossOriginIsolated ? 'yes' : 'no'}`,
    `Model: ${model}`,
  ];
  if (lastStats) {
    const t = lastStats.timings;
    if (lastStats.beatTracker) lines.push(`Beat tracker: ${lastStats.beatTracker}; drum transcription: ADTOF Frame_RNN; separation: Demucs htdemucs (two stems)`);
    lines.push(`Last run (${fmtDur(lastStats.duration)} of audio): model ${fmtSec(t.model)} · separate ${fmtSec(t.separate)} · transcribe ${fmtSec(t.transcribe)} · beats ${fmtSec(t.beats)} · total ${fmtSec(lastStats.wallMs)}`);
  }
  lines.push('Everything runs in this tab; your audio is never uploaded.');
  $('li-body').textContent = lines.join('\n');
}

function renderModelStatus() {
  const size = mc.formatBytes(pf.total), btn = $('mbtn');
  const set = (state, text, label, title = '') => {
    $('models').textContent = text; $('mchip').dataset.state = state; $('mchip').title = title;
    btn.hidden = !label; if (label) btn.textContent = label;
  };
  if (pf.state === 'ready') set('ready', 'Model ready', '', `${size}, cached in this browser`);
  else if (pf.state === 'downloading') set('busy', `Downloading model · ${Math.floor(100 * pf.done / pf.total)}% of ${size}`, 'Cancel');
  else if (pf.state === 'cancelled') set('idle', `Model downloads on first use (${size})`, 'Download now', 'Download cancelled');
  else if (pf.state === 'error') set('error', `Model download failed · retries on start`, 'Retry', pf.reason);
  else if (pf.state === 'lazy') set('idle', `Model downloads on first use (${size})`, 'Download now', pf.reason ? `Not downloaded in advance: ${pf.reason}` : '');
  else set('busy', 'Checking for the model…');
  if (pf.quotaLow) { $('models').textContent += ' · low storage'; $('mchip').title = 'The browser reports too little free storage to cache the model.'; }
  renderInfo();
}

async function showModelStatus() {
  if (!manifest) return;
  const s = await mc.status(manifest);
  pf.total = s.totalBytes; pf.quotaLow = s.fitsInQuota === false;
  if (pf.state === 'downloading') return renderModelStatus();
  if (!s.bytesToDownload) pf.state = 'ready';
  else if (pf.state === 'checking' || pf.state === 'ready') pf.state = 'lazy';
  renderModelStatus();
}

function startPrefetch({ manual = false } = {}) {
  if (!manifest || pf.state === 'downloading' || pf.state === 'ready') return pf.promise;
  if (manual) localStorage.removeItem(CANCEL_KEY);
  pf.ctrl = new AbortController(); pf.state = 'downloading'; pf.done = 0;
  renderModelStatus();
  pf.promise = (async () => {
    const names = Object.keys(manifest.files);
    let base = 0;
    try {
      for (const n of names) {
        // getModel stores the cache entry only after the whole body arrived and its sha256 matches the manifest
        await mc.getModel(manifest, n, { signal: pf.ctrl.signal, priority: manual ? 'auto' : 'low', onProgress: (d) => {
          pf.done = base + d; renderModelStatus(); for (const f of pf.listeners) f(pf.done, pf.total);
        } });
        base += manifest.files[n].size;
      }
      pf.state = 'ready';
    } catch (e) {
      if (pf.ctrl.signal.aborted) pf.state = 'cancelled';
      else { pf.state = 'error'; pf.reason = String(e.message || e).slice(0, 120); }
    }
    renderModelStatus();
    return pf.state;
  })();
  return pf.promise;
}

$('mbtn').addEventListener('click', () => {
  if (pf.state === 'downloading') { localStorage.setItem(CANCEL_KEY, '1'); pf.ctrl.abort(); }
  else startPrefetch({ manual: true });
});

function schedulePrefetch() {
  const go = () => {
    if (pf.state !== 'lazy') return;
    pf.reason = prefetchBlocker();
    if (pf.reason) { renderModelStatus(); return; }
    startPrefetch();
  };
  const idle = () => (window.requestIdleCallback ? requestIdleCallback(go, { timeout: 10000 }) : setTimeout(go, 2000));
  const afterLoad = () => setTimeout(idle, Number(q.get('prefetchDelay') ?? 1500));   // let the page and demo audio load first
  if (document.readyState === 'complete') afterLoad(); else window.addEventListener('load', afterLoad, { once: true });
}

async function pick(file) {
  if (!file) return;
  $('picked').hidden = false; $('prog').hidden = true;
  $('pk-name').textContent = file.name;
  $('pk-info').textContent = 'Reading the file…';
  $('pk-warn').hidden = true; $('go').disabled = true;
  try {
    const bytes = await file.arrayBuffer();
    const hashP = crypto.subtle.digest('SHA-256', bytes).then(d => Array.from(new Uint8Array(d).slice(0, 12), b => b.toString(16).padStart(2, '0')).join(''));
    // OfflineAudioContext at 44.1 kHz: decodeAudioData resamples to the context rate
    const buf = await new OfflineAudioContext(2, 1, 44100).decodeAudioData(bytes.slice(0));
    picked = { file, buf, hash: await hashP };
    const min = buf.duration / 60, est = PER_MIN[backendGuess()] * min;
    $('pk-info').textContent = `${fmtDur(buf.duration)} · ${buf.numberOfChannels === 1 ? 'mono' : 'stereo'} · takes about ${fmtEst(est)} on this device's ${backendGuess() === 'webgpu' ? 'GPU' : 'CPU'}`;
    const warn = [];
    if (buf.duration > 20 * 60) warn.push(`Very long file (${Math.round(min)} min): it needs several GB of memory and will likely crash the tab. Trim it first.`);
    else if (buf.duration > 8 * 60) warn.push(`Long file (${Math.round(min)} min): processing needs about ${(min * 0.15 + 1).toFixed(1)} GB of memory; close other tabs.`);
    if (phoneLike()) warn.push('On a phone or a small window this needs 1–2 GB of memory and may crash the tab or take very long. The demos above work everywhere.');
    if (backendGuess() === 'wasm1') warn.push('This browser can only use one CPU core here, so it will be slow.');
    if (warn.length) { $('pk-warn').textContent = warn.join(' '); $('pk-warn').hidden = false; }
    $('go').disabled = false;
  } catch (e) {
    picked = null;
    $('pk-info').textContent = `This file could not be read (${e.message || e}). Try MP3, WAV, FLAC, OGG or M4A.`;
  }
}

// worker stages, grouped into plain-language steps; weights give one overall progress bar
const STEPS = [
  { id: 'model', label: 'Getting the model', stages: ['download', 'init'] },
  { id: 'separate', label: 'Isolating the drums', stages: ['separate'] },
  { id: 'transcribe', label: 'Finding the hits', stages: ['transcribe'] },
  { id: 'beats', label: 'Finding the beat and bar lines', stages: ['beats'] },
];
const WEIGHT = { download: 0.12, init: 0.04, separate: 0.66, transcribe: 0.13, beats: 0.05 };
const fmtEst = s => s < 90 ? `${Math.max(1, Math.round(s))} s` : `${Math.round(s / 60)} min`;

function getWorker(backend) {
  if (worker && workerBackend === backend) return worker;
  worker?.terminate();
  worker = new Worker(new URL('./proc/pipeline-worker.js', import.meta.url), { type: 'module' });
  workerBackend = backend;
  return worker;
}

async function process() {
  if (!picked) return;
  const { buf, file, hash } = picked;
  $('go').disabled = true; $('prog').hidden = false; $('pr-err').hidden = true; $('pr-retry').hidden = true;
  $('picked').classList.add('busy');
  const frac = Object.fromEntries(Object.keys(WEIGHT).map(k => [k, 0]));
  const items = {}, stepT = {};
  $('stages').replaceChildren(...STEPS.map(st => {
    const li = document.createElement('li'); li.dataset.step = st.id;
    li.innerHTML = '<span class="st-icon" aria-hidden="true"></span><span class="st-label"></span><span class="st-detail"></span>';
    li.querySelector('.st-label').textContent = st.label; items[st.id] = li; return li;
  }));
  const stepOf = stage => STEPS.find(st => st.stages.includes(stage));
  const want = q.get('backend') || $('backend').value;
  $('pr-backend').textContent = want === 'auto' ? '' : want === 'webgpu' ? 'GPU' : 'CPU';
  const t0 = performance.now(), estTotal = PER_MIN[backendGuess()] * buf.duration / 60;
  const render = () => {
    const done = Object.entries(WEIGHT).reduce((x, [k, w]) => x + w * frac[k], 0);
    $('pr-bar').style.width = `${(100 * done).toFixed(1)}%`;
    $('pr-pct').textContent = `${Math.floor(100 * done)}%`;
    const el = (performance.now() - t0) / 1000;
    // remaining time: from the measured rate once there is some progress, from the rough estimate before that
    const left = done > 0.15 ? el * (1 - done) / done : Math.max(0, estTotal - el);
    $('pr-elapsed').textContent = `${fmtSec(el * 1000)} elapsed${done < 0.99 ? ` · about ${fmtEst(left)} left` : ''}`;
  };
  let active = null;
  const setActive = (stage) => {
    const st = stepOf(stage);
    if (!st || active === st.id) return;
    for (const s2 of STEPS) { if (s2.id === st.id) break; items[s2.id].className = 'done'; for (const k of s2.stages) frac[k] = 1; }
    if (active) items[active].classList.remove('active');
    active = st.id; items[st.id].className = 'active'; stepT[st.id] = performance.now();
    $('pr-step').textContent = `${st.label}…`;
  };
  const finish = (id, ms) => {
    const st = STEPS.find(x => x.id === id);
    items[id].className = 'done'; for (const k of st.stages) frac[k] = 1;
    if (ms != null) items[id].querySelector('.st-detail').textContent = fmtSec(ms);
    const next = STEPS[STEPS.indexOf(st) + 1];
    if (next && items[next.id].className === '') { items[next.id].className = 'active'; active = next.id; $('pr-step').textContent = `${next.label}…`; }
  };
  setActive('download'); render();
  const tick = setInterval(render, 250);
  if (pf.state === 'downloading') {   // finish the background download instead of starting a second one
    const upd = (d, t) => { frac.download = d / t; items.model.querySelector('.st-detail').textContent = `${(d / 1e6).toFixed(0)} of ${(t / 1e6).toFixed(0)} MB`; };
    upd(pf.done, pf.total); pf.listeners.add(upd);
    await pf.promise; pf.listeners.delete(upd);
  }
  const left = buf.getChannelData(0).slice(), right = (buf.numberOfChannels > 1 ? buf.getChannelData(1) : buf.getChannelData(0)).slice();
  const w = getWorker(want);
  try {
    const r = await new Promise((resolve, reject) => {
      w.onmessage = (e) => {
        const m = e.data;
        if (m.type === 'progress') {
          setActive(m.stage);
          if (m.stage in frac) frac[m.stage] = Math.max(frac[m.stage], m.frac);
          const st = stepOf(m.stage), d = st && items[st.id].querySelector('.st-detail');
          if (m.stage === 'download' && m.info?.total) d.textContent = m.info.source === 'cache' ? 'cached' : m.info.done ? `${(m.info.done / 1e6).toFixed(0)} of ${(m.info.total / 1e6).toFixed(0)} MB` : '';
          if (m.stage === 'init') { d.textContent = 'loading'; if (m.info?.backend) $('pr-backend').textContent = m.info.backend === 'webgpu' ? 'GPU' : `CPU · ${m.info.numThreads ?? dev?.threads ?? 1} threads`; }
          if (m.stage === 'download' && m.info?.source === 'cache') frac.download = 1;
        } else if (m.type === 'stage') {
          if (m.stage === 'model') finish('model', m.ms);
          else { const st = stepOf(m.stage); if (st) finish(st.id, m.ms); }
          render();
        } else if (m.type === 'error') reject(new Error(m.message));
        else if (m.type === 'result') resolve(m);
      };
      w.onerror = (e) => reject(new Error(e.message || 'worker failed to start'));
      w.postMessage({ cmd: 'run', left, right, backend: want, manifestUrl: new URL('models/manifest.json', location.href).href,
        modelBase: cfg?.modelBase, fileBases: cfg?.fileBases || {}, ortUrl: new URL('vendor/ort/ort.webgpu.min.mjs', location.href).href,
        numThreads: Number(q.get('threads')) || undefined,
        tune: { gpuCache: q.get('gpucache') || undefined, memArena: q.has('memarena') ? q.get('memarena') !== '0' : undefined,
                memPattern: q.has('mempattern') ? q.get('mempattern') !== '0' : undefined } }, [left.buffer, right.buffer]);
    });
    clearInterval(tick);
    // end the worker: frees its WASM heap, the ORT sessions and the GPU device with all its buffers
    // (several GB on WebGPU) instead of holding them while the player is open. Costs ~1 s on the next song.
    if (q.get('keepworker') === null) { worker?.terminate(); worker = null; }
    const total = performance.now() - t0;
    for (const st of STEPS) if (items[st.id].className !== 'done') finish(st.id);
    render();
    $('pr-step').textContent = 'Done'; $('pr-elapsed').textContent = `in ${fmtSec(total)}`;
    const toBuf = ([L, R]) => { const b = new AudioBuffer({ numberOfChannels: 2, length: L.length, sampleRate: 44100 }); b.copyToChannel(L, 0); b.copyToChannel(R, 1); return b; };
    const stats = { backend: r.backend, numThreads: r.numThreads, isolated: r.isolated, timings: r.timings, wallMs: Math.round(total), duration: buf.duration, hits: r.hits.length, cacheSource: r.cacheSource };
    window.lastRun = { ...stats, hitsList: r.hits, analysis: r.analysis };
    lastStats = { ...stats, beatTracker: r.analysis.beat_tracker }; renderInfo();
    console.log('drumextract run', stats);
    local = {
      key: `edits:file:${hash}`, title: file.name.replace(/\.[^.]+$/, ''),
      meta: [fmtDur(buf.duration)], hits: r.hits.length, badge: `Processed on this device in ${fmtSec(total)}`,
      about: [['Drum transcription', 'ADTOF Frame_RNN, in the browser'], ['Separation', 'Demucs htdemucs (two stems), in the browser'],
              ['Processing', `${backendLabel(r.backend, r.numThreads)}, ${fmtSec(total)} for ${fmtDur(buf.duration)} of audio`]],
      stems: { drums: toBuf(r.drums), no_drums: toBuf(r.no_drums), mix: buf }, auto: r.hits, grids: r.grids, analysis: r.analysis,
    };
    $('go').disabled = false; $('picked').classList.remove('busy');
    showModelStatus();
    location.hash = '#mine';
  } catch (e) {
    clearInterval(tick);
    console.error(e);
    if (active) items[active].className = 'failed';
    $('pr-step').textContent = 'Something went wrong';
    $('pr-err').textContent = String(e.message || e).split('\n')[0];
    $('pr-err').hidden = false; $('go').disabled = false; $('picked').classList.remove('busy');
    $('pr-retry').hidden = want === 'wasm';
    worker?.terminate(); worker = null;
  }
}
$('pr-retry').addEventListener('click', () => { $('backend').value = 'wasm'; renderInfo(); process(); });

$('file').addEventListener('change', e => pick(e.target.files[0]));
const drop = $('drop');
drop.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); $('file').click(); } });
for (const ev of ['dragenter', 'dragover']) drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.add('over'); });
for (const ev of ['dragleave', 'drop']) drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.remove('over'); });
drop.addEventListener('drop', e => pick(e.dataTransfer.files[0]));
$('go').addEventListener('click', process);
$('backend').addEventListener('change', () => { renderInfo(); if (picked) pick(picked.file); });

async function route() {
  if (player) { player.destroy(); player = null; }
  document.body.dataset.ready = '';
  const m = location.hash.match(/^#demo\/([\w-]+)/);
  if (m) return openDemo(m[1]);
  if (location.hash === '#mine') { if (local) return openSong(local); location.hash = ''; return; }
  return home();
}
window.addEventListener('hashchange', route);
route();
initOwn();
