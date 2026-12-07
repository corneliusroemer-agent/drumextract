// Notation view: the transcription as drum-kit notation on a five-line staff. Hand-drawn SVG, no dependencies.
//
// It reads the grid (cells, bars) and the hit-to-cell assignment from a Score and keeps no musical state of its own;
// the loop range and the loop gestures are the Score's too (player.js lends Notation the Score's loop methods), so
// both views always show the same range. Systems are laid out at once (cheap) and their music is drawn in time slices,
// the visible systems first, so a long song never blocks the main thread for long.

const NS = 'http://www.w3.org/2000/svg';
const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
const f1 = x => (Math.round(x * 10) / 10).toString();

// ADTOF's five classes on the staff. step: 0 = top line (F5), +1 per half space downward. voice 0: stems up (hands,
// cymbals), voice 1: stems down (feet).
export const NOTE_POS = {
  CY: { step: -2, head: 'x', voice: 0, name: 'Cymbal', note: 'crash / ride' },
  HH: { step: -1, head: 'x', voice: 0, name: 'Hi-hat' },
  TT: { step: 1, head: 'o', voice: 0, name: 'Toms' },
  SD: { step: 3, head: 'o', voice: 0, name: 'Snare' },
  BD: { step: 7, head: 'o', voice: 1, name: 'Kick' },
};
const KEY_ORDER = ['BD', 'SD', 'TT', 'HH', 'CY'];   // the legend, bottom of the staff to the top

// one beat's (or bar's) events for one voice: notes {k, q, dot, beams, lanes} and rests {k, q, rest: true}.
// k: slot in the bar; q: written length in quarters (dotted: q includes the dot)
function voiceBar(on, nSlots, subs) {
  const trip = subs % 3 === 0, B = trip ? subs * 2 / 3 : subs;   // written slots per quarter (a triplet slot is written as 8th / 16th)
  const NOTE_Q = [1, 0.75, 0.5, 0.375, 0.25, 0.125].filter(q => Number.isInteger(q * B) && q * B >= 1);
  const REST_Q = [1, 0.5, 0.25, 0.125].filter(q => Number.isInteger(q * B) && q * B >= 1);
  const beamsOf = (q, dot) => { const b = dot ? q / 1.5 : q; return b >= 1 ? 0 : Math.round(Math.log2(1 / b)); };
  const rests = (out, k, d) => {
    while (d > 0) { const q = REST_Q.find(v => v * B <= d) ?? REST_Q[REST_Q.length - 1]; out.push({ k, q, rest: true, beams: beamsOf(q, false) }); k += q * B; d -= q * B; }
  };
  if (!on.some(Boolean)) return { whole: true, groups: [] };
  const beats = Math.round(nSlots / subs), groups = [], empty = [];
  for (let b = 0; b < beats; b++) {
    const k0 = b * subs, ons = [];
    for (let k = k0; k < k0 + subs; k++) if (on[k]) ons.push(k);
    if (!ons.length) { empty[b] = true; continue; }
    const ev = [];
    if (trip && ons.length === 1 && ons[0] === k0) { ev.push({ k: k0, q: 1, dot: false, beams: 0, lanes: on[k0] }); groups.push({ beat: b, ev, tuplet: false }); continue; }
    if (ons[0] > k0) rests(ev, k0, ons[0] - k0);
    ons.forEach((k, i) => {
      const d = (ons[i + 1] ?? k0 + subs) - k, q = NOTE_Q.find(v => v * B <= d), dot = q === 0.75 || q === 0.375;
      ev.push({ k, q, dot, beams: beamsOf(q, dot), lanes: on[k] });
      rests(ev, k + q * B, d - q * B);
    });
    groups.push({ beat: b, ev, tuplet: trip });
  }
  for (let b = 0; b < beats; b++) {   // silent beats: quarter rests, two on beats 1-2 / 3-4 of an even bar as a half rest
    if (!empty[b]) continue;
    if (beats % 2 === 0 && b % 2 === 0 && empty[b + 1]) { groups.push({ beat: b, ev: [{ k: b * subs, q: 2, rest: true, beams: 0 }] }); b++; }
    else groups.push({ beat: b, ev: [{ k: b * subs, q: 1, rest: true, beams: 0 }] });
  }
  groups.sort((a, b) => a.beat - b.beat);
  return { whole: false, groups };
}

