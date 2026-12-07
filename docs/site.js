// Static (GitHub Pages) shell: home (hero player, song picker, own song), in-browser processing of the visitor's own
// song, player view. Edits, grid settings and processed songs are kept in IndexedDB. No server API.
import { createPlayer, AudioEngine, Synth, LANES, LANE_NAMES } from './player.js?v=7db2f20dc8';
import * as mc from './proc/modelcache.js?v=7db2f20dc8';
import { deviceInfo } from './proc/device.js?v=7db2f20dc8';
import { isolation } from './proc/isolation.js?v=7db2f20dc8';
import { gridFrom, midiBytes, asciiTab, musicxml } from './proc/export.js?v=7db2f20dc8';

const $ = id => document.getElementById(id);
const fmtDur = s => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, '0')}`;
const fmtSec = ms => `${(ms / 1000).toFixed(1)} s`;
const getJSON = async (url, init) => { const r = await fetch(url, init); if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`); return r.json(); };
const q = new URLSearchParams(location.search);
const SITE_TITLE = document.title;
const node = (tag, text, attrs = {}) => { const e = document.createElement(tag); if (text != null) e.textContent = text; Object.assign(e, attrs); return e; };
const isTouch = matchMedia('(pointer: coarse)').matches;

// ---- tiny IndexedDB key/value store: edits and grid settings per song, processed songs ----
const idb = (() => {
  let dbp = null;
  const open = () => dbp || (dbp = new Promise((res, rej) => {
    const rq = indexedDB.open('drumextract', 1);
    rq.onupgradeneeded = () => rq.result.createObjectStore('kv');
    rq.onsuccess = () => res(rq.result); rq.onerror = () => rej(rq.error);
  }));
  const tx = async (mode, fn) => { const db = await open(); return new Promise((res, rej) => {
    const t = db.transaction('kv', mode), r = fn(t.objectStore('kv')); t.oncomplete = () => res(r?.result); t.onerror = () => rej(t.error); t.onabort = () => rej(t.error); }); };
  return { get: k => tx('readonly', s => s.get(k)).catch(() => undefined), set: (k, v) => tx('readwrite', s => s.put(v, k)),
           del: k => tx('readwrite', s => s.delete(k)).catch(() => {}),
           keys: prefix => tx('readonly', s => s.getAllKeys(IDBKeyRange.bound(prefix, prefix + '￿'))).catch(() => []) };
})();

// ---- processed songs, kept in this browser: song:<hash> (metadata, hits, grid) and audio:<hash> (the original file and
// the two stems as 16-bit PCM). The oldest go when there are more than MAX_SONGS.
const MAX_SONGS = 6;
async function savedSongs() {
  const keys = await idb.keys('song:');
  const all = await Promise.all(keys.map(k => idb.get(k)));
  return all.filter(Boolean).sort((a, b) => b.created - a.created);
}
const toInt16 = ([L, R]) => {
  const out = new Int16Array(L.length * 2);
  for (let i = 0; i < L.length; i++) { out[2 * i] = Math.max(-32768, Math.min(32767, Math.round(L[i] * 32767))); out[2 * i + 1] = Math.max(-32768, Math.min(32767, Math.round(R[i] * 32767))); }
  return out;
};
const fromInt16 = (pcm, sampleRate = 44100) => {
  const n = pcm.length / 2, b = new AudioBuffer({ numberOfChannels: 2, length: n, sampleRate }), L = new Float32Array(n), R = new Float32Array(n);
  for (let i = 0; i < n; i++) { L[i] = pcm[2 * i] / 32767; R[i] = pcm[2 * i + 1] / 32767; }
  b.copyToChannel(L, 0); b.copyToChannel(R, 1);
  return b;
};
async function saveSong(meta, audio) {
  try {
    navigator.storage?.persist?.().catch(() => {});
    await idb.set(`audio:${meta.hash}`, audio);
    await idb.set(`song:${meta.hash}`, meta);
    const songs = await savedSongs();
    for (const s of songs.slice(MAX_SONGS)) await deleteSong(s.hash);
    return true;
  } catch (e) { console.warn('could not keep the song in this browser', e); return false; }
}
async function deleteSong(hash) {
  for (const k of [`song:${hash}`, `audio:${hash}`, `edits:file:${hash}`, `settings:edits:file:${hash}`]) await idb.del(k);
}

let demos = [], previews = {}, player = null, current = null, local = null, settings = null, lastOpened = null;
const loadDemos = async () => {
  if (!demos.length) demos = await getJSON('demos/index.json');
  return demos;
};
const loadPreview = slug => previews[slug] || (previews[slug] = getJSON(`demos/${slug}/preview.json`).catch(() => null));

