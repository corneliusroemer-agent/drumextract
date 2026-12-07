// Port of drumextract/export.py: settings, grid for the player, MIDI (raw + quantized), ASCII tab, MusicXML.
// Settings/analysis objects use the Python JSON key names (resolution, tempo_factor, first_downbeat, ...).
// Hits are [{t, lane, vel}]. Output is byte-identical to the Python app (see grid_parity.md).
import { TempoMap, applyOverrides, quantizeHits, subsPerBeat, pyRound, pyFormat, percentile, roundHalfEven } from './grid.js?v=4533feb8bc';

export const LANES = { CY: 49, HH: 42, TT: 47, SD: 38, BD: 36 };
export const RESOLUTIONS = [8, 12, 16, 24, 32];
const DEFAULTS = { mode: 'tracked', resolution: 16, tempo_factor: 1, meter: 0, phase: 0, nudge: 0.0, bpm: null, first_downbeat: null };
const pyInt = v => Math.trunc(Number(v));

export function cleanSettings(body, analysis) {
  const a = analysis || {};
  body = body || {};
  if (body.auto) body = { resolution: body.resolution ?? 16 };
  const s = { ...DEFAULTS };
  s.mode = ['tracked', 'fixed'].includes(body.mode) ? body.mode : 'tracked';
  const res = pyInt(body.resolution || 16);
  s.resolution = RESOLUTIONS.includes(res) ? res : 16;
  const tf = Number(body.tempo_factor || 1);
  s.tempo_factor = [0.5, 1, 2].includes(tf) ? tf : 1;
  s.tempo_factor = s.tempo_factor >= 1 ? Math.trunc(s.tempo_factor) : 0.5;
  const meter = pyInt(body.meter || 0);
  s.meter = meter >= 2 && meter <= 7 ? meter : 0;
  s.phase = Math.max(-7, Math.min(7, pyInt(body.phase || 0)));
  s.nudge = Math.max(-0.5, Math.min(0.5, Number(body.nudge || 0.0)));
  const bpm = Number(body.bpm || a.bpm || 120.0);
  s.bpm = pyRound(Math.min(400.0, Math.max(20.0, bpm)), 3);
  const fd = body.first_downbeat;
  s.first_downbeat = pyRound(Number(fd == null ? (a.origin ?? 0.0) : fd), 4);
  return s;
}

export function tempoMap(analysis, settings) {
  const a = analysis || {};
  const s = cleanSettings(settings || {}, a);
  const duration = Number(a.duration || 1.0);
  const tm = a.tempo_map ? TempoMap.fromJSON(a.tempo_map)
    : TempoMap.fromBeats(a.beats || [], (a.downbeats && a.downbeats.length) ? a.downbeats : null, { duration });
  const ov = { tempo_factor: s.tempo_factor, phase: s.phase, nudge: s.nudge };
  if (s.meter) ov.meter = s.meter;
  if (s.mode === 'fixed') Object.assign(ov, { bpm: s.bpm, first_downbeat: s.first_downbeat });
  return [applyOverrides(tm, ov, duration), s];
}

const firstBar = tm => tm.bars.find(b => b.index === 0) || tm.bars[0];

// {settings, cells: [{t, bar, beat, sub}], summary} as served by /api/jobs/{id}/result -> grid.
export function gridFrom(analysis, settings) {
  const a = analysis || {};
  const [tm, s] = tempoMap(a, settings);
  const subs = subsPerBeat(s.resolution);
  const duration = Number(a.duration || tm.times[tm.times.length - 1]);
  const p0 = Math.ceil(tm.position(0.0) * subs), p1 = Math.floor(tm.position(duration) * subs);
  const cells = [];
  for (let k = p0; k <= p1; k++) {
    const p = k / subs, bar = tm.barOf(p), rel = p - bar.start, beat = Math.floor(rel + 1e-9);
    cells.push({ t: pyRound(tm.time(p), 4), bar: bar.index, beat, sub: roundHalfEven((rel - beat) * subs) });
  }
  const fb = firstBar(tm);
  const bpms = tm.times.slice(1).map((t, i) => 60.0 / ((t - tm.times[i]) / (tm.positions[i + 1] - tm.positions[i])));
  const summary = {
    median_bpm: pyRound(tm.medianBpm(), 2), first_downbeat: pyRound(tm.time(fb.start), 4),
    meter: fb.beats, source: tm.source, bpm_range: [5, 95].map(q => pyRound(percentile(bpms, q), 1)),
  };
  return { settings: s, cells, summary };
}

// ---------- Standard MIDI File writer (mido's encoding: running status for channel messages) ----------
const vlq = v => { const o = [v & 0x7f]; while ((v >>= 7)) o.unshift((v & 0x7f) | 0x80); return o; };
const latin1 = s => Array.from(s, c => c.charCodeAt(0) & 0xff);
const meta = {
  tempo: us => [0xff, 0x51, 3, (us >> 16) & 0xff, (us >> 8) & 0xff, us & 0xff],
  timeSig: (n, d) => [0xff, 0x58, 4, n, Math.log2(d), 24, 8],
  name: s => [0xff, 0x03, ...vlq(s.length), ...latin1(s)],
};