export class Notation {
  // score: the Score whose cells / hits / loop this shows. container: the element the systems go in.
  constructor(score, container) {
    this.score = score; this.container = container;
    const coarse = typeof matchMedia !== 'undefined' && matchMedia('(pointer: coarse)').matches;
    this.s = 8;                        // staff space, px
    this.headH = coarse ? 32 : 18;     // bar-number strip (the loop band and its handles live here)
    this.handleW = coarse ? 32 : 14;
    this.maxBarsPerRow = 4;
    this.rows = null; this.active = false; this.follow = true; this.dragging = false;
    this._cur = -2; this._curRow = -1; this._curBar = null; this.pending = 0;
    container.classList.add('dx-notation');
    container.setAttribute('role', 'img');
    container.setAttribute('aria-roledescription', 'drum notation');
    container.setAttribute('aria-label', 'Drum notation of the transcription. Click a bar to loop it, Shift-click to extend the loop');
    container.addEventListener('click', e => {   // the click that ends a drag / long-press selection is not a loop click
      if (this._selEnd && performance.now() - this._selEnd < 400) { this._selEnd = 0; return; }
      this._selEnd = 0;
      this._click(e);
    });
    this._initLoopSelect();
    if (typeof ResizeObserver !== 'undefined') {
      let timer = 0;
      this._ro = new ResizeObserver(() => {
        if (!this.active || !this.rows || Math.abs(this._width() - this.W) < 2) return;
        clearTimeout(timer); timer = setTimeout(() => { if (this.active && Math.abs(this._width() - this.W) >= 2) this.render(); }, 150);
      });
      this._ro.observe(container);
    }
  }
  // the Score owns the grid, the hits and the loop
  get cells() { return this.score.cells; }
  get bar1() { return this.score.bar1; }
  get barNums() { return this.score.barNums; }
  get loopBars() { return this.score.loopBars; }
  get queuedBars() { return this.score.queuedBars; }
  get loopActive() { return this.score.loopActive; }
  get scrollInsets() { return this.score.scrollInsets; }
  get onBarClick() { return this.score.onBarClick; }
  get onBandClick() { return this.score.onBandClick; }
  setLoopBars(bars, notify = true) { this.score.setLoopBars(bars, notify); }   // the Score redraws both views
  loopRange() { return this.score.loopRange(); }
  _width() { return Math.max(200, this.container.clientWidth - 4); }
  destroy() { this._ro?.disconnect(); clearTimeout(this._pumpT); }
  setActive(on) {
    this.active = on;
    if (on) this.render();
    else { clearTimeout(this._pumpT); this.container.replaceChildren(); this.rows = null; this.pending = 0; }
  }
  // y of a staff step in a system (0 = top line)
  _y(step) { return this.y0 + step * this.s / 2; }

