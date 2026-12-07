// beats.js front end vs beat_this LogMelSpect (py_reference.py melspec NAME), same 22.05 kHz input;
// and the JS resampler vs soxr on the same 30 s.
//   node test_beats_node.mjs NAME
import fs from "node:fs";
import * as B from "./beats.js";
import { resample } from "./resample.js";
import { readWav } from "./wav.js";
import { downmix } from "./adtof.js";

const D = `${process.env.HOME}/work/drumextract/data/09-browser-adtof/beats`, name = process.argv[2];
const rd = (f) => { const b = fs.readFileSync(f); return new Float32Array(b.buffer, b.byteOffset, b.length / 4); };
const y = rd(`${D}/${name}.y22.f32`), ref = rd(`${D}/${name}.mel.f32`);
let t0 = performance.now();
const { spect, frames } = B.logMel(y);
console.log(`frames JS ${frames} py ${ref.length / 128}; logMel ${(performance.now() - t0).toFixed(0)} ms for 30 s`);
let m = 0, ma = 0; for (let i = 0; i < ref.length; i++) { m = Math.max(m, Math.abs(spect[i] - ref[i])); ma = Math.max(ma, ref[i]); }
console.log(`logmel max|d| ${m.toExponential(2)} (max ${ma.toFixed(2)}) with soxr input`);
const buf = fs.readFileSync(`${D}/${name}.wav`);
const { channels } = readWav(buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.length));
const x = downmix(channels).subarray(0, 44100 * 31);
t0 = performance.now();
const yj = resample(x, 44100, 22050);
const tr = performance.now() - t0;
let e = 0, p = 0; for (let i = 1000; i < y.length - 1000; i++) { e += (yj[i] - y[i]) ** 2; p += y[i] ** 2; }
const sj = B.logMel(yj.subarray(0, y.length));
let m2 = 0; for (let i = 0; i < ref.length; i++) m2 = Math.max(m2, Math.abs(sj.spect[i] - ref[i]));
console.log(`resampler vs soxr: SNR ${(10 * Math.log10(p / e)).toFixed(1)} dB, ${tr.toFixed(0)} ms for 31 s; logmel max|d| with JS resampler ${m2.toExponential(2)}`);
