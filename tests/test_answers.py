"""Tests for BMO's spoken answers (server/answers.py)."""
import sys
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))
import answers  # noqa: E402

NOW = datetime(2026, 11, 24, 17, 5)
MS = time.time() * 1000


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


SNAP = {
    "weather": {"temp": 53.6, "words": "Partly cloudy", "hi": 58, "lo": 47, "rainAt": "3PM"},
    "arrivals": [
        {"kind": "subway", "route": "G", "dest": "Court Sq", "from": "Classon Av",
         "times": [MS + 4.2 * 60_000, MS + 12.5 * 60_000]},
        {"kind": "subway", "route": "G", "dest": "Church Av", "from": "Classon Av", "times": [MS + 20_000]},
        {"kind": "bus", "route": "B38", "dest": "Ridgewood", "from": "Lafayette", "times": [MS + 7.5 * 60_000]},
    ],
    "sports": [
        {"name": "KNICKS", "short": "NYK", "live": None,
         "last": {"opp": "CLE", "oppName": "Cavaliers", "us": "109", "them": "97", "date": iso(NOW.astimezone() - timedelta(days=1))},
         "next": {"opp": "MIL", "home": True, "date": iso(NOW.astimezone().replace(hour=19, minute=30))}},
        {"name": "ARSENAL", "short": "ARS",
         "live": {"opp": "NEW", "us": "1", "them": "0", "detail": "62'"}, "last": None, "next": None},
    ],
}


def ask(q):
    return answers.answer(q, SNAP, {}, now=NOW)


class Answers(unittest.TestCase):
    def test_weather(self):
        self.assertEqual(ask("What's the weather?"),
                         "It's 54 degrees and partly cloudy. Today's high is 58 and the low is 47. "
                         "Rain is likely around 3 PM, so bring an umbrella.")

    def test_rain_only(self):
        self.assertEqual(ask("Do I need an umbrella?"), "Rain is likely around 3 PM, so bring an umbrella.")

    def test_no_weather_yet(self):
        self.assertIn("don't have the weather", answers.answer("weather?", {}, {}, now=NOW))

    def test_named_train(self):
        a = ask("When is the next G train?")
        self.assertEqual(a, "The next G train to Court Square is in 4 minutes, then 12. "
                            "The next G train to Church Avenue is now.")

    def test_bus(self):
        self.assertEqual(ask("When's the B38?"), "The next B 38 bus to Ridgewood is in 7 minutes.")
        self.assertIn("Ridgewood", ask("when is my bus"))
        self.assertNotIn("train", ask("when is my bus"))

    def test_several_stations_one_direction(self):
        arr = [{"kind": "subway", "route": "G", "dest": "Court Sq", "from": "Classon Av", "times": [MS + 6.5 * 60_000]},
               {"kind": "subway", "route": "G", "dest": "Court Sq", "from": "Bedford–Nostrand Avs", "times": [MS]}]
        self.assertEqual(answers.transit(arr, ["G"], now_ms=MS),
                         "The next G train to Court Square is now from Bedford Nostrand Avenues, "
                         "and in 6 minutes from Classon Avenue.")

    def test_spoken_stop_names(self):
        self.assertEqual(answers.spoken("Lafayette Av / Franklin Av"), "Lafayette Avenue and Franklin Avenue")

    def test_single_letter_needs_train(self):
        # "a" in a sentence is not the A train.
        self.assertIsNone(answers._routes_asked("is it a good day", [{"route": "A"}]) or None)
        self.assertEqual(answers._routes_asked("when's the A train", [{"route": "A"}]), ["A"])

    def test_team_last_and_next(self):
        self.assertEqual(ask("How did the Knicks do?"),
                         "The Knicks beat the Cavaliers 109 to 97 yesterday. Next is against M I L tonight at 7:30 PM.")

    def test_result_from_earlier_today(self):
        game = {"opp": "DOR", "oppName": "Dortmund", "us": "1", "them": "1",
                "date": iso(NOW.astimezone().replace(hour=15, minute=0))}
        snap = {"sports": [{"name": "ARSENAL", "live": None, "last": game, "next": None}]}
        self.assertEqual(answers.answer("how did arsenal do", snap, {}, now=NOW),
                         "Arsenal drew with Dortmund 1 to 1 earlier today.")

    def test_live_game(self):
        self.assertEqual(ask("What's the Arsenal score?"), "Arsenal is up 1 to 0 against N E W, 62'.")

    def test_time_and_date(self):
        self.assertEqual(ask("What time is it?"), "It's 5:05 PM.")
        self.assertEqual(ask("What's the date today?"), "Today is Tuesday, November 24.")

    def test_hello(self):
        self.assertIn("I'm BMO", ask("hello"))

    def test_unknown_goes_to_the_model(self):
        self.assertIsNone(ask("Who wrote The Jungle Book?"))


if __name__ == "__main__":
    unittest.main()
