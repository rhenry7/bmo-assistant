"""Tests for BMO's ears (server/voice.py), with made-up audio and a fake
transcriber: no mic or whisper needed.  python3 -m unittest discover tests"""
import array
import io
import math
import random
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))
import voice  # noqa: E402
import speak  # noqa: E402

RATE = voice.RATE


def noise(ms, level=60):
    rnd = random.Random(ms)
    return array.array("h", (int(rnd.gauss(0, level)) for _ in range(RATE * ms // 1000))).tobytes()


def tone(ms, level=4000):
    return array.array("h", (int(level * math.sin(2 * math.pi * 220 * i / RATE)) for i in range(RATE * ms // 1000))).tobytes()


def talk(ms, level=4000):
    """Talk with no pause: syllables (250 ms) with the short dips between them
    (60 ms), unlike a steady hum, which becomes the background."""
    out, left = b"", ms
    while left > 0:
        out += tone(min(250, left), level) + noise(min(60, max(left - 250, 0)) or 0)
        left -= 310
    return out


def run(audio, said):
    """Feeds [audio] through a Voice whose transcriber returns [said] in order."""
    said = list(said)
    heard_bursts = []

    def transcribe(pcm):
        heard_bursts.append(len(pcm))
        return said.pop(0)

    beeps = []
    v = voice.Voice(transcribe, play=beeps.append, log=lambda m: None)
    v.run_stream(io.BytesIO(audio + noise(1500)), realtime=False)
    return v, heard_bursts, beeps


class WakeWords(unittest.TestCase):
    def test_spellings_whisper_uses(self):
        for text in ["Hey BMO, what's the weather?", "hey b.m.o. what's the weather?", "Hey Beemo what's the weather?",
                     "Hey, BMO. What's the weather?", "Hi Bemo, what's the weather?", "OK BMO what's the weather?",
                     "A BMO, what's the weather?", "Hey, PMO, what's the weather?", "Hey Bee-mo, what's the weather?"]:
            woke, rest = voice.split_wake(text)
            self.assertTrue(woke, text)
            self.assertEqual(rest.lower().rstrip("?"), "what's the weather", text)

    def test_wake_words_file_examples(self):
        # Every example in data/wake-words.json: add a spelling there, add it
        # to examples.wake, and this checks it.
        import json
        data = json.loads(voice.WAKE_WORDS_PATH.read_text())
        for text in data["examples"]["wake"]:
            woke, rest = voice.find_wake(text)
            self.assertTrue(woke, f"should wake: {text!r}")
            self.assertEqual(rest.lower().rstrip("?"), "what's the weather", text)
        for text in data["examples"]["notWake"]:
            self.assertFalse(voice.find_wake(text)[0], f"should not wake: {text!r}")

    def test_wake_mid_sentence_needs_a_real_greeting(self):
        self.assertEqual(voice.find_wake("so anyway hey BMO what's the weather"), (True, "what's the weather"))
        self.assertFalse(voice.find_wake("we saw a demo yesterday")[0])
        self.assertFalse(voice.find_wake("they bmo")[0])

    def test_bare_wake(self):
        self.assertEqual(voice.split_wake("Hey BMO."), (True, ""))

    def test_not_wake(self):
        for text in ["What's the weather?", "hey bob", "they bmo", "", "The BMO account", "Hey, PM, the meeting", "hey pmos"]:
            self.assertFalse(voice.split_wake(text)[0], text)

    def test_clean_transcript(self):
        self.assertEqual(voice.clean_transcript("What time is it? " * 40), "What time is it?")
        self.assertEqual(voice.clean_transcript("Hey BMO, next G train. Next G train. Next G train. Next G train."),
                         "Hey BMO, next G train.")
        self.assertEqual(voice.clean_transcript("Go go go, team."), "Go go go, team.")
        self.assertEqual(voice.clean_transcript("No, no. What's the weather?"), "No, no. What's the weather?")
        self.assertEqual(voice.clean_transcript(" [BLANK_AUDIO]\n"), "")
        self.assertEqual(voice.clean_transcript("(wind blowing) Hey BMO [music]"), "Hey BMO")

    def test_noise_loops_are_dropped(self):
        # 2026-12-10: a door and a thump came out as one word over and over.
        for junk in ("door " * 60, "(Bop, thop, thop, thop, thop, thop, thop, thop, thop,",
                     "B-B-B-B-B-B-B-B-B-B-B-B-B-B"):
            self.assertEqual(voice.clean_transcript(junk), "", junk[:20])
        for real in ("Oh, it's kind of cool, so for the, you know?",
                     "what is the next G train the next one please",
                     "Hey BMO, what's the weather?", "no no no"):
            self.assertEqual(voice.clean_transcript(real), real)


class Detector(unittest.TestCase):
    def test_finds_each_burst(self):
        audio = noise(1000) + tone(1200) + noise(1200) + tone(700) + noise(1200)
        _, bursts, _ = run(audio, ["one", "two"])
        self.assertEqual(len(bursts), 2)
        # The first burst holds the speech plus pre-roll and the silence that ended it.
        self.assertAlmostEqual(bursts[0] / 2 / RATE, 1.2 + 0.3 + voice.END_SILENCE_MS / 1000, delta=0.15)

    def test_ignores_clicks_and_quiet(self):
        _, bursts, _ = run(noise(2000) + tone(60) + noise(2000), [])
        self.assertEqual(bursts, [])

    def test_long_speech_is_cut_at_the_limit(self):
        _, bursts, _ = run(noise(500) + talk(13_000) + noise(1000), ["a", "b"])
        self.assertEqual(len(bursts), 2)


    def test_learns_a_room_that_is_never_quiet(self):
        # 2026-12-09: a TV kept every frame over MIN_RMS. The background is
        # still learned, and speech well above it ends at its pause.
        d = voice.SpeechDetector()
        audio = noise(8000, level=400) + tone(1500, level=6000) + noise(1500, level=400)
        bursts = [b for i in range(0, len(audio) - voice.FRAME * 2 + 1, voice.FRAME * 2)
                  if (b := d.feed(audio[i:i + voice.FRAME * 2]))]
        self.assertGreater(d.noise, 250)
        self.assertEqual(len(bursts), 1)
        self.assertLess(len(bursts[0]) / 2 / RATE, 3)   # the tone and its pause, not a 10 s slice

    def test_cut_bursts_overlap(self):
        # Talk with no pause is cut every 10 s; the next slice starts 2 s back,
        # so "Hey BMO" right on the cut is whole in one of them.
        d = voice.SpeechDetector()
        audio = noise(500) + talk(15_000) + noise(1500)
        bursts = [b for i in range(0, len(audio) - voice.FRAME * 2 + 1, voice.FRAME * 2)
                  if (b := d.feed(audio[i:i + voice.FRAME * 2]))]
        first, second = bursts[0], bursts[1]
        overlap = voice.CUT_OVERLAP_FRAMES * voice.FRAME * 2
        self.assertEqual(first[-overlap:], second[:overlap])


    def feed_all(self, audio):
        d = voice.SpeechDetector()
        F = voice.FRAME * 2
        out = []
        for i in range(0, len(audio) - F + 1, F):
            b = d.feed(audio[i:i + F])
            if b:
                out.append((i // 2, b, d.cut))   # (sample where it was returned, burst, cut?)
        return out

    def test_tv_under_the_talker_does_not_hold_the_burst_open(self):
        # 2026-12-09 sims: a TV 10-20 dB under the question kept its burst
        # open for seconds (to the 10 s cut). Now it ends about 0.9 s after.
        tv = talk(20_000, level=700)
        question = tone(2000, level=6000)
        start = RATE * 4 * 2
        audio = mix(tv, question, start)
        bursts = self.feed_all(audio)
        q_end = (start + len(question)) // 2
        ending = [(at, cut) for at, b, cut in bursts if at >= q_end]
        at, cut = ending[0]
        self.assertFalse(cut)
        self.assertLess((at - q_end) / RATE, voice.END_SOFT_MS / 1000 + 0.15)

    def test_softer_words_after_a_loud_greeting_stay_in_one_burst(self):
        # "HEY BMO" then the question more quietly (a third as loud), short pauses.
        audio = noise(500) + tone(700, 6000) + noise(300) + talk(2000, 2000) + noise(400) + talk(800, 2000) + noise(1500)
        self.assertEqual(len(self.feed_all(audio)), 1)

    def test_speech_ending_just_after_a_cut_is_kept(self):
        # Talk that ends just after the 10 s cut: the slice after it has hardly any new speech
        # (plus the 2 s it carries over). It must still come out, or a held
        # question would never be answered.
        bursts = self.feed_all(noise(500) + talk(9_800) + noise(1500))
        self.assertEqual([cut for _, _, cut in bursts], [True, False])

    def test_cut_flag(self):
        bursts = self.feed_all(noise(500) + talk(13_000) + noise(1500))
        self.assertEqual([cut for _, _, cut in bursts], [True, False])


def mix(a, b, at):
    """[b] added into [a] from byte offset [at] (16-bit samples)."""
    x, y = array.array("h", a), array.array("h", b)
    for i, v in enumerate(y):
        j = at // 2 + i
        if j < len(x):
            x[j] = max(-32768, min(32767, x[j] + v))
    return x.tobytes()


class Flow(unittest.TestCase):
    def test_wake_and_question_in_one_breath(self):
        v, _, beeps = run(noise(500) + tone(1500) + noise(1000), ["Hey BMO, who wrote The Jungle Book?"])
        self.assertEqual(v.snapshot()["state"], "answered")
        self.assertEqual(v.snapshot()["question"], "who wrote The Jungle Book?")
        self.assertEqual(v.snapshot()["text"], voice.DONT_KNOW)
        self.assertEqual(beeps, [])

    def test_wake_then_question(self):
        audio = noise(500) + tone(600) + noise(1000) + tone(1200) + noise(1000)
        v, _, beeps = run(audio, ["Hey BMO.", "What's the weather?"])
        self.assertEqual(len(beeps), 1)
        self.assertEqual(v.snapshot()["state"], "answered")
        self.assertEqual(v.snapshot()["question"], "What's the weather?")

    def test_beep_echo_keeps_listening(self):
        audio = noise(500) + tone(600) + noise(1000) + tone(300) + noise(1000) + tone(1200) + noise(1000)
        v, _, _ = run(audio, ["Hey BMO", "[BEEP]", "What's the weather?"])
        self.assertEqual(v.snapshot()["question"], "What's the weather?")

    def test_other_talk_is_ignored(self):
        v, bursts, _ = run(noise(500) + tone(1500) + noise(1000), ["I'll grab coffee later"])
        self.assertEqual(len(bursts), 1)
        self.assertEqual(v.snapshot()["state"], "idle")

    def test_transcriber_error_does_not_stop_listening(self):
        calls = []

        def transcribe(pcm):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("boom")
            return "Hey BMO what time is it"

        v = voice.Voice(transcribe, log=lambda m: None)
        v.run_stream(io.BytesIO(noise(500) + tone(800) + noise(1000) + tone(800) + noise(1500)), realtime=False)
        self.assertEqual(v.snapshot()["question"], "what time is it")

    def test_question_times_out(self):
        v = voice.Voice(lambda pcm: "Hey BMO", log=lambda m: None)
        v.on_burst(b"")
        self.assertEqual(v.snapshot()["state"], "listening")
        v.waiting_since = time.time() - voice.ASK_TIMEOUT_S - 1
        v.tick()
        self.assertEqual(v.snapshot()["state"], "idle")

    def test_answers_and_speaks(self):
        said, states = [], []
        v = voice.Voice(lambda pcm: "Hey BMO what's the weather", log=lambda m: None,
                        answer=lambda q: f"answer to {q}")
        v.speak = lambda text: (states.append(v.snapshot()["state"]), said.append(text))
        self.assertTrue(v.on_burst(b""))
        self.assertEqual(said, ["answer to what's the weather"])
        self.assertEqual(states, ["speaking"])
        self.assertEqual(v.snapshot()["state"], "answered")

    def test_answer_error_is_spoken_kindly(self):
        v = voice.Voice(lambda pcm: "Hey BMO hi", log=lambda m: None, answer=lambda q: 1 / 0)
        v.on_burst(b"")
        self.assertIn("Oops", v.snapshot()["text"])

    def test_mic_backlog_dropped_after_speaking(self):
        class Stream(io.BytesIO):
            drained = 0

            def drain(self):
                Stream.drained += 1
        v = voice.Voice(lambda pcm: "Hey BMO hi", log=lambda m: None)
        v.run_stream(Stream(noise(500) + tone(800) + noise(1500)), realtime=False)
        self.assertEqual(Stream.drained, 1)

    def test_question_cut_mid_way_is_heard_whole(self):
        # Talk with no pause (a TV) is cut every 10 s. "Hey BMO, what's the–"
        # right before a cut: BMO waits for the next slice and hears both
        # together, instead of answering half a question.
        audio = noise(500) + talk(14_000) + noise(1500)
        v, bursts, beeps = run(audio, ["Hey BMO, what's the–", "Hey BMO, what's the next G train?"])
        self.assertEqual(v.snapshot()["question"], "what's the next G train?")
        self.assertEqual(beeps, [])
        self.assertEqual(len(bursts), 2)
        overlap = voice.CUT_OVERLAP_FRAMES * voice.FRAME * 2
        self.assertGreater(bursts[1], bursts[0])          # the cut slice and the rest, joined
        self.assertLess(bursts[1], 14.3 * RATE * 2 + overlap)

    def test_question_is_held_back_once_at_most(self):
        audio = noise(500) + talk(24_000) + noise(1500)
        v, bursts, _ = run(audio, ["Hey BMO, what's the–", "Hey BMO, what's the–", "next G train"])
        self.assertLessEqual(max(bursts), voice.CARRY_MAX_S * RATE * 2)   # whisper never gets a huge clip
        self.assertTrue(v.snapshot()["question"].startswith("what's the"))

    def test_one_letter_greeting_needs_a_break(self):
        for text in ["IBM, oh well.", "IBM. Oh well."]:
            self.assertFalse(voice.find_wake(text)[0], text)
        for text in ["I, BMO, what's the weather?", "K BMO, what's the weather?", "KBMO, what's the weather?"]:
            self.assertTrue(voice.find_wake(text)[0], text)

    def test_held_question_gets_a_fresh_wait(self):
        # After a bare "Hey BMO" BMO was already waiting; the question then ran
        # past a cut. The wait for the rest starts at the cut, or tick() gives
        # up on it (and the rest is heard alone, with no wake word: dropped).
        v = voice.Voice(lambda pcm: "what's the–", log=lambda m: None)
        v.waiting_since = time.time() - 30
        v.on_burst(b"\0\0" * RATE, cut=True)
        self.assertIsNotNone(v.carry)
        self.assertLess(time.time() - v.waiting_since, 1)
        v.tick(talking=False)
        self.assertIsNotNone(v.carry)

    def test_heard_lines_say_how_loud(self):
        logs = []
        v = voice.Voice(lambda pcm: "the news at six", log=logs.append)
        v.mic = lambda: (120, 360)
        v.on_burst(talk(1000))
        line = next(m for m in logs if m.startswith("voice: heard"))
        self.assertRegex(line, r"level \d+, voice band \d+; background 120, speech needs 360")

    def test_voice_band_drops_hum(self):
        hum = array.array("h", (int(4000 * math.sin(2 * math.pi * 50 * i / RATE)) for i in range(RATE))).tobytes()
        level, band = voice.speech_level(hum)
        self.assertLess(band, level / 3)
        level, band = voice.speech_level(tone(1000))
        self.assertGreater(band, level * 0.85)

    def test_whole_question_before_a_cut_is_answered_at_once(self):
        audio = noise(500) + talk(14_000) + noise(1500)
        v, bursts, _ = run(audio, ["Hey BMO, what's the weather? And on the news tonight", "more news"])
        self.assertEqual(v.snapshot()["question"], "what's the weather? And on the news tonight")
        self.assertEqual(bursts[0], 10 * RATE * 2)   # answered from the first 10 s slice

    def test_cut_short(self):
        for text in ["what's the–", "what's the...", "what's the–?", "", "what's the next"]:
            self.assertTrue(voice.cut_short(text), text)
        for text in ["what's the weather?", "who wrote it.", "what's the next G train? I need...",
                     "what time is it? So wrong with that question."]:
            self.assertFalse(voice.cut_short(text), text)

    def test_whisper_timings_line(self):
        err = ("whisper_print_timings:     load time =    51.02 ms\n"
               "whisper_print_timings:   encode time =    28.34 ms /     1 runs\n"
               "whisper_print_timings:    total time =   101.05 ms\n")
        line = voice.whisper_timings(err, 0.14)
        self.assertIn("load 0.05", line)
        self.assertIn("encode 0.03", line)
        self.assertIn("took 0.14 s", line)
        self.assertIn("no timings", voice.whisper_timings("", 1.0))

    def test_answer_fades_back_to_idle(self):
        v = voice.Voice(lambda pcm: "", log=lambda m: None)
        v.set("answered", "hi")
        v.state["at"] -= (voice.HEARD_SHOW_S + 1) * 1000
        self.assertEqual(v.snapshot()["state"], "idle")


class LiveStream(io.BytesIO):
    """Mic audio for run_live: then quiet until [done]() (or 5 s), then the end."""

    def __init__(self, audio, done):
        super().__init__(audio)
        self.done, self.drained, self.until = done, 0, None

    def drain(self):
        self.drained += 1

    def read(self, n):
        out = super().read(n)
        if len(out) == n:
            time.sleep(0.003)  # ten times faster than real time
            return out
        self.until = self.until or time.time() + 5
        if self.done() or time.time() > self.until:
            return b""
        time.sleep(0.005)
        return b"\0" * n


class Live(unittest.TestCase):
    def test_find_wake_after_other_talk(self):
        self.assertEqual(voice.find_wake("I'll grab coffee. Hey BMO, what's the weather?"),
                         (True, "what's the weather?"))
        self.assertEqual(voice.find_wake("Hey BMO. When's the next G?"), (True, "When's the next G?"))
        self.assertFalse(voice.find_wake("They saw it. A big one.")[0])

    def test_merge_keeps_the_newest(self):
        second = RATE * 2
        bursts = [b"\1" * 8 * second, b"\2" * 3 * second, b"\3" * 2 * second]
        merged = voice.merge_bursts(bursts)
        self.assertFalse(merged.startswith(b"\1"))      # the oldest didn't fit
        self.assertTrue(merged.startswith(b"\2") and merged.endswith(b"\3"))
        long = voice.merge_bursts([b"\4" * 12 * second])  # one burst always goes, trimmed to its start
        self.assertEqual(len(long), voice.WAKE_LISTEN_S * second)

    def test_question_after_a_pause_is_not_lost(self):
        """'Hey BMO' ... 'what's the weather', the second said while whisper
        is still on the first: no beep, and the question is answered."""
        said, beeps, answers = ["Hey BMO.", "What's the weather?"], [], []

        def transcribe(pcm):
            time.sleep(0.3)  # slow, like the Pi
            return said.pop(0)
        v = voice.Voice(transcribe, play=beeps.append, log=lambda m: None,
                        answer=lambda q: answers.append(q) or "Sunny.")
        audio = noise(500) + tone(700) + noise(700) + tone(900) + noise(1000)
        v.run_live(LiveStream(audio, done=lambda: bool(answers) and not v.busy))
        self.assertEqual(answers, ["What's the weather?"])
        self.assertEqual(beeps, [])

    def test_catches_up_on_a_backlog(self):
        """Talk piled up while whisper was busy is understood in one go."""
        calls, answers = [], []

        def transcribe(pcm):
            calls.append(len(pcm))
            time.sleep(0.5 if len(calls) == 1 else 0.05)
            return "On the news tonight." if len(calls) == 1 else "Blah blah. Hey BMO, what time is it?"
        v = voice.Voice(transcribe, log=lambda m: None, answer=lambda q: answers.append(q) or "Noon.")
        audio = noise(500) + b"".join(tone(400) + noise(700) for _ in range(4)) + noise(1000)
        v.run_live(LiveStream(audio, done=lambda: bool(answers) and not v.busy))
        self.assertEqual(len(calls), 2)
        self.assertEqual(answers, ["what time is it?"])


class Prompt(unittest.TestCase):
    def test_names_from_config(self):
        cfg = {"sports": [{"name": "KNICKS"}], "subway": [{"route": "G", "station": "Classon Av"}],
               "buses": [{"route": "B38"}]}
        self.assertEqual(voice.whisper_prompt(cfg), voice.WHISPER_PROMPT + " Knicks, G train, Classon Av, B38 bus.")
        self.assertEqual(voice.whisper_prompt({}), voice.WHISPER_PROMPT)


class Clips(unittest.TestCase):
    def test_picks_from_the_folder(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            Path(d, "thinking").mkdir()
            Path(d, "thinking", "a.wav").write_bytes(b"RIFF-a")
            sounds = voice.Sounds(d)
            self.assertEqual(sounds.pick("thinking"), b"RIFF-a")
            self.assertIsNone(sounds.pick("greeting"))
            self.assertIsNone(voice.Sounds(Path(d, "missing")).pick("thinking"))

    def test_slow_answer_plays_thinking_clip(self):
        played = []

        class OneClip:
            def pick(self, kind):
                return kind.encode()

        def slow(q):
            time.sleep(0.25)
            return "done"

        v = voice.Voice(lambda pcm: "Hey BMO what's up", play=played.append, log=lambda m: None,
                        answer=slow, sounds=OneClip())
        old = voice.THINKING_AFTER_S
        voice.THINKING_AFTER_S = 0.05
        try:
            v.on_burst(b"")
        finally:
            voice.THINKING_AFTER_S = old
        self.assertEqual(played, [b"thinking"])
        self.assertEqual(v.snapshot()["text"], "done")

    def test_fast_answer_plays_nothing(self):
        played = []
        v = voice.Voice(lambda pcm: "Hey BMO hi", play=played.append, log=lambda m: None,
                        answer=lambda q: "hello", sounds=voice.Sounds(ROOT / "sounds"))
        v.on_burst(b"")
        self.assertEqual(played, [])

    def test_repo_has_greetings(self):
        self.assertIsNotNone(voice.Sounds(ROOT / "sounds").pick("greeting"))


class Speaking(unittest.TestCase):
    def test_sentences(self):
        import speak
        self.assertEqual(speak.sentences("It's 43 degrees. No rain expected today."),
                         ["It's 43 degrees.", "No rain expected today."])
        self.assertEqual(speak.sentences("It's 5:05 PM."), ["It's 5:05 PM."])

    def test_plays_each_sentence_in_order(self):
        import speak
        played = []
        orig = speak.synthesize
        speak.synthesize = lambda cmd, model, text, pitch, speaker=None, effect=None: text
        try:
            ok = speak.Speaker([], "", played.append)("One. Two! Three?")
        finally:
            speak.synthesize = orig
        self.assertTrue(ok)
        self.assertEqual(played, ["One.", "Two!", "Three?"])

    def test_console_effect_keeps_length(self):
        import speak
        import wave as w
        wav = voice.to_wav(array.array("h", (int(8000 * math.sin(i / 5)) for i in range(4000))).tobytes())
        with w.open(io.BytesIO(speak.console(wav))) as r:
            self.assertEqual(r.getnframes(), 4000)

    def test_repitch_raises_the_rate(self):
        import speak
        wav = voice.to_wav(b"\0\0" * 1000)
        import wave as w
        with w.open(io.BytesIO(speak.repitch(wav, 1.25))) as r:
            self.assertEqual(r.getframerate(), 20_000)
            self.assertEqual(r.getnframes(), 1000)


class Devices(unittest.TestCase):
    def test_beep_is_a_wav(self):
        self.assertTrue(voice.beep_wav().startswith(b"RIFF"))


class Ahead(unittest.TestCase):
    """Answers made ahead (speak.Speaker.prepare, voice.Prepare) and the chirp."""

    def speaker(self, played):
        import speak
        made = []
        sp = speak.Speaker([], "", played.append)
        sp._synth = lambda text: made.append(text) or f"wav:{text}"
        return sp, made

    def test_ready_pieces_play_as_one_sound(self):
        import wave as w
        def tone(n, quiet):  # n loud samples, then [quiet] silent ones
            return voice.to_wav(array.array("h", [5000] * n + [0] * quiet).tobytes())
        played = []
        sp = speak.Speaker([], "", played.append)
        sp._synth = lambda text: self.fail("made " + text)
        sp.ready = {"At Classon Avenue:": tone(1600, 8000), "the G in 3 minutes, then 10.": tone(1600, 100)}
        sp("At Classon Avenue: the G in 3 minutes, then 10.")
        self.assertEqual(len(played), 1)              # one player, no gap from starting it twice
        with w.open(io.BytesIO(played[0])) as r:
            gap = r.getnframes() - 1600 - 1600 - 100
        self.assertAlmostEqual(gap, 16000 * speak.SENTENCE_GAP_MS // 1000, delta=2)  # long quiet cut to a pause

    def test_no_short_piece_after_a_cut(self):
        self.assertEqual(speak.pieces("Today: rain; tomorrow: sun."), ["Today: rain; tomorrow: sun."])
        self.assertEqual(speak.pieces("It is 5:05. The score is 3:2."), ["It is 5:05.", "The score is 3:2."])
        self.assertEqual(speak.pieces("At Classon Avenue: the G to Court Square in 3 minutes, then 10; "
                                      "and to Church Avenue in 8 minutes.")[0], "At Classon Avenue:")

    def test_prepared_answer_plays_without_making(self):
        played = []
        sp, made = self.speaker(played)
        self.assertEqual(sp.prepare(["It's 45 degrees. Clear."]), 2)
        made.clear()
        sp("It's 45 degrees. Clear.", ack="chirp")
        self.assertEqual(made, [])                       # nothing to make
        self.assertEqual(played, ["wav:It's 45 degrees.", "wav:Clear."])  # and no chirp

    def test_chirp_while_making(self):
        played = []
        sp, _ = self.speaker(played)
        sp("The G in 9 minutes.", ack="chirp")
        self.assertEqual(played, ["chirp", "wav:The G in 9 minutes."])

    def test_only_changed_sentences_are_made_and_old_ones_dropped(self):
        sp, made = self.speaker([])
        sp.prepare(["It's 45. Clear.", "The G in 9 minutes."])
        made.clear()
        self.assertEqual(sp.prepare(["It's 45. Clear.", "The G in 8 minutes."]), 1)
        self.assertEqual(made, ["The G in 8 minutes."])
        self.assertNotIn("The G in 9 minutes.", sp.ready)

    def test_steps_aside_when_someone_talks(self):
        sp, made = self.speaker([])
        self.assertEqual(sp.prepare(["One. Two."], pause=lambda: True), 0)
        self.assertEqual(made, [])

    def test_prepare_loop(self):
        sp, made = self.speaker([])
        v = voice.Voice(transcribe=None, log=lambda m: None, speak=sp)
        p = voice.Prepare(v, {"weather": "It's 45. Clear.", "lookup": None}.get, ["weather", "lookup"],
                          log=lambda m: None)
        self.assertEqual(p.once(), 2)
        v.set("thinking")                  # someone asked BMO something: wait
        self.assertIsNone(p.once())

    def test_prepare_runs_with_talk_in_the_room(self):
        # A TV keeps the mic hearing speech (and whisper busy) nearly all the
        # time; only someone talking TO BMO makes it wait.
        sp, made = self.speaker([])
        v = voice.Voice(transcribe=None, log=lambda m: None, speak=sp)
        v.busy, v.more_speech = True, lambda: True
        p = voice.Prepare(v, {"weather": "It's 45. Clear."}.get, ["weather"], log=lambda m: None)
        self.assertEqual(p.once(), 2)
        v.waiting_since = time.time()       # "Hey BMO": wait for the question
        self.assertIsNone(p.once())

    def test_prepare_skips_when_nothing_changed(self):
        sp, made = self.speaker([])
        v = voice.Voice(transcribe=None, log=lambda m: None, speak=sp)
        answers = {"weather": "It's 45. Clear."}
        p = voice.Prepare(v, answers.get, ["weather"], log=lambda m: None)
        p.once()
        self.assertEqual(p.once(), 0)
        answers["weather"] = "It's 46. Clear."
        p.once()
        self.assertEqual(made, ["It's 45.", "Clear.", "It's 46."])

    def test_each_prepared_piece_is_usable_at_once(self):
        sp, _ = self.speaker([])
        seen = []
        sp.prepare(["One. Two."], pause=lambda: seen.append(dict(sp.ready)) and False)
        self.assertIn("One.", seen[-1])     # ready before the round ends

    TRAIN = "At Classon Avenue: the G to Court Square in {} minutes, then 10; and to Church Avenue in 8 minutes."

    def test_pieces(self):
        import speak
        self.assertEqual(speak.pieces(self.TRAIN.format(3)),
                         ["At Classon Avenue:", "the G to Court Square in 3 minutes, then 10;",
                          "and to Church Avenue in 8 minutes."])
        self.assertEqual(speak.pieces("It's 5:05 PM. No rain."), ["It's 5:05 PM.", "No rain."])
        self.assertEqual(speak.pieces("Saturday: rain, high 42. Sunday: dry."),
                         ["Saturday: rain, high 42.", "Sunday: dry."])

    def test_changed_minutes_still_start_at_once(self):
        # Made ahead at "3 minutes"; asked a minute later, the answer says 2:
        # its first piece is ready (no chirp), only the changed piece is made.
        played = []
        sp, made = self.speaker(played)
        sp.prepare([self.TRAIN.format(3)])
        made.clear()
        sp(self.TRAIN.format(2), ack="chirp")
        self.assertEqual(made, ["the G to Court Square in 2 minutes, then 10;"])
        self.assertEqual(played[0], "wav:At Classon Avenue:")
        self.assertNotIn("chirp", played)

    def test_cut_short_keeps_what_is_ready_and_drops_the_rest(self):
        sp, made = self.speaker([])
        sp.prepare(["It's 45. Clear.", "The G in 9 minutes."])
        made.clear()
        calls = []
        # Talk starts before anything new is made: the unchanged pieces stay
        # ready (even after the missing one), the stale one is dropped.
        sp.prepare(["The G in 8 minutes.", "It's 45. Clear."], pause=lambda: calls.append(1) or True)
        self.assertEqual(made, [])
        self.assertEqual(set(sp.ready), {"It's 45.", "Clear."})

    def test_ready_swapped_while_speaking(self):
        # prepare() replaces ready from its own thread; make() must not look
        # twice (it used to: "in", then [] on the new dict -> KeyError).
        sp, made = self.speaker([])

        class Swaps(dict):
            def __contains__(self, k):
                sp.ready = {}
                return True
        sp.ready = Swaps({"Hi.": "wav:old"})
        self.assertIn(sp.make("Hi."), ("wav:old", "wav:Hi."))

    def test_questions_from_config(self):
        qs = voice.prepare_questions({"subway": [{"route": "G"}], "buses": [{"route": "B38"}],
                                      "sports": [{"name": "knicks"}]})
        self.assertIn("what's the next G train", qs)
        self.assertIn("when's the next B38 bus", qs)
        self.assertIn("when's the next knicks game", qs)
        self.assertEqual(voice.prepare_questions({"voice": {"prepare": ["hi"]}}), ["hi"])

    def test_chirp_is_a_short_wav(self):
        import wave
        with wave.open(io.BytesIO(voice.chirp_wav())) as w:
            self.assertLess(w.getnframes() / w.getframerate(), 0.3)


class FakeWake:
    """Stands in for wakeword.WakeWord: "Hey BMO" is tone at level 5000, its
    score rising while it lasts (so it peaks at its end, like the model's)."""

    def __init__(self):
        self.run = 0
        self.resets = 0

    def feed(self, frame):
        loudest = max(abs(x) for x in array.array("h", frame))
        self.run = self.run + 1 if 4900 < loudest <= 5000 else 0
        return min(0.99, 0.5 + 0.02 * self.run) if self.run else 0.0

    def reset(self):
        self.resets += 1
        self.run = 0


HEY = tone(700, 5000)


class WakeModel(unittest.TestCase):
    def listen(self, audio, said, mode="both"):
        calls, beeps, answers, logs = [], [], [], []

        def transcribe(pcm):
            calls.append(pcm)
            time.sleep(0.05)
            return said.pop(0) if said else ""
        v = voice.Voice(transcribe, play=beeps.append, log=logs.append,
                        answer=lambda q: answers.append(q) or "Sunny.")
        v.wake, v.wake_mode = FakeWake(), mode
        v.run_live(LiveStream(audio, done=lambda: bool(answers or beeps) and not v.busy))
        return v, calls, beeps, answers, logs

    def test_question_in_one_breath(self):
        """"Hey BMO, what's the weather?": whisper hears only the question."""
        audio = noise(500) + HEY + tone(900) + noise(1500)
        v, calls, beeps, answers, logs = self.listen(audio, ["Mo, what's the weather?"])
        self.assertEqual(answers, ["what's the weather?"])
        self.assertEqual(len(calls), 1)
        # not the whole burst (300 ms lead-in, "Hey BMO", the question, 600 ms quiet):
        # all but the last WAKE_BACK_MS of "Hey BMO" is left out
        burst_ms = 300 + 700 + 900 + voice.END_SILENCE_MS
        self.assertLessEqual(len(calls[0]) // 32, burst_ms - (300 + 700 - voice.WAKE_BACK_MS) + 60)
        self.assertTrue(any("wake model" in m for m in logs))

    def test_bare_hey_bmo_beeps_without_whisper(self):
        audio = noise(500) + HEY + noise(1500)
        v, calls, beeps, answers, logs = self.listen(audio, [])
        self.assertEqual(calls, [])                 # whisper never ran
        self.assertEqual(len(beeps), 1)
        self.assertEqual(v.snapshot()["state"], "listening")

    def test_text_still_wakes_when_both(self):
        """The model missed it, whisper's text didn't: still answered."""
        audio = noise(500) + tone(900) + noise(1500)
        v, calls, beeps, answers, logs = self.listen(audio, ["Hey BMO, what time is it?"])
        self.assertEqual(answers, ["what time is it?"])
        self.assertTrue(any("wake model 0.00" in m for m in logs))   # its score is logged

    def test_model_only_skips_whisper(self):
        audio = noise(500) + tone(900) + noise(1500)
        v, calls, beeps, answers, logs = self.listen(audio, ["Hey BMO, what time is it?"], mode="model")
        self.assertEqual(calls, [])
        self.assertEqual(answers, [])

    def test_wake_tail(self):
        for said, left in [("Mo, what's the weather?", "what's the weather?"),
                           ("Oh. When's the next G?", "When's the next G?"),
                           ("BMO, set a timer.", "set a timer."),
                           ("Okay what time is it", "Okay what time is it"),
                           ("Moving on, the score?", "Moving on, the score?")]:
            self.assertEqual(voice.WAKE_TAIL.sub("", said, count=1).strip(), left)


class RealWakeModel(unittest.TestCase):
    """server/wakeword.py with the real model files (needs numpy and onnxruntime)."""

    def test_quiet_scores_nothing(self):
        try:
            import wakeword
            w = wakeword.WakeWord(voice.WAKE_DATA)
        except ImportError:
            self.skipTest("no numpy/onnxruntime here")
        self.assertLess(max(w.feed(noise(30)) for _ in range(100)), 0.1)
        self.assertLess(w.feed(talk(3000)), 0.5)


if __name__ == "__main__":
    unittest.main()
