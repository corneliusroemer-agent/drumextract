// node parity_run.mjs cases.json out.json : JS side of test_grid_parity.py (same output layout as py_outputs()).
import { readFileSync, writeFileSync } from 'node:fs';
import { TempoMap, applyOverrides, quantizeHits, inferDownbeatPhase, subsPerBeat } from './grid.js';
import { tempoMap, gridFrom, midiBytes, asciiTab, musicxml } from './export.js';

const hex = u8 => Buffer.from(u8).toString('hex');
const cellsOut = cs => cs.map(c => [c.bar, c.beat, c.sub, c.lane, c.velocity, c.time, c.gridTime]);
const guard = f => { try { return f(); } catch (e) { return { error: String(e.message || e) }; } };

function tmOutputs(tm, hits, subs, probes) {
  return {
    tempo_map: tm.toJSON(),
    midi_events: tm.midiEvents(480),
    grid_lines: tm.gridLines(subs),
    cells: cellsOut(quantizeHits(hits, tm, subs)),
    median_bpm: tm.medianBpm(),
    probes: probes.map(t => {
      const bbs = tm.toBBS(t, subs);
      return [tm.position(t), tm.time(t), bbs, tm.fromBBS(...bbs, subs), tm.bpmAt(t)];
    }),
  };
}

function run(c) {
  const out = {};
  if (c.direct) {
    const d = c.direct;
    out.phase = inferDownbeatPhase(d.beats, d.meter ?? 4, d.kicks || [], d.snares || []);
    out.direct = guard(() => {
      const tm = TempoMap.fromBeats(d.beats, d.downbeats, { duration: d.duration, kicks: d.kicks || [], snares: d.snares || [] });
      return tmOutputs(applyOverrides(tm, c.overrides || {}, d.duration), c.hits, 4, c.probes);
    });
    return out;
  }
  out.tm = guard(() => {
    const [tm, s] = tempoMap(c.analysis, c.settings);
    return tmOutputs(tm, c.hits, subsPerBeat(s.resolution), c.probes);
  });
  out.grid = guard(() => gridFrom(c.analysis, c.settings));
  out.tab = guard(() => asciiTab(c.hits, c.analysis, c.settings));
  out.musicxml = guard(() => musicxml(c.hits, c.analysis, c.settings, c.title));
  out.midi = guard(() => hex(midiBytes(c.hits, c.analysis, c.settings)));
  out.midi_q = guard(() => hex(midiBytes(c.hits, c.analysis, c.settings, { quantize: true })));
  return out;
}

const [casesPath, outPath] = process.argv.slice(2);
const cases = JSON.parse(readFileSync(casesPath, 'utf8'));
writeFileSync(outPath, JSON.stringify(cases.map(run)));
