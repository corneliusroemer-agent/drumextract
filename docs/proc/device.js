// What the page needs to decide "full processing" vs "demos only" and which backend to offer.
// ES module, no dependencies. await deviceInfo() -> { mobile, webgpu, adapter, memoryGB, cores, isolated, threads, advice }
import { isolation } from "./isolation.js?v=4533feb8bc";

export async function deviceInfo() {
  const n = navigator;
  const ua = n.userAgent || "";
  // iPadOS reports a Mac UA; touch points tell it apart.
  const ipad = /Macintosh/.test(ua) && n.maxTouchPoints > 1;
  const mobile = (n.userAgentData && n.userAgentData.mobile) || /Android|iPhone|iPod|Mobile/i.test(ua) || ipad;
  const memoryGB = n.deviceMemory ?? null; // Chromium only; capped at 8 (privacy bucketing), null in Safari/Firefox
  const cores = n.hardwareConcurrency || 1;
  let webgpu = false, adapter = null;
  if (n.gpu) {
    try {
      const a = await n.gpu.requestAdapter();
      if (a) {
        webgpu = true;
        const info = a.info || {};
        adapter = { vendor: info.vendor || "", architecture: info.architecture || "", description: info.description || "", device: info.device || "", maxBufferSize: a.limits.maxBufferSize, maxStorageBufferBindingSize: a.limits.maxStorageBufferBindingSize, fallback: !!(info.isFallbackAdapter || a.isFallbackAdapter) };
        if (adapter.fallback) webgpu = false; // software adapter: slower than WASM
      }
    } catch { /* blocked or no adapter */ }
  }
  const { isolated, threads } = isolation();
  let advice = "full";
  if (mobile) advice = "demos"; // iOS kills tabs at ~1–2 GB; WASM memory is not reliably above a few hundred MB there
  else if (!webgpu && memoryGB !== null && memoryGB < 4) advice = "warn";
  return { mobile, webgpu, adapter, memoryGB, cores, isolated, threads, advice };
}