  render() {
    if (!this.active) return;
    const t0 = performance.now();
    clearTimeout(this._pumpT);
    this.container.replaceChildren();
    this.rows = [];
    this._cur = -2; this._curRow = -1; this._curBar = null; this._ph = null;
    const C = this.cells;
    if (!C.length) { this.pending = 0; return; }
    const s = this.s, W = this._width();
    this.W = W;
    this.head = this.headH;
    this.y0 = this.head + 6.5 * s;                 // room above the staff: crash ledger line, stems, beams, tuplet numbers
    const H = Math.round(this.y0 + 4 * s + 5.5 * s);   // the staff, then kick stems and beams below it
    this.H = H; this.gridH = H - this.head - 2;
    // bars: cell indices, slot count; subs per beat and the usual bar length as in the grid
    const subs = C.reduce((m, c) => Math.max(m, c.sub + 1), 1);
    this.subs = subs;
    const bars = [];
    C.forEach((c, i) => { if (!bars.length || c.bar !== C[bars[bars.length - 1].idx[0]].bar) bars.push({ bar: c.bar, idx: [] }); bars[bars.length - 1].idx.push(i); });
    const counts = new Map();
    for (const b of bars.slice(1, -1)) { const n = C[b.idx[b.idx.length - 1]].beat + 1; counts.set(n, (counts.get(n) || 0) + 1); }
    const nominal = counts.size ? [...counts].sort((a, b) => b[1] - a[1] || b[0] - a[0])[0][0] : 4;
    bars.forEach((b, bi) => { const own = C[b.idx[b.idx.length - 1]].beat + 1; b.beats = (bi === 0 || bi === bars.length - 1) ? Math.max(own, nominal) : own; });
    const maxSlots = Math.max(...bars.map(b => b.beats * subs));
    const prefixW = Math.round(5.2 * s), padL = Math.round(1.4 * s), padR = Math.round(0.6 * s);
    const minSlot = subs * nominal > 16 ? 10 : 13;
    const bpr = clamp(Math.floor((W - prefixW) / (maxSlots * minSlot + padL + padR)), 1, this.maxBarsPerRow);
    const barW = Math.floor((W - prefixW) / bpr);
    this.bpr = bpr; this.prefixW = prefixW;
    this.cellX = new Float64Array(C.length); this.cellW = new Float64Array(C.length); this.cellRow = new Int32Array(C.length);
    this.nx = 0.62 * s + 1;   // a notehead's centre right of its slot's start: the playhead crosses noteheads at their onset
    const frag = document.createDocumentFragment();
    const key = document.createElement('div'); key.className = 'dx-ntkey';
    key.innerHTML = `<span class="dx-ntkeytitle">Key</span>${notationKey()}`;
    frag.appendChild(key);
    for (let b0 = 0; b0 < bars.length; b0 += bpr) {
      const r = this.rows.length, rowBars = bars.slice(b0, b0 + bpr), xEnd = prefixW + rowBars.length * barW;
      const svg = document.createElementNS(NS, 'svg');
      for (const [k, v] of Object.entries({ width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: 'dx-row dx-nrow', 'data-row': r })) svg.setAttribute(k, v);
      const rb = rowBars.map((b, j) => {
        const x0 = prefixW + j * barW, slotW = (barW - padL - padR) / (b.beats * subs);
        for (const ci of b.idx) { const c = C[ci]; this.cellX[ci] = x0 + padL + (c.beat * subs + c.sub) * slotW + this.nx; this.cellW[ci] = slotW; this.cellRow[ci] = r; }
        return { bar: b.bar, x0, x1: x0 + barW, slotW, padL, beats: b.beats, idx: b.idx };
      });
      // static layers: header zone, loop band (under the music), music (filled later), loop handles on top
      const zone = document.createElementNS(NS, 'rect');
      for (const [k, v] of Object.entries({ x: prefixW, y: 0, width: xEnd - prefixW, height: H, class: 'dx-ntzone' })) zone.setAttribute(k, v);
      const loopG = document.createElementNS(NS, 'g'); loopG.setAttribute('class', 'dx-loopg');
      const music = document.createElementNS(NS, 'g'); music.setAttribute('class', 'dx-ntmusic');
      const handleG = document.createElementNS(NS, 'g'); handleG.setAttribute('class', 'dx-handles');
      svg.append(zone, loopG, music, handleG);
      frag.appendChild(svg);
      this.rows.push({ svg, music, loopG, handleG, bars: rb, idx: rowBars.flatMap(b => b.idx), x0: prefixW, x1: xEnd, gi: b0, barW, filled: false,
                       ph: { y: this.head - 2, h: H - this.head } });
    }
    this.container.appendChild(frag);
    // current bar (a tint over the measure) and playhead: HTML elements over the systems, moved with translate3d
    this.curEl = document.createElement('div'); this.curEl.className = 'dx-ntcur'; this.curEl.setAttribute('aria-hidden', 'true');
    this.phEl = document.createElement('div'); this.phEl.className = 'dx-playhead'; this.phEl.setAttribute('aria-hidden', 'true');
    this.container.append(this.curEl, this.phEl);
    this.phX = null;
    this._drawLoop();
    // music: visible systems first, then outward from the playhead's system
    const vis = [], cr = this.container.getBoundingClientRect(), top = Math.max(0, cr.top), bottom = Math.min(innerHeight, cr.bottom);
    const t0r = this.rows[0].svg.getBoundingClientRect().top, pitch = this.rows.length > 1 ? this.rows[1].svg.getBoundingClientRect().top - t0r : H;
    const rowTop = r => t0r + r * pitch;   // rows stack at a fixed pitch: one measurement, not one per row
    for (let r = 0; r < this.rows.length; r++) if (rowTop(r) + H > top && rowTop(r) < bottom) vis.push(r);
    const at = Math.max(0, this.score._curRow ?? 0), rest = this.rows.map((_, r) => r).filter(r => !vis.includes(r)).sort((a, b) => Math.abs(a - at) - Math.abs(b - at));
    this._queue = [...vis, ...rest];
    this.pending = this._queue.length;
    this._pump(8);
    this.renderMs = performance.now() - t0;
  }
  // draw queued systems for up to `budget` ms, then yield
  _pump(budget = 8) {
    const t0 = performance.now();
    while (this._queue.length && performance.now() - t0 < budget) this.fillRow(this._queue.shift());
    this.pending = this._queue.length;
    if (this._queue.length) this._pumpT = setTimeout(() => this._pump(), 16);   // one slice per frame: style and layout stay small too
    else this.container.dataset.drawn = '1';
  }
  // (re)draw the music of one system; called again for an edited system
  fillRow(r) {
    const row = this.rows?.[r];
    if (!row) return;
    row.music.innerHTML = this._rowSVG(row, r === this.rows.length - 1);
    row.filled = true;
  }
  refreshHits() {   // after an edit: redraw every drawn system (cheap: strings), others are drawn by the queue anyway
    if (!this.rows) return;
    for (let r = 0; r < this.rows.length; r++) if (this.rows[r].filled) this.fillRow(r);
  }

