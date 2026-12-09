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
import time
import wave

DEFAULT_VOICE = "en_GB-semaine-medium"   # four speakers; BMO is Poppy (young, British, cheerful)
DEFAULT_SPEAKER = 3                      # 0 prudence, 1 spike, 2 obadiah, 3 poppy
DEFAULT_PITCH = 1.0
SENTENCE_GAP_MS = 150   # quiet kept between pieces played as one sound
PIPER_NICE = 10         # Piper's CPU priority under whisper's (see LivePiper.start)
QUIET_LEVEL = 300       # samples below this (of 32767) count as quiet at a piece's end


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
            out = subprocess.run(["aplay", "-D", device, "-q", "-"], input=wav_bytes,
                                 capture_output=True, timeout=120)
            if out.returncode != 0:
                raise RuntimeError(f"aplay failed ({out.returncode}): "
                                   f"{out.stderr.decode(errors='replace').strip()[-200:]}")
        elif shutil.which("afplay"):
            with tempfile.NamedTemporaryFile(suffix=".wav") as f:
                f.write(wav_bytes)
                f.flush()
                subprocess.run(["afplay", f.name], timeout=120)
    return play


class LivePiper:
    """One Piper process kept running, so the voice isn't loaded again for every
    sentence (a second or two on a Pi). The Piper binary reads a line of text
    at a time and, with --output_dir, prints the path of each WAV it writes.
    Anything odd and the caller falls back to running Piper once per sentence."""

    def __init__(self, cmd, model, pitch=DEFAULT_PITCH, speaker=None, log=print):
        import threading
        self.args = [*cmd, "--model", model, "--length_scale", f"{pitch:.3f}",
                     *(["--speaker", str(speaker)] if speaker is not None else [])]
        self.log = log
        self.dir = tempfile.mkdtemp(prefix="bmo-tts-")
        self.proc = None
        self.lines = None
        self.lock = threading.Lock()

    def start(self):
        import os
        import queue
        import threading
        # Niced: answers made ahead run while whisper works out what someone
        # said, and must not slow it (sims: whisper 1.7x slower without this).
        # Costs answers nothing: whisper never runs while BMO answers.
        self.proc = subprocess.Popen([*self.args, "--output_dir", self.dir],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, bufsize=1,
                                     preexec_fn=lambda: os.nice(PIPER_NICE))
        self.lines = queue.Queue()
        out, lines = self.proc.stdout, self.lines

        def read():
            for line in out:
                lines.put(line.strip())
            lines.put(None)
        threading.Thread(target=read, daemon=True).start()

    def stop(self):
        if self.proc:
            try:
                self.proc.kill()
            except OSError:
                pass
        self.proc = None

    def __call__(self, text, timeout=30):
        """WAV bytes of [text] (not yet pitched)."""
        import os
        import queue
        with self.lock:
            if not self.proc or self.proc.poll() is not None:
                self.start()
            try:
                self.proc.stdin.write(" ".join(text.split()) + "\n")
                self.proc.stdin.flush()
                path = self.lines.get(timeout=timeout)
            except (OSError, ValueError, queue.Empty) as e:
                self.stop()
                raise RuntimeError(f"live piper: {e or 'no answer'}")
            if not path or not path.endswith(".wav"):
                self.stop()
                raise RuntimeError(f"live piper said {path!r}")
            try:
                data = open(path, "rb").read()
            finally:
                try:
                    os.remove(path)
                except OSError:
                    pass
            if not data.startswith(b"RIFF"):
                raise RuntimeError("live piper wrote no WAV")
            return data


def is_piper_binary(cmd):
    """True for the Piper program (or setup-voice.sh's wrapper around it), which
    can stay running; not the espeak-ng stand-in or the Python package."""
    if len(cmd) != 1:
        return False
    try:
        head = open(cmd[0], "rb").read(400)
    except OSError:
        return False
    if head.startswith(b"#!"):
        return b"with Piper" in head
    return cmd[0].endswith("piper")


