"""BMO's ears: "Hey BMO", then whatever you ask.

Listens to the USB mic with `arecord` (part of Pi OS), finds bursts of speech
with a simple loudness detector, and transcribes each one with whisper.cpp
(`whisper-cli`, built by pi/setup-voice.sh). A burst that starts with
"Hey BMO" wakes BMO: the rest of it is the question ("Hey BMO, what's the
weather?"), or, if you stopped after "Hey BMO", BMO beeps and the next thing
you say is the question. BMO then answers out loud (brain.py, speak.py).

There is no trained wake-word model: whisper only runs when someone is
talking, and is primed to spell the name "BMO".

The board reads the current state from /api/voice (see display_server.py):
  idle → listening → thinking → speaking → answered (shown a few seconds) → idle

Test on a laptop with a recording instead of the mic:
  python3 server/voice.py --file question.wav [--whisper PATH --model PATH]
"""
import array
import io
import json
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
# the room's background noise, and at least MIN_RMS. The background is the
# quiet end (NOISE_PERCENTILE) of the last NOISE_WINDOW_FRAMES: the gaps between
# words, so it's learned even in a room that's never quiet (2026-12-09: a TV
# kept every frame over MIN_RMS, the old "learn only while quiet" never
# learned, and all sound became back-to-back 10 s slices).
NOISE_RATIO = 3.0
MIN_RMS = 250
NOISE_WINDOW_FRAMES = 333  # 10 s: it has breaths and pauses even when people talk on
NOISE_PERCENTILE = 0.05
START_FRAMES = 3           # 90 ms of speech starts a burst
PRE_ROLL_FRAMES = 10       # keep 300 ms from before it started
END_SILENCE_MS = 600       # this much quiet ends it (a longer pause is fine: see on_burst)
END_RATIO = 0.25           # ...or this long under a quarter of the talker's own loud frames
END_SOFT_MS = 900          # (the 90th percentile of the burst's last END_REF_FRAMES): a TV
END_REF_FRAMES = 100       # under the talker no longer holds the burst open for seconds
                           # (2026-12-09 sims, TV 10-20 dB under the question: the end was
                           # heard 1.5-3.4 s after it, median; now 0.9 s. Mid-question
                           # pauses split no more often than before.)
MAX_BURST_MS = 10_000
CUT_OVERLAP_FRAMES = 67    # 2 s: a burst cut at MAX_BURST_MS starts the next one
                           # this far back, so "Hey BMO" on the cut isn't split
MIN_SPEECH_MS = 200        # bursts with less actual speech (a click, a cough) are dropped
CARRY_MAX_S = 20           # "Hey BMO" on a slice that was cut: hear up to this much more before answering

ASK_TIMEOUT_S = 10         # after a bare "Hey BMO", wait this long for the question to start
WAKE_LISTEN_S = 10         # waiting for "Hey BMO": a burst's first 10 s are understood (all of
                           # a MAX_BURST_MS burst; 6 s left 4 s of every slice unheard)
CATCH_UP_S = 10            # bursts that piled up while whisper was busy: the newest this much, at once
HEARD_SHOW_S = 8           # how long the board shows the answer afterwards
DONT_KNOW = "I don't know that one yet. Ask me about the weather, the trains, or the game!"
THINKING_AFTER_S = 1.2     # play a "let me think" clip if an answer takes longer
THINKING_EVERY_S = 5
# BMO's own "Hey BMO" model (server/wakeword.py, data/wake/): it scores every
# 80 ms of sound, so BMO knows it was called as soon as the words are said,
# without whisper writing out everything the room says first.
WAKE_THRESHOLD = 0.5       # a score this high is "Hey BMO" (config voice.wakeThreshold)
WAKE_BACK_MS = 200         # the question starts this long before the model's top score: it
                           # peaks a little into what follows "Hey BMO" (2026-12-17, the
                           # first words lost: "Until next downtown bus", "Internet B48 bus")
WAKE_QUESTION_MS = 300     # this much speech after "Hey BMO" is a question (less: beep and wait)
WAKE_DATA = Path(__file__).resolve().parent.parent / "data" / "wake"
# The end of "Hey BMO" that's still in the clip after where the model heard
# it: whisper writes it as "Mo, what's the weather?" or "Oh. What's...".
WAKE_TAIL = re.compile(r"^\W*(?:b\W*)?(?:m\W*)?(?:o+h?|oe|ow)\b\W*", re.I)
MIC_LOG_S = 300            # log the mic's loudest level this often
PREPARE_EVERY_S = 3        # make the sound of common answers ahead this often (Prepare)
LOG_MAX_BYTES = 2_000_000


class Sounds:
    """BMO's little clips (sounds/<kind>/*.wav), one picked at random."""

    def __init__(self, folder):
        self.folder = Path(folder)

    def pick(self, kind):
        import random
        files = sorted((self.folder / kind).glob("*.wav")) if self.folder.is_dir() else []
        return random.choice(files).read_bytes() if files else None

# "Hey BMO" as whisper writes it: the spellings are in data/wake-words.json
# (names, soundalikes, greetings, with the rules for each). Every spelling also
# matches with its letters stretched ("bmoooh"), spaced or dotted ("B. M. O."),
# joined to the greeting ("heybmo") and with a trailing h/e/w.
WAKE_WORDS_PATH = Path(__file__).resolve().parent.parent / "data" / "wake-words.json"
_WAKE_FALLBACK = {"greetings": ["hey", "hi", "ok", "okay"], "weakGreetings": ["a"],
                  "names": ["bmo", "bemo", "beamo", "bimo"], "soundalikes": ["pmo", "vmo"]}