  _rowSVG(row, last) {
    const s = this.s, y = st => this._y(st), C = this.cells, map = this.score.cellMap || new Map(), subs = this.subs;
    let o = '';
    // staff, clef, time signature
    let d = '';
    for (let l = 0; l <= 8; l += 2) d += `M0 ${f1(y(l))}H${f1(row.x1)}`;
    o += `<path class="dx-ntstaff" d="${d}"/>`;
    o += `<rect class="dx-ntclef" x="${f1(0.5 * s)}" y="${f1(y(2))}" width="${f1(0.5 * s)}" height="${f1(2 * s)}"/><rect class="dx-ntclef" x="${f1(1.5 * s)}" y="${f1(y(2))}" width="${f1(0.5 * s)}" height="${f1(2 * s)}"/>`;
    const first = row.bars.find(b => b.bar >= (this.bar1 ?? -Infinity)) || row.bars[0];
    const tx = f1(3.7 * s);
    o += `<text class="dx-nttime" x="${tx}" y="${f1(y(4) - 0.08 * s)}" font-size="${f1(2.6 * s)}">${first.beats}</text><text class="dx-nttime" x="${tx}" y="${f1(y(8) - 0.08 * s)}" font-size="${f1(2.6 * s)}">4</text>`;
    // barlines, bar numbers
    let bl = '';
    for (const b of row.bars) bl += `M${f1(b.x1)} ${f1(y(0))}V${f1(y(8))}`;
    bl += `M${f1(row.x0)} ${f1(y(0))}V${f1(y(8))}`;
    o += `<path class="dx-ntbar" d="${bl}"/>`;
    if (last) o += `<rect class="dx-ntfinal" x="${f1(row.x1 - 0.5 * s)}" y="${f1(y(0))}" width="${f1(0.5 * s)}" height="${f1(4 * s)}"/>`;
    for (const b of row.bars) o += `<text class="dx-barno" x="${f1(b.x0 + 3)}" y="${this.head - 5}">${this.score._barHead(b.bar)}</text>`;
    // music: per bar, per voice
    for (const b of row.bars) {
      const n = b.beats * subs, on = [[], []], ci = [];   // on[voice][slot] = lanes
      for (const i of b.idx) {
        const c = C[i], k = c.beat * subs + c.sub;
        if (k >= n) continue;
        ci[k] = i;
        const m = map.get(i);
        if (m) for (const lane in m) { const p = NOTE_POS[lane]; if (p) (on[p.voice][k] ||= []).push(lane); }
      }
      const sx = k => b.x0 + b.padL + k * b.slotW + this.nx;
      for (const v of [0, 1]) o += this._voiceSVG(voiceBar(on[v], n, subs), v, sx, b, ci);
    }
    return o;
  }

