"""BMO's brain against a made-up board (no internet needed).

  /usr/bin/python3 -m unittest tests/test_brain.py -v
"""
import json
import re
import sys
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))
import brain  # noqa: E402

CONFIG = {
    "location": {"name": "Test", "lat": 40.69, "lon": -73.96},
    "subway": [
        {"route": "G", "stop": "G34", "direction": "N", "station": "Classon Av", "dest": "Court Sq",
         "walkMin": 6, "aliases": ["queens", "long island city"]},
        {"route": "G", "stop": "G34", "direction": "S", "station": "Classon Av", "dest": "Church Av", "walkMin": 6},
        {"route": "G", "stop": "G33", "direction": "N", "station": "Bedford–Nostrand Avs", "dest": "Court Sq",
         "walkMin": 9},
        {"route": "G", "stop": "G33", "direction": "S", "station": "Bedford–Nostrand Avs", "dest": "Church Av",
         "walkMin": 9},
    ],
    "buses": [
        {"route": "B38", "stop": "1", "stopName": "Lafayette Av / Franklin Av", "dest": "Ridgewood", "walkMin": 3},
        {"route": "B38", "stop": "2", "stopName": "DeKalb Av / Franklin Av", "dest": "Downtown Brooklyn",
         "walkMin": 4},
    ],
    "sports": [
        {"league": "soccer/all", "team": "359", "name": "ARSENAL", "short": "ARS", "aliases": ["gunners"]},
        {"league": "basketball/nba", "team": "18", "name": "KNICKS", "short": "NYK", "aliases": ["nicks"]},
    ],
}