// ---- groove picture: a few bars of hits on the five lanes (an image, not a control) ----
const SVGNS = 'http://www.w3.org/2000/svg';
function grooveSVG(p, { cell = 7, lane = 7, gap = 1, labels = false } = {}) {
  const lw = labels ? 50 : 0, n = p.cells.length, W = lw + n * cell, H = LANES.length * lane;
  const svg = document.createElementNS(SVGNS, 'svg');
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.setAttribute('class', 'groove');
  svg.setAttribute('preserveAspectRatio', labels ? 'xMinYMid meet' : 'none');
  let d = '';
  p.cells.forEach((c, i) => { if (c.sub === 0) d += `M${lw + i * cell} 0V${H}`; });
  const lines = document.createElementNS(SVGNS, 'path'); lines.setAttribute('d', d); lines.setAttribute('class', 'groove-beat'); svg.append(lines);
  const bars = document.createElementNS(SVGNS, 'path');
  bars.setAttribute('d', p.cells.map((c, i) => c.beat === 0 && c.sub === 0 ? `M${lw + i * cell} 0V${H}` : '').join('') + `M${W} 0V${H}`);
  bars.setAttribute('class', 'groove-bar'); svg.append(bars);
  if (labels) LANES.forEach((l, k) => {
    const t = document.createElementNS(SVGNS, 'text'); t.setAttribute('x', 0); t.setAttribute('y', k * lane + lane * 0.68); t.setAttribute('class', 'groove-lane'); t.textContent = LANE_NAMES[l]; svg.append(t);
  });
  const T = p.cells.map(c => c.t);
  for (const h of p.hits) {
    let i = 0; for (let k = 0; k < T.length; k++) if (Math.abs(T[k] - h.t) < Math.abs(T[i] - h.t)) i = k;
    const r = document.createElementNS(SVGNS, 'rect'), l = LANES.indexOf(h.lane);
    if (l < 0) continue;
    r.setAttribute('x', lw + i * cell + gap); r.setAttribute('y', l * lane + gap); r.setAttribute('width', cell - 2 * gap); r.setAttribute('height', lane - 2 * gap);
    r.setAttribute('rx', Math.min(2, cell / 4)); r.setAttribute('class', `groove-hit lane-${h.lane}`);
    svg.append(r);
  }
  const ph = document.createElementNS(SVGNS, 'line');
  ph.setAttribute('x1', 0); ph.setAttribute('x2', 0); ph.setAttribute('y1', 0); ph.setAttribute('y2', H); ph.setAttribute('class', 'groove-head');
  svg.append(ph);
  svg.dataset.lw = lw; svg.dataset.w = W;
  return svg;
}
// the first two complete bars of a hit list (own songs have no preview files)
function previewOf(hits, cells) {
  const bars = [...new Set(cells.map(c => c.bar))], full = bars.find(b => { const c = cells.find(x => x.bar === b); return c.beat === 0 && c.sub === 0; }) ?? bars[0];
  const i = bars.indexOf(full), sel = cells.filter(c => c.bar >= full && c.bar < (bars[i + 2] ?? Infinity));
  if (!sel.length) return { cells: [], hits: [] };
  const a = sel[0].t, b = cells[cells.indexOf(sel[sel.length - 1]) + 1]?.t ?? sel[sel.length - 1].t + 0.2;
  return { a, b, cells: sel.map(c => ({ ...c, t: c.t - a })), hits: hits.filter(h => h.t >= a && h.t < b).map(h => ({ t: h.t - a, lane: h.lane })) };
}

// ---- preview player: two bars of a demo on a loop, with the real A/B switch. One at a time. ----
const pv = { engine: null, slug: null, side: 'A', raf: 0, svgs: [], onStop: null, starting: null };
function pvGains() {
  const e = pv.engine; if (!e) return;
  e.setMute('drums', pv.side !== 'A'); e.setMute('synth', pv.side !== 'B'); e.setVolume('no_drums', pv.side === 'none' ? 0 : -14);
}
function pvStop() {
  if (!pv.engine) return;
  cancelAnimationFrame(pv.raf);
  pv.synth?.destroy(); pv.engine.pause(); pv.engine.ctx.close();
  for (const s of pv.svgs) s.querySelector('.groove-head')?.setAttribute('transform', 'translate(-10 0)');
  pv.engine = null; pv.slug = null; pv.svgs = [];
  const f = pv.onStop; pv.onStop = null; f?.();
}
// start slug's preview (called inside the click: the AudioContext is created and resumed in the user gesture)
async function pvPlay(slug, svgs, onStop) {
  pvStop();
  const p = await loadPreview(slug);
  if (!p) return;
  const engine = new AudioEngine();
  const resumed = engine.ctx.resume();
  pv.engine = engine; pv.slug = slug; pv.svgs = svgs; pv.onStop = onStop;
  const base = `demos/${slug}/`;
  engine.addBus('drums', 0); engine.addBus('no_drums', -14);
  pv.synth = new Synth(engine, { db: -4 });
  pv.synth.setHits(p.hits);
  pvGains();
  await Promise.all([engine.load([{ id: 'drums', url: base + 'preview-drums.ogg' }, { id: 'no_drums', url: base + 'preview-no_drums.ogg' }]), resumed]);
  if (pv.engine !== engine) return;   // stopped or replaced while loading
  engine.setLoop({ a: 0, b: p.b - p.a });
  await engine.play();
  const len = p.b - p.a;
  const frame = () => {
    if (pv.engine !== engine) return;
    const pos = engine.audiblePosition() % len, f = pos / len;
    for (const s of pv.svgs) { const lw = +s.dataset.lw, w = +s.dataset.w; s.querySelector('.groove-head').setAttribute('transform', `translate(${(lw + f * (w - lw)).toFixed(2)} 0)`); }
    pv.raf = requestAnimationFrame(frame);
  };
  pv.raf = requestAnimationFrame(frame);
}

// ---- hero: the first demo's preview with play, A/B and a link into the song ----
let heroSlug = null;
function setHeroSide(side) {
  pv.side = side; pvGains();
  for (const b of document.querySelectorAll('.hp-seg [role=radio]')) { const on = b.dataset.side === side; b.setAttribute('aria-checked', String(on)); b.tabIndex = on ? 0 : -1; }
}
const PLAY_ICON = '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M6 3.8v12.4a.8.8 0 0 0 1.2.7l10-6.2a.8.8 0 0 0 0-1.4l-10-6.2A.8.8 0 0 0 6 3.8z"/></svg>';
const STOP_ICON = '<svg viewBox="0 0 20 20" aria-hidden="true"><rect x="5" y="5" width="10" height="10" rx="1.5"/></svg>';
async function renderHero() {
  const d = demos[0], p = d && await loadPreview(d.slug);
  if (!p) { $('hero').hidden = true; return; }
  heroSlug = d.slug;
  const b1 = barNo(p, p.bars[0]), b2 = barNo(p, p.bars[1]);
  $('hp-title').textContent = d.name;
  $('hp-meta').textContent = `Bars ${b1}–${b2} · ${Math.round(d.bpm)} BPM · ${d.artist}`;
  $('hp-grid').replaceChildren(grooveSVG(p, { cell: 12, lane: 15, gap: 1.5, labels: true }));
  $('hp-open').href = `#demo/${d.slug}`;
  $('hp-open').onclick = () => { pending = { bars: p.bars, side: pv.side }; autoplay = true; };
}
// display number of a grid bar (the first complete bar is 1), from the song's grid
const barNo = (p, bar) => bar - (p.bar1 ?? p.bars[0]) + 1;
const heroPlaying = () => pv.slug === heroSlug && pv.svgs.includes($('hp-grid').firstChild);
$('hp-play').addEventListener('click', () => {
  if (heroPlaying()) return pvStop();
  setRowButtons(null);
  pvPlay(heroSlug, [$('hp-grid').firstChild], () => setHeroButton(false));
  setHeroButton(true);
});
function setHeroButton(on) {
  $('hp-play').innerHTML = on ? STOP_ICON : PLAY_ICON;
  $('hp-play').setAttribute('aria-label', on ? 'Stop' : 'Play these two bars');
}
for (const b of document.querySelectorAll('.hp-seg [role=radio]')) b.addEventListener('click', () => setHeroSide(b.dataset.side));
document.querySelector('.hp-seg').addEventListener('keydown', e => {
  const btns = [...document.querySelectorAll('.hp-seg [role=radio]')], k = e.key;
  if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(k)) return;
  e.preventDefault();
  const i = Math.max(0, btns.indexOf(document.activeElement)), j = (i + (k === 'ArrowRight' || k === 'ArrowDown' ? 1 : 2)) % 3;
  btns[j].click(); btns[j].focus();
});

