// Minimal WAV reader for the parity tests (PCM 16/24/32-bit int and 32-bit float), soundfile scaling.
export function readWav(buf) {
  const dv = new DataView(buf);
  let p = 12, fmt = null;
  while (p + 8 <= dv.byteLength) {
    const id = String.fromCharCode(...new Uint8Array(buf, p, 4)), size = dv.getUint32(p + 4, true), body = p + 8;
    if (id === "fmt ") fmt = { tag: dv.getUint16(body, true), ch: dv.getUint16(body + 2, true), sr: dv.getUint32(body + 4, true), bits: dv.getUint16(body + 14, true) };
    if (id === "data") {
      const { ch, bits, tag } = fmt, bps = bits / 8, n = Math.floor(size / (bps * ch));
      const channels = Array.from({ length: ch }, () => new Float32Array(n));
      for (let i = 0; i < n; i++) for (let c = 0; c < ch; c++) {
        const o = body + (i * ch + c) * bps;
        let v;
        if (tag === 3) v = dv.getFloat32(o, true);
        else if (bits === 16) v = dv.getInt16(o, true) / 32768;
        else if (bits === 24) v = ((dv.getUint8(o) | (dv.getUint8(o + 1) << 8) | (dv.getInt8(o + 2) << 16))) / 8388608;
        else v = dv.getInt32(o, true) / 2147483648;
        channels[c][i] = v;
      }
      return { channels, sr: fmt.sr };
    }
    p = body + size + (size & 1);
  }
  throw new Error("no data chunk");
}
