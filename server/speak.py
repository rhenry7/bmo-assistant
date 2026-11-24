"""BMO's voice: Piper text-to-speech (offline), raised in pitch.

Piper writes a WAV; BMO plays it a little faster than it was made (the
`pitch` factor), which raises the voice, and Piper speaks a little slower
(length_scale = pitch) so the pace stays natural.

Works with the Piper binary on the Pi (pi/setup-voice.sh) and the
`piper-tts` Python package on a laptop: both take the same flags.
"""
import io
import shutil
import subprocess
import sys
import tempfile
import wave

DEFAULT_VOICE = "en_GB-semaine-medium"   # four speakers; BMO is Poppy (young, British, cheerful)
DEFAULT_SPEAKER = 3                      # 0 prudence, 1 spike, 2 obadiah, 3 poppy
DEFAULT_PITCH = 1.0


def synthesize(cmd, model, text, pitch=DEFAULT_PITCH, speaker=None, effect=None):
    """WAV bytes of [text], pitched up by [pitch]. [speaker] picks one voice of
    a many-speaker model; effect="console" makes it sound like it's coming
    out of a small game console."""
    extra = ["--speaker", str(speaker)] if speaker is not None else []
    with tempfile.NamedTemporaryFile(suffix=".wav") as f:
        out = subprocess.run(
            [*cmd, "--model", model, "--output_file", f.name, "--length_scale", f"{pitch:.3f}", *extra],
            input=text.encode(), capture_output=True, timeout=60,
        )
        data = open(f.name, "rb").read()
    if out.returncode != 0 or not data.startswith(b"RIFF"):
        raise RuntimeError(f"piper failed ({out.returncode}): {out.stderr.decode(errors='replace')[-300:]}")
    if effect == "console":
        data = console(data)
    return repitch(data, pitch)


def console(wav_bytes, shimmer_hz=60, shimmer=0.18, cutoff_hz=280):
    """A small-speaker robot sound: bass taken out (a tiny speaker) and a light,
    fast wobble in volume (the "electronic" shimmer)."""
    import array
    import math
    with wave.open(io.BytesIO(wav_bytes)) as r:
        params = r.getparams()
        x = array.array("h", r.readframes(r.getnframes()))
    rate = params.framerate
    a = 1 / (1 + 2 * math.pi * cutoff_hz / rate)   # one-pole high-pass
    y = array.array("h", bytes(len(x) * 2))
    prev_in = prev_out = 0.0
    step = 2 * math.pi * shimmer_hz / rate
    for i, s in enumerate(x):
        hp = a * (prev_out + s - prev_in)
        prev_in, prev_out = s, hp
        v = hp * (1 - shimmer + shimmer * math.sin(i * step)) * 1.15
        y[i] = max(-32768, min(32767, int(v)))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(params.nchannels)
        w.setsampwidth(params.sampwidth)
        w.setframerate(rate)
        w.writeframes(y.tobytes())
    return buf.getvalue()


def repitch(wav_bytes, pitch):
    """The same samples, labelled to play [pitch] times faster (higher)."""
    with wave.open(io.BytesIO(wav_bytes)) as r:
        params = r.getparams()
        frames = r.readframes(r.getnframes())
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(params.nchannels)
        w.setsampwidth(params.sampwidth)
        w.setframerate(int(params.framerate * pitch))
        w.writeframes(frames)
    return buf.getvalue()


def duration(wav_bytes):
    with wave.open(io.BytesIO(wav_bytes)) as r:
        return r.getnframes() / r.getframerate()


def player(device="default"):
    """Plays WAV bytes to the end: aplay on the Pi, afplay on a Mac."""
    def play(wav_bytes):
        if shutil.which("aplay"):
            subprocess.run(["aplay", "-D", device, "-q", "-"], input=wav_bytes, timeout=120)
        elif shutil.which("afplay"):
            with tempfile.NamedTemporaryFile(suffix=".wav") as f:
                f.write(wav_bytes)
                f.flush()
                subprocess.run(["afplay", f.name], timeout=120)
    return play


class Speaker:
    def __init__(self, cmd, model, play, pitch=DEFAULT_PITCH, log=print, speaker=None, effect=None):
        self.cmd = cmd
        self.model = model
        self.play = play
        self.pitch = pitch
        self.log = log
        self.speaker = speaker
        self.effect = effect

    def make(self, text):
        return synthesize(self.cmd, self.model, text, self.pitch, self.speaker, self.effect)

    def __call__(self, text):
        """Says [text] a sentence at a time (the next one is made while this one
        plays, so BMO starts talking sooner); returns once it's finished."""
        from concurrent.futures import ThreadPoolExecutor
        parts = sentences(text)
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                nxt = pool.submit(self.make, parts[0])
                for i in range(len(parts)):
                    wav = nxt.result()
                    if i + 1 < len(parts):
                        nxt = pool.submit(self.make, parts[i + 1])
                    self.play(wav)
            return True
        except Exception as e:
            self.log(f"voice: speaking failed: {e}")
            return False


def sentences(text):
    """'It's 43. No rain.' → ["It's 43.", 'No rain.'] (never empty)."""
    import re
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+(?=[A-Z])", text.strip()) if p.strip()]
    return parts or [text]


def main():
    import argparse
    p = argparse.ArgumentParser(description="Hear BMO say something.")
    p.add_argument("text")
    p.add_argument("--voice", default=f"voice/models/{DEFAULT_VOICE}.onnx")
    p.add_argument("--pitch", type=float, default=DEFAULT_PITCH)
    p.add_argument("--piper", default="voice/.venv/bin/python -m piper")
    p.add_argument("--speaker", type=int, default=DEFAULT_SPEAKER, help="speaker number in a many-speaker voice")
    p.add_argument("--effect", choices=["console"])
    p.add_argument("--out", help="save the WAV here instead of playing it")
    a = p.parse_args()
    wav = synthesize(a.piper.split(), a.voice, a.text, a.pitch, a.speaker, a.effect)
    if a.out:
        open(a.out, "wb").write(wav)
        print(f"{a.out}: {duration(wav):.1f} s")
    else:
        player()(wav)


if __name__ == "__main__":
    sys.exit(main())