// ---- song picker: demo rows (groove, title link, facts, Preview), then this browser's own songs ----
const tempoWord = bpm => bpm < 90 ? 'slow' : bpm < 130 ? 'mid-tempo' : 'fast';
function setRowButtons(active) {
  for (const b of document.querySelectorAll('.song-preview')) {
    const on = b === active;
    b.setAttribute('aria-pressed', String(on));
    b.querySelector('.pv-label').textContent = on ? 'Stop' : 'Preview';
  }
}
function songRow({ href, title, facts, blurb, groove, slug, onDelete }) {
  const li = node('li', null, { className: 'song' });
  const g = node('div', null, { className: 'song-groove' });
  if (groove) g.append(groove);
  const body = node('div', null, { className: 'song-body' });
  const h = node('h3', null, { className: 'song-title' });
  const a = node('a', title, { href });
  a.addEventListener('click', () => { autoplay = true; lastOpened = href; });
  h.append(a);
  body.append(h, node('p', facts, { className: 'song-facts num' }));
  if (blurb) body.append(node('p', blurb, { className: 'song-blurb' }));
  const act = node('div', null, { className: 'song-actions' });
  if (slug) {
    const b = node('button', null, { type: 'button', className: 'song-preview' });
    b.setAttribute('aria-pressed', 'false'); b.setAttribute('aria-label', `Preview two bars of ${title}`);
    b.innerHTML = `${PLAY_ICON}<span class="pv-label">Preview</span>`;
    b.addEventListener('click', () => {
      if (b.getAttribute('aria-pressed') === 'true') return pvStop();
      setHeroButton(false);
      pvPlay(slug, [groove], () => setRowButtons(null));
      setRowButtons(b);
    });
    act.append(b);
  }
  if (onDelete) {
    const b = node('button', 'Delete', { type: 'button', className: 'song-delete' });
    b.setAttribute('aria-label', `Delete ${title} from this browser`);
    b.addEventListener('click', onDelete);
    act.append(b);
  }
  li.append(g, body, act);
  return li;
}
async function renderPicker() {
  const edited = await Promise.all(demos.map(d => idb.get(`edits:demo:${d.slug}`)));
  const ps = await Promise.all(demos.map(d => loadPreview(d.slug)));
  $('demos').replaceChildren(...demos.map((d, i) => songRow({
    href: `#demo/${d.slug}`, title: d.name, slug: ps[i] ? d.slug : null, blurb: d.blurb || '',
    facts: [...(d.tags || []), `${Math.round(d.bpm)} BPM, ${tempoWord(d.bpm)}`, fmtDur(d.duration), ...(edited[i] ? ['your edits saved'] : [])].join(' · '),
    groove: ps[i] ? grooveSVG(ps[i]) : null,
  })));
  await renderMine();
}
async function renderMine() {
  const songs = await savedSongs();
  $('mine-block').hidden = !songs.length && !linkQueue.length;
  renderQueue();
  $('mine').replaceChildren(...songs.map(s => songRow({
    href: `#song/${s.hash}`, title: s.title, groove: s.preview?.cells?.length ? grooveSVG(s.preview) : null,
    facts: [`${Math.round(s.bpm)} BPM`, fmtDur(s.duration), `processed ${new Date(s.created).toLocaleDateString()}`, s.mb ? `${s.mb.toFixed(0)} MB stored` : ''].filter(Boolean).join(' · '),
    onDelete: async () => { if (!confirm(`Delete "${s.title}" and your edits to it from this browser?`)) return; await deleteSong(s.hash); renderMine(); },
  })));
}

async function home() {
  document.body.dataset.view = 'home';
  document.title = SITE_TITLE;
  for (const s of ['home', 'job']) $(s).hidden = s !== 'home';
  await loadDemos();
  await Promise.all([renderHero(), renderPicker()]);
  const target = location.hash === '#own' || location.hash === '#songs' ? $(location.hash.slice(1)) : null;
  if (target) target.scrollIntoView({ block: 'start' });
  // back from a song: focus the link that opened it
  const back = lastOpened && document.querySelector(`.song-title a[href="${lastOpened}"]`);
  if (back) back.focus({ preventScroll: !!target });
}
// a song opened by a click starts playing as soon as it is loaded (the click is the user gesture audio needs);
// pending: {bars, side} to start on (from the hero)
let autoplay = false, pending = null;