function track(events) {                       // events: [[delta, bytes]], end_of_track included by the caller
  const data = [];
  let running = null;
  for (const [dt, b] of events) {
    data.push(...vlq(dt));
    if (b[0] >= 0xf0) { data.push(...b); running = null; continue; }
    data.push(...(b[0] === running ? b.slice(1) : b));
    running = b[0];
  }
  return data;
}

function smf(ppq, tracks) {
  const u32 = n => [(n >>> 24) & 0xff, (n >>> 16) & 0xff, (n >>> 8) & 0xff, n & 0xff];
  const out = [0x4d, 0x54, 0x68, 0x64, ...u32(6), 0, 1, 0, tracks.length, (ppq >> 8) & 0xff, ppq & 0xff];
  for (const t of tracks) out.push(0x4d, 0x54, 0x72, 0x6b, ...u32(t.length), ...t);
  return Uint8Array.from(out);
}

const absToDelta = evs => { let last = 0; return evs.map(([t, b]) => { const d = t - last; last = t; return [d, b]; }); };

function rawMidi(hits, tm) {                   // replicates pretty_midi 0.2.11 PrettyMIDI.write, resolution 220
  const res = 220, bpm = tm.medianBpm();
  const tickScale = 60.0 / (bpm * res);
  const tempo = Math.trunc(6e7 / (60.0 / (tickScale * res)));
  const toTick = t => (t > 0 ? roundHalfEven(t / tickScale) : 0);
  const t0 = track([[0, meta.tempo(tempo)], [0, meta.timeSig(4, 4)], [1, [0xff, 0x2f, 0]]]);
  // pretty_midi sorts by (tick, type score); track_name/program_change stay first, note_on by (pitch, velocity)
  const notes = [];
  for (const h of hits) {
    const t = Number(h.t), pitch = LANES[h.lane], vel = Math.trunc(h.vel ?? 90);
    notes.push([toTick(t), pitch * 256 + vel, [0x99, pitch, vel]], [toTick(t + 0.05), pitch * 256, [0x99, pitch, 0]]);
  }
  notes.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const abs = [[0, meta.name('Drums')], [0, [0xc9, 0]], ...notes.map(n => [n[0], n[2]])];
  return smf(res, [t0, track([...absToDelta(abs), [1, [0xff, 0x2f, 0]]])]);
}

function quantizedMidi(hits, tm, s) {          // replicates the mido construction in export.midi_bytes(quantize=True)
  const ppq = 480;
  const [, tempos, sigs] = tm.midiEvents(ppq);
  const p0 = tm.bars[0].start, subs = subsPerBeat(s.resolution);
  const ev = [...tempos.map(([t, us]) => [t, meta.tempo(us)]), ...sigs.map(([t, n, d]) => [t, meta.timeSig(n, d)])];
  ev.sort((a, b) => a[0] - b[0]);
  const notes = [];
  for (const c of quantizeHits(hits, tm, subs)) {
    const tick = roundHalfEven((tm.position(c.gridTime) - p0) * ppq);
    if (tick < 0) continue;
    notes.push([tick, 1, [0x99, LANES[c.lane], c.velocity]], [tick + Math.floor(ppq / (2 * subs)), 0, [0x89, LANES[c.lane], 0]]);
  }
  notes.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const eot = [0, [0xff, 0x2f, 0]];
  return smf(ppq, [track([...absToDelta(ev), eot]),
    track([[0, meta.name('Drums')], ...absToDelta(notes.map(n => [n[0], n[2]])), eot])]);
}

export function midiBytes(hits, analysis, settings, { quantize = false } = {}) {
  const [tm, s] = tempoMap(analysis, settings);
  return quantize ? quantizedMidi(hits, tm, s) : rawMidi(hits, tm);
}

// ---------- text exports ----------
function barsLayout(tm, cells) {
  const lastBar = cells.reduce((m, c) => Math.max(m, c.bar), cells.length ? -Infinity : 0);
  return tm.bars.filter(b => b.index >= 0 && b.index <= lastBar);
}

export function asciiTab(hits, analysis, settings, barsPerLine = 4) {
  const [tm, s] = tempoMap(analysis, settings);
  const subs = subsPerBeat(s.resolution), cells = quantizeHits(hits, tm, subs);
  const occ = new Map(cells.map(c => [`${c.bar},${c.beat},${c.sub},${c.lane}`, c]));
  const bars = barsLayout(tm, cells);
  const sym = { CY: 'x', HH: 'x', TT: 'o', SD: 'o', BD: 'o' };
  const bar1 = tm.bars.find(b => b.index === 0).start;
  const out = [`Tempo ~${pyFormat(tm.medianBpm(), 1)} BPM (tempo map from ${tm.source}), bar 1 at `
    + `${pyFormat(tm.time(bar1), 3)}s, grid 1/${s.resolution}. Upper case = accent.`, ''];
  for (let i = 0; i < bars.length; i += barsPerLine) {
    const chunk = bars.slice(i, i + barsPerLine);
    out.push('   ' + chunk.map(b => String(b.index + 1).padEnd(b.beats * subs + 1)).join(''));
    for (const lane of Object.keys(LANES)) {
      const row = chunk.map(b => {
        let r = '';
        for (let k = 0; k < b.beats * subs; k++) {
          const c = occ.get(`${b.index},${Math.floor(k / subs)},${k % subs},${lane}`);
          r += !c ? '-' : (c.velocity >= 110 ? sym[lane].toUpperCase() : sym[lane]);
        }
        return r;
      });
      out.push(`${lane}|` + row.join('|') + '|');
    }
    out.push('');
  }
  return out.join('\n');
}

