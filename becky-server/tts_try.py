#!/usr/bin/env python3
"""Becky voice test (2026-12-15; English engines 2026-12-20): the same sentences with one engine, timed.
Portuguese engines use SENTENCES, English engines (kokoro, piper, pocket) SENTENCES_EN. Run with that engine's venv:
  ~/tts/kokoro/venv/bin/python  ~/becky/tts/tts_try.py kokoro     (kokoro-onnx, Python 3.12 venv)
  ~/tts/piper/venv/bin/python   ~/becky/tts/tts_try.py piper
  ~/tts/pocket/venv/bin/python  ~/becky/tts/tts_try.py pocket     (Python 3.12 venv; presets + a clone of ~/tts/ref/emilia.wav)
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
SENTENCES_EN = [
    "Hello! I'm Becky. How can I help?",
    "The capital of Australia is Canberra.",
    "It's 3:15 in the afternoon, and the temperature in here is 21.4 degrees.",
    "Pico da Neblina is the highest mountain in Brazil, at 2,995.3 meters.",
    "Your next appointment is at 10:30: team meeting with Paul.",
    "Playing Bossa Nova Radio from Rio de Janeiro.",
    "I don't know that.",
]
EN_ENGINES = ("kokoro", "piper", "pocket")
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
    if name == "kokoro":
        from kokoro_onnx import Kokoro
        d = os.path.join(T, "kokoro")
        k = Kokoro(os.path.join(d, "kokoro-v1.0.onnx"), os.path.join(d, "voices-v1.0.bin"))
        def mk(v):
            lang = "en-gb" if v.startswith("b") else "en-us"
            def synth(text):
                a, sr = k.create(text, voice=v, speed=1.0, lang=lang)
                return sr, a
            return synth
        # American af_heart (grade A), af_bella (A-), af_nicole; British bf_emma, bf_isabella
        return [("kokoro_" + v, mk(v)) for v in ("af_heart", "af_bella", "af_nicole", "bf_emma", "bf_isabella")]
    if name == "piper":
        import wave
        from piper import PiperVoice
        vdir = os.path.join(T, "piper", "voices")
        out = []
        for f in sorted(glob.glob(os.path.join(vdir, "*.onnx"))):
            voice = PiperVoice.load(f)
            def synth(text, voice=voice):
                p = os.path.join(OUT, "_tmp.wav")
                with wave.open(p, "wb") as w:
                    voice.synthesize_wav(text, w)
                a, sr = sf.read(p, dtype="float32")
                return sr, a
            out.append(("piper_" + os.path.basename(f)[:-5], synth))
        if not out:
            sys.exit("no Piper voices in %s (run tts_setup.sh piper)" % vdir)
        return out
    if name == "pocket":
        from pocket_tts import TTSModel
        model = TTSModel.load_model()
        out = []
        prompts = [("alba", "alba"), ("fantine", "fantine"), ("cosette", "cosette"), ("eponine", "eponine")]
        ref = os.path.join(T, "ref", "emilia.wav")
        if os.path.exists(ref):
            prompts.append(("emilia_clone", ref))
        for label, prompt in prompts:
            try:
                state = model.get_state_for_audio_prompt(prompt)
            except Exception as e:  # unknown preset, or the cloning weights need a Hugging Face login
                print("  pocket %s skipped: %s" % (label, str(e).splitlines()[0][:160]))
                continue
            def synth(text, state=state):
                a = model.generate_audio(state, text)
                return model.sample_rate, a.numpy()
            out.append(("pocket_" + label, synth))
        return out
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
    sentences = SENTENCES_EN if name in EN_ENGINES else SENTENCES
    for label, synth in voices:
        synth(sentences[0])                                    # warm-up, not timed
        parts, rate, tot_s, tot_a = [], None, 0.0, 0.0
        for i, text in enumerate(sentences, 1):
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