// ---- song view (demo or own song) ----
// spec: {key, title, meta: [nodes], badge?, about: [[label, text | node]], stems: {drums, no_drums, mix} (URLs or AudioBuffers),
//        auto, grids, analysis}
function scoreHint() {
  const p = node('div', null, { className: 'scorehint' });
  const legend = node('ul', null, { className: 'legend' });
  legend.setAttribute('aria-label', 'Lanes');
  for (const [k, n] of [['cy', 'Cymbal'], ['hh', 'Hi-hat'], ['tt', 'Toms'], ['sd', 'Snare'], ['bd', 'Kick']]) legend.append(node('li', n, { className: `lane-key lane-key-${k}` }));
  const tip = node('p', isTouch ? 'Tap a bar number to loop from that bar; tap the loop to stop. Turn on Edit hits to change the transcription.'
    : 'Click a bar number to loop from that bar (Shift-click another to loop everything between); click the loop to stop. Click a cell to add or remove a hit.', { className: 'tips' });
  p.append(legend, tip);
  return p;
}
async function openSong(spec) {
  pvStop(); setHeroButton(false); setRowButtons(null);
  document.body.dataset.view = 'job';
  for (const s of ['home', 'job']) $(s).hidden = s !== 'job';
  current = spec;
  document.title = `${spec.title} – DrumExtract`;
  $('job-title').textContent = spec.title;
  $('job-badge').hidden = !spec.badge; $('job-badge').textContent = spec.badge || '';
  $('job-title').focus({ preventScroll: true });
  window.scrollTo(0, 0);
  renderSongMenu();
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
    moreItems: [   // the rare things, also reachable from the sticky bar
      { label: 'Fix grid…', onClick: () => { setGridPanel(true); $('gridctl').scrollIntoView({ block: 'start', behavior: 'smooth' }); $('s-res').focus({ preventScroll: true }); } },
      { label: 'Export…', onClick: () => { $('exportmenu').open = true; $('exportmenu').scrollIntoView({ block: 'center', behavior: 'smooth' }); $('exportmenu').querySelector('[data-exp]').focus({ preventScroll: true }); } },
    ],
    onSave: hits => { $('reset-hits').hidden = false; return idb.set(spec.key, hits.map(({ t, lane, vel }) => ({ t, lane, vel }))); },
  });
  window.player = player;
  document.body.dataset.ready = '1';
  if (pending) {
    const { bars, side } = pending; pending = null;
    player.setLoopBars(bars);
    if (side) player.setSide(side);
  }
  if (autoplay) { autoplay = false; player.engine.play(); }
}

// song switcher in the player: every demo and saved song, as links
async function renderSongMenu() {
  const songs = await savedSongs();
  const items = [...demos.map(d => [`#demo/${d.slug}`, d.name]), ...songs.map(s => [`#song/${s.hash}`, s.title])];
  $('songmenu-list').replaceChildren(...items.map(([href, t]) => {
    const li = node('li'), a = node('a', t, { href, className: 'menu-item' });
    if (href === location.hash) a.setAttribute('aria-current', 'page');
    a.addEventListener('click', () => { $('songmenu').open = false; autoplay = true; });
    li.append(a); return li;
  }), ...linkQueue.filter(e => e.state !== 'done').map(e => {   // links still in the queue: not openable yet
    const li = node('li'), s = node('span', null, { className: 'menu-item menu-queued' });
    s.append(node('span', e.name.replace(/\.[^.]+$/, '')), node('small', e.msg)); li.append(s); return li;
  }));
}
$('shortcuts-item').addEventListener('click', () => { $('songmenu').open = false; player?.showShortcuts(); });

async function openDemo(slug) {
  await loadDemos();
  const d = demos.find(x => x.slug === slug);
  if (!d) { location.hash = ''; return; }
  const base = `demos/${slug}/`;
  const [auto, grids, analysis] = await Promise.all([getJSON(base + 'hits.json'), getJSON(base + 'grids.json'), getJSON(base + 'analysis.json')]);
  const artist = node('a', d.artist, { href: d.page });
  return openSong({
    key: `edits:demo:${slug}`, title: d.name, meta: [artist, ` · ${fmtDur(d.duration)}`],
    about: [['Song', node('span', '')], ['Drum transcription', d.transcriber], ['Beat tracking', d.beats], ['Processing', 'Precomputed for this demo']],
    credit: [node('a', `"${d.name}" by ${d.artist}`, { href: d.page }), ' · ', node('a', d.license, { href: d.license_url || '#' })],
    stems: { drums: base + 'drums.ogg', no_drums: base + 'no_drums.ogg', mix: base + 'original.ogg' },
    auto, grids, analysis,
  });
}
// an own song: from memory right after processing, else from this browser's storage
async function openOwn(hash) {
  if (local?.hash === hash) return openSong(local);
  const [meta, audio] = await Promise.all([idb.get(`song:${hash}`), idb.get(`audio:${hash}`)]);
  if (!meta || !audio) { location.hash = ''; return; }
  const mix = await new AudioContext({ sampleRate: 44100 }).decodeAudioData(audio.mix.slice(0)).catch(() => null);
  local = specOf(meta, { drums: fromInt16(audio.drums), no_drums: fromInt16(audio.no_drums), ...(mix ? { mix } : {}) });
  return openSong(local);
}
function specOf(meta, stems) {
  return {
    hash: meta.hash, key: `edits:file:${meta.hash}`, title: meta.title, meta: [fmtDur(meta.duration)],
    badge: meta.badge, about: meta.about, stems, auto: meta.hits, grids: meta.grids, analysis: meta.analysis,
  };
}

