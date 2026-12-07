"""Export htdemucs (demucs 4.0.1, MIT weights 955717e8) to ONNX with STFT/iSTFT outside the graph.

Graph:  inputs  mix  (1, 2, 343980) float32   -- one 7.8 s segment, already track-normalised
                spec (1, 4, 2048, 336) float32 -- CaC spectrogram of `mix` (= HTDemucs._magnitude(_spec(mix)))
        outputs spec_out (1, 2, 4, 2048, 336)  -- freq-branch output, [drums, bass+other+vocals], CaC layout
                wave_out (1, 2, 2, 343980)     -- time-branch output, same source grouping
Final stem = ispec(spec_out) + wave_out (done in JS / numpy).

Usage: python export_onnx.py OUTDIR
"""
import math
import sys
from pathlib import Path

import torch
from torch import nn
from einops import rearrange
from demucs.pretrained import get_model

SEG = 343980  # int(7.8 * 44100)


class Core(nn.Module):
    def __init__(self, m):
        super().__init__()
        self.m = m

    def forward(self, mix, mag):
        m = self.m
        x = mag
        B, C, Fq, T = x.shape
        mean = x.mean(dim=(1, 2, 3), keepdim=True)
        std = x.std(dim=(1, 2, 3), keepdim=True)
        x = (x - mean) / (1e-5 + std)
        xt = mix
        meant = xt.mean(dim=(1, 2), keepdim=True)
        stdt = xt.std(dim=(1, 2), keepdim=True)
        xt = (xt - meant) / (1e-5 + stdt)
        saved, saved_t, lengths, lengths_t = [], [], [], []
        for idx, encode in enumerate(m.encoder):
            lengths.append(x.shape[-1])
            inject = None
            if idx < len(m.tencoder):
                lengths_t.append(xt.shape[-1])
                tenc = m.tencoder[idx]
                xt = tenc(xt)
                if not tenc.empty:
                    saved_t.append(xt)
                else:
                    inject = xt
            x = encode(x, inject)
            if idx == 0 and m.freq_emb is not None:
                frs = torch.arange(x.shape[-2], device=x.device)
                emb = m.freq_emb(frs).t()[None, :, :, None].expand_as(x)
                x = x + m.freq_emb_scale * emb
            saved.append(x)
        if m.crosstransformer:
            if m.bottom_channels:
                b, c, f, t = x.shape
                x = rearrange(x, "b c f t-> b c (f t)")
                x = m.channel_upsampler(x)
                x = rearrange(x, "b c (f t)-> b c f t", f=f)
                xt = m.channel_upsampler_t(xt)
            x, xt = m.crosstransformer(x, xt)
            if m.bottom_channels:
                x = rearrange(x, "b c f t-> b c (f t)")
                x = m.channel_downsampler(x)
                x = rearrange(x, "b c (f t)-> b c f t", f=f)
                xt = m.channel_downsampler_t(xt)
        for idx, decode in enumerate(m.decoder):
            skip = saved.pop(-1)
            x, pre = decode(x, skip, lengths.pop(-1))
            offset = m.depth - len(m.tdecoder)
            if idx >= offset:
                tdec = m.tdecoder[idx - offset]
                length_t = lengths_t.pop(-1)
                if tdec.empty:
                    pre = pre[:, :, 0]
                    xt, _ = tdec(pre, None, length_t)
                else:
                    skip = saved_t.pop(-1)
                    xt, _ = tdec(xt, skip, length_t)
        S = len(m.sources)
        x = x.view(B, S, -1, Fq, T)
        x = x * std[:, None] + mean[:, None]
        xt = xt.view(B, S, -1, SEG)
        xt = xt * stdt[:, None] + meant[:, None]
        # sources = [drums, bass, other, vocals]; two-stem grouping like demucs/separate.py
        spec_out = torch.stack([x[:, 0], x[:, 1:].sum(1)], 1)
        wave_out = torch.stack([xt[:, 0], xt[:, 1:].sum(1)], 1)
        return spec_out, wave_out


def load():
    bag = get_model("htdemucs")
    m = bag.models[0] if hasattr(bag, "models") else bag
    m.eval()
    assert m.sources == ["drums", "bass", "other", "vocals"], m.sources
    assert int(m.segment * m.samplerate) == SEG
    return m


def main():
    torch.backends.mha.set_fastpath_enabled(False)  # else aten::_native_multi_head_attention, not exportable
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    m = load()
    core = Core(m).eval()
    torch.manual_seed(0)
    mix = torch.randn(1, 2, SEG) * 0.1
    mag = m._magnitude(m._spec(mix))
    print("mag", tuple(mag.shape))
    with torch.no_grad():
        torch.onnx.export(core, (mix, mag), str(out / "htdemucs_2s.onnx"),
                          input_names=["mix", "spec"], output_names=["spec_out", "wave_out"],
                          opset_version=17, do_constant_folding=True, dynamo=False)
    print("wrote", out / "htdemucs_2s.onnx")


if __name__ == "__main__":
    main()
