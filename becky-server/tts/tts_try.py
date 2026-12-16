#!/usr/bin/env python3
"""Becky voice test (2026-12-15): the same Portuguese sentences with one engine, timed. Run with that engine's venv:
  ~/tts/rapido/venv/bin/python  ~/becky/tts/tts_try.py rapido
  ~/tts/kitsune/venv/bin/python ~/becky/tts/tts_try.py kitsune
  ~/tts/sopro/venv/bin/python   ~/becky/tts/tts_try.py sopro      (clones ~/tts/ref/factory.wav)

WAVs go to ~/tts/out/<engine>[_<voice>]_<n>.wav plus one joined file per voice (<...>_all.wav) to listen to.
The first sentence is also synthesized once before timing (warm-up). CPU threads: 4 (like Gemma's -t 4)."""
import os, sys, time, glob, subprocess
import numpy as np
import soundfile as sf

T = os.path.expanduser("~/tts")
OUT = os.path.join(T, "out")
SENTENCES = [
    "Olá! Eu sou a Becky. Como posso ajudar?",
    "Segundo a Wikipédia, em junho de 2026, o prefeito de Friedrichsdorf é Lars Keitel.",
    "A capital da Austrália é Camberra.",
    "Agora são três e quinze da tarde, e a temperatura aqui dentro é de vinte e um graus.",
    "Machado de Assis foi um escritor brasileiro, considerado o maior nome da literatura do país.",
    "Não sei.",
]
try:
    import torch
    torch.set_num_threads(4)
except ImportError:
    pass


def engine(name):
    """-> list of (voice label, synth(text) -> (sample_rate, float32 mono))"""
    if name == "rapido":
        sys.path.insert(0, os.path.join(T, "rapido", "rapido-tts"))
        from rapido import Rapido
        tts = Rapido.from_pretrained()
        def synth(text):
            p = os.path.join(OUT, "_tmp.wav")
            tts.synthesize(text).save(p)
            a, sr = sf.read(p, dtype="float32")
            return sr, a
        return [("rapido", synth)]
    if name == "kitsune":
        sys.path.insert(0, os.path.join(T, "kitsune", "Kitsune-TTS"))
        from kitsune.api import KitsuneSynthesizer
        s = KitsuneSynthesizer(checkpoint=os.path.join(T, "kitsune", "model", "latest_model_fp16.pth"),
                               device="cpu", fast_cpu=True)
        print("speakers:", s.list_speakers())
        return [("kitsune_" + v, (lambda v: lambda text: (s.sample_rate, np.asarray(s.synthesize(text, speaker=v),
                                                                                      dtype=np.float32)))(v))
                for v in ("emilia", "frieren", "violet", "zerotwo")]
    if name == "sopro":
        from sopro import SoproTTS
        ref = os.path.join(T, "ref", "factory.wav")
        if not os.path.exists(ref):
            sys.exit("put 5-20 s of the factory voice in %s first" % ref)
        tts = SoproTTS.from_pretrained("samuel-vitorino/sopro-v2-turbo", device="cpu")
        def synth(text):
            try:
                wav = tts.synthesize(text, ref_audio_path=ref, lang="pt")
            except TypeError:
                wav = tts.synthesize(text, ref_audio_path=ref)
            p = os.path.join(OUT, "_tmp.wav")
            tts.save_wav(p, wav)
            a, sr = sf.read(p, dtype="float32")
            return sr, a
        return [("sopro_clone", synth)]
    if name == "broca":
        d = os.path.join(T, "broca", "tiny-broca-v2")
        sys.path.insert(0, d)
        os.chdir(d)
        import api
        return [("broca_" + v, (lambda v: lambda text: api.synthesize(text, voice=v, seed=42))(v)) for v in ("F1", "M1")]
    sys.exit(__doc__)


def main():
    name = sys.argv[1] if len(sys.argv) > 1 else ""
    os.makedirs(OUT, exist_ok=True)
    t0 = time.time()
    voices = engine(name)
    print("%s loaded in %.1f s" % (name, time.time() - t0))
    for label, synth in voices:
        synth(SENTENCES[0])                                    # warm-up, not timed
        parts, rate, tot_s, tot_a = [], None, 0.0, 0.0
        for i, text in enumerate(SENTENCES, 1):
            t1 = time.time()
            sr, a = synth(text)
            dt = time.time() - t1
            a = np.asarray(a, dtype=np.float32).reshape(-1)
            dur = len(a) / sr
            tot_s += dt
            tot_a += dur
            sf.write(os.path.join(OUT, "%s_%d.wav" % (label, i)), a, sr)
            rate = rate or sr
            parts += [a, np.zeros(int(0.7 * sr), dtype=np.float32)]
            print("  %-18s %d  %5.2f s for %4.1f s of audio  (%.1fx real time)  %s" % (label, i, dt, dur, dur / dt, text))
        sf.write(os.path.join(OUT, "%s_all.wav" % label), np.concatenate(parts), rate)
        print("  %-18s total %.1f s for %.1f s of audio = %.1fx real time -> %s_all.wav" % (label, tot_s, tot_a,
              tot_a / tot_s, label))


if __name__ == "__main__":
    main()