class Speaker:
    takes_on_start = True  # voice.py: call(text, on_start=...) when the sound starts

    def __init__(self, cmd, model, play, pitch=DEFAULT_PITCH, log=print, speaker=None, effect=None):
        self.cmd = cmd
        self.model = model
        self.play = play
        self.pitch = pitch
        self.log = log
        self.speaker = speaker
        self.effect = effect
        self.live = LivePiper(cmd, model, pitch, speaker, log) if is_piper_binary(cmd) else None
        self.cache = {}  # the last few things said, ready to say again at once
        self.ready = {}  # answers made ahead of time (prepare), replaced each round

    def warm_up(self):
        """Loads the voice now, so the first answer doesn't wait for it."""
        if self.live:
            try:
                started = time.time()
                self.live("Hi.")
                self.log(f"voice: Piper is ready ({time.time() - started:.1f} s to load)")
            except Exception as e:
                self.log(f"voice: keeping Piper running didn't work ({e}); starting it per sentence")
                self.live = None

    def has(self, text):
        """Is [text]'s first piece ready to play at once?"""
        first = pieces(text)[0]
        return first in self.cache or first in self.ready

    def prepare(self, texts, pause=lambda: False):
        """Makes the sound of [texts] ahead of time, a piece at a time, and
        keeps only those (older ones are dropped). Stops early when [pause]()
        says someone is talking to BMO. Returns how many pieces it made."""
        wanted = list(dict.fromkeys(p for t in texts for p in pieces(t)))
        old = self.ready
        ready, made, stopped = {}, 0, False
        for part in wanted:
            wav = self.cache.get(part) or old.get(part)
            if wav is None and not stopped:
                stopped = pause()
                if not stopped:
                    wav = self._synth(part)
                    made += 1
                    self.ready = {**self.ready, part: wav}   # usable at once
            if wav is not None:
                ready[part] = wav
        # Swapped in whole (make() reads it from another thread). Cut short,
        # it keeps what's done; old pieces no answer says now are dropped.
        self.ready = ready
        return made

    def make(self, text):
        wav = self.cache.get(text) or self.ready.get(text)   # one read each: ready is swapped by prepare
        if wav is not None:
            return wav
        wav = self._synth(text)
        if len(self.cache) >= 40:
            self.cache.pop(next(iter(self.cache)))
        self.cache[text] = wav
        return wav

    def _synth(self, text):
        wav = None
        if self.live:
            try:
                raw = self.live(text)
                wav = repitch(console(raw) if self.effect == "console" else raw, self.pitch)
            except Exception as e:
                self.log(f"voice: {e}; making this one the slow way")
        if wav is None:
            wav = synthesize(self.cmd, self.model, text, self.pitch, self.speaker, self.effect)
        return wav

    def __call__(self, text, on_start=None, ack=None):
        """Says [text] a sentence at a time (the next one is made while this one
        plays, so BMO starts talking sooner); returns once it's finished.
        [on_start] is called just before the first sound plays. [ack]: a short
        sound to play while the first sentence is being made (not when it's
        ready already), so you know BMO heard you."""
        from concurrent.futures import ThreadPoolExecutor
        parts = pieces(text)
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                started = time.time()
                waiting = ack is not None and not self.has(text)
                nxt = pool.submit(self.make, parts[0])
                if waiting:
                    self.play(ack)
                i = 0
                while i < len(parts):
                    wav = nxt.result()
                    if i == 0:
                        self.log(f"voice: first sentence made in {time.time() - started:.1f} s")
                        if on_start:
                            on_start()
                    i += 1
                    # pieces already made play as one sound: no gap from
                    # starting the player again between them
                    while i < len(parts):
                        later = self.cache.get(parts[i]) or self.ready.get(parts[i])
                        both = later and join_wavs(wav, later)
                        if not both:
                            break
                        wav, i = both, i + 1
                    if i < len(parts):
                        nxt = pool.submit(self.make, parts[i])
                    self.play(wav)
            return True
        except Exception as e:
            self.log(f"voice: speaking failed: {e}")
            return False


def join_wavs(a, b, gap_ms=SENTENCE_GAP_MS):
    """WAV [a] then WAV [b] as one sound, the quiet at the end of [a] cut
    down to [gap_ms] (a pause at a full stop, colon or semicolon). Unchanged
    None if their formats differ or either can't be read."""
    import io
    import wave
    try:
        with wave.open(io.BytesIO(a)) as wa, wave.open(io.BytesIO(b)) as wb:
            fa, fb = wa.getparams(), wb.getparams()
            if (fa.nchannels, fa.sampwidth, fa.framerate) != (fb.nchannels, fb.sampwidth, fb.framerate) \
                    or fa.sampwidth != 2:
                raise ValueError("formats differ")
            da, db = wa.readframes(fa.nframes), wb.readframes(fb.nframes)
    except (wave.Error, EOFError, ValueError, TypeError):
        return None
    step = fa.nchannels * 2
    end = len(da)
    while end >= step and abs(int.from_bytes(da[end - step:end - step + 2], "little", signed=True)) < QUIET_LEVEL:
        end -= step
    keep = min(len(da), end + int(fa.framerate * gap_ms / 1000) * step)
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(fa.nchannels)
        w.setsampwidth(2)
        w.setframerate(fa.framerate)
        w.writeframes(da[:keep] + db)
    return out.getvalue()


def sentences(text):
    """'It's 43. No rain.' → ["It's 43.", 'No rain.'] (never empty)."""
    import re
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+(?=[A-Z])", text.strip()) if p.strip()]
    return parts or [text]


def pieces(text):
    """What BMO makes the sound of at a time: its sentences, also cut after a
    colon or semicolon (where the voice pauses anyway). "At Classon Avenue:
    the G to Court Square in 3 minutes, then 10; and to Church Avenue in 8
    minutes." → 3 pieces: the first never changes, so it's made ahead and BMO
    starts talking at once while the minutes (which change every minute) are
    made; and a smaller piece is made sooner. "5:05" isn't cut, and neither
    is a lead of one or two words ("Saturday: ..."), which would play long
    before the rest is made and leave a gap."""
    import re
    out = []
    for s in sentences(text):
        cuts = re.split(r"(?<=[;:])\s+(?=[A-Za-z])", s)
        out.append(cuts[0])
        for c in cuts[1:]:
            # no lone one- or two-word piece on either side of a cut
            if len(c.split()) < 3 or (len(out[-1].split()) < 3 and out[-1][-1] in ";:"):
                out[-1] += " " + c
            else:
                out.append(c)
    return [c for c in out if c.strip()] or [text]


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
