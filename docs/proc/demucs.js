// htdemucs two-stem (drums / no_drums) separation with onnxruntime-web. Worker-friendly, no DOM.
// Equals `python -m demucs -n htdemucs --two-stems drums --shifts 0 --overlap 0.25` (float output,
// before the CLI's 16-bit writer).
// no_drums = bass + other + vocals (as demucs/separate.py writes it), not mix - drums.
import { SEG, NBINS, NFRAMES, specCaC, ispecCaC, trackStats, plan, WEIGHT, readSegment } from './demucs-dsp.js?v=7db2f20dc8';

// left/right: Float32Array at 44.1 kHz. onProgress(frac, ms) after each segment (ms: that segment's wall time).
export async function separate(ort, session, left, right, { overlap = 0.25, onProgress } = {}) {
  const L = left.length;
  const { mean, std } = trackStats(left, right);
  const chunks = plan(L, overlap);
  const out = [0, 1].map(() => [new Float32Array(L), new Float32Array(L)]); // [stem][ch]
  const sumW = new Float32Array(L);
  const seg = [new Float32Array(SEG), new Float32Array(SEG)];
  const mixBuf = new Float32Array(2 * SEG);
  const specBuf = new Float32Array(4 * NBINS * NFRAMES);
  const acc = [new Float64Array(SEG), new Float64Array(SEG)];

  for (let ci = 0; ci < chunks.length; ci++) {
    const tSeg = performance.now();
    const { offset, clen, start, trim } = chunks[ci];
    readSegment(left, right, start, mean, std, seg);
    mixBuf.set(seg[0], 0); mixBuf.set(seg[1], SEG);
    specCaC(seg, specBuf);
    const res = await session.run({
      mix: new ort.Tensor('float32', mixBuf, [1, 2, SEG]),
      spec: new ort.Tensor('float32', specBuf, [1, 4, NBINS, NFRAMES]),
    });
    const specOut = await res.spec_out.getData();
    const waveOut = await res.wave_out.getData(); // (1, 2 stems, 2 ch, SEG)
    for (let s = 0; s < 2; s++) {
      ispecCaC(specOut, s, acc);
      for (let c = 0; c < 2; c++) {
        const o = out[s][c], a = acc[c], wo = (s * 2 + c) * SEG;
        for (let n = 0; n < clen; n++) o[offset + n] += WEIGHT[n] * (a[trim + n] + waveOut[wo + trim + n]);
      }
    }
    for (let n = 0; n < clen; n++) sumW[offset + n] += WEIGHT[n];
    res.spec_out.dispose?.(); res.wave_out.dispose?.();
    onProgress?.((ci + 1) / chunks.length, performance.now() - tSeg);
  }
  // undo track normalisation; no_drums is the sum of 3 sources, each de-normalised (3 * mean)
  for (let s = 0; s < 2; s++) {
    const m = s === 0 ? mean : 3 * mean;
    for (let c = 0; c < 2; c++) {
      const o = out[s][c];
      for (let i = 0; i < L; i++) o[i] = (o[i] / sumW[i]) * std + m;
    }
  }
  return { drums: out[0], no_drums: out[1] };
}