// user-facing beat tracker name
const beatLabel = src => {
  const base = String(src || '').split(/[:+]/)[0];
  return (base.startsWith('js fallback') ? 'estimated in the browser (onset autocorrelation)' : base) + (/\+ov/.test(src || '') ? ', adjusted' : '');
};
function showGrid(g) {
  const s = g.summary;
  const bars = new Set(g.cells.map(c => c.bar)).size;
  $('grid-summary').textContent = `≈${s.median_bpm} BPM · ${s.meter}/4`;
  $('job-info').replaceChildren(...current.meta, ` · ${Math.round(s.median_bpm)} BPM · ${s.meter}/4 · ${bars} bars`);
  const dl = $('about-body');
  dl.replaceChildren();
  const rows = [...current.about.filter(([k]) => k !== 'Song'), ['Grid', `${s.median_bpm} BPM, ${s.meter}/4, first downbeat at ${s.first_downbeat.toFixed(2)} s`], ['Beats from', beatLabel(s.source)]];
  if (current.credit) rows.unshift(['Song', current.credit]);
  for (const [k, v] of rows) { const dd = document.createElement('dd'); dd.append(...(Array.isArray(v) ? v : [v])); dl.append(node('dt', k), dd); }
}
function setGridPanel(open) { $('gridctl').hidden = !open; $('fixgrid-btn').setAttribute('aria-expanded', String(open)); }
$('fixgrid-btn').addEventListener('click', () => setGridPanel($('gridctl').hidden));
// menus (<details>): close on a click outside and on Esc (focus back on the summary), before the player sees the key
document.addEventListener('click', e => { for (const m of document.querySelectorAll('details.menu[open]')) if (!m.contains(e.target)) m.open = false; });
document.addEventListener('keydown', e => {
  if (e.key !== 'Escape') return;
  const m = document.querySelector('details.menu[open]');
  if (!m) return;
  m.open = false; m.querySelector('summary').focus();
  e.preventDefault(); e.stopPropagation();
}, true);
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
  const offsetOnly = Object.keys(patch).every(k => k === 'nudge');
  Object.assign(settings, patch);
  setControls();
  const g = currentGrid();
  // keep the bar under the playhead where it is on screen (the grid re-renders); an offset change leaves a 300 ms
  // ghost of the hits where they were, so the slide under the fixed bar lines is visible
  const rowOf = () => player?.score.rows?.[player.score.cellRow?.[Math.max(0, player.score._cur)]]?.svg;
  const r0 = rowOf()?.getBoundingClientRect().top;
  const ghosts = offsetOnly ? [...document.querySelectorAll('.dx-row .dx-hits')].map(gq => gq.cloneNode(true)) : [];
  showGrid(g); player?.setGrid(g.cells);   // score only; audio keeps playing
  if (player) { const f = player.score.follow; player.score.follow = false; player.score.update(player.engine.audiblePosition()); player.score.follow = f; }
  const r1 = rowOf()?.getBoundingClientRect().top;
  if (r0 != null && r1 != null && Math.abs(r1 - r0) > 1) window.scrollBy(0, r1 - r0);
  if (ghosts.length) {
    const rows = document.querySelectorAll('.dx-row');
    ghosts.forEach((gq, i) => { if (!rows[i]) return; gq.setAttribute('class', 'dx-ghost'); rows[i].insertBefore(gq, rows[i].querySelector('.dx-hits')); });
    setTimeout(() => document.querySelectorAll('.dx-ghost').forEach(x => x.remove()), 300);
  }
  idb.set('settings:' + current.key, { ...settings }).catch(() => {});
}
$('s-res').addEventListener('change', e => applySettings({ resolution: Number(e.target.value) }));
$('s-tf').addEventListener('change', e => applySettings({ tempo_factor: Number(e.target.value) }));
$('s-meter').addEventListener('change', e => applySettings({ meter: Number(e.target.value) }));
$('s-ph-').addEventListener('click', () => applySettings({ phase: Math.max(-7, settings.phase - 1) }));
$('s-ph+').addEventListener('click', () => applySettings({ phase: Math.min(7, settings.phase + 1) }));
const setNudge = ms => applySettings({ nudge: Math.max(-0.5, Math.min(0.5, Math.round(ms) / 1000)) });
$('s-nudge').addEventListener('change', e => setNudge(Number(e.target.value)));
$('s-nudge-').addEventListener('click', () => setNudge(settings.nudge * 1000 - 10));
$('s-nudge+').addEventListener('click', () => setNudge(settings.nudge * 1000 + 10));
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
  if (!current || !confirm('Discard all your edits to this song and go back to the automatic transcription?')) return;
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
  } catch (e) { $('models').textContent = `Model unavailable (${e.message})`; $('mchip').dataset.state = 'error'; pf.state = 'error'; }
  dev = await deviceInfo();
  const iso = isolation({ maxThreads: Math.min(navigator.hardwareConcurrency || 4, 8) });
  dev.threads = iso.threads;
  $('dev').textContent = `This browser: ${dev.webgpu ? 'GPU (WebGPU)' : 'CPU only'} · ${iso.isolated ? `${iso.threads} threads` : `single-threaded (${iso.reason})`}`;
  $('phone-note').hidden = !phoneLike();
  $('mchip').hidden = phoneLike();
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
  $('li-body').replaceChildren(...lines.flatMap(l => { const i = l.indexOf(': '); return [node('dt', l.slice(0, i)), node('dd', l.slice(i + 2))]; }));
}