const XML = { CY: ['A', 5, 'x', 'Crash/Ride'], HH: ['G', 5, 'x', 'Hi-hat'], TT: ['D', 5, 'normal', 'Tom'],
  SD: ['C', 5, 'normal', 'Snare'], BD: ['F', 4, 'normal', 'Kick'] };
const escapeXml = s => String(s).replace(/&/g, '&amp;').replace(/>/g, '&gt;').replace(/</g, '&lt;');

export function musicxml(hits, analysis, settings, title = 'Drums') {
  const [tm, s] = tempoMap(analysis, settings);
  const subs = subsPerBeat(s.resolution), cells = quantizeHits(hits, tm, subs);
  const occ = new Map();
  for (const c of cells) { const k = `${c.bar},${c.beat},${c.sub}`; if (!occ.has(k)) occ.set(k, []); occ.get(k).push(c); }
  const types = { 1: 'quarter', 2: 'eighth', 3: 'eighth', 4: '16th', 6: '16th', 8: '32nd' };
  const ntype = types[subs] || '16th', triplet = subs === 3 || subs === 6;
  const x = ['<?xml version="1.0" encoding="UTF-8" standalone="no"?>',
    '<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" "http://www.musicxml.org/dtds/partwise.dtd">',
    '<score-partwise version="4.0">', `<work><work-title>${escapeXml(title)}</work-title></work>`,
    '<identification><encoding><software>DrumExtract</software></encoding></identification>',
    '<part-list><score-part id="P1"><part-name>Drums</part-name>'];
  for (const [lane, v] of Object.entries(XML)) x.push(`<score-instrument id="P1-${lane}"><instrument-name>${v[3]}</instrument-name></score-instrument>`);
  for (const lane of Object.keys(XML)) x.push(`<midi-instrument id="P1-${lane}"><midi-channel>10</midi-channel><midi-unpitched>${LANES[lane] + 1}</midi-unpitched></midi-instrument>`);
  x.push('</score-part></part-list><part id="P1">');
  let prev = null;
  const tmMod = triplet ? '<time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification>' : '';
  for (const b of barsLayout(tm, cells)) {
    x.push(`<measure number="${b.index + 1}">`);
    if (prev === null || b.beats !== prev) {
      let attrs = prev === null ? `<divisions>${subs}</divisions><time><beats>${b.beats}</beats><beat-type>4</beat-type></time>`
        : `<time><beats>${b.beats}</beats><beat-type>4</beat-type></time>`;
      if (prev === null) attrs += '<clef><sign>percussion</sign></clef>';
      x.push(`<attributes>${attrs}</attributes>`);
      if (prev === null) {
        const bpm = tm.bpmAt(tm.time(b.start));
        x.push('<direction placement="above"><direction-type><metronome><beat-unit>quarter</beat-unit>'
          + `<per-minute>${roundHalfEven(bpm)}</per-minute></metronome></direction-type><sound tempo="${pyFormat(bpm, 1)}"/></direction>`);
      }
      prev = b.beats;
    }
    [['CY', 'HH'], ['TT', 'SD', 'BD']].forEach((voiceLanes, i) => {
      const vi = i + 1, stem = vi === 1 ? 'up' : 'down';
      if (vi === 2) x.push(`<backup><duration>${b.beats * subs}</duration></backup>`);
      for (let k = 0; k < b.beats * subs; k++) {
        const here = (occ.get(`${b.index},${Math.floor(k / subs)},${k % subs}`) || []).filter(c => voiceLanes.includes(c.lane));
        if (!here.length) x.push(`<note><rest/><duration>1</duration><voice>${vi}</voice><type>${ntype}</type>${tmMod}</note>`);
        here.sort((a, c) => (a.lane < c.lane ? -1 : a.lane > c.lane ? 1 : 0)).forEach((c, j) => {
          const [st, octv, head] = XML[c.lane];
          const accent = c.velocity >= 110 ? '<notations><articulations><accent/></articulations></notations>' : '';
          x.push(`<note>${j ? '<chord/>' : ''}<unpitched><display-step>${st}</display-step>`
            + `<display-octave>${octv}</display-octave></unpitched><duration>1</duration>`
            + `<instrument id="P1-${c.lane}"/><voice>${vi}</voice><type>${ntype}</type>${tmMod}`
            + `<stem>${stem}</stem><notehead>${head}</notehead>${accent}</note>`);
        });
      }
    });
    x.push('</measure>');
  }
  x.push('</part></score-partwise>');
  return x.join('\n');
}