def load_wake_words(path=WAKE_WORDS_PATH):
    try:
        data = json.loads(Path(path).read_text())
        return {k: [w.lower() for w in data.get(k, [])] for k in _WAKE_FALLBACK}
    except (OSError, ValueError) as e:
        print(f"voice: can't read {path} ({e}); using the built-in wake words", flush=True)
        return _WAKE_FALLBACK


def _spelling(word):
    """"bemo" → b+ e+ m+ o+, anything but letters allowed between them
    (doubled letters in the list count once: "beemo" is "bemo")."""
    letters = re.sub(r"(.)\1+", r"\1", re.sub(r"[^a-z]", "", word))
    return r"[\W_]*".join(re.escape(c) + "+" for c in letters)


def _any(words):
    return "(?:" + "|".join(sorted({_spelling(w) for w in words if w}, key=len, reverse=True)) + ")"


def build_wake(words):
    """(at the start of a sentence, anywhere) regexes from load_wake_words()."""
    greet = _any(words["greetings"])
    weak_words = [w for w in words["weakGreetings"] if w]
    names, sounds = _any(words["names"]), _any(words["soundalikes"])
    sep, end = r"[\W_]*", r"[ehw]*\b[\W_]*"
    # A one-letter weak greeting needs a real break before the name: "I, BMO"
    # and "K BMO" wake, "IBM, oh well" doesn't.
    weak = "|".join(f"{_any(group)}{gap}" for group, gap in (
        ([w for w in weak_words if len(w) > 1], sep), ([w for w in weak_words if len(w) == 1], r"[\W_]+")) if group)
    start = re.compile(
        rf"^{sep}(?:{greet}{sep}(?:{names}|{sounds})|(?:{weak}){names}|{names}){end}", re.IGNORECASE)
    anywhere = re.compile(rf"\b{greet}{sep}(?:{names}|{sounds}){end}", re.IGNORECASE)
    return start, anywhere


WAKE, WAKE_ANYWHERE = build_wake(load_wake_words())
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


def find_wake(text):
    """split_wake, also after the first sentence: bursts heard together read
    like "I'll grab coffee. Hey BMO, what's the weather?"."""
    parts = re.split(r"(?<=[.!?])\s+", text or "")
    for i in range(len(parts)):
        woke, rest = split_wake(parts[i])
        if woke:
            return True, " ".join([rest, *parts[i + 1:]]).strip()
    # Mid-sentence, after a real greeting: "so anyway hey BMO what's the weather".
    m = WAKE_ANYWHERE.search(text or "")
    if m:
        return True, text[m.end():].strip()
    return False, ""