  _voiceSVG(vb, v, sx, bar, ci) {
    const s = this.s, y = st => this._y(st), up = v === 0, hw = 0.62 * s, stemDx = up ? 0.56 * s : -0.56 * s;
    let o = '';
    const restY = up ? 1 : 8;   // centre step of a voice's rests: hands' high, feet's low
    if (vb.whole) {   // a silent bar: one whole rest in the middle
      const cx = (bar.x0 + bar.x1) / 2, ly = y(up ? 2 : 8);
      return `<rect class="dx-ntrest" x="${f1(cx - 0.65 * s)}" y="${f1(ly)}" width="${f1(1.3 * s)}" height="${f1(0.55 * s)}"/>`;
    }
    for (const g of vb.groups) {
      const notes = g.ev.filter(e => !e.rest);
      // stem tips: flat beam over a beamed group, else per note
      const beamed = notes.filter(e => e.beams > 0);
      const doBeam = beamed.length >= 2;
      const maxB = Math.max(0, ...beamed.map(e => e.beams));
      const ext = st => (maxB > 1 ? (maxB - 1) * 1.5 : 0) + st;
      let beamStep = null;
      if (doBeam) beamStep = up ? Math.min(...beamed.map(e => Math.min(...e.lanes.map(l => NOTE_POS[l].step)))) - ext(7)
                                : Math.max(...beamed.map(e => Math.max(...e.lanes.map(l => NOTE_POS[l].step)))) + ext(7);
      for (const e of g.ev) {
        const cx = sx(e.k);
        if (e.rest) { o += this._rest(cx, y(restY), e.q, up); continue; }
        const steps = e.lanes.map(l => NOTE_POS[l].step), lo = Math.max(...steps), hi = Math.min(...steps);
        // noteheads; a second (adjacent steps, e.g. hi-hat + cymbal) puts the upper / lower head on the other side of the stem
        const sorted = e.lanes.slice().sort((a, b) => up ? NOTE_POS[b].step - NOTE_POS[a].step : NOTE_POS[a].step - NOTE_POS[b].step);
        let prev = null, prevFlip = false;
        for (const lane of sorted) {
          const p = NOTE_POS[lane], flip = prev !== null && Math.abs(prev - p.step) === 1 && !prevFlip;
          const hx = cx + (flip ? 2 * stemDx : 0), hy = y(p.step), attrs = `data-lane="${lane}" data-ci="${ci[e.k] ?? ''}" data-step="${p.step}"`;
          if (p.step <= -2) for (let st = -2; st >= p.step; st -= 2) o += `<path class="dx-ntledger" d="M${f1(hx - hw - 0.35 * s)} ${f1(y(st))}H${f1(hx + hw + 0.35 * s)}"/>`;
          if (p.head === 'x') o += `<path class="dx-nh dx-nhx dx-nt-${lane}" ${attrs} d="M${f1(hx - 0.5 * s)} ${f1(hy - 0.5 * s)}L${f1(hx + 0.5 * s)} ${f1(hy + 0.5 * s)}M${f1(hx + 0.5 * s)} ${f1(hy - 0.5 * s)}L${f1(hx - 0.5 * s)} ${f1(hy + 0.5 * s)}"/>`;
          else o += `<ellipse class="dx-nh dx-nt-${lane}" ${attrs} cx="${f1(hx)}" cy="${f1(hy)}" rx="${f1(hw)}" ry="${f1(0.43 * s)}" transform="rotate(-20 ${f1(hx)} ${f1(hy)})"/>`;
          if (e.dot) o += `<circle class="dx-ntdot" cx="${f1(cx + (up ? 1.6 : 1.1) * s)}" cy="${f1(hy - (p.step % 2 === 0 ? 0.5 * s : 0))}" r="${f1(0.17 * s)}"/>`;
          prevFlip = flip; prev = p.step;
        }
        if (e.q >= 2) continue;   // (half / whole notes are not written: a note lasts at most a beat)
        const xs = cx + stemDx, tip = doBeam && e.beams > 0 ? beamStep : up ? hi - 7 - (e.beams > 1 ? (e.beams - 1) * 1.5 : 0) : lo + 7 + (e.beams > 1 ? (e.beams - 1) * 1.5 : 0);
        o += `<path class="dx-ntstem" d="M${f1(xs)} ${f1(y(up ? lo : hi))}V${f1(y(tip))}"/>`;
        if (!doBeam || e.beams === 0) for (let i = 0; i < e.beams; i++) o += this._flag(xs, y(tip) + (up ? 1 : -1) * i * 0.75 * s, up);
      }
      if (doBeam) {
        const xsOf = e => sx(e.k) + stemDx, by = y(beamStep), th = 0.5 * s;
        const beamRect = (x0, x1, lvl) => { const yy = up ? by + lvl * 0.75 * s : by - th - lvl * 0.75 * s; return `<rect class="dx-ntbeam" x="${f1(Math.min(x0, x1) - 0.6)}" y="${f1(yy)}" width="${f1(Math.abs(x1 - x0) + 1.2)}" height="${f1(th)}"/>`; };
        o += beamRect(xsOf(beamed[0]), xsOf(beamed[beamed.length - 1]), 0);
        for (let lvl = 1; lvl < maxB; lvl++) {
          for (let i = 0; i < beamed.length; i++) {
            if (beamed[i].beams <= lvl) continue;
            const nextOn = beamed[i + 1]?.beams > lvl, prevOn = beamed[i - 1]?.beams > lvl;
            if (nextOn) o += beamRect(xsOf(beamed[i]), xsOf(beamed[i + 1]), lvl);
            else if (!prevOn) { const stub = Math.min(1.1 * s, 0.5 * Math.abs(xsOf(beamed[Math.max(0, i - 1)]) - xsOf(beamed[Math.min(beamed.length - 1, i + 1)])) || 1.1 * s); o += beamRect(xsOf(beamed[i]), xsOf(beamed[i]) + (i === 0 ? stub : -stub), lvl); }
          }
        }
        if (g.tuplet) { const xm = (xsOf(beamed[0]) + xsOf(beamed[beamed.length - 1])) / 2; o += `<text class="dx-nttuplet" x="${f1(xm)}" y="${f1(up ? by - 0.5 * s : by + 1.6 * s)}" font-size="${f1(1.35 * s)}">3</text>`; }
      } else if (g.tuplet && notes.length) {
        const xm = (sx(g.ev[0].k) + sx(g.ev[g.ev.length - 1].k)) / 2;
        o += `<text class="dx-nttuplet" x="${f1(xm)}" y="${f1(up ? y(-9) : y(16))}" font-size="${f1(1.35 * s)}">3</text>`;
      }
    }
    return o;
  }
  _flag(x, ty, up) {
    const s = this.s, k = up ? 1 : -1;
    return `<path class="dx-ntflag" d="M${f1(x)} ${f1(ty)}c${f1(0.1 * s)} ${f1(k * 1.1 * s)} ${f1(1.3 * s)} ${f1(k * 1.3 * s)} ${f1(0.95 * s)} ${f1(k * 3 * s)}c${f1(0.2 * s)} ${f1(-k * 1.3 * s)} ${f1(-0.5 * s)} ${f1(-k * 1.8 * s)} ${f1(-0.95 * s)} ${f1(-k * 2.1 * s)}z"/>`;
  }
  _rest(cx, cy, q, up) {
    const s = this.s;
    if (q >= 2) { const ly = this._y(up ? 2 : 8); return `<rect class="dx-ntrest" x="${f1(cx - 0.65 * s)}" y="${f1(ly - 0.55 * s)}" width="${f1(1.3 * s)}" height="${f1(0.55 * s)}"/>`; }
    if (q >= 1) return `<path class="dx-ntqrest" d="M${f1(cx - 0.2 * s)} ${f1(cy - 1.5 * s)}L${f1(cx + 0.45 * s)} ${f1(cy - 0.7 * s)}L${f1(cx - 0.2 * s)} ${f1(cy)}L${f1(cx + 0.45 * s)} ${f1(cy + 0.75 * s)}Q${f1(cx - 0.45 * s)} ${f1(cy + 0.45 * s)} ${f1(cx + 0.05 * s)} ${f1(cy + 1.45 * s)}"/>`;
    // 8th, 16th, 32nd: a slanted stem with one, two, three flags
    const n = q >= 0.5 ? 1 : q >= 0.25 ? 2 : 3, top = cy - 0.9 * s, bot = cy + 0.9 * s + (n - 1) * 0.8 * s, xt = cx + 0.45 * s, xb = cx - 0.05 * s - (n - 1) * 0.15 * s;
    let o = `<path class="dx-ntrstem" d="M${f1(xt)} ${f1(top)}L${f1(xb)} ${f1(bot)}"/>`;
    for (let i = 0; i < n; i++) {
      const fy = top + i * 0.8 * s, fx = xt - (xt - xb) * (fy - top) / (bot - top);
      o += `<circle class="dx-ntrdot" cx="${f1(fx - 0.75 * s)}" cy="${f1(fy + 0.2 * s)}" r="${f1(0.27 * s)}"/><path class="dx-ntrstem" d="M${f1(fx - 0.75 * s)} ${f1(fy + 0.35 * s)}Q${f1(fx - 0.3 * s)} ${f1(fy + 0.5 * s)} ${f1(fx)} ${f1(fy)}"/>`;
    }
    return o;
  }

