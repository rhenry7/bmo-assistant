"""Tests for BMO's kitchen timers: lengths from what whisper writes, the brain's
answers, and the voice ringing.  python3 -m unittest discover tests"""
import json
import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))
import brain  # noqa: E402
import timers  # noqa: E402
import voice  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Lengths(unittest.TestCase):
    def test_what_whisper_writes(self):
        cases = {
            "set a timer for 10 seconds": 10, "set a timer for ten minutes": 600, "10-minute timer": 600,
            "timer for 5 mins": 300, "set the timer for 3 min.": 180, "a minute and a half": 90,
            "half an hour": 1800, "one and a half hours": 5400, "an hour and a half": 5400,
            "2 minutes and 30 seconds": 150, "1:30": 90, "twenty five minutes": 1500, "thirty seconds": 30,
            "forty-five seconds": 45, "1.5 minutes": 90, "an hour": 3600, "a few minutes": 180,
            "10m": 600, "eighteen seconds": 18, "sixteen minutes": 960,
        }
        for q, want in cases.items():
            self.assertEqual(timers.parse_duration(q), want, q)

    def test_no_length(self):
        for q in ("set a timer", "what time is it", "the pizza is done", "it's 5:30 pm", ""):
            self.assertIsNone(timers.parse_duration(q), q)

    def test_spoken(self):
        self.assertEqual(timers.spoken(600), "10 minutes")
        self.assertEqual(timers.spoken(90), "1 minute and 30 seconds")
        self.assertEqual(timers.spoken(3661), "1 hour, 1 minute and 1 second")
        self.assertEqual(timers.label(600), "10 minute")
        self.assertEqual(timers.left_spoken(250), "4 minutes")   # rounded past 2 minutes
        self.assertEqual(timers.left_spoken(75), "1 minute and 15 seconds")


