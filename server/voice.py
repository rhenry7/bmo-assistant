"""BMO's ears: "Hey BMO", then whatever you ask.

Listens to the USB mic with `arecord` (part of Pi OS), finds bursts of speech
with a simple loudness detector, and transcribes each one with whisper.cpp
(`whisper-cli`, built by pi/setup-voice.sh). A burst that starts with
"Hey BMO" wakes BMO: the rest of it is the question ("Hey BMO, what's the
weather?"), or, if you stopped after "Hey BMO", BMO beeps and the next thing
you say is the question. BMO then answers out loud (answers.py, speak.py).

There is no trained wake-word model: whisper only runs when someone is
talking, and is primed to spell the name "BMO".

The board reads the current state from /api/voice (see display_server.py):
  idle → listening → thinking → speaking → answered (shown a few seconds) → idle

Test on a laptop with a recording instead of the mic:
  python3 server/voice.py --file question.wav [--whisper PATH --model PATH]
"""
import array
import io
import math
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path

RATE = 16_000
FRAME = 480                # 30 ms of 16 kHz mono 16-bit audio
FRAME_MS = 30

# Speech detection: a frame is speech when it's this many times louder than
# the room's background noise (tracked as it changes), and at least MIN_RMS.
NOISE_RATIO = 3.0
MIN_RMS = 250
START_FRAMES = 3           # 90 ms of speech starts a burst
PRE_ROLL_FRAMES = 10       # keep 300 ms from before it started
END_SILENCE_MS = 800       # this much quiet ends it
MAX_BURST_MS = 10_000
MIN_SPEECH_MS = 200        # bursts with less actual speech (a click, a cough) are dropped

ASK_TIMEOUT_S = 8          # after a bare "Hey BMO", wait this long for the question
HEARD_SHOW_S = 8           # how long the board shows the answer afterwards
DONT_KNOW = "I don't know that one yet. Ask me about the weather, the trains, or the game!"
THINKING_AFTER_S = 1.2     # play a "let me think" clip if an answer takes longer
THINKING_EVERY_S = 5


class Sounds:
    """BMO's little clips (sounds/<kind>/*.wav), one picked at random."""

    def __init__(self, folder):
        self.folder = Path(folder)

    def pick(self, kind):
        import random
        files = sorted((self.folder / kind).glob("*.wav")) if self.folder.is_dir() else []
        return random.choice(files).read_bytes() if files else None

# "Hey BMO" as whisper tends to write it: "hey bmo", "hey b.m.o.", "hey beemo",
# "hey, bemo", "a bmo", "hi bmo", "ok bmo"...
WAKE = re.compile(
    r"^\W*(?:hey|hay|hi|a|ok|okay)\W+(?:b\W*m\W*o|be+mo|bea?mo|bimo|vimo|beemo|bmo)\b\W*",
    re.IGNORECASE,
)
WHISPER_PROMPT = "Hey BMO, what's the weather?"


def whisper_prompt(config):
    """The base prompt plus names from config.json (teams, stations, buses),
    so the tiny model writes "Knicks" rather than "next"."""
    words = [s.get("name", "").title() for s in config.get("sports", [])]
    words += [f"{s['route']} train" for s in config.get("subway", []) if s.get("route")]
    words += [s.get("station", "") for s in config.get("subway", [])]
    words += [f"{b['route']} bus" for b in config.get("buses", []) if b.get("route")]
    words = list(dict.fromkeys(w for w in words if w))
    return WHISPER_PROMPT + (" " + ", ".join(words) + "." if words else "")


def split_wake(text):
    """("hey BMO, who wrote X?") → (True, "who wrote X?"); no wake → (False, "")."""
    m = WAKE.match(text or "")
    if not m:
        return False, ""
    return True, text[m.end():].strip()


def clean_transcript(text):
    """Whisper's text without its bracketed noises ("[BLANK_AUDIO]", "(wind)")."""
    text = re.sub(r"\[[^\]]*\]|\([^)]*\)|\*[^*]*\*", " ", text or "")
    return re.sub(r"\s+", " ", text).strip()


def rms(frame_bytes):
    a = array.array("h", frame_bytes)
    if not a:
        return 0.0
    return math.sqrt(sum(x * x for x in a) / len(a))