  _click(e) {
    const svg = e.target.closest?.('svg.dx-nrow');
    if (!svg || !this.rows) return;
    const row = this.rows[Number(svg.dataset.row)], box = svg.getBoundingClientRect(), x = e.clientX - box.left;
    if (x < row.x0 || x >= row.x1) return;
    const bar = this._barAt(row, x);
    if (bar == null) return;
    if (this.loopBars && bar >= this.loopBars[0] && bar <= this.loopBars[1] && !e.shiftKey) { this.onBandClick ? this.onBandClick() : this.setLoopBars(null, true); return; }
    this.onBarClick?.(bar, e.shiftKey);
  }
  // header strip and staff both count as the bar's target (the grid's _inHeader looks at the strip only)
  _inHeader(e) {
    const svg = e.target.closest?.('svg.dx-nrow');
    if (!svg || !this.rows) return null;
    const row = this.rows[Number(svg.dataset.row)], box = svg.getBoundingClientRect(), x = e.clientX - box.left, yy = e.clientY - box.top;
    return yy < this.head && x >= row.x0 && x < row.x1 ? this._barAt(row, x) : null;
  }

  // every frame: the clock position (s). Returns the current cell index.
  update(pos) {
    if (!this.rows || !this.rows.length) return -1;
    const T = this.cells;
    let lo = 0, hi = T.length;
    while (lo < hi) { const m = (lo + hi) >> 1; if (T[m].t < pos + 1e-9) lo = m + 1; else hi = m; }
    let i = lo - 1;
    if (i >= 0 && pos >= this._cellEnd(i)) i = -1;
    if (i !== this._cur) {
      if (i < 0) { this.phEl.style.visibility = 'hidden'; this.curEl.style.visibility = 'hidden'; this._ph = null; this.phX = null; this._curBar = null; }
      else if (this._cur < 0 || this.cellRow[i] !== this.cellRow[this._cur]) this._ph = null;
      if (i >= 0) {
        const row = this.rows[this.cellRow[i]];
        if (this.cellRow[i] !== this._curRow && this.follow && !this.dragging) this._scrollTo(row.svg);
        this._curRow = this.cellRow[i];
      }
      this._cur = i;
      this.container.dataset.cell = i;
    }
    if (i >= 0) {
      const row = this.rows[this.cellRow[i]];
      if (!this._ph) {   // the system's place in the container: measured once per system, not per frame
        const c = this.container, cr = c.getBoundingClientRect(), r = row.svg.getBoundingClientRect();
        const left = r.left - cr.left - c.clientLeft + c.scrollLeft, top = r.top - cr.top - c.clientTop + c.scrollTop;
        this._ph = { left, top: top + row.ph.y, rowTop: top };
        this.phEl.style.height = `${row.ph.h}px`; this.phEl.style.visibility = 'visible';
        this._curBar = null;
      }
      const bar = T[i].bar;
      if (bar !== this._curBar) {   // the current measure's tint: moved on a bar change only
        const b = row.bars.find(x => x.bar === bar);
        if (b) {
          this.curEl.style.width = `${b.x1 - b.x0}px`; this.curEl.style.height = `${this.H - this.head}px`;
          this.curEl.style.transform = `translate3d(${(this._ph.left + b.x0).toFixed(1)}px, ${(this._ph.rowTop + this.head).toFixed(1)}px, 0)`;
          this.curEl.style.visibility = 'visible';
          this.container.dataset.bar = bar;
        }
        this._curBar = bar;
      }
      const f = clamp((pos - T[i].t) / (this._cellEnd(i) - T[i].t), 0, 1);
      this.phX = this.cellX[i] + f * this.cellW[i];
      this.phEl.style.transform = `translate3d(${(this._ph.left + this.phX).toFixed(2)}px, ${this._ph.top.toFixed(1)}px, 0)`;
    }
    return i;
  }
}

