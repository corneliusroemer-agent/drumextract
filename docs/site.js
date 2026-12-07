// Static (GitHub Pages) shell: demo list, player view, edits kept in IndexedDB. No server API.
import { createPlayer } from './player.js';

const $ = id => document.getElementById(id);
const fmtDur = s => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, '0')}`;
const getJSON = async url => { const r = await fetch(url); if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`); return r.json(); };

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

let demos = [], player = null, current = null;

async function home() {
  for (const s of ['home', 'job']) $(s).hidden = s !== 'home';
  if (!demos.length) demos = await getJSON('demos/index.json');
  const edited = await Promise.all(demos.map(d => idb.get(`edits:demo:${d.slug}`)));
  $('demos').replaceChildren(...demos.map((d, i) => {
    const a = document.createElement('a');
    a.className = 'demo'; a.href = `#demo/${d.slug}`; a.dataset.slug = d.slug;
    a.innerHTML = `<b></b><small></small><small>${fmtDur(d.duration)} · ${d.bpm.toFixed(0)} BPM · ${d.hits} hits${edited[i] ? ' · <span class="edited">edited</span>' : ''}</small>`;
    a.querySelector('b').textContent = d.name;
    a.querySelector('small').textContent = `${d.artist} · ${d.license}`;
    return a;
  }));
}

async function openDemo(slug) {
  if (!demos.length) demos = await getJSON('demos/index.json');
  const d = demos.find(x => x.slug === slug);
  if (!d) { location.hash = ''; return; }
  for (const s of ['home', 'job']) $(s).hidden = s !== 'job';
  current = { key: `edits:demo:${slug}`, base: `demos/${slug}/`, demo: d };
  $('job-title').textContent = d.name;
  $('job-info').textContent = `${d.artist} · ${fmtDur(d.duration)} · ${d.transcriber} · beats: ${d.beats} · precomputed`;
  const att = $('attribution'); att.replaceChildren();
  const link = document.createElement('a'); link.href = d.page; link.textContent = `"${d.name}" by ${d.artist}`;
  const lic = document.createElement('a'); lic.href = d.license_url || '#'; lic.textContent = d.license;
  att.append(link, ' · ', lic);
  const [auto, grids, saved] = await Promise.all([getJSON(current.base + 'hits.json'), getJSON(current.base + 'grids.json'), idb.get(current.key)]);
  current.auto = auto; current.grids = grids;
  const res = $('s-res').value;
  showGrid(grids[res]);
  $('player').replaceChildren();
  player = await createPlayer($('player'), {
    stems: { drums: current.base + 'drums.ogg', no_drums: current.base + 'no_drums.ogg', mix: current.base + 'original.ogg' },
    hits: saved || auto, cells: grids[res].cells,
    onSave: hits => idb.set(current.key, hits.map(({ t, lane, vel }) => ({ t, lane, vel }))),
  });
  window.player = player;
  document.body.dataset.ready = '1';
}

function showGrid(g) {
  const s = g.summary;
  $('grid-summary').textContent = `≈${s.median_bpm} BPM · ${s.meter}/4 · bar 1 at ${s.first_downbeat.toFixed(2)} s · ${s.source}`;
}
$('s-res').addEventListener('change', () => {
  if (!current) return;
  const g = current.grids[$('s-res').value];
  showGrid(g); player?.setGrid(g.cells);   // score only; audio keeps playing
});
$('reset-hits').onclick = async () => {
  if (!current || !confirm('Discard your edits for this song?')) return;
  await idb.del(current.key); player?.setHits(current.auto);
};

async function route() {
  if (player) { player.destroy(); player = null; }
  document.body.dataset.ready = '';
  const m = location.hash.match(/^#demo\/([\w-]+)/);
  return m ? openDemo(m[1]) : home();
}
window.addEventListener('hashchange', route);
route();