function renderModelStatus() {
  const size = mc.formatBytes(pf.total), btn = $('mbtn');
  const set = (state, text, label) => {
    $('models').textContent = text; $('mchip').dataset.state = state;
    btn.hidden = !label; if (label) btn.textContent = label;
  };
  if (pf.state === 'ready') set('ready', `Model ready (${size}, cached in this browser)`, '');
  else if (pf.state === 'downloading') set('busy', `Downloading model · ${Math.floor(100 * pf.done / pf.total)}% of ${size}`, 'Cancel');
  else if (pf.state === 'cancelled') set('idle', `Model downloads on first use (${size})`, 'Download now');
  else if (pf.state === 'error') set('error', `Model download failed (${pf.reason}); it retries when you start`, 'Retry');
  else if (pf.state === 'lazy') set('idle', `Model downloads on first use (${size})`, 'Download now');
  else set('busy', 'Checking for the model…');
  if (pf.quotaLow) $('models').textContent += ' · the browser reports too little free storage to cache it';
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

async function pick(file, { auto = false } = {}) {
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
    if (await idb.get(`song:${picked.hash}`)) {   // transcribed before in this browser
      if (auto) { location.hash = `#song/${picked.hash}`; return 'cached'; }
      $('pk-info').replaceChildren(`${fmtDur(buf.duration)} · you transcribed this song before: `, node('a', 'open it', { href: `#song/${picked.hash}` }), ', or transcribe it again.');
      $('go').disabled = false;
      return 'cached';
    }
    const min = buf.duration / 60, est = PER_MIN[backendGuess()] * min;
    $('pk-info').textContent = `${fmtDur(buf.duration)} · ${buf.numberOfChannels === 1 ? 'mono' : 'stereo'} · takes about ${fmtEst(est)} on this device's ${backendGuess() === 'webgpu' ? 'GPU' : 'CPU'}`;
    const warn = [];
    if (buf.duration > 20 * 60) warn.push(`Very long file (${Math.round(min)} min): it needs several GB of memory and will likely crash the tab. Trim it first.`);
    else if (buf.duration > 8 * 60) warn.push(`Long file (${Math.round(min)} min): processing needs about ${(min * 0.15 + 1).toFixed(1)} GB of memory; close other tabs.`);
    if (phoneLike()) warn.push('On a phone or a small window this needs 1–2 GB of memory and may crash the tab or take very long. The demos above work everywhere.');
    if (backendGuess() === 'wasm1') warn.push('This browser can only use one CPU core here, so it will be slow.');
    if (warn.length) { $('pk-warn').textContent = warn.join(' '); $('pk-warn').hidden = false; }
    $('go').disabled = false;
    if (auto && !phoneLike()) process();
    return 'ready';
  } catch (e) {
    picked = null;
    $('pk-info').textContent = `This file could not be read (${e.message || e}). Try MP3, WAV, FLAC, OGG or M4A.`;
    return 'error';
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
  worker = new Worker(new URL('./proc/pipeline-worker.js?v=7db2f20dc8', import.meta.url), { type: 'module' });
  workerBackend = backend;
  return worker;
}

// returns 'done', 'cancelled' or { error }; open: go to the song when done (the link queue opens only its first)
async function process({ open = true, onProgress = null } = {}) {
  if (!picked) return { error: 'no file' };
  const { buf, file, hash } = picked;
  $('go').disabled = true; $('prog').hidden = false; $('pr-err').hidden = true; $('pr-retry').hidden = true;
  $('picked').classList.add('busy'); $('mchip').hidden = true; $('pr-cancel').hidden = false;
  $('drop').inert = true; $('urlform').inert = true; $('pr-step').textContent = '';
  $('prog').focus({ preventScroll: true });
  const runId = ++runs;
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
    $('pr-bar').value = done; onProgress?.(done);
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
  };
  const finish = (id, ms) => {
    const st = STEPS.find(x => x.id === id);
    items[id].className = 'done'; for (const k of st.stages) frac[k] = 1;
    if (ms != null) items[id].querySelector('.st-detail').textContent = fmtSec(ms);
    const next = STEPS[STEPS.indexOf(st) + 1];
    if (next && items[next.id].className === '') { items[next.id].className = 'active'; active = next.id; }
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
    if (runId !== runs) return 'cancelled';
    // end the worker: frees its WASM heap, the ORT sessions and the GPU device with all its buffers
    // (several GB on WebGPU) instead of holding them while the player is open. Costs ~1 s on the next song.
    if (q.get('keepworker') === null) { worker?.terminate(); worker = null; }
    const total = performance.now() - t0;
    for (const st of STEPS) if (items[st.id].className !== 'done') finish(st.id);
    render();
    $('pr-step').textContent = 'Done.'; $('pr-elapsed').textContent = `in ${fmtSec(total)}`; $('pr-cancel').hidden = true;
    const toBuf = ([L, R]) => { const b = new AudioBuffer({ numberOfChannels: 2, length: L.length, sampleRate: 44100 }); b.copyToChannel(L, 0); b.copyToChannel(R, 1); return b; };
    const stats = { backend: r.backend, numThreads: r.numThreads, isolated: r.isolated, timings: r.timings, wallMs: Math.round(total), duration: buf.duration, hits: r.hits.length, cacheSource: r.cacheSource };
    window.lastRun = { ...stats, hitsList: r.hits, analysis: r.analysis };
    lastStats = { ...stats, beatTracker: r.analysis.beat_tracker }; renderInfo();
    console.log('drumextract run', stats);
    const meta = {
      hash, title: file.name.replace(/\.[^.]+$/, ''), duration: buf.duration, created: Date.now(), bpm: r.analysis.bpm,
      badge: `· processed on this device in ${fmtSec(total)}`,
      about: [['Drum transcription', 'ADTOF Frame_RNN, in the browser'], ['Separation', 'Demucs htdemucs (two stems), in the browser'],
              ['Processing', `${backendLabel(r.backend, r.numThreads)}, ${fmtSec(total)} for ${fmtDur(buf.duration)} of audio`]],
      hits: r.hits, grids: r.grids, analysis: r.analysis, preview: previewOf(r.hits, r.grids?.['16']?.cells || []),
    };
    local = specOf(meta, { drums: toBuf(r.drums), no_drums: toBuf(r.no_drums), mix: buf });
    // keep it in this browser: the original file, and the stems as 16-bit PCM (about 21 MB per stem-minute)
    const drums16 = toInt16(r.drums), back16 = toInt16(r.no_drums);
    meta.mb = (drums16.byteLength + back16.byteLength + file.size) / 1e6;
    const saved = saveSong(meta, { mix: await file.arrayBuffer(), type: file.type, drums: drums16, no_drums: back16 });
    await saved;
    finishRun();
    showModelStatus();
    if (open) location.hash = `#song/${hash}`;
    return 'done';
  } catch (e) {
    clearInterval(tick);
    console.error(e);
    if (runId !== runs) return 'cancelled';
    if (active) items[active].className = 'failed';
    $('pr-step').textContent = 'Something went wrong:';
    $('pr-err').textContent = String(e.message || e).split('\n')[0];
    $('pr-err').hidden = false;
    finishRun();
    $('pr-retry').hidden = want === 'wasm';
    worker?.terminate(); worker = null;
    return { error: String(e.message || e).split('\n')[0] };
  }
}
$('pr-retry').addEventListener('click', () => { $('backend').value = 'wasm'; renderInfo(); process(); });
let runs = 0;
function finishRun() {
  $('go').disabled = false; $('picked').classList.remove('busy'); $('pr-cancel').hidden = true;
  $('drop').inert = false; $('urlform').inert = false; $('mchip').hidden = phoneLike();
}
// Cancel: end the worker (and with it the run); the file stays picked
const cancelRun = () => {
  runs++; stopQueue();
  worker?.terminate(); worker = null;
  $('prog').hidden = true;
  finishRun();
};
$('pr-cancel').addEventListener('click', () => { cancelRun(); $('go').focus(); });

$('file').addEventListener('change', e => pick(e.target.files[0]));
const drop = $('drop');
$('choose').addEventListener('click', () => $('file').click());
for (const ev of ['dragenter', 'dragover']) drop.addEventListener(ev, () => drop.classList.add('over'));
for (const ev of ['dragleave', 'drop']) drop.addEventListener(ev, () => drop.classList.remove('over'));

