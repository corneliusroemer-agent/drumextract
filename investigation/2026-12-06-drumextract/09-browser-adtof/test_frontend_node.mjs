// Stage-by-stage parity of adtof.js against the Python intermediates (dump_py_intermediates.py).
//   node test_frontend_node.mjs DUMPDIR
// Feeds Python's normalised y into the JS STFT, compares mag/spec/filterbank; feeds Python's
// activations into the JS peak picker + velocities and compares hits exactly.
import fs from "node:fs";
import * as A from "./adtof.js";

const dir = process.argv[2];
const rd = (n) => { const b = fs.readFileSync(`${dir}/${n}.f32`); return new Float32Array(b.buffer, b.byteOffset, b.length / 4); };
const meta = JSON.parse(fs.readFileSync(`${dir}/meta.json`));
const maxRel = (a, b) => { let m = 0, ma = 0, ne = 0; for (let i = 0; i < a.length; i++) { const d = Math.abs(a[i] - b[i]); m = Math.max(m, d); ma = Math.max(ma, Math.abs(b[i])); if (a[i] !== b[i]) ne++; } return `max|d|=${m.toExponential(2)} (max|ref|=${ma.toFixed(2)}), ${ne}/${a.length} not bit-equal`; };

const y = rd("y");
let t0 = performance.now();
const S = A.stftMag(y);
const t1 = performance.now();
const L = A.logSpec(S);
const t2 = performance.now();
console.log(`frames JS ${S.frames} py ${meta.frames}; stft ${(t1 - t0).toFixed(0)} ms, filterbank+log ${(t2 - t1).toFixed(0)} ms for ${(y.length / 44100).toFixed(1)} s`);
console.log("mag :", maxRel(S.mag, rd("mag")));
const fbPy = rd("fb"), fbJs = new Float32Array(fbPy.length);
A.filterbank().forEach((r, i) => fbJs.set(r.w, i * 1024 + r.start));
console.log("fb  :", maxRel(fbJs, fbPy), `(${A.filterbank().length} bands)`);
console.log("spec:", maxRel(L.spec, rd("spec")));

// peak picker on Python activations
const act = rd("act");
const hits = A.hitsFromActivations(S, act);
const ref = JSON.parse(fs.readFileSync(`${dir}/hits.json`));
const key = (h) => `${h.t.toFixed(2)}|${h.lane}`;
const rm = new Map(ref.map((h) => [key(h), h.vel]));
let same = 0, velDiff = 0, extra = 0;
for (const h of hits) { if (!rm.has(key(h))) extra++; else if (rm.get(key(h)) === h.vel) same++; else velDiff++; }
console.log(`hits from py act: JS ${hits.length}, py ${ref.length}, identical ${same}, vel differs ${velDiff}, JS-only ${extra}`);
