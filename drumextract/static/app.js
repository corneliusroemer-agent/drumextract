// App shell: job list + upload, progress view, and the player view (player.js from topic 05).
import { createPlayer } from './player.js';

const $ = id => document.getElementById(id);
const api = async (url, opts = {}) => {
  const r = await fetch(url, opts);
  if (!r.ok) throw new Error(`${r.status} ${(await r.text()).slice(0, 300)}`);
  return r.status === 204 ? null : r.json();
};
const fmtDur = s => (s == null ? '' : `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, '0')}`);
let player = null, pollTimer = null, current = null;

function show(id) { for (const s of ['home', 'job', 'progress']) $(s).hidden = s !== id; }
function stop() { clearTimeout(pollTimer); if (player) { player.destroy(); player = null; } current = null; }

async function route() {
  stop();
  const m = location.hash.match(/^#job\/(\w+)/);
  if (m) return openJob(m[1]);
  show('home');
  refreshJobs();
}
window.addEventListener('hashchange', route);

async function refreshJobs() {
  const jobs = await api('/api/jobs');
  const tb = $('jobs').querySelector('tbody');
  tb.replaceChildren(...jobs.map(j => {
    const tr = document.createElement('tr');
    tr.dataset.id = j.id; tr.dataset.status = j.status;
    const state = j.status === 'running'
      ? `${j.stage} <span class="mini"><span style="width:${(j.progress * 100).toFixed(0)}%"></span></span>`
      : j.status === 'failed' ? `failed: ${(j.error || '').slice(0, 80)}` : j.status;
    tr.innerHTML = `<td><a href="#job/${j.id}"></a></td><td class="num">${fmtDur(j.duration)}</td><td class="st-${j.status}">${state}</td><td><button class="del">delete</button></td>`;
    tr.querySelector('a').textContent = j.name;
    tr.querySelector('.del').onclick = async () => { if (confirm(`Delete ${j.name}?`)) { await api(`/api/jobs/${j.id}`, { method: 'DELETE' }).catch(e => alert(e.message)); refreshJobs(); } };
    return tr;
  }));
  if (!jobs.length) tb.innerHTML = '<tr><td colspan="4" class="muted">No jobs yet.</td></tr>';
  if (jobs.some(j => j.status === 'running' || j.status === 'queued') && !location.hash.startsWith('#job'))
    pollTimer = setTimeout(refreshJobs, 1500);
}

$('upload').addEventListener('submit', e => {
  e.preventDefault();
  const f = $('file').files[0];
  if (!f) return;
  const fd = new FormData(); fd.append('file', f);
  const xhr = new XMLHttpRequest();
  xhr.open('POST', '/api/jobs');
  xhr.upload.onprogress = ev => { $('upload-status').textContent = `uploading ${(100 * ev.loaded / ev.total).toFixed(0)}%`; };
  xhr.onload = () => {
    if (xhr.status >= 300) { $('upload-status').textContent = `upload failed: ${xhr.responseText.slice(0, 200)}`; return; }
    $('upload-status').textContent = '';
    location.hash = `#job/${JSON.parse(xhr.responseText).id}`;
  };
  xhr.onerror = () => { $('upload-status').textContent = 'upload failed (network)'; };
  xhr.send(fd);
});

async function openJob(id) {
  current = id;
  const meta = await api(`/api/jobs/${id}`).catch(() => null);
  if (current !== id) return;
  if (!meta) { show('home'); return refreshJobs(); }
  if (meta.status !== 'done') {
    show('progress');
    $('p-title').textContent = meta.name;
    $('p-bar').style.width = `${(meta.progress * 100).toFixed(1)}%`;
    $('p-stage').textContent = meta.status === 'queued' ? 'waiting in queue…'
      : meta.status === 'failed' ? 'failed' : `${meta.stage} – ${(meta.progress * 100).toFixed(0)}%`;
    $('p-error').hidden = meta.status !== 'failed';
    $('p-error').textContent = meta.error || '';
    if (meta.status !== 'failed') pollTimer = setTimeout(() => current === id && openJob(id), 1000);
    return;
  }
  show('job');
  const res = await api(`/api/jobs/${id}/result`);
  $('job-title').textContent = meta.name;
  const a = res.analysis;
  $('job-info').textContent = `${fmtDur(meta.duration)} · ${a.transcriber} · beats: ${a.beat_tracker} · processed in ${meta.elapsed}s`;
  fillSettings(res.grid);
  for (const el of document.querySelectorAll('[data-export]')) el.href = `/api/jobs/${id}/export/${el.dataset.export}`;
  for (const el of document.querySelectorAll('[data-audio]')) el.href = `/api/jobs/${id}/audio/${el.dataset.audio}`;
  $('player').replaceChildren();
  player = await createPlayer($('player'), {
    stems: { drums: res.audio.drums, no_drums: res.audio.rest, mix: res.audio.mix },
    hits: res.hits, cells: res.grid.cells,
    onSave: hits => api(`/api/jobs/${id}/hits`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(hits) }),
  });
  window.player = player;
  document.body.dataset.ready = '1';
}

let settings = null;
function fillSettings(grid) {
  const s = settings = grid.settings, g = grid.summary;
  $('s-mode').value = s.mode; $('s-bpm').value = s.bpm; $('s-fd').value = s.first_downbeat;
  $('s-tf').value = String(s.tempo_factor); $('s-meter').value = String(s.meter); $('s-ph').textContent = ` ${s.phase > 0 ? '+' : ''}${s.phase} `;
  $('s-nudge').value = Math.round(s.nudge * 1000); $('s-res').value = String(s.resolution);
  for (const el of document.querySelectorAll('.fixed-only')) el.hidden = s.mode !== 'fixed';
  $('grid-summary').textContent = `≈${g.median_bpm} BPM (${g.bpm_range[0]}–${g.bpm_range[1]}) · ${g.meter}/4 · bar 1 at ${g.first_downbeat.toFixed(2)} s · ${g.source}`;
}
async function saveSettings(body) {
  const grid = await api(`/api/jobs/${current}/settings`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  fillSettings(grid);
  player?.setGrid(grid.cells);  // re-render the score only; audio keeps playing
}
const readSettings = () => ({ ...settings, mode: $('s-mode').value, bpm: Number($('s-bpm').value), first_downbeat: Number($('s-fd').value),
  tempo_factor: Number($('s-tf').value), meter: Number($('s-meter').value), nudge: Number($('s-nudge').value) / 1000, resolution: Number($('s-res').value) });
for (const id of ['s-mode', 's-bpm', 's-fd', 's-tf', 's-meter', 's-nudge', 's-res']) $(id).addEventListener('change', () => saveSettings(readSettings()));
$('s-ph-').onclick = () => saveSettings({ ...readSettings(), phase: settings.phase - 1 });
$('s-ph+').onclick = () => saveSettings({ ...readSettings(), phase: settings.phase + 1 });
$('s-auto').onclick = () => saveSettings({ auto: true, resolution: Number($('s-res').value) });
$('reset-hits').onclick = async () => {
  if (!confirm('Discard all edits?')) return;
  player?.setHits(await api(`/api/jobs/${current}/hits/reset`, { method: 'POST' }));
};

route();