class Running(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.t = timers.Timers(clock=self.clock)

    def test_counts_down_rings_and_stops(self):
        self.t.set(10)
        self.assertEqual(self.t.check(), [])
        self.clock.t += 10
        ended = self.t.check()
        self.assertEqual(len(ended), 1)
        self.assertTrue(self.t.ringing())
        self.assertTrue(self.t.snapshot()[0]["ringing"])
        self.assertTrue(self.t.stop_ringing())
        self.assertEqual(self.t.snapshot(), [])

    def test_a_ring_ends_by_itself(self):
        self.t.set(1)
        self.clock.t += 1
        self.t.check()
        self.clock.t += timers.RING_S + 1
        self.t.check()
        self.assertEqual(self.t.ringing(), [])

    def test_cancel_one_or_all(self):
        self.t.set(60)
        self.t.set(300)
        self.assertEqual(self.t.cancel(300), 1)
        self.assertEqual([x["seconds"] for x in self.t.running()], [60])
        self.assertEqual(self.t.cancel(999), 0)
        self.assertEqual(self.t.cancel(), 1)

    def test_at_most_five(self):
        for _ in range(timers.MAX_TIMERS):
            self.assertTrue(self.t.set(60))
        self.assertIsNone(self.t.set(60))

    def test_snapshot_for_the_board(self):
        self.t.set(600)
        s = self.t.snapshot()[0]
        self.assertEqual((s["seconds"], s["label"], s["endsAt"]), (600, "10 minute", 1_600_000))


class Answers(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.t = timers.Timers(clock=self.clock)
        self.b = brain.Brain(lambda: {}, json.loads((ROOT / "config.example.json").read_text()),
                             log=lambda m: None, timers=self.t)

    def ask(self, q):
        r = self.b.ask(q)
        self.t.release()    # what the voice does once it's said the answer
        return r["intents"][0], r["answer"]

    def test_counts_from_when_bmo_has_said_so(self):
        # 2026-12-15: a 10 second timer showed 6 by the time the board got to it.
        self.b.ask("set a timer for 10 seconds")
        self.clock.t += 4                       # BMO saying "...starting now"
        self.assertEqual(self.t.left(self.t.running()[0]), 10)
        self.assertIsNone(self.t.snapshot()[0]["endsAt"])
        self.t.release()
        self.clock.t += 4
        self.assertEqual(self.t.left(self.t.running()[0]), 6)

    def test_a_held_timer_starts_by_itself(self):
        self.b.ask("set a timer for 10 seconds")    # nothing releases it
        self.clock.t += timers.HOLD_MAX_S + 1
        self.t.check()
        self.clock.t += 10
        self.assertTrue(self.t.check())

    def test_set_in_many_words(self):
        for q in ("Hey BMO, set a timer for 10 seconds", "said a timer for two minutes",
                  "Set a time for 12 minutes.", "10 minute timer", "start a 3 minute timer",
                  "remind me in 20 minutes", "set the tymer for 5 minutes", "count down from 30 seconds"):
            self.t.cancel()
            intent, a = self.ask(q)
            self.assertEqual(intent, "timer.set", q)
            self.assertEqual(len(self.t.running()), 1, q)
            self.assertNotIn("{", a)

    def test_not_timers(self):
        for q in ("what time is it", "how long until the next train", "what's the weather",
                  "stop", "how much time is left"):
            intent, _ = self.ask(q)
            self.assertFalse(intent.startswith("timer."), q)
        self.assertEqual(self.t.running(), [])

    def test_ask_for_the_length(self):
        intent, a = self.ask("set a timer")
        self.assertEqual(a, "For how long?")
        self.assertTrue(self.b.expecting)
        intent, a = self.ask("5 minutes")
        self.assertEqual(intent, "timer.set")
        self.assertFalse(self.b.expecting)
        self.assertEqual(self.t.running()[0]["seconds"], 300)

    def test_how_long_left(self):
        self.ask("set a timer for 10 minutes")
        self.clock.t += 250
        intent, a = self.ask("how much time is left")
        self.assertEqual((intent, a), ("timer.left", "6 minutes left."))
        self.ask("set a timer for 30 seconds")
        _, a = self.ask("how long is left on the timer")
        self.assertIn("30 second timer has 30 seconds left", a)
        self.assertIn("10 minute timer has 6 minutes left", a)

    def test_cancel(self):
        _, a = self.ask("cancel the timer")
        self.assertEqual(a, "There's no timer going.")
        self.ask("set a timer for 1 minute")
        self.ask("set a timer for 3 minutes")
        _, a = self.ask("stop the 3 minute timer")
        self.assertEqual(a, "Timer cancelled.")
        self.assertEqual([x["seconds"] for x in self.t.running()], [60])

    def test_stop_a_ringing_timer(self):
        self.ask("set a timer for 10 seconds")
        self.clock.t += 10
        self.t.check()
        intent, a = self.ask("stop")
        self.assertEqual(self.t.ringing(), [])
        self.ask("set a timer for 10 seconds")
        self.clock.t += 10
        self.t.check()
        intent, _ = self.ask("turn it off")
        self.assertEqual(intent, "timer.cancel")
        self.assertEqual(self.t.ringing(), [])


class Ringing(unittest.TestCase):
    def test_rings_until_bmo_is_woken(self):
        played, said = [], []
        v = voice.Voice(transcribe=None, play=played.append, log=lambda m: None, speak=said.append)
        t = timers.Timers()
        t.set(1)
        t.timers[0]["ends"] = 0
        t.check()
        ring = threading.Thread(target=v.ring, args=(t,))
        ring.start()
        time.sleep(1.0)
        self.assertEqual(said, ["Time's up!"])
        self.assertGreaterEqual(len(played), 1)
        v.set("listening")             # "Hey BMO": silence it to hear what's next
        ring.join(3)
        self.assertFalse(ring.is_alive())
        self.assertEqual(t.ringing(), [])

    def test_said_starts_held_timers(self):
        t = timers.Timers()
        v = voice.Voice(transcribe=None, log=lambda m: None, answer=lambda q: "Okay!",
                        speak=lambda text: time.sleep(0.2))
        v.said = t.release
        t.set(10, hold=True)
        v.respond("set a timer for 10 seconds")
        self.assertIsNotNone(t.running()[0]["ends"])
        self.assertAlmostEqual(t.left(t.running()[0]), 10, delta=0.1)   # from after the speech

    def test_listens_after_asking_back(self):
        played = []
        v = voice.Voice(transcribe=None, play=played.append, log=lambda m: None,
                        answer=lambda q: "For how long?")
        v.expects_reply = lambda: True
        v.respond("set a timer")
        self.assertIsNotNone(v.waiting_since)
        self.assertEqual(v.snapshot()["state"], "listening")
        self.assertEqual(len(played), 1)   # the beep


if __name__ == "__main__":
    unittest.main()