MERGE_GAP = b"\0" * (RATE // 4 * 2)   # a quarter second of quiet between merged bursts


def merge_bursts(bursts, asking=False):
    """One clip from bursts that piled up: the newest first, up to CATCH_UP_S
    (when nobody has asked yet, only each one's start: "Hey BMO" would be there),
    in the order they were said, a quarter second of quiet between them."""
    gap = MERGE_GAP
    kept, total = [], 0
    for pcm in reversed(bursts):
        if not asking:
            pcm = pcm[:WAKE_LISTEN_S * RATE * 2]
        if kept and total + len(pcm) > CATCH_UP_S * RATE * 2:
            break
        kept.insert(0, pcm)
        total += len(pcm) + len(gap)
    return gap.join(kept)


def cut_short(question):
    """Does whisper's text stop mid-question ("what's the–", "what's the...",
    nothing at all)? A finished one ends in . ? or ! (whisper's punctuation),
    or has more talk after it."""
    parts = [p for p in re.split(r"(?<=[.?!])\s+", (question or "").strip()) if p]
    if len(parts) != 1:
        return not parts
    last = parts[0].rstrip("?!\"' ")
    return bool(re.search(r"(\.\.\.|…|–|—|-)$", last)) or not re.search(r"[.?!][\"']?$", parts[0])


def clean_transcript(text):
    """Whisper's text without its bracketed noises ("[BLANK_AUDIO]", "(wind)"),
    and without the loops it writes for a noise ("door door door ...")."""
    text = re.sub(r"\[[^\]]*\]|\([^)]*\)|\*[^*]*\*", " ", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    # A phrase said once, written over and over ("What time is it? What time
    # is it? ..." x40, 2026-12-17 after the wake model woke BMO): keep one.
    return "" if is_loop(text) else REPEATS.sub(r"\1", text)


REPEATS = re.compile(r"(\b\w.{4,}?[.?!,]?)(?:\s+\1)+", re.I)   # twice is enough: "Let's try to size. Let's try to size."


LOOP_MIN_WORDS = 8


def is_loop(text):
    """Whisper's text for a door or a thump on 2026-12-10: one word over and
    over ("door door door ...", "(Bop, thop, thop, ...", "B-B-B-B-..."), 4–5
    s of whisper each. Real speech never repeats one word for most of 8+."""
    words = re.findall(r"[a-z0-9']+", text.lower())
    if len(words) < LOOP_MIN_WORDS:
        return False
    return max(words.count(w) for w in set(words)) > len(words) / 2


def rms(frame_bytes):
    a = array.array("h", frame_bytes)
    if not a:
        return 0.0
    return math.sqrt(sum(x * x for x in a) / len(a))


BAND_BLOCK = 48   # 3 ms: taking out each block's average halves 100 Hz, quarters 50 Hz hum (-3 dB at ~150 Hz)


def voice_band_rms(frame_bytes):
    """Loudness without the low rumble (TV bass, traffic, hum): roughly the
    part of the sound where speech is. Measured, not yet used to decide what
    counts as speech (2026-12-09: logged to see if it would hear BMO farther)."""
    a = array.array("h", frame_bytes)
    if not a:
        return 0.0
    total = 0.0
    for i in range(0, len(a), BAND_BLOCK):
        block = a[i:i + BAND_BLOCK]
        m = sum(block) / len(block)
        total += sum((x - m) ** 2 for x in block)
    return math.sqrt(total / len(a))


def speech_level(pcm, every=3):
    """(loudness, voice-band loudness) of a burst's loud part: the 90th
    percentile over its frames (every [every]th one, to save the Pi's time)."""
    step = FRAME * 2
    frames = [pcm[i:i + step] for i in range(0, len(pcm) - step + 1, step * every)]
    if not frames:
        return 0.0, 0.0
    pick = lambda xs: sorted(xs)[int(len(xs) * 0.9)]  # noqa: E731
    return pick([rms(f) for f in frames]), pick([voice_band_rms(f) for f in frames])


class SpeechDetector:
    """Feed it 30 ms frames; it returns each finished burst of speech (bytes)."""

    def __init__(self):
        self.level = 0.0       # the last frame's loudness, for the mic-level log
        self.noise = None
        self.recent = []       # the last NOISE_WINDOW_FRAMES levels
        self.pre = []
        self.burst = None
        self.loud_run = 0
        self.quiet_ms = 0
        self.loud_frames = 0
        self.cut = False       # the last burst returned was cut at MAX_BURST_MS (the talk goes on)
        self.levels = []       # the burst's last END_REF_FRAMES levels
        self.soft_ms = 0       # how long it's been under END_RATIO of them

    def threshold(self):
        return max(MIN_RMS, (self.noise or 0) * NOISE_RATIO)

    def feed(self, frame):
        level = rms(frame)
        self.level = level
        self.recent.append(level)
        if len(self.recent) > NOISE_WINDOW_FRAMES:
            self.recent.pop(0)
        self.noise = sorted(self.recent)[int(len(self.recent) * NOISE_PERCENTILE)]
        loud = level > self.threshold()

        if self.burst is None:
            self.pre.append(frame)
            self.levels.append(level)
            if len(self.pre) > PRE_ROLL_FRAMES:
                self.pre.pop(0)
                self.levels.pop(0)
            self.loud_run = self.loud_run + 1 if loud else 0
            if self.loud_run >= START_FRAMES:
                self.burst = list(self.pre)
                self.pre = []
                self.quiet_ms = self.soft_ms = 0
                self.loud_frames = self.loud_run
            return None

        self.burst.append(frame)
        self.levels.append(level)
        if len(self.levels) > END_REF_FRAMES:
            self.levels.pop(0)
        self.quiet_ms = 0 if loud else self.quiet_ms + FRAME_MS
        self.loud_frames += loud
        # Quiet next to this talker: under END_RATIO of their own recent loud
        # frames. A TV well below them then can't hold the burst open.
        ref = sorted(self.levels)[int(len(self.levels) * 0.9)]
        self.soft_ms = 0 if level > max(self.threshold(), ref * END_RATIO) else self.soft_ms + FRAME_MS
        ended = self.quiet_ms >= END_SILENCE_MS or self.soft_ms >= END_SOFT_MS
        if ended or len(self.burst) * FRAME_MS >= MAX_BURST_MS:
            audio = b"".join(self.burst)
            speech_ms = self.loud_frames * FRAME_MS
            self.cut = not ended
            if ended:
                self.burst = None
                self.loud_run = 0
                self.levels = []
            else:
                # No pause yet (talk, or a TV): carry on in a new burst that
                # starts 2 s back.
                self.burst = self.burst[-CUT_OVERLAP_FRAMES:]
                self.levels = self.levels[-CUT_OVERLAP_FRAMES:]
                # its speech so far (or a question that ends just after the
                # cut would be dropped as too short, and never answered)
                self.loud_frames = sum(lv > self.threshold() for lv in self.levels)
            if speech_ms >= MIN_SPEECH_MS:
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


def alarm_wav(freq=1046, beeps=3, ms=110, gap_ms=90, volume=0.45):
    """A done timer's sound: three quick high beeps."""
    n, gap, fade = RATE * ms // 1000, RATE * gap_ms // 1000, RATE // 200
    one = [int(32767 * volume * math.sin(2 * math.pi * freq * i / RATE) * min(1, i / fade, (n - i) / fade))
           for i in range(n)] + [0] * gap
    return to_wav(array.array("h", one * beeps).tobytes())


def beep_wav(freq=880, ms=140, volume=0.3):
    n = RATE * ms // 1000
    fade = RATE // 100
    samples = array.array("h", (
        int(32767 * volume * math.sin(2 * math.pi * freq * i / RATE) * min(1, i / fade, (n - i) / fade))
        for i in range(n)
    ))
    return to_wav(samples.tobytes())


def chirp_wav(volume=0.18):
    """A soft rising two-note "got it" (not the listening beep): plays while
    BMO makes the sound of an answer that isn't ready yet."""
    out = b""
    for freq, ms in ((660, 70), (990, 90)):
        n = RATE * ms // 1000
        fade = RATE // 200
        out += array.array("h", (
            int(32767 * volume * math.sin(2 * math.pi * freq * i / RATE) * min(1, i / fade, (n - i) / fade))
            for i in range(n)
        )).tobytes()
    return to_wav(out)


class Prepare:
    """Makes the sound of BMO's most-asked answers ahead of time (the weather,
    the next train, the next game), every PREPARE_EVERY_S, so asking one starts
    speaking as soon as BMO has understood you. Only sentences that changed
    are made again; it steps aside whenever someone is talking to BMO."""

    def __init__(self, voice, preview, questions, log=print):
        self.voice = voice
        self.preview = preview        # brain.preview: question → answer or None
        self.questions = questions
        self.log = log
        self.logged = False
        self.last = None              # the answers the last full round made

    def busy(self):
        """Is someone talking to BMO? (Not just talk in the room: with a TV on
        the mic hears speech nearly all the time, and this never ran. Piper
        is niced, so it doesn't slow whisper.)"""
        v = self.voice
        return bool(v.waiting_since is not None or v.carry is not None
                    or v.snapshot()["state"] != "idle")

    def once(self):
        if self.busy():
            return None
        texts = [t for t in (self.preview(q) for q in self.questions) if t]
        if texts == self.last:
            return 0          # nothing changed since a full round
        started = time.time()
        made = self.voice.speak.prepare(texts, pause=self.busy)
        self.last = None if self.busy() else texts   # cut short: try again
        if not self.logged and texts:
            self.log(f"voice: {len(texts)} answers ready ahead ({made} sentences made in {time.time() - started:.1f} s)")
            self.logged = True
        return made

    def run(self):
        while True:
            try:
                self.once()
            except Exception as e:  # never stop BMO over this
                self.log(f"voice: preparing answers failed: {e}")
            time.sleep(PREPARE_EVERY_S)   # a round only makes what changed


def prepare_questions(config):
    """The questions whose answers are made ahead: the weather, each train and
    bus at your stops, each team's next game (config.json: voice.prepare can
    list others)."""
    cfg = config.get("voice") or {}
    if isinstance(cfg.get("prepare"), list):
        return cfg["prepare"]
    qs = ["what's the weather", "what's the next train"]
    qs += [f"what's the next {s['route']} train" for s in config.get("subway", []) if s.get("route")]
    qs += [f"when's the next {b['route']} bus" for b in config.get("buses", []) if b.get("route")]
    qs += [f"when's the next {t['name']} game" for t in config.get("sports", []) if t.get("name")]
    return list(dict.fromkeys(qs))


class Whisper:
    """Runs whisper-cli on a burst of speech and returns the text."""

    TIMED_CALLS = (2, 200)  # these runs log where whisper's time goes (the 1st has a cold cache)

    def __init__(self, binary, model, threads=4, prompt=WHISPER_PROMPT, audio_ctx="auto", log=None):
        self.binary = binary
        self.model = model
        self.threads = threads
        self.prompt = prompt
        self.audio_ctx = audio_ctx
        self.log = log
        self.calls = 0

    def context(self, pcm):
        """Whisper always works through a 30-second window (1500 steps, 50 a
        second) however short the clip; a smaller one that still covers the
        clip, with room to spare, is several times faster on a Pi. "auto":
        sized to the clip; 0: the full window; a number: that size."""
        if self.audio_ctx == "auto":
            seconds = len(pcm) / 2 / RATE
            return min(1500, max(512, int(seconds * 50) + 128))
        return int(self.audio_ctx or 0)

    def __call__(self, pcm):
        ctx = self.context(pcm)
        self.calls += 1
        timed = bool(self.log) and self.calls in self.TIMED_CALLS
        with tempfile.NamedTemporaryFile(suffix=".wav") as f:
            f.write(to_wav(pcm))
            f.flush()
            started = time.time()
            out = subprocess.run(
                [self.binary, "-m", self.model, "-f", f.name, "-l", "en", "-t", str(self.threads),
                 "-nt", *([] if timed else ["-np"]), "--prompt", self.prompt, *(["-ac", str(ctx)] if ctx else []),
                 # Greedy decoding, no retries: whisper-cli otherwise searches
                 # 5 ways at once and retries "unsure" clips at higher
                 # temperatures, several times the work for a short question.
                 "-bs", "1", "-bo", "1", "-nf"],
                capture_output=True, text=True, timeout=60,
            )
        if out.returncode != 0:
            raise RuntimeError(f"whisper-cli exited {out.returncode}: {out.stderr.strip()[-200:]}")
        if timed:
            self.log(whisper_timings(out.stderr, time.time() - started))
        return clean_transcript(out.stdout)


def whisper_timings(stderr, wall_s):
    """One log line from whisper-cli's own timings: how much of each run is
    loading the model (a whisper-server kept running would skip it) and how
    much is the work itself."""
    parts = dict(re.findall(r"whisper_print_timings:\s+(\w+) time =\s+([\d.]+) ms", stderr or ""))
    if not parts:
        return f"voice: whisper run took {wall_s:.2f} s (no timings printed)"
    shown = ", ".join(f"{k} {float(parts[k]) / 1000:.2f}" for k in ("load", "encode", "decode", "batchd", "total")
                      if k in parts)
    return f"voice: whisper run took {wall_s:.2f} s ({shown} s); the rest is starting the program"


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
        self.busy = False           # working on a burst
        self.heard_at = None        # when the burst being answered ended
        self.more_speech = lambda: False  # run_live: has the mic more speech waiting?
        self.ack = None             # a sound while an answer's sound is made (chirp_wav)
        self.carry = None           # a cut slice with "Hey BMO" in it, waiting for the rest
        self.talk = threading.Lock()  # one sound at a time: an answer, or a timer's alarm
        self.expects_reply = lambda: False  # the brain asked something back ("For how long?")
        self.said = lambda: None    # an answer has been said (a new timer starts counting)
        self.mic = lambda: (0, 0)   # the mic's (background, speech needs) now, for the log
        self.wake = None            # wakeword.WakeWord (None: "Hey BMO" only from whisper's text)
        self.wake_threshold = WAKE_THRESHOLD
        self.wake_mode = "both"     # "both": the model or whisper's text wakes BMO;
                                    # "model": only the model (whisper hears nothing until then)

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
        """Works out the answer and says it. Returns it. The face shows
        "thinking" until the sound starts, then "speaking" until it ends."""
        self.log(f"voice: question {question!r}")
        asked = time.time()
        self.set("thinking", question, question)
        try:
            reply = self.think(question) or DONT_KNOW
        except Exception as e:
            self.log(f"voice: answer failed: {e}")
            reply = "Oops, something went wrong. Try again?"
        self.log(f"voice: answer {reply!r}")
        if self.speak:
            def sound_starts():
                stopped = f", {time.time() - self.heard_at:.1f} s after you stopped talking" if self.heard_at else ""
                self.log(f"voice: speaking {time.time() - asked:.1f} s after the question{stopped}")
                self.set("speaking", reply, question)
            try:
                with self.talk:
                    if getattr(self.speak, "takes_on_start", False):
                        self.speak(reply, on_start=sound_starts, **({"ack": self.ack} if self.ack else {}))
                    else:
                        sound_starts()
                        self.speak(reply)
            except Exception as e:  # no sound shouldn't lose the answer
                self.log(f"voice: speaking failed: {e}")
        self.said()
        self.set("answered", reply, question)
        if self.expects_reply():
            # "Set a timer" → "For how long?": the answer comes without "Hey BMO".
            self.waiting_since = time.time()
            self.set("listening")
            self.play(beep_wav())
        return reply

    def ring(self, timers):
        """A timer is done: "Time's up!", then beeps until it's stopped ("Hey
        BMO, stop", a touch on the screen) or RING_S runs out. "Hey BMO"
        silences it at once, so the mic can hear what comes next."""
        import timers as bmo_timers
        self.log("voice: a timer is done")
        quiet = lambda: self.snapshot()["state"] in ("listening", "thinking")  # noqa: E731
        if self.speak and self.talk.acquire(timeout=20):
            try:
                self.speak("Time's up!")
            except Exception as e:  # the beeps still ring
                self.log(f"voice: speaking failed: {e}")
            finally:
                self.talk.release()
        until = time.time() + bmo_timers.RING_S
        while timers.ringing() and time.time() < until:
            if quiet():
                timers.stop_ringing()
                break
            if self.talk.acquire(timeout=5):
                try:
                    self.play(alarm_wav())
                finally:
                    self.talk.release()
            time.sleep(0.7)
        timers.stop_ringing()

    def clip(self, kind):
        """Plays one of BMO's clips of [kind]; False if there are none."""
        wav = self.sounds.pick(kind) if self.sounds else None
        if wav:
            if kind == "greeting":
                self.log("voice: playing the greeting")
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

    def on_burst(self, pcm, merged=False, cut=False, score=None):
        """One burst of speech (or several, [merged]): wake up, or take the
        question if awake. [cut]: the (last) burst was cut at MAX_BURST_MS and
        the talk goes on. Returns True when BMO made a sound (so the mic's
        backlog is dropped)."""
        carry, self.carry = self.carry, None   # read once: tick() may clear it
        carried = carry is not None
        if carried:
            # The slice before this one was cut with "Hey BMO" in it: this one
            # starts CUT_OVERLAP_FRAMES back, so join them where it was cut
            # (no longer than CARRY_MAX_S: whisper is slow on long clips).
            pcm = (carry + pcm[CUT_OVERLAP_FRAMES * FRAME * 2:])[:CARRY_MAX_S * RATE * 2]
        asking = self.waiting_since is not None
        if self.heard_at is None or not merged:
            self.heard_at = time.time()
        if asking:
            self.set("thinking")
        if not asking and not merged and len(pcm) > WAKE_LISTEN_S * RATE * 2:
            # A long burst while nobody's asked BMO anything is usually a TV or
            # a conversation: "Hey BMO" would be at the start, so only that
            # part is worth the Pi's time (whisper is slow on it).
            pcm = pcm[:WAKE_LISTEN_S * RATE * 2]
        started = time.time()
        try:
            text = clean_transcript(self.transcribe(pcm))
            self.log(f"voice: {len(pcm) / 2 / RATE:.1f} s of speech understood in {time.time() - started:.1f} s")
        except Exception as e:  # a bad burst shouldn't stop BMO listening
            self.log(f"voice: transcribe failed: {e}")
            if asking:
                self.waiting_since = None
                self.set("idle")
            return False
        # How loud it was next to what counts as speech: says whether BMO
        # misses far-away talk by not noticing it, or by mishearing it.
        level, band = speech_level(pcm)
        noise, needs = self.mic()
        model = "" if score is None else f"; wake model {score:.2f}"
        self.log(f"voice: heard {text!r} (level {level:.0f}, voice band {band:.0f}; "
                 f"background {noise:.0f}, speech needs {needs:.0f}{model})")
        woke, rest = (True, text) if asking else (find_wake if merged else split_wake)(text)
        if cut and woke and not carried and cut_short(rest):   # held back once at most
            # "... Hey BMO, what's the–" | cut | "next G train?": answering now
            # would answer half a question (2026-12-09 sims over a loud TV:
            # about 1 in 8 questions straddled a cut). Hear the rest first; no
            # beep, the talk goes on. A question that ends, or has more talk
            # after it, is answered now.
            self.log("voice: the question goes on past a cut; hearing the rest")
            self.carry = pcm
            self.waiting_since = time.time()   # the wait for the rest starts now
            self.set("listening")
            return False
        if asking:
            woke, rest = (find_wake if carried else split_wake)(text)
            question = rest if woke else text
            if not question:
                # Only noise (often BMO's own beep): keep waiting.
                self.set("listening")
                return False
            self.waiting_since = None
            self.respond(question)
            return True
        woke, question = find_wake(text) if merged else split_wake(text)
        if not woke:
            return False
        self.log(f"voice: woke ({text!r})")
        if question:
            self.respond(question)
        elif self.more_speech():
            # "Hey BMO ... what's the weather": the question came while whisper
            # was on "Hey BMO". No beep (it would throw the question away).
            self.waiting_since = time.time()
            self.set("listening")
            return False
        else:
            self.waiting_since = time.time()
            self.set("listening")
            self.play(beep_wav())
        return True

    def on_wake(self, pcm, score, cut=False):
        """The wake model heard "Hey BMO"; [pcm] is the sound from there on.
        What follows is the question, and whisper only hears that. A bare
        "Hey BMO" gets its beep without waiting on whisper at all. Returns
        True when BMO made a sound."""
        self.log(f"voice: woke (wake model {score:.2f})")
        if cut:
            # Still talking at MAX_BURST_MS: the next slice has the rest.
            self.carry = pcm
            self.waiting_since = time.time()
            self.set("listening")
            return False
        question = ""
        if self.spoken_ms(pcm) >= WAKE_QUESTION_MS:
            started = time.time()
            try:
                text = clean_transcript(self.transcribe(pcm))
            except Exception as e:
                self.log(f"voice: transcribe failed: {e}")
                text = ""
            self.log(f"voice: {len(pcm) / 2 / RATE:.1f} s after the wake word understood in "
                     f"{time.time() - started:.1f} s: {text!r}")
            woke, rest = find_wake(text)
            question = rest if woke else WAKE_TAIL.sub("", text, count=1).strip()
        if question:
            self.respond(question)
            return True
        self.waiting_since = time.time()
        self.set("listening")
        if self.more_speech():
            return False   # the question's already being said: no beep over it
        self.play(beep_wav())
        return True

    def spoken_ms(self, pcm):
        """How much of [pcm] is louder than what counts as speech right now."""
        needs = max(MIN_RMS, self.mic()[1])
        step = FRAME * 2
        return FRAME_MS * sum(rms(pcm[i:i + step]) > needs for i in range(0, len(pcm) - step + 1, step))

    def heard_wake(self, frame, detector, live):
        """Runs the wake model on one frame of the mic. Notes where in the
        burst "Hey BMO" scored highest (its end: the question starts there),
        and shows BMO listening the moment it's heard."""
        score = self.wake.feed(frame)
        if not detector.in_speech:
            return
        live["best"] = max(live["best"], score)
        if score < self.wake_threshold or self.waiting_since is not None or self.carry is not None:
            return
        first = live["hit"] is None
        if first or score > live["hit"][0]:
            live["hit"] = (score, len(detector.burst) * FRAME * 2)
        if first and not self.busy:
            # The face (and a ringing timer) know at once. (Busy: whisper's on
            # earlier talk, or BMO's answering: then the hit waits its turn.)
            self.set("listening")

    def tick(self, talking=False):
        """Gives up on a question that never came (not while someone's talking:
        that may be the question, or while BMO's working on what it heard)."""
        if self.waiting_since and not talking and not self.busy and time.time() - self.waiting_since > ASK_TIMEOUT_S:
            self.waiting_since = None
            self.carry = None
            self.set("idle")

    def run_live(self, stream):
        """Listens to the mic in real time while another thread understands
        what it heard. Bursts that come in while whisper is busy (a TV, or the
        question after "Hey BMO") wait, and are then understood together, so
        BMO never falls behind the room."""
        lock = threading.Condition()
        pending = []              # (bursts not understood yet)
        # hit: (score, where in the burst) the wake model heard "Hey BMO"; best: its top score
        live = {"detector": SpeechDetector(), "reset": False, "stop": False, "hit": None, "best": 0.0}
        self.mic = lambda: (live["detector"].noise or 0, live["detector"].threshold())
        self.more_speech = lambda: bool(pending) or live["detector"].in_speech

        def understand():
            while True:
                with lock:
                    while not pending and not live["stop"]:
                        lock.wait()
                    if live["stop"]:
                        return
                    heard = list(pending)
                    bursts, ended, cut = [h[0] for h in heard], heard[-1][1], heard[-1][2]
                    pending.clear()
                    self.busy = True
                try:
                    if len(bursts) > 1:
                        self.log(f"voice: catching up on {len(bursts)} bursts at once")
                    self.heard_at = ended
                    hits = [i for i, h in enumerate(heard) if h[3]]
                    calling = self.waiting_since is None and self.carry is None
                    if hits and calling:
                        # The model heard "Hey BMO": the question is what came
                        # after it (in that burst, and any that came after).
                        i = hits[-1]
                        score, at = heard[i][3]
                        at = max(0, at - WAKE_BACK_MS * RATE // 1000 * 2)
                        made_sound = self.on_wake(MERGE_GAP.join([bursts[i][at:], *bursts[i + 1:]]),
                                                  score, cut=cut)
                    elif self.wake and self.wake_mode == "model" and calling:
                        made_sound = False   # no "Hey BMO": whisper needn't hear it
                    else:
                        # After a cut slice with "Hey BMO" (self.carry) the next
                        # burst goes on from it: keep it, whatever piled up after.
                        pcm = (MERGE_GAP.join(bursts) if self.carry is not None
                               else merge_bursts(bursts, self.waiting_since is not None))
                        made_sound = self.on_burst(pcm, merged=True, cut=cut,
                                                   score=max(h[4] for h in heard) if self.wake else None)
                except Exception as e:  # never stop listening
                    self.log(f"voice: {e}")
                    made_sound = False
                with lock:
                    self.busy = False
                    self.heard_at = None
                    if made_sound:
                        # What the mic caught meanwhile is BMO's own beep or
                        # voice: the listening thread throws it away.
                        live["reset"] = True
                        while live["reset"] and not live["stop"]:
                            lock.wait()

        worker = threading.Thread(target=understand, daemon=True, name="understand")
        worker.start()
        loudest, since = 0.0, time.time()
        try:
            while True:
                frame = stream.read(FRAME * 2)
                if len(frame) < FRAME * 2:
                    return
                with lock:
                    if live["reset"]:
                        stream.drain()
                        pending.clear()
                        live["detector"] = SpeechDetector()
                        live["hit"], live["best"] = None, 0.0
                        if self.wake:
                            self.wake.reset()
                        live["reset"] = False
                        lock.notify_all()
                    detector = live["detector"]
                    burst = detector.feed(frame)
                    if self.wake:
                        self.heard_wake(frame, detector, live)
                    if burst:
                        pending.append((burst, time.time() - END_SILENCE_MS / 1000, detector.cut,
                                        live["hit"], live["best"]))
                        live["hit"], live["best"] = None, 0.0
                        lock.notify_all()
                loudest = max(loudest, detector.level)
                if time.time() - since >= MIC_LOG_S:
                    self.log(f"voice: mic level over {MIC_LOG_S // 60} min: loudest {loudest:.0f}, "
                             f"background {detector.noise or 0:.0f}, speech needs {detector.threshold():.0f}")
                    loudest, since = 0.0, time.time()
                # speech heard but not yet understood may be the question
                self.tick(detector.in_speech or bool(pending))
        finally:
            with lock:
                live["stop"] = True
                lock.notify_all()
            self.more_speech = lambda: False

    def run_stream(self, stream, realtime=True):
        """Reads raw 16 kHz mono audio from [stream] until it ends (one burst
        at a time; run_live is the mic's real-time version)."""
        detector = SpeechDetector()
        self.mic = lambda: (detector.noise or 0, detector.threshold())
        loudest, since = 0.0, time.time()
        while True:
            frame = stream.read(FRAME * 2)
            if len(frame) < FRAME * 2:
                return
            burst = detector.feed(frame)
            loudest = max(loudest, detector.level)
            if realtime and time.time() - since >= MIC_LOG_S:
                # Is the mic hearing anything? (Speech has to beat the threshold.)
                self.log(f"voice: mic level over {MIC_LOG_S // 60} min: loudest {loudest:.0f}, "
                         f"background {detector.noise or 0:.0f}, speech needs {detector.threshold():.0f}")
                loudest, since = 0.0, time.time()
            if burst and self.on_burst(burst, cut=detector.cut) and hasattr(stream, "drain"):
                # Don't listen to what the mic caught while BMO was beeping
                # or talking (its own voice).
                stream.drain()
                detector = SpeechDetector()
            if realtime:
                self.tick(detector.in_speech)

    def run_mic(self, device):
        """Listens forever, restarting the recorder if the mic goes away."""
        while True:
            cmd = mic_command(device)
            self.log(f"voice: listening on {device} ({cmd[0]})")
            try:
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                self.run_live(Buffered(proc.stdout))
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
        except Exception as e:  # no sound shouldn't stop BMO
            print(f"voice: sound failed: {e}", flush=True)
    return play


def start(config, root, answer=None, preview=None):
    """Starts listening in the background if voice is set up; returns the Voice
    or None. [answer] turns a question into the words to say; [preview] (the
    brain's) lets BMO make common answers' sound ahead of time."""
    cfg = config.get("voice") or {}
    if not cfg.get("enabled", True):
        return None
    home = Path(cfg.get("dir") or os.environ.get("BMO_VOICE_DIR") or root / "voice")
    binary = cfg.get("whisper") or str(home / "whisper.cpp/build/bin/whisper-cli")
    # The faster of the two speech models on this Pi, as setup-voice.sh measured.
    chosen = home / "whisper-model"
    name = chosen.read_text().strip() if chosen.exists() else "ggml-tiny.en.bin"
    model = cfg.get("model") or str(home / "models" / name)
    if not (os.path.exists(binary) and os.path.exists(model)) or not (shutil.which("arecord") or shutil.which("rec")):
        file_log(Path(root) / "bmo-log.txt")(
            f"voice: off (no whisper-cli/model in {home}, or no arecord/rec); run pi/setup-voice.sh")
        return None
    mic = cfg.get("mic", "auto")
    speaker = cfg.get("speaker", "auto")
    mic = find_usb_device("mic") if mic == "auto" else mic
    speaker = find_usb_device("speaker") if speaker == "auto" else speaker
    log = file_log(root / "bmo-log.txt")
    voice = Voice(Whisper(binary, model, cfg.get("threads", 4), whisper_prompt(config),
                          cfg.get("audioCtx", "auto"), log=log),
                  play=aplay(speaker) if cfg.get("beep", True) else None,
                  log=log, answer=answer, speak=make_speaker(cfg, home, speaker, log),
                  sounds=Sounds(cfg.get("sounds") or root / "sounds") if cfg.get("clips", True) else None)

    voice.wake_mode = cfg.get("wake", "both")   # "both", "model", or "text" (whisper only)
    if voice.wake_mode != "text":
        voice.wake = load_wake_model(home, log)
        voice.wake_threshold = cfg.get("wakeThreshold", WAKE_THRESHOLD)
        if voice.wake:
            log(f"voice: wake model on ({voice.wake_mode}, threshold {voice.wake_threshold})")

    if voice.speak and cfg.get("ack", True):
        voice.ack = chirp_wav()
    if voice.speak and preview and cfg.get("prepare", True) and hasattr(voice.speak, "prepare"):
        threading.Thread(target=Prepare(voice, preview, prepare_questions(config), log).run,
                         daemon=True, name="prepare").start()

    def run():
        voice.clip("greeting")  # "BMO is online!" before the mic opens
        voice.run_mic(mic)
    threading.Thread(target=run, daemon=True, name="voice").start()
    return voice


def load_wake_model(home, log):
    """BMO's "Hey BMO" model, or None. numpy and onnxruntime come from the
    system, or from [home]/wake-py (pi/setup-voice.sh puts them there)."""
    import sys
    extra = Path(home) / "wake-py"
    if extra.is_dir() and str(extra) not in sys.path:
        sys.path.append(str(extra))
    import wakeword
    return wakeword.load(WAKE_DATA, log=log)


def file_log(path):
    """Prints, and also appends to [path] when it can. (On the Pi the board
    can't write to /boot: bmo-logs.timer copies the journal there instead.)"""
    lock = threading.Lock()

    def log(message):
        print(message, flush=True)
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n"
        try:
            with lock:
                if path.exists() and path.stat().st_size > LOG_MAX_BYTES:
                    path.write_text(path.read_text()[-LOG_MAX_BYTES // 2:])
                with open(path, "a") as f:
                    f.write(line)
        except OSError:
            pass
    return log


def make_speaker(cfg, home, device, log):
    """BMO's voice (Piper), or None if it isn't installed: answers are then only shown."""
    import speak
    # bmo-tts: what setup-voice.sh found works here (Piper, or espeak-ng).
    tts = home / "bmo-tts"
    piper = cfg.get("piper") or str(tts if tts.exists() else home / "piper/piper")
    model = cfg.get("voiceModel") or str(home / f"models/{cfg.get('voiceName', speak.DEFAULT_VOICE)}.onnx")
    if not (os.path.exists(piper.split()[0]) and os.path.exists(model)):
        log(f"voice: BMO won't talk (no Piper or voice in {home}); answers are shown only")
        return None
    default_voice = cfg.get("voiceName", speak.DEFAULT_VOICE) == speak.DEFAULT_VOICE
    speaker = cfg.get("speaker_id", speak.DEFAULT_SPEAKER if default_voice else None)
    voice = speak.Speaker(piper.split(), model, speak.player(device),
                          pitch=cfg.get("pitch", speak.DEFAULT_PITCH), log=log,
                          speaker=speaker, effect=cfg.get("effect"))
    import threading
    threading.Thread(target=voice.warm_up, daemon=True).start()
    return voice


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

    import brain
    cfg = json.loads(Path(a.config).read_text()) if a.config else {}
    snap = json.loads(Path(a.state).read_text()) if a.state else {}
    bmo = brain.Brain(lambda: snap, cfg)
    speaker = None
    if a.speak:
        import speak
        speaker = speak.Speaker(["voice/.venv/bin/python", "-m", "piper"],
                                f"voice/models/{speak.DEFAULT_VOICE}.onnx", speak.player(),
                                speaker=speak.DEFAULT_SPEAKER)
    voice = Voice(transcribe, answer=bmo.answer, speak=speaker)
    voice.run_stream(io.BytesIO(pcm), realtime=False)
    print("final state:", voice.snapshot())


if __name__ == "__main__":
    main()