def iso_utc(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def make_snapshot(now):
    """A board at [now]: rain at 3 PM today, colder tomorrow, a Knicks win last night."""
    today = now.date()
    days = []
    for i in range(-1, 7):
        d = today + timedelta(days=i)
        days.append({"date": d.isoformat(), "hi": 48 - 2 * i, "lo": 36 - 2 * i,
                     "code": 61 if i == 3 else 73 if i == 5 else 2, "icon": "partly", "words": "Partly cloudy",
                     "rain": 70 if i in (0, 3) else 10, "sunrise": "07:05", "sunset": "16:29"})
    hourly = []
    for h in range(72):
        t = datetime.combine(today, datetime.min.time()) + timedelta(hours=h)
        rain = 60 if (t.date() == today and t.hour == 15) else 5
        hourly.append({"t": t.strftime("%Y-%m-%dT%H"), "rain": rain, "code": 61 if rain >= 50 else 2,
                       "temp": 40 + (5 if 10 <= t.hour <= 16 else 0) - 3 * (t.date() - today).days})
    ms = lambda minutes: (time.time() + minutes * 60) * 1000  # noqa: E731
    at = lambda days, hour, minute=0: iso_utc(  # noqa: E731
        datetime.combine(today + timedelta(days=days), datetime.min.time()).replace(hour=hour, minute=minute)
        .astimezone())
    knicks_last = {"state": "post", "date": at(-1, 19, 30), "opp": "CHA", "oppName": "Hornets", "home": False,
                   "city": "Charlotte", "us": "112", "them": "104", "detail": "Final", "comp": "NBA"}
    knicks_next = {"state": "pre", "date": at(1, 19, 30), "opp": "BOS", "oppName": "Celtics", "home": True,
                   "city": "New York", "us": None, "them": None, "detail": "", "comp": "NBA", "tv": "MSG"}
    ars_last = {"state": "post", "date": at(-3, 12), "opp": "CHE", "oppName": "Chelsea", "home": True,
                "city": "London", "us": "2", "them": "0", "detail": "FT", "comp": "Premier League"}
    ars_next = {"state": "pre", "date": at(4, 15), "opp": "RMA", "oppName": "Real Madrid", "home": False,
                "city": "Madrid", "us": None, "them": None, "detail": "", "comp": "UEFA Champions League",
                "tv": "Paramount+"}
    return {
        "arrivals": [
            {"kind": "subway", "route": "G", "dest": "Court Sq", "from": "Classon Av", "direction": "N",
             "walkMin": 6, "aliases": ["queens"], "times": [ms(3), ms(10), ms(18)]},
            {"kind": "subway", "route": "G", "dest": "Church Av", "from": "Classon Av", "direction": "S",
             "walkMin": 6, "aliases": [], "times": [ms(8), ms(16)]},
            {"kind": "subway", "route": "G", "dest": "Court Sq", "from": "Bedford–Nostrand Avs", "direction": "N",
             "walkMin": 9, "aliases": [], "times": [ms(5), ms(12)]},
            {"kind": "subway", "route": "G", "dest": "Church Av", "from": "Bedford–Nostrand Avs", "direction": "S",
             "walkMin": 9, "aliases": [], "times": [ms(6), ms(14)]},
            {"kind": "bus", "route": "B38", "dest": "Ridgewood", "from": "Lafayette Av / Franklin Av",
             "walkMin": 3, "aliases": [], "times": [ms(4), ms(15)], "note": None},
            {"kind": "bus", "route": "B38", "dest": "Downtown Brooklyn", "from": "DeKalb Av / Franklin Av",
             "walkMin": 4, "aliases": [], "times": [ms(9)], "note": None},
        ],
        "weather": {"temp": 41.3, "icon": "partly", "words": "Partly cloudy", "hi": 48, "lo": 36, "rainAt": "3PM",
                    "code": 2, "feelsLike": 35, "wind": 17, "today": today.isoformat(), "sunrise": "07:05",
                    "sunset": "16:29", "days": days, "hourly": hourly},
        "alerts": [],
        "plannedAlerts": [{"routes": ["G"], "text": "[G] No trains between Court Sq and Bedford-Nostrand Avs. "
                                                    "Take shuttle buses.", "start": ms(60 * 30), "end": None}],
        "sports": [
            {"name": "ARSENAL", "short": "ARS", "id": "359", "league": "soccer/all", "live": None,
             "last": ars_last, "next": ars_next, "recent": [ars_last], "upcoming": [ars_next],
             "record": "9-4-1", "standing": "1st in English Premier League", "wins": 9, "losses": 1, "ties": 4,
             "points": 31},
            {"name": "KNICKS", "short": "NYK", "id": "18", "league": "basketball/nba", "live": None,
             "last": knicks_last, "next": knicks_next,
             "recent": [knicks_last, knicks_last, knicks_last], "upcoming": [knicks_next, knicks_next],
             "record": "12-10", "standing": "3rd in Atlantic Division", "wins": 12, "losses": 10, "ties": None},
        ],
        "fetchedAt": {k: int(time.time() * 1000) for k in ("weather", "subway", "buses", "sports", "standings")},
    }


class NoLookup:
    """Stands in for Wikipedia/Claude: no internet in tests."""
    def cloud_ready(self):
        return False

    def answer(self, q):
        return f"(looked up: {q})"


def make_brain(snap=None, now=None):
    now = now or datetime.now().replace(hour=8, minute=30)
    snap = snap or make_snapshot(now)
    return brain.Brain(lambda: snap, CONFIG, fallback=NoLookup(), log=lambda m: None), now


MATRIX = json.loads((ROOT / "data" / "intents.json").read_text())


def expect_ok(got, expect):
    want = set(expect.split("|"))
    return got in want or ("sports.auto" == got and any(w.startswith("sports.") for w in want) and len(want) > 1)


class HeldOut(unittest.TestCase):
    def test_held_out_questions(self):
        b, now = make_brain()
        wrong = []
        for t in MATRIX["held_out_tests"]:
            b.ctx = None
            got = b.ask(t["q"], now=now)["intents"][0]
            if not expect_ok(got, t["expect"]):
                wrong.append(f"{t['q']!r}: {got} (want {t['expect']})")
        self.assertEqual(wrong, [])

    def test_examples_match_their_own_intent(self):
        """Every example phrasing in intents.json (with names filled in) lands on its intent."""
        b, now = make_brain()
        fill = {"team": "Knicks", "route": "G", "bus": "B38", "station": "Classon Av", "dest": "Court Sq",
                "weekday": "saturday"}
        wrong = []
        total = 0
        for i in MATRIX["intents"]:
            for ex in i["examples"]:
                q = re.sub(r"\{(\w+)\}", lambda m: fill[m.group(1)], ex)
                b.ctx = None
                got = b.ask(q, now=now)["intents"][0]
                total += 1
                ok = got == i["id"] or (got == "sports.auto" and i["id"].startswith("sports."))
                if not ok:
                    wrong.append(f"{q!r}: {got} (want {i['id']})")
        rate = 1 - len(wrong) / total
        print(f"\n  examples matched: {total - len(wrong)}/{total} ({rate:.0%})")
        for w in wrong:
            print("   ", w)
        self.assertGreaterEqual(rate, 0.95)

    def test_followups(self):
        b, now = make_brain()
        wrong = []
        for t in MATRIX["followup_examples"]:
            b.ctx = None
            got = [b.ask(q, now=now)["intents"][0] for q in t["turns"]]
            want = [e.split(" ")[0] for e in t["expect"]]
            if got != want:
                wrong.append(f"{t['turns']}: {got} (want {want})")
        self.assertEqual(wrong, [])

    def test_two_questions_at_once(self):
        b, now = make_brain()
        for t in MATRIX["multi_intent_examples"]:
            b.ctx = None
            self.assertEqual(b.ask(t["q"], now=now)["intents"], t["expect"], t["q"])


class Answers(unittest.TestCase):
    def setUp(self):
        self.b, self.now = make_brain()

    def ask(self, q):
        return self.b.ask(q, now=self.now)["answer"]

    def test_every_intent_answers_cleanly(self):
        fill = {"team": "Knicks", "route": "G", "bus": "B38", "station": "Classon Av", "dest": "Court Sq",
                "weekday": "saturday"}
        for i in MATRIX["intents"]:
            for ex in i["examples"][:3]:
                q = re.sub(r"\{(\w+)\}", lambda m: fill[m.group(1)], ex)
                a = self.ask(q)
                self.assertTrue(a, q)
                self.assertNotIn("{", a, q)
                self.assertNotIn("Oops", a, q)
                self.assertNotIn("None", a, q)
                self.assertNotIn("the the", a.lower(), q)

    def test_tomorrow_is_tomorrow(self):
        """The old bug: tomorrow's questions were answered with today."""
        tomorrow = self.now.date() + timedelta(days=1)
        self.assertIn(tomorrow.strftime("%A"), self.ask("what day is tomorrow"))
        a = self.ask("what's the weather tomorrow")
        self.assertIn("Tomorrow", a)
        self.assertIn("46", a)   # tomorrow's high in the made-up forecast

    def test_rain_today(self):
        self.assertIn("3 PM", self.ask("will it rain"))
        self.assertIn("umbrella", self.ask("do I need an umbrella"))

    def test_rain_on_a_later_day(self):
        d = self.now.date() + timedelta(days=3)
        a = self.ask(f"will it rain on {d.strftime('%A')}")
        self.assertIn("70 percent", a)

    def test_jacket(self):
        a = self.ask("do I need a jacket")
        self.assertIn("coat", a)
        self.assertIn("umbrella", a)    # rain at 3 PM

    def test_knicks_result(self):
        self.assertEqual(self.ask("did the Knicks win"),
                         "The Knicks won 112 to 104 against the Hornets. That was last night.")

    def test_arsenal_record_in_words(self):
        a = self.ask("where's Arsenal in the table")
        self.assertIn("first in the English Premier League", a)
        self.assertIn("9 wins, 4 draws and 1 loss", a)

    def test_next_game(self):
        a = self.ask("when do the Knicks play next")
        self.assertIn("tomorrow", a)
        self.assertIn("7:30 PM", a)
        self.assertIn("Celtics", a)

    def test_not_tonight(self):
        self.assertTrue(self.ask("are the Knicks playing tonight").startswith("Not today."))

    def test_other_team_declined(self):
        self.assertIn("only follow", self.ask("did the Lakers win"))

    def test_next_train_both_ways(self):
        a = self.ask("when's the next train")
        self.assertIn("Court Square in 3 minutes", a)
        self.assertIn("Church Avenue in 8 minutes", a)

    def test_direction(self):
        a = self.ask("next G to Church Av")
        self.assertIn("Church Avenue", a)
        self.assertNotIn("Court", a)

    def test_when_to_leave(self):
        # Classon, Court Sq: trains in 3, 10, 18 min; 6 min walk + 1 buffer → the one in 10.
        a = self.ask("when should I leave")
        self.assertIn("Leave in 3 minutes", a)

    def test_leave_without_walk_times(self):
        snap = make_snapshot(self.now)
        for a in snap["arrivals"]:
            a["walkMin"] = None
        b, now = make_brain(snap, self.now)
        self.assertIn("walkMin", b.ask("when should I leave", now=now)["answer"])

    def test_bus(self):
        a = self.ask("when's the bus")
        self.assertIn("B 38 to Ridgewood is 4 minutes away", a)

    def test_planned_work(self):
        a = self.ask("is the G running this weekend")
        self.assertIn("No trains between Court Square and Bedford Nostrand Avenues", a)

    def test_followup_keeps_the_subject(self):
        self.ask("did the Knicks win")
        self.assertIn("Celtics", self.ask("when do they play next"))
        self.ask("what's the weather")
        self.assertIn("Tomorrow", self.ask("what about tomorrow"))

    def test_new_question_isnt_a_followup(self):
        self.ask("Knicks?")
        self.assertEqual(self.b.ask("what's the Knicks score", now=self.now)["intents"], ["sports.live"])
        self.ask("when's the next train")
        self.assertEqual(self.b.ask("next G to Queens", now=self.now)["intents"], ["transit.direction"])
        self.assertEqual(self.b.ask("train or bus", now=self.now)["intents"], ["transit.compare"])

    def test_leave_picks_the_train_you_can_board_first(self):
        self.ask("next G to Church Av")
        # Classon (6 min walk): trains in 8, 16 → leave in 1; Bedford (9 min): 6, 14 → later.
        self.assertIn("Leave in 1 minute to catch the G to Church Avenue from Classon Avenue", self.ask("can I make it"))

    def test_repeat(self):
        first = self.ask("what time is it")
        self.assertEqual(self.ask("say that again"), first)

    def test_unknown_goes_to_lookup(self):
        self.assertIn("looked up", self.ask("who painted the Mona Lisa"))

    def test_no_data_yet(self):
        b, now = make_brain({"arrivals": [], "sports": [], "weather": None}, self.now)
        self.assertIn("don't have the weather", b.ask("will it rain", now=now)["answer"])
        self.assertIn("don't have the scores", b.ask("did the Knicks win", now=now)["answer"])

    def test_wake_word_is_ignored(self):
        self.assertIn("degrees", self.ask("Hey BMO, what's the weather?"))
        self.assertTrue(self.ask("hey BMO"))   # just the name: a hello


class Preview(unittest.TestCase):
    """brain.preview: what voice.py's Prepare makes the sound of ahead of time."""

    def test_same_words_as_asking(self):
        for q in ["what's the weather", "what's the next G train", "when's the next Knicks game"]:
            b, now = make_brain()
            ahead = b.preview(q, now)
            self.assertTrue(ahead, q)
            self.assertEqual(ahead, b.ask(q, now)["answer"], q)

    def test_remembers_nothing(self):
        b, now = make_brain()
        b.ask("when's the next Knicks game", now)
        ctx, last = b.ctx, b.last_answer
        b.preview("what's the weather", now)
        self.assertIs(b.ctx, ctx)              # "and tomorrow?" still follows the real question
        self.assertEqual(b.last_answer, last)  # "say that again" too

    def test_never_looks_things_up(self):
        b, now = make_brain()
        self.assertIsNone(b.preview("who wrote the hobbit", now))
        self.assertIsNone(b.preview("thanks", now))

    def test_wording_holds_for_a_while(self):
        b, now = make_brain()
        self.assertEqual(len({b.ask("hey BMO", now)["answer"] for _ in range(5)}), 1)


class LookupTime(unittest.TestCase):
    """Claude then Wikipedia share one time budget (brain.LOOKUP_S)."""

    def test_a_hanging_network_gives_up_within_the_budget(self):
        import socket
        from unittest import mock
        clock = [0.0]
        timeouts = []

        def hang(req, timeout):            # every request waits its whole timeout
            timeouts.append(timeout)
            clock[0] += timeout
            raise socket.timeout("timed out")
        look = brain.Lookup({"brain": {"cloud": {"apiKey": "k", "timeout": 25}}}, log=lambda m: None)
        with mock.patch.object(brain.urllib.request, "urlopen", hang), \
                mock.patch.object(brain.time, "monotonic", lambda: clock[0]):
            self.assertEqual(look.answer("who wrote the hobbit"), "I can't reach the internet right now.")
        self.assertLessEqual(clock[0], brain.LOOKUP_S)   # was 25 + 10 = 35 s here (up to 95 s)
        self.assertEqual(timeouts[0], brain.LOOKUP_S - brain.WIKI_SPARE_S)   # Claude first, leaving time for Wikipedia


class ClockJump(unittest.TestCase):
    """The Pi boots on the time it shut down; the network sets the clock right
    a minute later (2026-12-10: the weather said "As of 1428 minutes ago")."""

    def test_jump_keeps_ages_and_refetches(self):
        import threading
        import display_server as ds
        saved, wakers = dict(ds.FETCHED), list(ds.WAKERS)
        try:
            ds.FETCHED.clear()
            ds.WAKERS.clear()
            now = time.time() * 1000
            ds.FETCHED["weather"] = int(now - 60_000)        # fetched a minute ago
            wake = threading.Event()
            ds.WAKERS.append(wake)
            ds.clock_jumped(86_400)                           # clock moves a day on
            age_min = (now + 86_400_000 - ds.FETCHED["weather"]) / 60000
            self.assertAlmostEqual(age_min, 1, places=2)
            self.assertTrue(wake.is_set())
        finally:
            ds.FETCHED.clear(); ds.FETCHED.update(saved)
            ds.WAKERS[:] = wakers


MISHEARD = json.loads((ROOT / "data" / "misheard.json").read_text())


class Misheard(unittest.TestCase):
    """What whisper really wrote on BMO (data/misheard.json): each lands where
    it was meant to, and the questions around them still do."""

    def check(self, cases, key):
        b, now = make_brain()
        wrong = []
        for c in cases:
            b.ctx = None
            r = b.ask(c[key], now=now)
            ok = expect_ok(r["intents"][0], c["expect"])
            if ok and c.get("says"):
                ok = c["says"] in r["answer"]
            if ok and c.get("looks_up"):
                ok = r["answer"] == f"(looked up: {c['looks_up']})"
            if not ok:
                wrong.append(f"{c[key]!r}: {r['intents'][0]} {r['answer'][:80]!r} (want {c['expect']} "
                             f"{c.get('says') or c.get('looks_up') or ''})")
        self.assertEqual(wrong, [])

    def test_misheard(self):
        self.check(MISHEARD["cases"], "heard")

    def test_keep_working(self):
        self.check(MISHEARD["keep_working"], "q")

    def test_says_what_it_guessed(self):
        b, now = make_brain()
        self.assertTrue(b.ask("One is the next B48.", now=now)["answer"].startswith("I think you meant the B 38."))
        self.assertFalse(b.ask("When's the next B38 bus?", now=now)["answer"].startswith("I think"))

    def test_sound_key(self):
        self.assertEqual(brain.sound_key("Arsenal")[:4], brain.sound_key("are snow"))
        self.assertNotEqual(brain.sound_key("next"), brain.sound_key("knicks"))


class Calc(unittest.TestCase):
    def test_sums(self):
        import calc
        for q, want in [("what is 5 + 5", "5 plus 5 is 10."), ("what's 12 times 3", "12 times 3 is 36."),
                        ("how much is twenty five plus seventeen", "25 plus 17 is 42."),
                        ("what is 2 + 3 * 4", "2 plus 3 times 4 is 14."),
                        ("what is 15 percent of 80", "15 percent of 80 is 12."),
                        ("what's 7 squared", "7 squared is 49."),
                        ("what is the square root of 144", "the square root of 144 is 12."),
                        ("what is 100 divided by 3", "100 divided by 3 is 33.33.")]:
            self.assertEqual(calc.calculate(q), want, q)
        self.assertIn("divide by zero", calc.calculate("what is 10 divided by 0"))
        for q in ["what is the weather", "who won the last world cup", "set a timer for 5 minutes", "5 minutes"]:
            self.assertIsNone(calc.calculate(q), q)

    def test_units(self):
        import calc
        for q, want in [("how many ounces in a cup", "There are 8 fluid ounces in a cup."),
                        ("how many feet in a mile", "There are 5280 feet in a mile."),
                        ("convert 5 miles to kilometers", "5 miles is 8.05 kilometers."),
                        ("what is 70 fahrenheit in celsius", "70 degrees Fahrenheit is 21.1 degrees Celsius.")]:
            self.assertEqual(calc.convert(q), want, q)
        self.assertIsNone(calc.convert("how many people in new york"))


class WikipediaAnswers(unittest.TestCase):
    """ask_wikipedia's choices, with Wikipedia's replies made up."""

    def lookup(self, question, title, extract):
        replies = iter([json.dumps({"query": {"search": [{"title": title}]}}).encode(),
                        json.dumps({"type": "standard", "extract": extract}).encode()])
        old = brain.fetch
        brain.fetch = lambda url, timeout=10: next(replies)
        try:
            return brain.Lookup({}, log=lambda m: None).ask_wikipedia(question)
        finally:
            brain.fetch = old

    def test_not_about_the_question(self):
        self.assertIsNone(self.lookup("the next b48", "BMW X1",
                                      "The third generation of the BMW X1 consists of the U11 and the U12."))

    def test_about_the_question(self):
        self.assertTrue(self.lookup("what is the capital of france", "Paris",
                                    "Paris is the capital and largest city of France.").startswith("Paris"))

    def test_who_won_gives_the_winner(self):
        got = self.lookup("who won the last world cup", "2022 FIFA World Cup",
                          "The 2022 FIFA World Cup was the 22nd FIFA World Cup. It took place in Qatar. "
                          "Argentina won the title after defeating France on penalties.")
        self.assertTrue(got.startswith("Argentina won"), got)


if __name__ == "__main__":
    unittest.main()