class SpeechDetector:
    """Feed it 30 ms frames; it returns each finished burst of speech (bytes)."""

    def __init__(self):
        self.noise = None
        self.pre = []
        self.burst = None
        self.loud_run = 0
        self.quiet_ms = 0
        self.loud_frames = 0

    def threshold(self):
        return max(MIN_RMS, (self.noise or 0) * NOISE_RATIO)

    def feed(self, frame):
        level = rms(frame)
        loud = level > self.threshold()
        if not loud:
            # Follow the background noise slowly, only while it's quiet.
            self.noise = level if self.noise is None else self.noise * 0.95 + level * 0.05

        if self.burst is None:
            self.pre.append(frame)
            if len(self.pre) > PRE_ROLL_FRAMES:
                self.pre.pop(0)
            self.loud_run = self.loud_run + 1 if loud else 0
            if self.loud_run >= START_FRAMES:
                self.burst = list(self.pre)
                self.pre = []
                self.quiet_ms = 0
                self.loud_frames = self.loud_run
            return None

        self.burst.append(frame)
        self.quiet_ms = 0 if loud else self.quiet_ms + FRAME_MS
        self.loud_frames += loud
        length_ms = len(self.burst) * FRAME_MS
        if self.quiet_ms >= END_SILENCE_MS or length_ms >= MAX_BURST_MS:
            audio = b"".join(self.burst)
            self.burst = None
            self.loud_run = 0
            if self.loud_frames * FRAME_MS >= MIN_SPEECH_MS:
                return audio
        return None

    @property
    def in_speech(self):
        return self.burst is not None


def to_wav(pcm):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm)
    return buf.getvalue()


def beep_wav(freq=880, ms=140, volume=0.3):
    n = RATE * ms // 1000
    fade = RATE // 100
    samples = array.array("h", (
        int(32767 * volume * math.sin(2 * math.pi * freq * i / RATE) * min(1, i / fade, (n - i) / fade))
        for i in range(n)
    ))
    return to_wav(samples.tobytes())


class Whisper:
    """Runs whisper-cli on a burst of speech and returns the text."""

    def __init__(self, binary, model, threads=4, prompt=WHISPER_PROMPT):
        self.binary = binary
        self.model = model
        self.threads = threads
        self.prompt = prompt

    def __call__(self, pcm):
        with tempfile.NamedTemporaryFile(suffix=".wav") as f:
            f.write(to_wav(pcm))
            f.flush()
            out = subprocess.run(
                [self.binary, "-m", self.model, "-f", f.name, "-l", "en", "-t", str(self.threads),
                 "-nt", "-np", "--prompt", self.prompt],
                capture_output=True, text=True, timeout=60,
            )
        if out.returncode != 0:
            raise RuntimeError(f"whisper-cli exited {out.returncode}: {out.stderr.strip()[-200:]}")
        return clean_transcript(out.stdout)