// the key: each instrument's notehead at its place on a short staff
export function notationKey() {
  const s = 7, w = 62, W = KEY_ORDER.length * w + 10, y0 = 4.5 * s + 4, y = st => y0 + st * s / 2, H = Math.round(y(7) + 2.8 * s + 18);
  let o = `<svg class="dx-ntkeysvg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Key: kick in the bottom space, snare in the third space, toms in the top space, hi-hat as an x above the staff, cymbal as an x on a ledger line">`;
  let d = '';
  for (let l = 0; l <= 8; l += 2) d += `M2 ${f1(y(l))}H${W - 2}`;
  o += `<path class="dx-ntstaff" d="${d}"/>`;
  KEY_ORDER.forEach((lane, j) => {
    const p = NOTE_POS[lane], cx = 5 + j * w + w / 2, hy = y(p.step), hw = 0.62 * s;
    if (p.step <= -2) o += `<path class="dx-ntledger" d="M${f1(cx - hw - 0.35 * s)} ${f1(y(-2))}H${f1(cx + hw + 0.35 * s)}"/>`;
    if (p.head === 'x') o += `<path class="dx-nh dx-nhx dx-nt-${lane}" d="M${f1(cx - 0.5 * s)} ${f1(hy - 0.5 * s)}L${f1(cx + 0.5 * s)} ${f1(hy + 0.5 * s)}M${f1(cx + 0.5 * s)} ${f1(hy - 0.5 * s)}L${f1(cx - 0.5 * s)} ${f1(hy + 0.5 * s)}"/>`;
    else o += `<ellipse class="dx-nh dx-nt-${lane}" cx="${f1(cx)}" cy="${f1(hy)}" rx="${f1(hw)}" ry="${f1(0.43 * s)}" transform="rotate(-20 ${f1(cx)} ${f1(hy)})"/>`;
    const up = p.voice === 0, xs = cx + (up ? 0.56 : -0.56) * s;
    o += `<path class="dx-ntstem" d="M${f1(xs)} ${f1(hy)}V${f1(up ? hy - 3 * s : hy + 2.8 * s)}"/>`;
    o += `<text class="dx-ntkeyname" x="${f1(cx)}" y="${H - 3}">${p.name}</text>`;
  });
  return o + '</svg>';
}