// a new song from anywhere: dropped on the page (any view) or Open file… in the song switcher. A song that is playing
// stops, a run in progress is cancelled, and the new file is processed on its own (on a desktop).
function loadFile(file) {
  if (!file) return;
  player?.engine.pause();
  if ($('picked').classList.contains('busy') || queueBusy()) cancelRun();
  if (document.body.dataset.view !== 'home') location.hash = '#own';
  else $('own').scrollIntoView({ block: 'start' });
  pick(file, { auto: true });
}
const hasFiles = e => [...(e.dataTransfer?.types || [])].includes('Files');
let dragDepth = 0;
const veil = on => { $('dropveil').hidden = !on; if (!on) dragDepth = 0; };
window.addEventListener('dragenter', e => { if (!hasFiles(e)) return; e.preventDefault(); dragDepth++; veil(true); });
window.addEventListener('dragover', e => { if (!hasFiles(e)) return; e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; });
window.addEventListener('dragleave', e => { if (!hasFiles(e)) return; if (--dragDepth <= 0 || !e.relatedTarget) veil(false); });
window.addEventListener('drop', e => { if (!hasFiles(e)) return; e.preventDefault(); veil(false); loadFile(e.dataTransfer.files[0]); });
window.addEventListener('dragend', () => veil(false));
$('menu-open').addEventListener('click', () => { $('songmenu').open = false; $('menu-file').click(); });
$('menu-file').addEventListener('change', e => { loadFile(e.target.files[0]); e.target.value = ''; });
$('go').addEventListener('click', process);
$('backend').addEventListener('change', () => { renderInfo(); if (picked) pick(picked.file); });

// ---- open a song from a link: the field, or ?url=<audio url> in the address (processes on its own on a desktop) ----
// The fetch is mode 'cors'. Under the isolation service worker's COEP (credentialless, or require-corp with ?coep=corp)
// a CORS response loads whether or not it carries Cross-Origin-Resource-Policy: CORS is what COEP accepts. A site
// without CORS cannot be read by any page; a failed fetch gives no reason, so it is diagnosed with one more request.
const URL_MSG = {
  insecure: 'This link uses insecure http:// and browsers block it on this page.',
  redirect: 'This link redirects somewhere browsers block on this page, usually insecure http://. Download it and drop it here instead.',
  cors: "That site doesn't allow other pages to load its files. Download it and drop it here instead.",
  stream: 'This looks like a live stream, not a file.',
  page: 'That link is a web page, not an audio file.',
  fail: "Couldn't load that link. Download the file and drop it here instead.",
};
const LINK_MAX_BYTES = 60e6, LINK_MAX_MS = 30000;   // no Content-Length and still going past either: a live stream
class LinkError extends Error { constructor(kind) { super(kind); this.kind = kind; } }
// why a cors fetch failed with no response. Fetched again without following redirects, a redirect comes back as an
// opaque redirect (pages can't see its target; in practice http://, which is mixed content on this https page);
// anything else is the server's missing CORS (an unreachable server ends up here too). A no-cors probe can't tell
// more: under the service worker it fails for an audio file without CORS just as for an unreachable one.
async function linkFailure(href) {
  const r = await fetch(href, { cache: 'no-store', credentials: 'omit', mode: 'cors', redirect: 'manual' }).catch(() => null);
  return r?.type === 'opaqueredirect' ? 'redirect' : 'cors';
}
const looksLikePage = (type, head) => /^(text\/|application\/(json|xhtml|xml))/i.test(type)
  || /^\s*<(!doctype|html|head|\?xml)/i.test(new TextDecoder().decode(head.slice(0, 64)));
