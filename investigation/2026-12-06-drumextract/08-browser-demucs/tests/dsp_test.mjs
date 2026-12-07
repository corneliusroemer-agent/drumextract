// node dsp_test.mjs DIR  -- compares demucs-dsp.js with torch references from dsp_ref.py
import fs from 'node:fs';
import { SEG, specCaC, ispecCaC } from '../demucs-dsp.js';
const dir = process.argv[2];
const rd = (f) => new Float32Array(fs.readFileSync(`${dir}/${f}`).buffer.slice(0));
const seg = rd('seg.f32'), ref = rd('spec.f32'), so = rd('so.f32'), iref = rd('ispec.f32');
const chans = [seg.subarray(0, SEG), seg.subarray(SEG)];
let t = performance.now();
const spec = specCaC(chans);
const tS = performance.now() - t;
let md = 0, mr = 0; for (let i = 0; i < ref.length; i++) { md = Math.max(md, Math.abs(spec[i] - ref[i])); mr = Math.max(mr, Math.abs(ref[i])); }
console.log(`spec  max|diff| ${md.toExponential(3)} (max|ref| ${mr.toFixed(3)}) ${tS.toFixed(0)} ms`);
const acc = [new Float64Array(SEG), new Float64Array(SEG)];
for (let s = 0; s < 2; s++) {
  t = performance.now();
  ispecCaC(so, s, acc);
  const tI = performance.now() - t;
  let d = 0, r = 0;
  for (let c = 0; c < 2; c++) for (let n = 0; n < SEG; n++) { const v = iref[(s * 2 + c) * SEG + n]; d = Math.max(d, Math.abs(acc[c][n] - v)); r = Math.max(r, Math.abs(v)); }
  console.log(`ispec src${s} max|diff| ${d.toExponential(3)} (max|ref| ${r.toFixed(3)}) ${tI.toFixed(0)} ms`);
}