def find_usb_device(kind):
    """'plughw:CARD=X,DEV=0' for the first USB sound card (`arecord -l` / `aplay -l`)."""
    tool = "arecord" if kind == "mic" else "aplay"
    try:
        listing = subprocess.run([tool, "-l"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return "default"
    for line in listing.splitlines():
        m = re.match(r"card \d+: (\S+) \[(.*?)\], device (\d+):", line)
        if m and "usb" in (m.group(1) + m.group(2)).lower():
            return f"plughw:CARD={m.group(1)},DEV={m.group(3)}"
    for line in listing.splitlines():  # USB speakerphones don't always say "USB"
        m = re.match(r"card \d+: (\S+) \[(.*?)\], device (\d+):", line)
        if m and not re.search(r"bcm2835|vc4|hdmi|headphones", line, re.IGNORECASE):
            return f"plughw:CARD={m.group(1)},DEV={m.group(3)}"
    return "default"


class Voice:
    """The listening loop and the state the board shows."""

    def __init__(self, transcribe, play=None, log=print, answer=None, speak=None, sounds=None):
        self.transcribe = transcribe
        self.play = play or (lambda wav: None)
        self.sounds = sounds
        self.log = log
        self.answer = answer or (lambda q: None)
        self.speak = speak             # None: show the answer without saying it
        self.lock = threading.Lock()
        self.state = {"state": "idle", "text": "", "question": "", "at": 0}
        self.waiting_since = None   # set after a bare "Hey BMO"

    def set(self, state, text="", question=""):
        with self.lock:
            self.state = {"state": state, "text": text, "question": question, "at": int(time.time() * 1000)}

    def snapshot(self):
        with self.lock:
            s = dict(self.state)
        if s["state"] == "answered" and time.time() * 1000 - s["at"] > HEARD_SHOW_S * 1000:
            s = {"state": "idle", "text": "", "question": "", "at": s["at"]}
        return s

    def respond(self, question):
        """Works out the answer, says it, then leaves it on screen."""
        self.log(f"voice: question {question!r}")
        self.set("thinking", question, question)
        try:
            reply = self.think(question) or DONT_KNOW
        except Exception as e:
            self.log(f"voice: answer failed: {e}")
            reply = "Oops, something went wrong. Try again?"
        self.log(f"voice: answer {reply!r}")
        if self.speak:
            self.set("speaking", reply, question)
            self.speak(reply)
        self.set("answered", reply, question)

    def clip(self, kind):
        """Plays one of BMO's clips of [kind]; False if there are none."""
        wav = self.sounds.pick(kind) if self.sounds else None
        if wav:
            self.play(wav)
        return bool(wav)

    def think(self, question):
        """The answer; if it's slow, BMO says "let me think" while it waits."""
        from concurrent.futures import ThreadPoolExecutor, TimeoutError as Slow
        with ThreadPoolExecutor(max_workers=1) as pool:
            job = pool.submit(self.answer, question)
            wait = THINKING_AFTER_S
            while True:
                try:
                    return job.result(timeout=wait)
                except Slow:
                    self.clip("thinking")
                    wait = THINKING_EVERY_S

    def on_burst(self, pcm):
        """One burst of speech: wake up, or take the question if awake.
        Returns True when BMO made a sound (so the mic's backlog is dropped)."""
        asking = self.waiting_since is not None
        if asking:
            self.set("thinking")
        try:
            text = clean_transcript(self.transcribe(pcm))
        except Exception as e:  # a bad burst shouldn't stop BMO listening
            self.log(f"voice: transcribe failed: {e}")
            if asking:
                self.waiting_since = None
                self.set("idle")
            return False
        if asking:
            woke, rest = split_wake(text)
            question = rest if woke else text
            if not question:
                # Only noise (often BMO's own beep): keep waiting.
                self.set("listening")
                return False
            self.waiting_since = None
            self.respond(question)
            return True
        woke, question = split_wake(text)
        if not woke:
            return False
        self.log(f"voice: woke ({text!r})")
        if question:
            self.respond(question)
        else:
            self.waiting_since = time.time()
            self.set("listening")
            self.play(beep_wav())
        return True

    def tick(self):
        """Gives up on a question that never came."""
        if self.waiting_since and time.time() - self.waiting_since > ASK_TIMEOUT_S:
            self.waiting_since = None
            self.set("idle")

    def run_stream(self, stream, realtime=True):
        """Reads raw 16 kHz mono audio from [stream] until it ends."""
        detector = SpeechDetector()
        while True:
            frame = stream.read(FRAME * 2)
            if len(frame) < FRAME * 2:
                return
            burst = detector.feed(frame)
            if burst and self.on_burst(burst) and hasattr(stream, "drain"):
                # Don't listen to what the mic caught while BMO was beeping
                # or talking (its own voice).
                stream.drain()
                detector = SpeechDetector()
            if realtime:
                self.tick()

    def run_mic(self, device):
        """Listens forever, restarting the recorder if the mic goes away."""
        while True:
            cmd = mic_command(device)
            self.log(f"voice: listening on {device} ({cmd[0]})")
            try:
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                self.run_stream(Buffered(proc.stdout))
                err = proc.stderr.read().decode(errors="replace").strip()
                proc.wait()
                self.log(f"voice: {cmd[0]} stopped ({proc.returncode}): {err[-200:]}")
            except Exception as e:
                self.log(f"voice: mic failed: {e}")
            time.sleep(5)


class Buffered:
    """Reads the mic on its own thread, so audio keeps coming in (queued, not
    lost) while whisper is busy with the last burst."""

    def __init__(self, raw):
        self.q = queue.Queue()
        self.pending = b""

        def pump():
            while True:
                chunk = raw.read(FRAME * 2)
                self.q.put(chunk)
                if len(chunk) < FRAME * 2:
                    return
        threading.Thread(target=pump, daemon=True, name="mic").start()

    def drain(self):
        self.pending = b""
        while True:
            try:
                self.q.get_nowait()
            except queue.Empty:
                return

    def read(self, n):
        while len(self.pending) < n:
            try:
                chunk = self.q.get(timeout=1)
            except queue.Empty:
                return b"\0" * n  # keeps tick() running if the mic stalls
            if not chunk:
                break
            self.pending += chunk
        out, self.pending = self.pending[:n], self.pending[n:]
        return out


def mic_command(device):
    """Raw 16 kHz mono audio on stdout: arecord on the Pi, sox's `rec` on a Mac
    (for trying BMO on a laptop; uses the default microphone)."""
    if shutil.which("arecord"):
        return ["arecord", "-D", device, "-f", "S16_LE", "-r", str(RATE), "-c", "1", "-t", "raw", "-q"]
    # On a Mac, "mic" is the input's name, e.g. "MacBook Pro Microphone".
    source = ["-d"] if device in ("default", "auto", "", None) else ["-t", "coreaudio", device]
    return ["sox", "-q", *source, "-t", "raw", "-r", str(RATE), "-c", "1", "-b", "16", "-e", "signed-integer", "-"]


def aplay(device):
    """Plays BMO's beep and clips (aplay on the Pi, afplay on a Mac)."""
    import speak
    out = speak.player(device)

    def play(wav):
        try:
            out(wav)
        except (OSError, subprocess.SubprocessError) as e:
            print(f"voice: sound failed: {e}", flush=True)
    return play


def start(config, root, answer=None):
    """Starts listening in the background if voice is set up; returns the Voice
    or None. [answer] turns a question into the words to say."""
    cfg = config.get("voice") or {}
    if not cfg.get("enabled", True):
        return None
    home = Path(cfg.get("dir") or os.environ.get("BMO_VOICE_DIR") or root / "voice")
    binary = cfg.get("whisper") or str(home / "whisper.cpp/build/bin/whisper-cli")
    model = cfg.get("model") or str(home / "models/ggml-tiny.en.bin")
    if not (os.path.exists(binary) and os.path.exists(model)) or not (shutil.which("arecord") or shutil.which("rec")):
        print(f"voice: off (no whisper-cli/model in {home}, or no arecord/rec); run pi/setup-voice.sh", flush=True)
        return None
    mic = cfg.get("mic", "auto")
    speaker = cfg.get("speaker", "auto")
    mic = find_usb_device("mic") if mic == "auto" else mic
    speaker = find_usb_device("speaker") if speaker == "auto" else speaker
    log = lambda m: print(m, flush=True)  # noqa: E731
    voice = Voice(Whisper(binary, model, cfg.get("threads", 4), whisper_prompt(config)),
                  play=aplay(speaker) if cfg.get("beep", True) else None,
                  log=log, answer=answer, speak=make_speaker(cfg, home, speaker, log),
                  sounds=Sounds(cfg.get("sounds") or root / "sounds") if cfg.get("clips", True) else None)

    def run():
        voice.clip("greeting")  # "BMO is online!" before the mic opens
        voice.run_mic(mic)
    threading.Thread(target=run, daemon=True, name="voice").start()
    return voice


def make_speaker(cfg, home, device, log):
    """BMO's voice (Piper), or None if it isn't installed: answers are then only shown."""
    import speak
    piper = cfg.get("piper") or str(home / "piper/piper")
    model = cfg.get("voiceModel") or str(home / f"models/{cfg.get('voiceName', speak.DEFAULT_VOICE)}.onnx")
    if not (os.path.exists(piper.split()[0]) and os.path.exists(model)):
        log(f"voice: BMO won't talk (no Piper or voice in {home}); answers are shown only")
        return None
    default_voice = cfg.get("voiceName", speak.DEFAULT_VOICE) == speak.DEFAULT_VOICE
    speaker = cfg.get("speaker_id", speak.DEFAULT_SPEAKER if default_voice else None)
    return speak.Speaker(piper.split(), model, speak.player(device),
                         pitch=cfg.get("pitch", speak.DEFAULT_PITCH), log=log,
                         speaker=speaker, effect=cfg.get("effect"))


def main():
    import argparse
    p = argparse.ArgumentParser(description="Run BMO's ears over a WAV file (16 kHz mono).")
    p.add_argument("--file", required=True)
    p.add_argument("--whisper", default="voice/whisper.cpp/build/bin/whisper-cli")
    p.add_argument("--model", default="voice/models/ggml-tiny.en.bin")
    p.add_argument("--config", help="config.json whose teams/stations prime whisper")
    p.add_argument("--state", help="a saved /api/state JSON to answer from")
    p.add_argument("--speak", action="store_true", help="say the answers (Piper in voice/.venv)")
    a = p.parse_args()
    with wave.open(a.file) as w:
        assert w.getframerate() == RATE and w.getnchannels() == 1 and w.getsampwidth() == 2, \
            "needs 16 kHz mono 16-bit WAV"
        pcm = w.readframes(w.getnframes())
    pcm += b"\0" * (RATE * 2)  # a second of silence so the last burst ends
    import json
    prompt = whisper_prompt(json.loads(Path(a.config).read_text())) if a.config else WHISPER_PROMPT
    whisper = Whisper(a.whisper, a.model, prompt=prompt)

    def transcribe(burst):
        text = whisper(burst)
        print(f"  heard: {text!r}")
        return text

    import answers
    cfg = json.loads(Path(a.config).read_text()) if a.config else {}
    snap = json.loads(Path(a.state).read_text()) if a.state else {}
    speaker = None
    if a.speak:
        import speak
        speaker = speak.Speaker(["voice/.venv/bin/python", "-m", "piper"],
                                f"voice/models/{speak.DEFAULT_VOICE}.onnx", speak.player(),
                                speaker=speak.DEFAULT_SPEAKER)
    voice = Voice(transcribe, answer=lambda q: answers.answer(q, snap, cfg), speak=speaker)
    voice.run_stream(io.BytesIO(pcm), realtime=False)
    print("final state:", voice.snapshot())


if __name__ == "__main__":
    main()