const mb = n => (n / 1e6).toFixed(n < 10e6 ? 1 : 0);
async function fetchLink(url, onProgress, signal) {
  if (url.protocol === 'http:' && location.protocol === 'https:') throw new LinkError('insecure');
  let r;
  try { r = await fetch(url.href, { mode: 'cors', signal }); }
  catch (e) { if (e.name === 'AbortError') throw e; throw new LinkError(await linkFailure(url.href)); }
  if (!r.ok) throw Object.assign(new LinkError('fail'), { status: r.status });
  if (location.protocol === 'https:' && r.url.startsWith('http:')) throw new LinkError('insecure');
  const type = r.headers.get('content-type') || '', total = Number(r.headers.get('content-length')) || 0;
  if ([...r.headers.keys()].some(k => k.startsWith('icy-'))) { r.body?.cancel(); throw new LinkError('stream'); }
  const reader = r.body.getReader(), parts = [], t0 = performance.now();
  let got = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    if (!got && looksLikePage(type, value)) { reader.cancel(); throw new LinkError('page'); }
    parts.push(value); got += value.length;
    onProgress(got, total);
    if (!total && (got > LINK_MAX_BYTES || performance.now() - t0 > LINK_MAX_MS)) { reader.cancel(); throw new LinkError('stream'); }
    if (total && got > total * 1.05 + 1e6) { reader.cancel(); throw new LinkError('stream'); }
  }
  if (!got && looksLikePage(type, new Uint8Array())) throw new LinkError('page');
  const blob = new Blob(parts, { type: type.split(';')[0] });
  const cd = r.headers.get('content-disposition') || '', fn = /filename\*=(?:UTF-8'')?([^;]+)|filename="?([^";]+)"?/i.exec(cd);
  if (fn) { try { blob.fileName = decodeURIComponent((fn[1] || fn[2]).trim()); } catch (e) { blob.fileName = (fn[1] || fn[2]).trim(); } }
  return blob;
}
let linkAbort = null;
async function loadUrl(u, { auto = false } = {}) {
  $('url-msg').textContent = '';
  let url;
  try { url = new URL(u); if (!/^https?:$/.test(url.protocol)) throw new Error(); } catch (e) { $('url-msg').textContent = 'That is not a web address (it should start with https://).'; return; }
  if (linkQueue.some(x => ['waiting', 'downloading', 'separating'].includes(x.state))) cancelRun();
  linkAbort?.abort(); const ac = linkAbort = new AbortController();
  $('url-go').disabled = true; $('url-msg').textContent = 'Loading…';
  try {
    let shown = 0;   // progress text at most 4 times a second (the line is a live region)
    const blob = await fetchLink(url, (got, total) => {
      if (performance.now() - shown < 250) return; shown = performance.now();
      $('url-msg').textContent = total ? `Loading… ${mb(got)} of ${mb(total)} MB (${Math.min(100, Math.round(100 * got / total))}%)` : `Loading… ${mb(got)} MB`;
    }, ac.signal);
    const name = decodeURIComponent(url.pathname.split('/').pop() || 'song') || 'song';
    $('url-msg').textContent = '';
    await pick(new File([blob], name, { type: blob.type }), { auto });
    $('own').scrollIntoView({ block: 'start' });
  } catch (e) {
    if (e.name === 'AbortError') return;
    console.warn('link', e);
    $('url-msg').textContent = e.status ? `The server answered ${e.status}: ${URL_MSG.fail}` : URL_MSG[e.kind] || URL_MSG.fail;
  } finally { if (linkAbort === ac) { $('url-go').disabled = false; linkAbort = null; } }
}
// ---- several links: a queue, processed one after another (the worker ends between songs, as for one); the first
// song done opens in the player, the rest keep going and appear in the song lists. A failed link doesn't stop it.
const splitLinks = s => String(s || '').split(/[\s,]+/).map(x => x.trim()).filter(Boolean);
const linkName = u => { try { return decodeURIComponent(new URL(u).pathname.split('/').pop() || '') || 'song'; } catch (e) { return u; } };
const linkQueue = [];   // { url, file, name, state: waiting | downloading | separating | done | error | cancelled, msg, hash }
let queueId = 0, queueAbort = null;
const queueBusy = () => linkQueue.some(e => e.state === 'downloading' || e.state === 'separating');
function stopQueue() {
  queueId++; queueAbort?.abort();
  let changed = false;
  for (const e of linkQueue) if (!['done', 'error'].includes(e.state)) { e.state = 'cancelled'; e.msg = 'Cancelled'; changed = true; }
  if (changed) renderQueue();
}
function renderQueue() {
  const ol = $('linkq'); if (!ol) return;
  ol.hidden = !linkQueue.length;
  if (linkQueue.length) $('mine-block').hidden = false;
  ol.replaceChildren(...linkQueue.map(e => {
    const li = node('li'); li.dataset.state = e.state;
    const name = e.state === 'done' ? node('a', e.name.replace(/\.[^.]+$/, ''), { href: `#song/${e.hash}`, className: 'lq-name' }) : node('span', e.name.replace(/\.[^.]+$/, ''), { className: 'lq-name' });
    name.title = e.url;
    li.append(name, node('span', e.msg, { className: 'lq-state' })); return li;
  }));
  if (player && document.body.dataset.view !== 'home') renderSongMenu();
}
async function loadQueue(urls) {
  stopQueue();
  const my = ++queueId, ac = queueAbort = new AbortController();
  linkQueue.splice(0, linkQueue.length, ...urls.map(url => ({ url, name: linkName(url), state: 'waiting', msg: 'Waiting', hash: null })));
  renderMine();
  $('url-msg').textContent = `${urls.length} links: they are processed one after another, under Your songs on this device.`;
  let opened = false;
  for (const e of linkQueue) {
    if (my !== queueId) return;
    let last = 0;
    const set = (state, msg, force = true) => {
      if (!force && performance.now() - last < 250) return;
      last = performance.now(); e.state = state; e.msg = msg; renderQueue();
    };
    let url;
    try { url = new URL(e.url); if (!/^https?:$/.test(url.protocol)) throw new Error(); } catch (err) { set('error', 'Not a web address (it should start with https://).'); continue; }
    set('downloading', 'Downloading…');
    let blob;
    try { blob = await fetchLink(url, got => set('downloading', `Downloading ${mb(got)} MB`, false), ac.signal); }
    catch (err) {
      if (my !== queueId) return;
      set('error', err.status ? `The server answered ${err.status}.` : URL_MSG[err.kind] || URL_MSG.fail); continue;
    }
    if (my !== queueId) return;
    if (blob.fileName) e.name = blob.fileName;
    set('separating', 'Reading the file…');
    const how = await pick(new File([blob], e.name, { type: blob.type }));
    if (my !== queueId) return;
    if (how === 'error') { set('error', 'Not an audio file this browser can read.'); continue; }
    if (how === 'ready') {
      set('separating', 'Separating…');
      const r = await process({ open: false, onProgress: f => set('separating', `Separating… ${Math.floor(100 * f)}%`, false) });
      if (r === 'cancelled' || my !== queueId) return;
      if (r?.error) { set('error', r.error); continue; }
    }
    e.hash = picked.hash; set('done', how === 'cached' ? 'Done (processed before)' : 'Done');
    await renderMine();
    if (!opened) { opened = true; location.hash = `#song/${e.hash}`; }
  }
  if (my === queueId) $('url-msg').textContent = '';
}
// several links only when every piece looks like one ("not a link" is one bad address, not three)
const submitLinks = v => { const urls = splitLinks(v); if (urls.length > 1 && urls.every(u => /^https?:\/\//i.test(u))) loadQueue(urls); else if (v.trim()) loadUrl(v.trim()); };
$('urlform').addEventListener('submit', e => { e.preventDefault(); submitLinks($('url').value); });
// the field: one row, growing to one row per link (up to 8); Enter submits, Shift+Enter starts a new line
const growUrl = () => { const t = $('url'); t.rows = Math.min(8, Math.max(1, t.value.split('\n').length)); };
$('url').addEventListener('input', growUrl);
$('url').addEventListener('paste', e => {
  const urls = splitLinks(e.clipboardData?.getData('text'));
  if (urls.length < 2) return;
  e.preventDefault();
  const t = $('url'); t.value = (t.value.trim() ? t.value.trim() + '\n' : '') + urls.join('\n'); growUrl();
});
$('url').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); $('urlform').requestSubmit(); } });

async function route() {
  if (player) { player.destroy(); player = null; }
  document.body.dataset.ready = '';
  const m = location.hash.match(/^#demo\/([\w-]+)/);
  if (m) return openDemo(m[1]);
  const s = location.hash.match(/^#song\/([0-9a-f]+)/);
  if (s) return openOwn(s[1]);
  return home();
}
window.addEventListener('hashchange', route);
route();
initOwn().then(() => {
  const urls = [...q.getAll('url').flatMap(splitLinks), ...splitLinks(q.get('urls'))];
  if (urls.length) { $('url').value = urls.join('\n'); growUrl(); }
  if (urls.length > 1) loadQueue(urls); else if (urls.length) loadUrl(urls[0], { auto: true });
});
