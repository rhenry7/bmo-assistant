"""BMO's brain: a question in, the words to say out.

How it works is in docs/brain.md; the questions it knows are in
data/intents.json. In short:

  clean up → split "X and Y" → follow-up? → match an intent (rules, then
  nearest example) → fill slots (day, team, route...) → check the data →
  fill in an answer template

Facts only ever come from the board's own data (/api/state: weather, trains,
buses, ESPN) or from a lookup (Wikipedia, or Claude with web search when a key
is in config.json). Nothing here makes facts up.

Try it on a laptop against live data:
  python3 server/brain.py "will it rain tomorrow"
  python3 server/brain.py            # type questions, one per line
"""
import difflib
import json
import math
import random
import re
import threading
import time
import urllib.parse
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import calc
import timers as bmo_timers

ROOT = Path(__file__).resolve().parent.parent
INTENTS_PATH = ROOT / "data" / "intents.json"

FOLLOWUP_S = 60                # how long BMO remembers the last question
LOOKUP_S = 30                  # the most a lookup (Claude, then Wikipedia) may take, all told
WIKI_SPARE_S = 6   # of the lookup budget, kept for Wikipedia if Claude doesn't answer
WORDING_S = 600                # answers with several wordings keep one this long (see say)
PREVIEW_DOMAINS = ("weather", "transit", "sports")  # preview: answers from the board's own data
STALE_MIN = {"weather": 60, "subway": 2, "buses": 2, "sports": 5, "standings": 12 * 60}
UA = {"User-Agent": "bmo-assistant/1.0 (personal home display)"}

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]
PARTS = {"morning": (6, 12), "afternoon": (12, 17), "evening": (17, 21), "night": (21, 30)}
RAIN_CODES = set(range(51, 68)) | set(range(80, 83)) | {95, 96, 99}
SNOW_CODES = set(range(71, 78)) | {85, 86}
HOLIDAYS = {"christmas": (12, 25), "new year": (1, 1), "new year's": (1, 1), "halloween": (10, 31),
            "valentine": (2, 14), "valentine's": (2, 14), "july 4th": (7, 4), "fourth of july": (7, 4),
            "independence day": (7, 4)}

# Team names BMO doesn't follow, so "did the Lakers win" isn't answered with
# the Knicks. (Words that are also weather, like "heat" or "thunder", left out.)
OTHER_TEAMS = set("""nets liberty yankees mets giants jets rangers islanders devils nycfc lakers celtics
warriors bulls sixers 76ers cavaliers cavs bucks nuggets suns mavericks mavs clippers raptors pacers
hawks hornets pistons wizards spurs rockets grizzlies pelicans timberwolves wolves blazers chelsea
liverpool tottenham everton newcastle villa brighton fulham brentford barcelona barca madrid bayern
juventus psg dodgers cubs astros braves phillies padres mariners orioles cowboys eagles patriots
chiefs packers steelers bills 49ers niners ravens bengals bruins flyers penguins canadiens""".split())
OTHER_TEAMS |= {"red sox", "white sox", "red bulls", "man city", "man united", "manchester city",
                "manchester united", "maple leafs", "trail blazers"}

STOP = set("""a an the is are was were be been do does did i me my you your it its it's to of in on at
for and or with what's what whats how how's hows when when's whens where who who's will would can
could should shall please bmo hey hi ok okay so that this there just like gonna going get got
about any some we us our""".split())

# Spoken forms of the short names stations and stops use (Piper reads these).
SPOKEN = [(r"\bSq\b", "Square"), (r"\bAvs\b", "Avenues"), (r"\bAv\b|\bAve\b", "Avenue"),
          (r"\bSts\b", "Streets"), (r"\bSt\b", "Street"), (r"\bBlvd\b", "Boulevard"),
          (r"\bPkwy\b", "Parkway"), (r"\bHts\b", "Heights"), (r"\bBK\b|\bBklyn\b", "Brooklyn"),
          (r"\bCtr\b", "Center"), (r"&", "and"), (r"\s*/\s*", " and "), (r"[-–—]", " ")]


def spoken(name):
    for pat, word in SPOKEN:
        name = re.sub(pat, word, name or "", flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", name).strip()


def bus_spoken(route):
    """'B38' → 'B 38' (said "B thirty-eight")."""
    return re.sub(r"^([A-Za-z]+)(\d+)", r"\1 \2", route or "")


def clock(dt):
    h = dt.hour % 12 or 12
    return f"{h}{':%02d' % dt.minute if dt.minute else ''} {'AM' if dt.hour < 12 else 'PM'}"


def hhmm_spoken(s):
    """'16:31' → '4:31 PM'."""
    try:
        h, m = (int(x) for x in s.split(":"))
    except (ValueError, AttributeError):
        return s or ""
    return clock(datetime(2000, 1, 1, h, m))


def ordinal(n):
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def team_spoken(name):
    """'KNICKS' → 'the Knicks', 'ARSENAL' → 'Arsenal'."""
    n = (name or "").title()
    return f"the {n}" if n.endswith("s") and not n.endswith("ss") else n


def opp_spoken(game):
    name = game.get("oppName") or ""
    if not name:
        return " ".join(game.get("opp", ""))  # "IND" → "I N D"
    return f"the {name}" if name.endswith("s") and not name.endswith("ss") else name


def cap(s):
    return s[:1].upper() + s[1:] if s else s


def stem(w):
    for suf in ("'s", "ing", "ed", "es", "s"):
        if len(w) > 4 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def tokens(text):
    return [stem(w) for w in re.findall(r"[a-z0-9']+", text.lower()) if w not in STOP]


# ── Understanding the question ───────────────────────────────────

WAKE = re.compile(r"^\W*(?:(?:hey|hay|hi|ok|okay|yo|a)\W+)?(?:b\W*m\W*o|beemo|bemo|bimo)\b\W*", re.I)
SHORTHAND = [(r"\btmrw?\b|\btomorow\b|\btommorow\b", "tomorrow"), (r"\btonite\b", "tonight"),
             (r"\bwhats\b", "what's"), (r"\bhows\b", "how's"), (r"\bwhens\b", "when's"),
             (r"\bdont\b", "don't"), (r"\bim\b", "i'm"), (r"\btil+\b", "till"), (r"\bt shirt\b", "t-shirt"),
             (r"\b(\d+)\s*(?:a\.m\.|am)\b", r"\1 am"), (r"\b(\d+)\s*(?:p\.m\.|pm)\b", r"\1 pm")]


# Whisper's usual mishearings of a question's first words (BMO's log,
# 2026-12-17): "one is the next G train", "until next downtown bus",
# "internet B48 bus" ("when's the next B38 bus"), "who in the last are snow
# game", "that is 5 + 5", "how many days have you expressed in Christmases".
HOLIDAY_W = r"(?:christmas|halloween|new year|thanksgiving|valentine|easter|hanukkah|independence day|july 4th)"
MISHEARD = [
    (r"\bchristmases\b", "christmas"),
    (r"^(?:one|won|wan|until|and is|when the)(?:'s| is)?\s+(?:the\s+)?next\b", "when's the next"),
    # "1's and Max R Smoke Game." (when's the next Arsenal game)
    (r"^(?:1|one|won|when)(?:'s| is)\s+(?:and |the |in |a )?(?:max|next|necks|nest|nix)\b", "when's the next"),
    (r"^(?:internet|in the next|and the next)\b", "when's the next"),
    (r"^who (?:one|on|in|want|wan|win)\b(?=\s+(?:the\s+)?(?:last|next|it|that|yesterday|tonight)\b)", "who won"),
    # "We want the first World Cup." (who won the last World Cup)
    (r"^(?:we|he|so|who) (?:want|wan|went|won't|one|on)\b(?=\s+the\s+(?:last|first|next)\b)", "who won"),
    (r"^that is\b", "what is"),
    (r"^that'?s the (?:best|next)\b(?=.*\b(?:game|match|train|bus)\b)", "what's the next"),
    (rf"^how many days\b(?!\s+(?:until|till|to)\b).*?\b(?={HOLIDAY_W})", "how many days until "),
]


def clean(text):
    q = (text or "").replace("’", "'").replace("‘", "'").strip()
    q = WAKE.sub("", q)
    q = q.lower()
    q = re.sub(r"\bbmo\b[,.!?]*", " ", q)
    q = re.sub(r"\bplease\b", " ", q)
    for pat, rep in SHORTHAND:
        q = re.sub(pat, rep, q)
    for pat, rep in MISHEARD:
        q = re.sub(pat, rep, q)
    q = re.sub(r"[?!.]+$", "", q)
    q = re.sub(r"[\s,]+$", "", q)
    return re.sub(r"\s+", " ", q).strip(" ,")


def has(q, *patterns):
    return any(re.search(p, q) for p in patterns)


class Slots(dict):
    """Details pulled from a question: day, part, team, route, bus, direction..."""


def find_day(q, now):
    """('tomorrow', date) etc. Dates are worked out here, never guessed."""
    today = now.date()
    if has(q, r"\byesterday\b", r"\blast night\b"):
        return "yesterday", today - timedelta(days=1)
    if has(q, r"\btomorrow('s)?\b", r"\bin the morning\b"):
        return "tomorrow", today + timedelta(days=1)
    if has(q, r"\btonight\b", r"\bthis evening\b"):
        return "tonight", today
    if has(q, r"\b(this|the|next) weekend\b", r"\bweekend\b", r"\bsaturday and sunday\b"):
        return "weekend", today + timedelta(days=(5 - today.weekday()) % 7)
    if has(q, r"\b(this|the) week\b", r"\bnext (few|couple( of)?) days\b", r"\bweek('s|ly)?\b"):
        return "week", today
    for i, name in enumerate(WEEKDAYS):
        if re.search(rf"\b{name}('s)?\b", q):
            ahead = (i - today.weekday()) % 7
            if re.search(rf"\bnext {name}\b", q) and ahead == 0:
                ahead = 7
            return "weekday", today + timedelta(days=ahead)
    if has(q, r"\btoday('s)?\b", r"\bthis (morning|afternoon)\b", r"\blater\b"):
        return "today", today
    return None, None


def find_part(q):
    if has(q, r"\bmorning\b", r"\bbefore work\b"):
        return "morning"
    if has(q, r"\bafternoon\b", r"\blunch\b", r"\bmidday\b"):
        return "afternoon"
    if has(q, r"\bevening\b", r"\bafter work\b"):
        return "evening"
    if has(q, r"\bnight\b", r"\bovernight\b"):
        return "night"
    return None


class Places:
    """Teams, routes, stations and directions from config.json, ready to match."""

    def __init__(self, config):
        self.teams = []
        for t in config.get("sports", []):
            names = {t.get("name", "").lower(), (t.get("short") or "").lower()}
            names |= {a.lower() for a in t.get("aliases", [])}
            n = t.get("name", "").lower()
            if n.endswith("s"):
                names.add(n[:-1])          # "knick"
            self.teams.append((t.get("name", ""), {x for x in names if x}))
        self.routes = sorted({s["route"] for s in config.get("subway", [])})
        self.buses = sorted({b["route"] for b in config.get("buses", [])})
        # Direction words for each subway direction: destination names and aliases.
        self.dirs = {}
        for s in config.get("subway", []):
            words = self.dirs.setdefault(s["direction"], set())
            words |= self._place_words(s.get("dest", "")) | {a.lower() for a in s.get("aliases", [])}
        # Bus destinations ("ridgewood", "downtown brooklyn").
        self.bus_dirs = {}
        for b in config.get("buses", []):
            self.bus_dirs[b["dest"]] = self._place_words(b["dest"]) | {a.lower() for a in b.get("aliases", [])}
        self.stations = {}
        for s in config.get("subway", []):
            self.stations[s["station"]] = self._place_words(s["station"])
        for b in config.get("buses", []):
            self.stations[b["stopName"]] = self._place_words(b["stopName"])

    @staticmethod
    def _place_words(name):
        """'Court Sq' → {'court sq', 'court square', 'court'}."""
        full = spoken(name).lower()
        raw = re.sub(r"\s+", " ", re.sub(r"[-–—/&]", " ", name.lower())).strip()
        first = full.split()[0] if full else ""
        words = {full, raw}
        if first and first not in {"av", "avenue", "street", "the", "north", "south", "east", "west"}:
            words.add(first)
        return {w for w in words if w}

    def team(self, q):
        hits = []
        for name, names in self.teams:
            if any(re.search(rf"\b{re.escape(n)}\b", q) for n in names):
                hits.append(name)
        return hits

    def team_like(self, q, close=0.8):
        """A team whose name sounds like a few words of [q] ("are snow" →
        ARSENAL), for when whisper mangles it. None if nothing's [close]."""
        words = re.findall(r"[a-z0-9'-]+", q)
        best, score = None, close - 1e-9
        for i in range(len(words)):
            for n in (1, 2, 3):
                window = words[i:i + n]
                if len(window) < n or all(w in STOP for w in window) or \
                        any(w in NOT_NAMES or w in OTHER_TEAMS or re.fullmatch(SPORTS_W, w) for w in window):
                    continue
                key = sound_key(" ".join(window))
                if len(key) < 4:
                    continue
                for name, names in self.teams:
                    for alias in names:
                        r = difflib.SequenceMatcher(None, key, sound_key(alias)).ratio()
                        if r > score:
                            best, score = name, r
        return best

    def bus_like(self, q):
        """("B38", "B48"): a route of ours for one whisper got wrong, or None."""
        m = re.search(r"\b([a-z])\s*-?\s*(\d{1,3})\b", q)
        if not m:
            return None
        said = (m.group(1) + m.group(2)).upper()
        same = [b for b in self.buses if b[:1].upper() == said[:1] and b.upper() != said]
        if not same:
            return None
        return max(same, key=lambda b: difflib.SequenceMatcher(None, b.upper(), said).ratio()), said

    def other_team(self, q):
        return any(re.search(rf"\b{re.escape(t)}\b", q) for t in OTHER_TEAMS)

    def route(self, q):
        found = []
        for r in self.routes:
            rl = re.escape(r.lower())
            if len(r) == 1:
                # A one-letter line counts only next to train/line/the ("the G", "G train").
                pats = [rf"\b{rl}\s*-?\s*(train|trains|line)\b", rf"\bthe {rl}\b", rf"\bnext {rl}\b",
                        rf"^{rl}\b(?! (is|was|are))", rf"\b{rl} (to|toward|towards|going|heading|coming|running|doing)\b"]
                if r == "A":
                    pats = pats[:1]
                if any(re.search(p, q) for p in pats):
                    found.append(r)
            elif re.search(rf"\b{rl}\b", q):
                found.append(r)
        return found

    def bus(self, q):
        q2 = re.sub(r"\b([a-z]{1,2})[\s-]+(\d{1,3})\b", r"\1\2", q)   # "b 38" → "b38"
        return [b for b in self.buses if re.search(rf"\b{re.escape(b.lower())}\b", q2)]

    def direction(self, q):
        if has(q, r"\buptown\b", r"\bnorth(bound)?\b"):
            return "N"
        if has(q, r"\bdowntown\b", r"\bsouth(bound)?\b"):
            return "S"
        for d, words in self.dirs.items():
            if any(re.search(rf"\b{re.escape(w)}\b", q) for w in words):
                return d
        return None

    def bus_dest(self, q):
        for dest, words in self.bus_dirs.items():
            if any(re.search(rf"\b{re.escape(w)}\b", q) for w in words):
                return dest
        if has(q, r"\bdowntown\b"):
            return next((d for d in self.bus_dirs if "downtown" in d.lower()), None)
        return None

    def station(self, q):
        for name, words in self.stations.items():
            if any(re.search(rf"\b{re.escape(w)}\b", q) for w in words):
                return name
        return None


LETTER_SOUNDS = {"r": "ar", "s": "es", "b": "bee", "m": "em", "n": "en", "l": "el", "f": "ef", "x": "ex",
                 "g": "gee", "k": "kay", "t": "tee", "d": "dee", "p": "pee", "a": "ay", "o": "oh"}
NOT_NAMES = set("""the who what when where how is was did does do it to of in on at a an and or i you
we they he she my your our this that will can next last best first game games match night tonight today tomorrow yesterday week
weekend time they them their he she team play playing train bus the when's what's who's won win""".split())


def sound_key(text):
    """A rough key for how words sound: "are snow" and "Arsenal" → "arsn..",
    "R-S" → "ar es". Spelled letters become their names, vowels after the
    first sound are dropped, doubles collapse."""
    t = re.sub(r"\b([a-z])\b", lambda m: LETTER_SOUNDS.get(m.group(1), m.group(1)), text.lower())
    t = re.sub(r"[^a-z]", "", t)
    for a, b in (("ph", "f"), ("ck", "k"), ("c", "k"), ("q", "k"), ("x", "ks"), ("z", "s")):
        t = t.replace(a, b)
    if not t:
        return ""
    key = t[0] + re.sub(r"[aeiouyhw]", "", t[1:])
    return re.sub(r"(.)\1+", r"\1", key)


def slots_of(q, places, now):
    s = Slots()
    s["guessed"] = []   # names BMO took to mean one of ours ("B48" → the B38): said back
    s["day"], s["date"] = find_day(q, now)
    s["part"] = find_part(q)
    s["teams"] = places.team(q)
    s["routes"] = places.route(q)
    s["buses"] = places.bus(q)
    s["direction"] = places.direction(q)
    s["bus_dest"] = places.bus_dest(q)
    s["station"] = places.station(q)
    shaped = bool(re.search(SPORTS_SHAPE, q))
    if not s["teams"] and not places.other_team(q) and (shaped or re.search(SPORTS_W, q)):
        # "the next ___ game": the blank is a team, so a looser match will do
        team = places.team_like(q, close=0.6 if shaped else 0.8)
        if team:
            s["teams"] = [team]
            s["guessed"].append(team_spoken(team))
    if not s["buses"]:
        got = places.bus_like(q)
        if got and (re.search(r"\b(bus|buses|next|when'?s|coming)\b", q)):
            s["buses"] = [got[0]]
            s["guessed"].append(f"the {bus_spoken(got[0])}")
    s["other_team"] = places.other_team(q) and not s["teams"]
    return s


WEATHER_W = (r"\b(weather|temp|temperature|degrees|rain\w*|umbrella|snow\w*|sunny|sun|cloudy|clouds|forecast|"
             r"cold\w*|hot|warm\w*|chilly|freez\w*|jacket|coat|wear|dress|hoodie|sweater|gloves|hat|scarf|boots|"
             r"shorts|t-shirt|outside|windy|wind|breezy|humid|sunset|sunrise|dark|daylight|storm\w*|wet|"
             r"drizzle|showers?|feels like|wind chill|cool\w*|nice out|layers?)\b")
SPORTS_W = (r"\b(score|scores|game|games|match|play|playing|plays|played|won|win|winning|wins|lose|lost|"
            r"losing|beat|record|standings|table|playoffs|league|team|teams|schedule|channel|tv|network|"
            r"quarter|halftime|streak|opponent|sports|final|fixture|season)\b")
TRANSIT_W = (r"\b(trains?|subway|bus|buses|leave|leaving|catch|commute|delays?|delayed|service|uptown|"
             r"downtown|northbound|southbound|station|stop|mta|arriving)\b|\bmake it\b|\bhave time\b|"
             r"\bshould i run\b")


# Words that settle a topic count twice; the rest ("play", "cold", "record",
# "stop", "running") mean different things in different topics.
STRONG_W = {
    "weather": r"\b(weather|temperature|degrees|rain\w*|umbrella|snow\w*|forecast|freez\w*|storm\w*|drizzle|"
               r"showers?|wind chill|feels like)\b",
    "sports": r"\b(score|scores|game|games|match|won|beat|standings|playoffs|fixture|halftime|opponent)\b",
    "transit": r"\b(trains?|subway|bus|buses|mta|station|delays?|delayed|uptown|downtown|northbound|southbound)\b",
}
# The shape of a question settles it even when whisper slips in a word from
# another topic ("who won the last are snow game": "snow" isn't weather).
SPORTS_SHAPE = (r"\b(last|next|tonight'?s?|today'?s|tomorrow'?s|this)\b(\s+\S+){0,3}\s+(game|match)\b|"
                r"\bwhat'?s the score\b|\bwhat was the score\b|^who won\b.*\b(game|match)\b")
SHAPES = {
    "sports": SPORTS_SHAPE,
    "transit": r"\bnext\b(\s+\S+){0,3}\s+(bus|train)\b|^when'?s the next \w+ (bus|train)\b",
    "weather": r"^(will|is) it (going to |gonna )?(rain|snow|storm|be (cold|hot|warm|nice|sunny|windy|chilly))\b|"
               r"\bdo i need (a |an )?(coat|jacket|umbrella|hat|gloves|scarf)\b",
}


def domain_scores(q, s):
    sc = {"weather": 0, "sports": 0, "transit": 0}
    sc["weather"] += len(re.findall(WEATHER_W, q))
    sc["sports"] += len(re.findall(SPORTS_W, q)) + 3 * bool(s["teams"]) + 2 * bool(s["other_team"])
    sc["transit"] += len(re.findall(TRANSIT_W, q)) + 3 * bool(s["routes"] or s["buses"]) + \
        2 * bool(s["station"]) + bool(s["direction"] or s["bus_dest"])
    for d in sc:
        sc[d] += len(re.findall(STRONG_W[d], q)) + 3 * bool(re.search(SHAPES[d], q))
    if has(q, r"\b(be|looking|look) like\b") and s["day"]:
        sc["weather"] += 1                 # "what's it gonna be like Saturday"
    if has(q, r"\bwhat'?s\b.*\bdoing\b") and (s["routes"] or s["buses"]):
        sc["transit"] += 1
    if sc["weather"] and has(q, r"\bplay(ing)? outside\b"):
        sc["sports"] = 0
    return sc


# Words a sports question can have that aren't what it's about: with no team
# of ours named, any other word ("world cup", "super bowl") means it's a
# question for the lookup, not the board.
SPORTS_CONTEXT = set("""last next night tonight today tomorrow yesterday week weekend morning afternoon evening
time day days they them their he she guys we who what when where how did does do was were is are many much
who's what's when's how's go going doing up""".split()) | set(WEEKDAYS)


def other_subject(q, known=frozenset()):
    """Words of [q] that aren't sports talk BMO knows ([known]: the words of
    its own sports examples)."""
    return [w for w in re.findall(r"[a-z0-9']+", q)
            if w not in STOP and w not in SPORTS_CONTEXT and w not in known and stem(w) not in known
            and not re.fullmatch(SPORTS_W, w) and len(w) > 2]


QUESTION_START = (r"^(what|what's|who|who's|whose|where|where's|when|when's|why|how|how's|which|is|are|was|"
                  r"were|do|does|did|can|could|will|would|should|tell me|explain|define|describe|give me|"
                  r"show me|look up|search)\b")


def looks_like_question(q, said=""):
    """A real question to look up: a question word and something to look up,
    or a name ("Julius Caesar": two capitalised words in whisper's [said]).
    Not "this size, this size", "let's try to size" or "and": whisper's
    guesses at noise or half a word (2026-12-17)."""
    content = {w for w in re.findall(r"[a-z0-9]+", q) if w not in STOP and len(w) >= 3}
    if not content:
        return False
    if re.match(QUESTION_START, q):
        return True
    # a capital that doesn't start a sentence marks a name ("Julius Caesar")
    names = [w for part in re.split(r"[.!?]\s+", said or "") for w in part.split()[1:] if re.match(r"[A-Z][a-z]", w)]
    return len(content) >= 2 and bool(names)


def weather_intent(q, s):
    if has(q, r"\bsun ?set\b", r"\bsun ?rise\b", r"\bdark\b", r"\bdaylight\b", r"\bsun (come|go) (up|down)\b",
           r"\bget light\b"):
        return "weather.sun"
    if has(q, r"\bwind\w*\b", r"\bbreezy\b", r"\bfeels? like\b(?! (tomorrow|today|tonight))", r"\bwind chill\b") \
            and not has(q, r"\bfeels? like (rain|snow)"):
        return "weather.wind"
    if has(q, r"\b(warmer|colder|hotter|cooler)\b") and (
            has(q, r"\bthan\b", r"\bor\b") or (has(q, r"\bgetting\b") and s["day"] != "week")
            or (s["day"] == "tomorrow" and has(q, r"\bwill it be\b"))):
        return "weather.compare"
    if has(q, r"\bsnow\w*\b"):
        return "weather.snow"
    if has(q, r"\b(jacket|coat|wear|dress|hoodie|sweater|gloves|hat|scarf|boots|shorts|t-shirt|layers?)\b"):
        return "weather.wear"
    if has(q, r"\b(rain\w*|umbrella|wet|drizzle|showers?|storm\w*)\b"):
        return "weather.rain"
    day = s["day"]
    if day == "week":
        return "weather.week"
    if day in ("weekend", "weekday"):
        return "weather.day"
    if day == "tomorrow":
        return "weather.tomorrow"
    if day == "tonight":
        return "weather.tonight"
    if day == "today" or has(q, r"\bforecast\b", r"\bhigh\b", r"\blow\b", r"\bwill it get\b",
                             r"\bwarm up\b", r"\bhow (warm|cold|hot) will\b"):
        return "weather.today"
    return "weather.now"


def sports_intent(q, s, snap):
    if s["other_team"]:
        return "sports.other_team"
    if has(q, r"\b(channel|tv|network|stream\w*)\b", r"\bwatch\b"):
        return "sports.watch"
    if has(q, r"\b(record|standings?|table|playoffs?|ranked|rank|position)\b", r"\bin first\b",
           r"\bwhat place\b", r"\bin the league\b", r"\bhow many wins\b", r"\bfirst place\b"):
        return "sports.record"
    if has(q, r"\b(lately|streak|recently|recent)\b", r"\bin a row\b", r"\blast (five|5|few)\b",
           r"\bbeen doing\b", r"\bany good\b"):
        return "sports.form"
    if has(q, r"\bschedule\b", r"\bcoming up\b", r"\bupcoming\b", r"\bhome game\b", r"\bon the road\b",
           r"\baway game\b", r"\bhow many games\b") or (s["day"] == "week" and has(q, r"\bplay")):
        return "sports.schedule"
    if has(q, r"\b(winning|losing)\b", r"\bwho'?s up\b", r"\bis \w+ up\b", r"\bare the \w+ up\b",
           r"\bquarter\b", r"\bhalftime\b", r"\btime left\b", r"\btime is left\b", r"\bgame going\b"):
        return "sports.live"
    if has(q, r"\bwho\b", r"\bopponent\b", r"\bagainst who\b", r"\bwhat team\b") and \
            not has(q, r"\bwon\b", r"\bwin\b", r"\bwho'?s up\b") and (s["teams"] or has(q, r"\bopponent\b")):
        return "sports.opponent"
    if has(q, r"\b(did|won|lost|lose|beat|final|result)\b", r"\bhow'?d\b", r"\bhow did\b", r"\blast night\b",
           r"\byesterday\b", r"\blast game\b", r"\bwas the\b"):
        return "sports.last"
    if has(q, r"\b(next|when|tonight|today|tomorrow)\b", r"\bwhat time\b", r"\bplay(ing|s)?\b",
           r"\bhave a game\b", r"\bis there a game\b", r"\bweekend\b"):
        if not s["teams"] and has(q, r"\bany ?(one|body)?\b", r"\bgames\b", r"\bwho'?s playing\b"):
            return "sports.any"
        return "sports.next"
    if not s["teams"] and has(q, r"\bscores\b", r"\bsports\b", r"\bmy teams\b", r"\bgames\b", r"\bupdate\b"):
        return "sports.any"
    if has(q, r"\bscore\b"):
        return "sports.live"   # no game on: says so, then the last result
    if has(q, r"\bhow are\b", r"\bhow'?s\b") and s["teams"]:
        return "sports.form"
    return "sports.auto"   # just a team name: live > today > last


def transit_intent(q, s):
    if has(q, r"\bweekend\b", r"\bplanned\b", r"\bservice changes?\b") or (
            s["day"] in ("tomorrow", "weekday") and has(q, r"\brunning\b")):
        return "transit.weekend"
    if has(q, r"\b(delays?|delayed|running|service|problems?|alerts?|normal\w*|status|suspended)\b",
           r"\bmessed up\b", r"\bscrewed up\b", r"\bbroken\b"):
        return "transit.status"
    if has(q, r"\btrain or (the )?bus\b", r"\bbus or (the )?train\b", r"\bfaster\b", r"\bquickest\b",
           r"\bwhich (one )?comes first\b"):
        return "transit.compare"
    if has(q, r"\bleave\b", r"\bleaving\b", r"\bmake it\b", r"\bmake the\b", r"\bhave time\b",
           r"\bshould i run\b", r"\bcatch\b", r"\bhave to go\b"):
        return "transit.leave"
    if s["buses"] or has(q, r"\bbus(es)?\b"):
        return "transit.bus"
    if s["direction"]:
        return "transit.direction"
    if s["station"]:
        return "transit.station"
    return "transit.next"


PHRASES = [
    ("control.repeat", r"^(what|huh|pardon|sorry what|come again|say that again|repeat that|repeat|"
                       r"what did you say|say again|sorry)$"),
    ("control.cancel", r"^(never ?mind|cancel|stop|forget it|nothing|that's all|shush|be quiet|quiet|"
                       r"nevermind)$"),
    ("control.more", r"^(and )?(after that|then what|and then|what else|anything else|tell me more|"
                     r"what about the one after|the one after( that)?|and the one after|the next one)$"),
    ("chat.thanks", r"^(thanks|thank you|thank you so much|thanks a lot|cool thanks|appreciate it|nice|"
                    r"perfect|great|awesome|cool)$"),
    ("chat.identity", r"^(who are you|what are you|what's your name|are you a robot|how are you|"
                      r"how are you doing|how's it going|are you alive)$"),
    ("chat.help", r"^(what can you do|help|what can i ask( you)?|what do you know|how do i use you|"
                  r"what are your skills)$"),
    ("briefing.morning", r"^(good morning|morning|what do i need to know|give me the rundown|"
                         r"what's the rundown|rundown|what's going on today|brief me|briefing|"
                         r"anything i should know( today)?)$"),
    ("briefing.leaving", r"^(i'm heading out|heading out( the door)?|i'm leaving( now)?|leaving now|"
                         r"about to head out|anything before i go|i'm going out)$"),
    ("chat.greeting", r"^(hi|hello|hey|yo|what's up|sup|hey there|hi there|good (afternoon|evening))?$"),
]


def phrase_intent(q):
    for intent, pat in PHRASES:
        if re.match(pat, q):
            return intent
    return None


# "Set a timer": whisper also writes "said a timer", "set a time for",
# "time her", "tymer". "Timer" alone or a set-word with "time" and a length.
TIMER_W = r"\b(timers?|timer's|time ?her|time ?or|tymers?|timmers?|tiemers?|count ?down)\b"
TIMER_SET_W = (r"\b(set|sat|said|sets|setting|start|started|starting|make|put|create|begin|give me|"
               r"run|need|want)\b")
TIMER_STOP_W = (r"\b(cancel|cancell?ed|stop|end|kill|delete|remove|clear|turn off|switch off|shut off|"
                r"reset|dismiss|silence|get rid of|forget|turn it off|shut up)\b")


def timer_intent(q, running, ringing):
    """timer.set / timer.left / timer.cancel for [q], or None. [running]:
    timers are counting down; [ringing]: one is done and ringing."""
    named = re.search(TIMER_W, q)
    length = bmo_timers.parse_duration(q)
    if re.search(TIMER_STOP_W, q) and (named or (ringing and len(q.split()) <= 4) or
                                        (running and has(q, r"\b(it|that)\b") and len(q.split()) <= 4)):
        return "timer.cancel"
    if named:
        if has(q, r"\bhow (much|long)\b", r"\b(left|remaining|to go|done|up|status|check|ringing|going)\b") \
                and not (length and re.search(TIMER_SET_W, q)):
            return "timer.left"
        return "timer.set"
    if length and (has(q, r"\bremind me in\b", r"^(in )?\S+ \S+ from now$") or
                   (re.search(TIMER_SET_W, q) and re.search(r"\btime\b", q))):
        return "timer.set"
    if running and has(q, r"^how (much )?(time|long)('s| is)? (left|remaining)\b", r"^how much longer\b",
                       r"^(how much )?time left$", r"^how long left$"):
        return "timer.left"
    return None


def time_intent(q, s):
    if has(q, r"\bhow (many days|long) (until|till|to)\b", r"\bdays (until|till)\b"):
        target = s["day"] in ("weekday", "weekend") or any(h in q for h in HOLIDAYS)
        if target:
            return "time.until"
    if has(q, r"\bwhat time is it\b", r"^time$", r"\bwhat'?s the time\b", r"\bgot the time\b",
           r"\bknow what time it is\b", r"^the time$"):
        return "time.now"
    if has(q, r"\bwhat'?s the date\b", r"\bwhat day\b", r"\btoday'?s date\b", r"\bwhat month\b",
           r"\bwhat year\b", r"^date$", r"\bthe date (on|tomorrow)\b", r"\bwhat'?s the date\b"):
        return "time.date"
    return None


# ── Answering ─────────────────────────────────────────────────────

class Brain:
    """One BMO brain: remembers the last question for follow-ups."""

    def __init__(self, snapshot, config, intents_path=INTENTS_PATH, fallback=None, log=print, timers=None):
        self.snapshot = snapshot        # () → /api/state dict
        self.config = config
        self.matrix = json.loads(Path(intents_path).read_text())
        self.intents = {i["id"]: i for i in self.matrix["intents"]}
        self.places = Places(config)
        self.examples = self._expand_examples()
        self.sports_words = frozenset(w for intent, words in self.examples if intent.startswith("sports.")
                                      for w in words)
        self.fallback = fallback or Lookup(config, log=log)
        self.log = log
        self.lock = threading.Lock()
        self.timers = timers or bmo_timers.Timers()
        self.said = ""                  # the question as whisper wrote it (its capitals mark names)
        self.expecting = False          # the last answer asked something back ("For how long?")
        self.ctx_asked = False          # set by an answer that asks back
        self.ctx = None                 # the last turn (for follow-ups)
        self.last_answer = ""
        self._debug = {}

    # The answers of an intent, from data/intents.json.
    def say(self, intent, case, **vals):
        t = self.intents[intent]["answers"][case]
        if isinstance(t, list):
            # Varied, but the same wording for 10 minutes at a time: then an
            # answer BMO prepared ahead (voice.py, preview) is word for word
            # what it says when asked, and its sound is ready.
            t = random.Random(f"{intent}/{case}/{int(time.time() // WORDING_S)}").choice(t)
        return t.format(**vals)

    def _expand_examples(self):
        """intents.json examples with {team}, {route}... filled from config."""
        cfg = self.config
        fill = {
            "team": [t.get("name", "").title() for t in cfg.get("sports", [])] or ["Knicks"],
            "route": sorted({s["route"] for s in cfg.get("subway", [])}) or ["G"],
            "bus": sorted({b["route"] for b in cfg.get("buses", [])}) or ["B38"],
            "station": [s["station"] for s in cfg.get("subway", [])] or ["the station"],
            "dest": [spoken(s["dest"]) for s in cfg.get("subway", [])] or ["downtown"],
            "weekday": ["saturday", "friday"],
        }
        out = []
        for i in self.matrix["intents"]:
            for ex in i["examples"]:
                keys = re.findall(r"\{(\w+)\}", ex)
                variants = [ex]
                for k in keys:
                    variants = [v.replace("{" + k + "}", val, 1) for v in variants for val in fill.get(k, [k])]
                out += [(i["id"], set(tokens(v))) for v in variants]
        return out

    def nearest(self, q):
        """The intent of the most similar example, and how similar (0-1)."""
        qt = set(tokens(q))
        if not qt:
            return None, 0.0
        best, score = None, 0.0
        for intent, et in self.examples:
            if not et:
                continue
            sim = len(qt & et) / math.sqrt(len(qt) * len(et))
            if sim > score:
                best, score = intent, sim
        return best, score

    # ── Matching ────────────────────────────────────────────────

    def classify(self, q, now, snap):
        """(intent, slots) for one cleaned-up question."""
        s = slots_of(q, self.places, now)
        if not q:
            return "chat.greeting", s
        t = timer_intent(q, bool(self.timers.running()), bool(self.timers.ringing()))
        if t:
            return t, s
        p = phrase_intent(q)
        if p:
            return p, s
        if calc.convert(q) or calc.calculate(q):
            return "math.calc", s
        sc = domain_scores(q, s)
        top = max(sc.values())
        t = time_intent(q, s)
        # "What day is tomorrow" is about time; "what time is the Knicks game" isn't.
        if t and (top == 0 or t == "time.until"):
            return t, s
        if top > 0:
            tied = [d for d in sc if sc[d] == top]
            if len(tied) > 1:   # a tie: whatever was named wins
                tied = (["sports"] if (s["teams"] or s["other_team"]) and "sports" in tied else
                        ["transit"] if (s["routes"] or s["buses"] or s["station"]) and "transit" in tied else
                        ["weather"] if "weather" in tied else tied)
            dom = tied[0]
            if dom == "weather":
                return weather_intent(q, s), s
            if dom == "sports":
                # "who won the last World Cup": not one of ours. (With "the
                # next ___ game", one odd word is a mangled team name; two
                # are something else: "the next World Cup game".)
                other = [] if s["teams"] or s["other_team"] else other_subject(q, self.sports_words)
                if len(other) >= (2 if re.search(SPORTS_SHAPE, q) else 1):
                    return "fallback.lookup", s
                return sports_intent(q, s, snap), s
            return transit_intent(q, s), s
        intent, score = self.nearest(q)
        if intent and score >= 0.6 and not intent.startswith("fallback"):
            return intent, s
        if not looks_like_question(q, self.said):
            return "fallback.unclear", s   # "this size, this size": don't look that up
        return "fallback.lookup", s

    def followup(self, q, now, snap):
        """(intent, slots) when [q] continues the last question, else None."""
        ctx = self.ctx
        if not ctx or time.time() - ctx["at"] > FOLLOWUP_S:
            return None
        last, ls = ctx["intent"], ctx["slots"]
        dom = last.split(".")[0]
        s = slots_of(q, self.places, now)
        words = q.split()
        if has(q, r"^(the )?other (way|direction|one)$", r"^opposite (way|direction)$", r"^the other way$"):
            if dom == "transit":
                ns = Slots(ls)
                ns["direction"] = {"N": "S", "S": "N"}.get(ls.get("direction") or self._default_dir(ls), "S")
                return "transit.direction", ns
        if has(q, r"^(can|will|could) i make it$", r"^do i have time$", r"^should i (leave|run|go)( now)?$"):
            if dom == "transit":
                return "transit.leave", Slots(ls)
        lead = re.match(r"^(and|what about|how about|and what about|what about for|and for|ok and|also)\b\s*", q)
        if not lead and len(words) > 4:
            return None
        rest = q[lead.end():] if lead else q
        own_sc = domain_scores(rest, s)
        # A question with its own topic words ("what's the Knicks score",
        # "train or bus") is a new question, not a follow-up.
        if re.search(WEATHER_W, rest) or re.search(SPORTS_W, rest) or re.search(TRANSIT_W, rest):
            return None
        merged = Slots(ls)
        for k in ("day", "date", "part", "teams", "routes", "buses", "direction", "bus_dest", "station"):
            if s.get(k):
                merged[k] = s[k]
        if s.get("day") and not s.get("part"):
            merged["part"] = None
        if s.get("teams"):
            merged["other_team"] = False
        if dom == "weather" and (s["day"] or s["part"]) and not own_sc["sports"] and not own_sc["transit"]:
            if lead and last in ("weather.rain", "weather.snow", "weather.wear", "weather.compare"):
                return last, merged
            return weather_intent(rest + " weather", merged), merged
        if dom == "sports" and s["teams"] and not own_sc["weather"] and not own_sc["transit"]:
            return (last if last != "sports.other_team" else "sports.auto"), merged
        if dom == "transit" and (s["routes"] or s["buses"] or has(rest, r"\btrains?\b", r"\bbus\b")):
            if s["direction"] and not s["buses"]:
                return "transit.direction", merged
            if s["buses"] or has(rest, r"\bbus\b"):
                merged["routes"] = []
                return "transit.bus", merged
            merged["buses"] = []
            return "transit.next", merged
        if dom == "transit" and (s["direction"] or s["bus_dest"]) and lead:
            return ("transit.bus" if last == "transit.bus" else "transit.direction"), merged
        if lead and dom in ("weather", "sports", "transit") and not any(own_sc.values()):
            return None
        return None

    def _default_dir(self, s):
        return s.get("direction") or "N"

    # ── The entry points ────────────────────────────────────────

    def answer(self, question):
        """The words to say for [question]."""
        return self.ask(question)["answer"]

    def preview(self, question, now=None):
        """The answer [question] would get right now, from the board's own data
        only (weather, transit, sports; never a lookup), without remembering it
        (no follow-up, no "repeat", no log). None if it isn't one of those.
        voice.py uses it to make the sound of common answers ahead of time."""
        with self.lock:
            now = now or datetime.now()
            snap = self.snapshot() or {}
            saved = self.ctx, self.last_answer, self._debug
            self.ctx = None            # as if asked fresh
            try:
                texts = []
                for part in self.split(clean(question), now, snap):
                    intent, s = self.understand(part, now, snap)
                    if not intent or intent.split(".")[0] not in PREVIEW_DOMAINS:
                        return None
                    texts.append(self.respond(intent, s, part, now, snap))
                return " ".join(t for t in texts if t).strip() or None
            except Exception:
                return None
            finally:
                self.ctx, self.last_answer, self._debug = saved

    def last_debug(self):
        return dict(self._debug)

    def ask(self, question, now=None):
        with self.lock:
            now = now or datetime.now()
            snap = self.snapshot() or {}
            self.said = question or ""
            q = clean(question)
            parts = self.split(q, now, snap)
            answers, intents = [], []
            for part in parts:
                intent, s = self.understand(part, now, snap)
                self.ctx_asked = False
                try:
                    text = self.respond(intent, s, part, now, snap)
                except Exception as e:  # one bad answer shouldn't break BMO
                    self.log(f"brain: {intent} failed: {type(e).__name__}: {e}")
                    text = "Oops, I got mixed up. Try asking a different way?"
                if s.get("guessed") and text and intent.split(".")[0] in ("sports", "transit"):
                    text = f"I think you meant {join(s['guessed'])}. {text}"
                answers.append(text)
                intents.append(intent)
                if not intent.startswith("control.") and intent != "chat.thanks":
                    self.ctx = {"intent": intent, "slots": s, "at": time.time(), "q": part, "more": 0,
                                "asked": self.ctx_asked}
            reply = " ".join(a for a in answers if a).strip()
            # BMO asked something back: the voice listens for the answer
            # without "Hey BMO".
            self.expecting = bool(self.ctx and self.ctx.get("asked") and intents and intents[-1] == "timer.set")
            if intents and intents[-1] != "control.repeat":
                self.last_answer = reply
            self._debug = {"intents": intents, "cleaned": q}
            self.log(f"brain: {question!r} → {intents} → {reply!r}")
            return {"answer": reply, "intents": intents}

    def understand(self, q, now, snap):
        # "Set a timer" / "For how long?" / "10 minutes"
        if self.ctx and self.ctx["intent"] == "timer.set" and self.ctx.get("asked") and \
                time.time() - self.ctx["at"] <= FOLLOWUP_S and bmo_timers.parse_duration(q):
            return "timer.set", slots_of(q, self.places, now)
        if not phrase_intent(q):
            f = self.followup(q, now, snap)
            if f:
                return f
        intent, s = self.classify(q, now, snap)
        # "When do they play next?": a sports question with no team uses the last one.
        if self.ctx and time.time() - self.ctx["at"] <= FOLLOWUP_S:
            ls = self.ctx["slots"]
            if intent.startswith("sports.") and not s["teams"] and ls.get("teams") and \
                    has(q, r"\b(they|them|their|he|she)\b"):
                s["teams"] = ls["teams"]
            if intent.startswith("transit.") and not (s["routes"] or s["buses"]) and \
                    has(q, r"\b(it|that one|that train|that bus)\b"):
                s["routes"], s["buses"] = ls.get("routes", []), ls.get("buses", [])
        return intent, s

    def split(self, q, now, snap):
        """'will it rain and when's the next train' → both questions."""
        m = re.split(r",? (?:and|also|and also) (?=(?:what|when|how|will|is|are|do|does|did|can|should|who|where)\b)", q)
        if len(m) == 2 and all(len(x.split()) >= 2 for x in m):
            a, _ = self.classify(m[0], now, snap)
            b, _ = self.classify(m[1], now, snap)
            if not a.startswith(("fallback", "chat", "control")) and not b.startswith(("fallback", "chat", "control")):
                return m
        return [q]

    def respond(self, intent, s, q, now, snap):
        fn = getattr(self, "a_" + intent.replace(".", "_"), None)
        if not fn:
            return self.a_fallback_lookup(s, q, now, snap)
        return fn(s, q, now, snap)

    # ── Data checks ─────────────────────────────────────────────

    def age_min(self, snap, source):
        at = (snap.get("fetchedAt") or {}).get(source)
        return None if not at else (time.time() * 1000 - at) / 60000

    def stale_prefix(self, snap, source):
        age = self.age_min(snap, source)
        if age is not None and age > STALE_MIN.get(source, 60):
            return f"As of {round(age)} minutes ago, "
        return ""

    # ── Weather ─────────────────────────────────────────────────

    def wx(self, snap):
        return snap.get("weather")

    def day_info(self, wx, d):
        return next((x for x in wx.get("days") or [] if x["date"] == d.isoformat()), None)

    def hours(self, wx, d, start=0, end=24):
        """Hourly forecast for date [d], hours start..end (end may run past midnight)."""
        out = []
        for x in wx.get("hourly") or []:
            t = datetime.strptime(x["t"], "%Y-%m-%dT%H")
            off = (t.date() - d).days * 24 + t.hour
            if start <= off < end:
                out.append((t, x))
        return out

    def day_phrase(self, s, now):
        day, d = s.get("day"), s.get("date")
        if not d or d == now.date():
            return "tonight" if day == "tonight" else "today"
        if d == now.date() + timedelta(days=1):
            return "tomorrow"
        if d == now.date() - timedelta(days=1):
            return "yesterday"
        if 0 < (d - now.date()).days < 7:
            return f"on {d.strftime('%A')}"
        return f"on {d.strftime('%A')}, {MONTHS[d.month - 1]} {ordinal(d.day)}"

    def missing_weather(self):
        return self.say("weather.now", "missing")

    def a_weather_now(self, s, q, now, snap):
        wx = self.wx(snap)
        if not wx:
            return self.missing_weather()
        words = (wx.get("words") or "").lower()
        text = self.say("weather.now", "ok", temp=round(wx["temp"]), conditions=words) if words else \
            f"It's {round(wx['temp'])} degrees."
        fl = wx.get("feelsLike")
        if fl is not None and abs(fl - wx["temp"]) >= 5:
            text += f" It feels like {fl}."
        prefix = self.stale_prefix(snap, "weather")
        return prefix + text[0].lower() + text[1:] if prefix else text

    def rain_line(self, wx, d, now, start=0, end=24):
        """'Rain is likely around 3 PM.' / '' for one day (from now, if today)."""
        hs = self.hours(wx, d, start, end)
        if d == now.date():
            hs = [(t, x) for t, x in hs if t.hour >= now.hour or t.date() > d]
        for t, x in hs:
            if x["rain"] >= 50:
                return t, x["rain"]
        return None, max([x["rain"] for _, x in hs] or [0])

    def a_weather_today(self, s, q, now, snap):
        wx = self.wx(snap)
        if not wx:
            return self.missing_weather()
        t, chance = self.rain_line(wx, now.date(), now)
        rain = (self.say("weather.today", "rain_line_rain", rain_time=clock(t)) if t
                else self.say("weather.today", "rain_line_dry"))
        return self.say("weather.today", "ok", hi=wx["hi"], lo=wx["lo"], rain_line=rain)

    def a_weather_rain(self, s, q, now, snap):
        wx = self.wx(snap)
        if not wx:
            return self.missing_weather()
        d = s.get("date") or now.date()
        if s.get("day") in ("week", "weekend"):
            return self.a_weather_week(s, q, now, snap) if s["day"] == "week" else self.a_weather_day(s, q, now, snap)
        start, end = PARTS.get(s.get("part"), (0, 24))
        if s.get("day") == "tonight":
            start, end = 18, 30
        phrase = self.day_phrase(s, now) + (f" {s['part']}" if s.get("part") and s.get("day") not in
                                            (None, "today", "tonight") else "")
        if d == now.date() and start == 0:
            cur = (wx.get("hourly") or [{}])
            now_h = next((x for x in cur if x["t"] == now.strftime("%Y-%m-%dT%H")), None)
            if wx.get("code") in RAIN_CODES or (now_h and now_h["rain"] >= 70):
                return self.say("weather.rain", "raining_now")
        info = self.day_info(wx, d)
        if info is None:
            return self.say("weather.day", "too_far")
        hs = self.hours(wx, d, start, end)
        if hs:
            t, chance = self.rain_line(wx, d, now, start, end)
            if t:
                when = clock(t) if d == now.date() else f"{clock(t)} {self.day_phrase(s, now)}"
                return self.say("weather.rain", "rain_later", rain_time=when, chance=chance)
            if 30 <= chance < 50:
                peak = max(hs, key=lambda h: h[1]["rain"])[0]
                return self.say("weather.rain", "maybe", rain_time=clock(peak), chance=chance)
            return self.say("weather.rain", "dry", day_phrase=phrase)
        chance = info.get("rain") or 0
        if chance >= 50:
            return f"Rain is likely {phrase}, about {chance} percent."
        if chance >= 30:
            return f"There's a small chance of rain {phrase}, about {chance} percent."
        return self.say("weather.rain", "dry", day_phrase=phrase)

    def a_weather_tonight(self, s, q, now, snap):
        wx = self.wx(snap)
        if not wx:
            return self.missing_weather()
        if has(q, r"\brain\w*\b", r"\bumbrella\b"):
            return self.a_weather_rain(Slots(s, day="tonight", date=now.date()), q, now, snap)
        hs = self.hours(wx, now.date(), 18, 30)
        if not hs:
            return self.missing_weather()
        lo = min(x["temp"] for _, x in hs)
        codes = [x["code"] for _, x in hs]
        conditions = (self._words(max(set(codes), key=codes.count)) or "").lower() or "clear"
        t = next((t for t, x in hs if x["rain"] >= 50), None)
        rain = f"Rain is likely around {clock(t)}." if t else "No rain expected."
        return self.say("weather.tonight", "ok", lo=lo, conditions=conditions, rain_line=rain)

    def _words(self, code):
        names = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "cloudy", 45: "foggy", 48: "foggy",
                 51: "drizzly", 53: "drizzly", 55: "drizzly", 61: "light rain", 63: "rainy", 65: "heavy rain",
                 66: "freezing rain", 67: "freezing rain", 71: "light snow", 73: "snowy", 75: "heavy snow",
                 77: "snowy", 80: "showers", 81: "showers", 82: "heavy showers", 85: "snow showers",
                 86: "snow showers", 95: "thunderstorms", 96: "thunderstorms", 99: "thunderstorms"}
        return names.get(code, "")

    def day_sentence(self, info, phrase):
        conditions = self._words(info["code"]) or (info.get("words") or "").lower()
        chance = info.get("rain") or 0
        rain = (f" Rain is likely, about {chance} percent." if chance >= 50 else
                f" A small chance of rain, about {chance} percent." if chance >= 30 else " No rain expected.")
        return f"{cap(phrase)} will be {conditions}, with a high of {info['hi']} and a low of {info['lo']}.{rain}"

    def a_weather_tomorrow(self, s, q, now, snap):
        wx = self.wx(snap)
        if not wx:
            return self.missing_weather()
        d = now.date() + timedelta(days=1)
        info = self.day_info(wx, d)
        if not info:
            return "I can only see today's weather right now."
        if s.get("part"):
            start, end = PARTS[s["part"]]
            hs = self.hours(wx, d, start, end)
            if hs:
                temp = round(sum(x["temp"] for _, x in hs) / len(hs))
                codes = [x["code"] for _, x in hs]
                conditions = self._words(max(set(codes), key=codes.count)) or "clear"
                return self.say("weather.tomorrow", "part_of_day", part_of_day=s["part"], temp=temp,
                                conditions=conditions)
        return self.day_sentence(info, "tomorrow")

    def a_weather_day(self, s, q, now, snap):
        wx = self.wx(snap)
        if not wx:
            return self.missing_weather()
        if s.get("day") == "weekend":
            sat = s.get("date") or now.date() + timedelta(days=(5 - now.weekday()) % 7)
            a, b = self.day_info(wx, sat), self.day_info(wx, sat + timedelta(days=1))
            if not a and not b:
                return self.say("weather.day", "too_far")
            parts = []
            for info, name in ((a, "Saturday"), (b, "Sunday")):
                if info:
                    c = self._words(info["code"]) or "mixed"
                    r = f", {info['rain']} percent chance of rain" if (info.get("rain") or 0) >= 30 else ""
                    parts.append(f"{name}: {c}, high {info['hi']}{r}.")
            return " ".join(parts)
        d = s.get("date")
        if d is None:
            return self.a_weather_today(s, q, now, snap)
        if d == now.date():
            return self.a_weather_today(s, q, now, snap)
        info = self.day_info(wx, d)
        if not info:
            return self.say("weather.day", "too_far")
        return self.day_sentence(info, d.strftime("%A"))

    def a_weather_week(self, s, q, now, snap):
        wx = self.wx(snap)
        if not wx:
            return self.missing_weather()
        days = [x for x in wx.get("days") or [] if x["date"] >= now.date().isoformat()]
        if len(days) < 2:
            return "I can only see today's weather right now."
        his = [x["hi"] for x in days]
        wet = [self.day_phrase(Slots(day="weekday", date=datetime.strptime(x["date"], "%Y-%m-%d").date()), now)
               for x in days if (x.get("rain") or 0) >= 50
               and (x["date"] != now.date().isoformat() or self.rain_line(wx, now.date(), now)[0])]
        rain = (f"Rain likely {join(wet)}." if wet else self.say("weather.week", "rain_days_line_dry"))
        text = self.say("weather.week", "ok", min_hi=min(his), max_hi=max(his), rain_days_line=rain)
        if has(q, r"\bnicest\b", r"\bbest\b"):
            best = min(days, key=lambda x: ((x.get("rain") or 0) >= 50, abs(x["hi"] - 70)))
            name = datetime.strptime(best["date"], "%Y-%m-%d").strftime("%A")
            text = self.say("weather.week", "best_day", best_day=name,
                            best_conditions=self._words(best["code"]) or "nice", best_hi=best["hi"])
        elif has(q, r"\bcolder\b", r"\bwarmer\b"):
            trend = "colder" if his[-1] < his[0] - 3 else "warmer" if his[-1] > his[0] + 3 else "about the same"
            text = f"It's getting {trend} this week: highs from {his[0]} today to {his[-1]} by " \
                   f"{datetime.strptime(days[-1]['date'], '%Y-%m-%d').strftime('%A')}." \
                if trend != "about the same" else f"About the same all week, highs around {round(sum(his) / len(his))}."
        return text

    def a_weather_wear(self, s, q, now, snap):
        wx = self.wx(snap)
        if not wx:
            return self.missing_weather()
        d = s.get("date") or now.date()
        if d == now.date():
            hs = [x for t, x in self.hours(wx, d, now.hour, 22)]
            temps = [x["temp"] for x in hs] + [wx.get("feelsLike") if wx.get("feelsLike") is not None else wx["temp"]]
            temp = round(min(temps))
            phrase = ""
        else:
            hs = [x for t, x in self.hours(wx, d, 8, 22)]
            info = self.day_info(wx, d)
            if not hs and not info:
                return self.say("weather.day", "too_far")
            temp = round(min([x["temp"] for x in hs] or [info["lo"]]))
            phrase = " " + self.day_phrase(s, now)
        case = ("below_32" if temp < 32 else "32_44" if temp < 45 else "45_59" if temp < 60
                else "60_74" if temp < 75 else "75_up")
        if not phrase:
            text = self.say("weather.wear", case, temp=temp)
        else:
            advice = {"below_32": "Wear a heavy coat, gloves and a hat.", "32_44": "Wear a warm coat.",
                      "45_59": "Bring a jacket.", "60_74": "A light layer is plenty.", "75_up": "T-shirt weather!"}
            text = f"{cap(phrase.strip())} it'll get down to about {temp} degrees. {advice[case]}"
        wet = next((h for h in hs if h["rain"] >= 50), None)
        if wet:
            text += self.say("weather.wear", "add_rain", rain_time=clock(datetime.strptime(wet["t"], "%Y-%m-%dT%H")))
        if d == now.date() and (wx.get("wind") or 0) >= 15 and case != "75_up":
            text += self.say("weather.wear", "add_wind")
        return text

    def a_weather_snow(self, s, q, now, snap):
        wx = self.wx(snap)
        if not wx:
            return self.missing_weather()
        d = s.get("date") or now.date()
        phrase = self.day_phrase(s, now)
        if s.get("day") in ("week", "weekend"):
            days = [x for x in wx.get("days") or [] if x["date"] >= now.date().isoformat()]
            if s["day"] == "weekend":
                sat = s["date"]
                days = [x for x in days if x["date"] in (sat.isoformat(), (sat + timedelta(days=1)).isoformat())]
            snowy = [datetime.strptime(x["date"], "%Y-%m-%d").strftime("%A") for x in days if x["code"] in SNOW_CODES]
            return f"Snow is likely on {join(snowy)}." if snowy else \
                self.say("weather.snow", "none", day_phrase="this " + s["day"])
        if d == now.date() and wx.get("code") in SNOW_CODES:
            return self.say("weather.snow", "snowing")
        hs = self.hours(wx, d, 0, 24)
        if d == now.date():
            hs = [(t, x) for t, x in hs if t.hour >= now.hour]
        t = next((t for t, x in hs if x["code"] in SNOW_CODES), None)
        if t:
            when = clock(t) if d == now.date() else f"{clock(t)} {phrase}"
            return self.say("weather.snow", "snow_later", snow_time=when)
        if not hs:
            info = self.day_info(wx, d)
            if not info:
                return self.say("weather.day", "too_far")
            if info["code"] in SNOW_CODES:
                return f"Snow is likely {phrase}."
        return self.say("weather.snow", "none", day_phrase=phrase)

    def a_weather_sun(self, s, q, now, snap):
        wx = self.wx(snap)
        if not wx or not wx.get("sunset"):
            return self.missing_weather()
        today = self.day_info(wx, now.date()) or {}
        tomorrow = self.day_info(wx, now.date() + timedelta(days=1)) or {}
        sunset = datetime.combine(now.date(), datetime.strptime(today.get("sunset") or wx["sunset"], "%H:%M").time())
        sunrise = datetime.combine(now.date(), datetime.strptime(today.get("sunrise") or wx["sunrise"], "%H:%M").time())
        if has(q, r"\bsun ?rise\b", r"\bget light\b", r"\bcome up\b"):
            if s.get("day") == "tomorrow" or now > sunrise:
                return f"Sunrise tomorrow is at {hhmm_spoken(tomorrow.get('sunrise'))}." if tomorrow.get("sunrise") \
                    else self.say("weather.sun", "sunrise", sunrise=clock(sunrise))
            return self.say("weather.sun", "sunrise", sunrise=clock(sunrise))
        if has(q, r"\bis it dark\b", r"\bdark yet\b"):
            dark = now >= sunset or now < sunrise
            return self.say("weather.sun", "dark_yet", yes_no="Yes" if dark else "Not yet",
                            was_is="was" if now >= sunset else "is", sunset=clock(sunset))
        if has(q, r"\bdaylight\b", r"\bhow much (light|sun)\b"):
            left = sunset - now
            if left.total_seconds() <= 0:
                return f"The sun already set at {clock(sunset)}."
            hours, minutes = divmod(int(left.total_seconds() // 60), 60)
            return (f"About {minutes} minutes of daylight left." if not hours else
                    self.say("weather.sun", "daylight_left", hours=hours, minutes=minutes))
        if s.get("day") == "tomorrow" and tomorrow.get("sunset"):
            return f"Sunset tomorrow is at {hhmm_spoken(tomorrow['sunset'])}."
        if now > sunset + timedelta(minutes=30) and tomorrow.get("sunset"):
            return f"The sun set at {clock(sunset)}. Tomorrow it sets at {hhmm_spoken(tomorrow['sunset'])}."
        return self.say("weather.sun", "sunset", sunset=clock(sunset))

    def a_weather_wind(self, s, q, now, snap):
        wx = self.wx(snap)
        if not wx or wx.get("wind") is None:
            return self.missing_weather()
        if has(q, r"\bfeels like\b", r"\bwind chill\b", r"\bfeel like\b"):
            return self.say("weather.wind", "feels_like", feels_like=wx.get("feelsLike", round(wx["temp"])))
        if wx["wind"] >= 15:
            return self.say("weather.wind", "windy", wind=wx["wind"], feels_like=wx.get("feelsLike"))
        return self.say("weather.wind", "calm", wind=wx["wind"])

    def a_weather_compare(self, s, q, now, snap):
        wx = self.wx(snap)
        if not wx:
            return self.missing_weather()
        today, tomorrow, yesterday = (now.date(), now.date() + timedelta(days=1), now.date() - timedelta(days=1))
        if has(q, r"\byesterday\b"):
            a, b, na, nb = today, yesterday, "today", "yesterday"
        else:
            a, b, na, nb = tomorrow, today, "tomorrow", "today"
        ia, ib = self.day_info(wx, a), self.day_info(wx, b)
        if not ia or not ib:
            return "I don't have enough days of weather to compare."
        diff = ia["hi"] - ib["hi"]
        if abs(diff) < 3:
            return self.say("weather.compare", "same", hi=ia["hi"])
        return self.say("weather.compare", "warmer" if diff > 0 else "colder",
                        day_a=cap(na), day_b=nb, diff=abs(diff))

    # ── Sports ──────────────────────────────────────────────────

    def teams(self, snap):
        return snap.get("sports") or []

    def team_of(self, s, snap, prefer="auto"):
        """The team asked about, or the most relevant one (live > today > latest)."""
        ts = self.teams(snap)
        if s.get("teams"):
            names = [n.lower() for n in s["teams"]]
            hit = [t for t in ts if t.get("name", "").lower() in names]
            if hit:
                return hit[0]
        if not ts:
            return None
        live = [t for t in ts if t.get("live")]
        if live:
            return live[0]
        today = [t for t in ts if t.get("next") and self.when(t["next"]).date() == datetime.now().date()]
        if today and prefer != "last":
            return today[0]
        if prefer == "next":
            return min((t for t in ts if t.get("next")), key=lambda t: t["next"]["date"], default=ts[0])
        return max((t for t in ts if t.get("last")), key=lambda t: t["last"]["date"], default=ts[0])

    def when(self, game):
        """The game's start in local time."""
        return datetime.fromisoformat(game["date"].replace("Z", "+00:00")).astimezone().replace(tzinfo=None)

    def game_day(self, game, now):
        t = self.when(game)
        days = (t.date() - now.date()).days
        if days == 0:
            return "tonight" if t.hour >= 17 else "today"
        if days == 1:
            return "tomorrow"
        if days == -1:
            return "last night" if t.hour >= 17 else "yesterday"
        if 0 < days < 7:
            return f"on {t.strftime('%A')}"
        if -7 < days < 0:
            return f"on {t.strftime('%A')}"
        return f"on {MONTHS[t.month - 1]} {ordinal(t.day)}"

    def where(self, game):
        if game.get("home"):
            return " at home"
        return f" away in {game['city']}" if game.get("city") else " away"

    def result(self, team, g, now, with_when=True):
        name = team_spoken(team["name"])
        us, them = g.get("us"), g.get("them")
        try:
            u, t = int(float(us)), int(float(them))
        except (TypeError, ValueError):
            return f"{cap(name)} played {opp_spoken(g)} {self.game_day(g, now)}."
        soccer = team.get("league", "").startswith("soccer")
        num = (lambda n: "nil" if soccer and n == 0 else str(n))
        if u > t:
            text = self.say("sports.last", "won", team=team["name"].title(), us=num(u), them=num(t), opp=opp_spoken(g))
        elif u < t:
            text = self.say("sports.last", "lost", team=team["name"].title(), us=num(u), them=num(t), opp=opp_spoken(g))
        else:
            text = self.say("sports.last", "draw", team=cap(name), us=num(u), opp=opp_spoken(g))
        text = text.replace("The " + team["name"].title(), cap(name)) if not name.startswith("the ") else text
        if with_when:
            days = (now.date() - self.when(g).date()).days
            if days >= 1:
                text += self.say("sports.last", "when_suffix", when_phrase=self.game_day(g, now))
        return text

    def next_line(self, team, now):
        g = team.get("next")
        if not g:
            return self.say("sports.next", "none", team=team_spoken(team["name"]))
        name = team_spoken(team["name"])
        comp = ""
        if team.get("league", "").startswith("soccer") and g.get("comp") and "premier" not in g["comp"].lower():
            comp = f" in the {g['comp']}"
        return f"{cap(name)} play {opp_spoken(g)} {self.game_day(g, now)} at {clock(self.when(g))}{self.where(g)}{comp}."

    def no_sports(self):
        return "I don't have the scores yet. Try again in a minute."

    def a_sports_last(self, s, q, now, snap):
        team = self.team_of(s, snap, prefer="last")
        if not team:
            return self.no_sports()
        g = team.get("last")
        if not g:
            return self.say("sports.last", "no_recent", team=team_spoken(team["name"]),
                            next_phrase=self.game_day(team["next"], now) if team.get("next") else "not scheduled yet")
        if team.get("live") and not has(q, r"\blast\b", r"\byesterday\b", r"\bdid\b"):
            return self.a_sports_live(s, q, now, snap)
        return self.result(team, g, now)

    def period(self, detail):
        d = (detail or "").strip()
        m = re.match(r"^(\d+:\d+)\s*-\s*(\d)(st|nd|rd|th)\b", d) or re.match(r"^(\d+:\d+)\s*-\s*(\d)", d)
        if m:
            return f"with {m.group(1)} left in the {ordinal(int(m.group(2)))} quarter"
        m = re.match(r"^Q(\d)\s+(\d+:\d+)", d)
        if m:
            return f"with {m.group(2)} left in the {ordinal(int(m.group(1)))} quarter"
        if re.search(r"half ?time", d, re.I):
            return "at halftime"
        m = re.match(r"^(\d+)'", d)
        if m:
            return f"in the {ordinal(int(m.group(1)))} minute"
        if re.search(r"\bOT\b", d):
            return "in overtime"
        return d.lower() or "right now"

    def a_sports_live(self, s, q, now, snap):
        team = self.team_of(s, snap)
        if not team:
            return self.no_sports()
        g = team.get("live")
        name = team_spoken(team["name"])
        if not g:
            other = self.next_line(team, now) if team.get("next") and self.when(team["next"]).date() == now.date() \
                else (self.result(team, team["last"], now) if team.get("last") else self.next_line(team, now))
            return self.say("sports.live", "not_live", team=name, last_or_next_line=other).replace("The the ", "The ")\
                .replace(f"The {name}", cap(name))
        try:
            u, t = int(float(g.get("us"))), int(float(g.get("them")))
        except (TypeError, ValueError):
            return f"{cap(name)} are playing {opp_spoken(g)} right now."
        period = self.period(g.get("detail"))
        if u == t:
            return self.say("sports.live", "tied", us=u, period=period)
        case = "leading" if u > t else "trailing"
        text = self.say("sports.live", case, team=team["name"].title(), us=u, them=t, period=period)
        return text if name.startswith("the ") else text.replace("The " + team["name"].title(), cap(name))

    def a_sports_next(self, s, q, now, snap):
        team = self.team_of(s, snap, prefer="next")
        if not team:
            return self.no_sports()
        g = team.get("next")
        name = team_spoken(team["name"])
        if team.get("live"):
            return self.a_sports_live(s, q, now, snap)
        if not g:
            return self.say("sports.next", "none", team=name)
        day = self.game_day(g, now)
        asked_today = has(q, r"\btonight\b", r"\btoday\b")
        if asked_today and self.when(g).date() != now.date():
            return f"Not today. {self.next_line(team, now)}"
        if asked_today:
            return "Yes! " + self.next_line(team, now)
        if s.get("day") == "weekend":
            sat = s["date"]
            if self.when(g).date() not in (sat, sat + timedelta(days=1)):
                return f"Not this weekend. {self.next_line(team, now)}"
        return self.next_line(team, now)

    def a_sports_auto(self, s, q, now, snap):
        team = self.team_of(s, snap)
        if not team:
            return self.no_sports()
        if team.get("live"):
            return self.a_sports_live(s, q, now, snap)
        if team.get("next") and self.when(team["next"]).date() == now.date():
            return self.next_line(team, now)
        if team.get("last"):
            text = self.result(team, team["last"], now)
            if team.get("next"):
                text += " " + self.next_line(team, now).replace(cap(team_spoken(team["name"])), "Next they", 1)
            return text
        return self.next_line(team, now)

    def a_sports_opponent(self, s, q, now, snap):
        team = self.team_of(s, snap, prefer="next")
        if not team:
            return self.no_sports()
        g = team.get("live") or team.get("next")
        if not g:
            return self.say("sports.next", "none", team=team_spoken(team["name"]))
        day = "right now" if g is team.get("live") else self.game_day(g, now)
        return cap(self.say("sports.opponent", "ok", team=team["name"].title(), opp=opp_spoken(g), day_phrase=day)
                   .replace("The " + team["name"].title(), team_spoken(team["name"])))

    def a_sports_schedule(self, s, q, now, snap):
        team = self.team_of(s, snap, prefer="next")
        if not team:
            return self.no_sports()
        games = team.get("upcoming") or ([team["next"]] if team.get("next") else [])
        name = team_spoken(team["name"])
        if has(q, r"\bhome\b"):
            g = next((g for g in games if g.get("home")), None)
            return (f"The next home game is {self.game_day(g, now)} at {clock(self.when(g))} against {opp_spoken(g)}."
                    if g else f"I don't see a home game in {name}'s next few games.")
        if has(q, r"\broad\b", r"\baway\b"):
            g = next((g for g in games if not g.get("home")), None)
            return (f"The next away game is {self.game_day(g, now)} in {g.get('city') or 'away'} against {opp_spoken(g)}."
                    if g else f"I don't see an away game in {name}'s next few games.")
        week = [g for g in games if (self.when(g).date() - now.date()).days < 7]
        if not week:
            return self.next_line(team, now)
        items = [f"{self.game_day(g, now).replace('on ', '')} against {opp_spoken(g)}" for g in week[:3]]
        n = len(week)
        return f"{cap(name)} play {n} game{'s' if n > 1 else ''} in the next week: {join(items)}."

    def a_sports_form(self, s, q, now, snap):
        team = self.team_of(s, snap, prefer="last")
        if not team:
            return self.no_sports()
        games = team.get("recent") or ([team["last"]] if team.get("last") else [])
        name = team_spoken(team["name"])
        res = []
        for g in games:
            try:
                u, t = int(float(g.get("us"))), int(float(g.get("them")))
            except (TypeError, ValueError):
                continue
            res.append("W" if u > t else "L" if u < t else "D")
        if not res:
            return f"I don't have recent results for {name}."
        k = 1
        while k < len(res) and res[k] == res[0]:
            k += 1
        text = f"{cap(name)} have won {res.count('W')} of their last {len(res)}."
        if res[0] == "W" and k >= 3:
            text = f"{cap(name)} have won {k} in a row!"
        elif res[0] == "L" and k >= 3:
            text = f"{cap(name)} have lost {k} in a row."
        if team.get("record") and team.get("standing"):
            text += f" They're {self.record_words(team)}, {standing_words(team['standing'])}."
        return text

    def record_words(self, team):
        w, l, d = team.get("wins"), team.get("losses"), team.get("ties")
        if w is None:
            return team.get("record", "")
        if team.get("league", "").startswith("soccer") or d:
            return f"{plural(w, 'win')}, {plural(d or 0, 'draw')} and {plural(l, 'loss')}"
        return f"{w} and {l}"

    def a_sports_record(self, s, q, now, snap):
        team = self.team_of(s, snap, prefer="last")
        if not team:
            return self.no_sports()
        name = team_spoken(team["name"])
        if not team.get("record"):
            return f"I don't have {name}'s record yet."
        standing = standing_words(team.get("standing"))
        if has(q, r"\bplayoffs?\b"):
            return self.say("sports.record", "playoffs", team=name, standing=standing).replace("the the ", "the ")
        if team.get("league", "").startswith("soccer"):
            text = f"{cap(name)} are {standing}, with {self.record_words(team)}"
            pts = team.get("points")
            return text + (f", {pts} points." if pts is not None else ".")
        return f"{cap(name)} are {team.get('wins')} and {team.get('losses')}" + (f", {standing}." if standing else ".")

    def a_sports_any(self, s, q, now, snap):
        ts = self.teams(snap)
        if not ts:
            return self.no_sports()
        live = [t for t in ts if t.get("live")]
        today = [t for t in ts if not t.get("live") and t.get("next") and self.when(t["next"]).date() == now.date()]
        lines = [self.a_sports_live(Slots(teams=[t["name"]]), q, now, snap) for t in live]
        lines += [self.next_line(t, now) for t in today]
        if has(q, r"\b(today|tonight|on|anyone|anybody|playing)\b") and not lines:
            nxt = [self.next_line(t, now) for t in ts if t.get("next")]
            return "No games today. " + " ".join(nxt)
        rest = [t for t in ts if t not in live and t not in today and t.get("last")]
        lines += [self.result(t, t["last"], now) for t in rest]
        return " ".join(lines[:3]) or "No games for your teams right now."

    def a_sports_other_team(self, s, q, now, snap):
        names = join([team_spoken(t.get("name", "")) for t in self.config.get("sports", [])])
        if self.fallback.cloud_ready():
            return self.a_fallback_lookup(s, q, now, snap)
        return f"I only follow {names}."

    def a_sports_watch(self, s, q, now, snap):
        team = self.team_of(s, snap, prefer="next")
        if not team:
            return self.no_sports()
        g = team.get("live") or team.get("next")
        if not g:
            return self.say("sports.next", "none", team=team_spoken(team["name"]))
        if g.get("tv"):
            return f"The {team['name'].title()} game {self.game_day(g, now)} is on {g['tv']}."
        return self.say("sports.watch", "unknown")

    # ── Trains and buses ────────────────────────────────────────

    def arrivals(self, snap, kind=None):
        out = []
        now_ms = time.time() * 1000
        for a in snap.get("arrivals") or []:
            if kind and a.get("kind") != kind:
                continue
            mins = [max(0, round((t - now_ms) / 60000)) for t in a.get("times") or [] if t > now_ms - 30_000]
            out.append({**a, "mins": mins})
        return out

    def subway_for(self, s, snap):
        subs = self.arrivals(snap, "subway")
        routes = s.get("routes") or ([subs[0]["route"]] if subs else [])
        return [a for a in subs if a["route"] in routes]

    def nearest_station(self, entries):
        if not entries:
            return None
        walk = [a for a in entries if a.get("walkMin") is not None]
        return min(walk, key=lambda a: a["walkMin"])["from"] if walk else entries[0]["from"]

    def mins_text(self, mins):
        if not mins:
            return None
        first = "arriving now" if mins[0] <= 0 else f"{mins[0]} minute{'s' if mins[0] != 1 else ''}"
        return first

    def a_transit_next(self, s, q, now, snap):
        entries = self.subway_for(s, snap)
        if not entries:
            return "I don't have any trains set up."
        prefix = self.stale_prefix(snap, "subway")
        station = s.get("station") if s.get("station") in {a["from"] for a in entries} else self.nearest_station(entries)
        here = [a for a in entries if a["from"] == station]
        route = here[0]["route"]
        if not any(a["mins"] for a in here):
            return self.say("transit.next", "none", route=route)
        parts = []
        for a in here:
            dest = spoken(a["dest"])
            if not a["mins"]:
                parts.append(f"none showing to {dest}")
            elif a["mins"][0] <= 0:
                nxt = f", then {a['mins'][1]}" if len(a["mins"]) > 1 else ""
                parts.append(f"to {dest} arriving now{nxt}")
            else:
                nxt = f", then {a['mins'][1]}" if len(a["mins"]) > 1 else ""
                parts.append(f"to {dest} in {self.mins_text(a['mins'])}{nxt}")
        text = f"At {spoken(station)}: the {route} " + "; and ".join(parts) + "."
        return cap(prefix + text) if prefix else text

    def a_transit_direction(self, s, q, now, snap):
        entries = [a for a in self.subway_for(s, snap) if a.get("direction") == (s.get("direction") or "N")]
        if not entries:
            return self.a_transit_next(s, q, now, snap)
        route, dest = entries[0]["route"], spoken(entries[0]["dest"])
        with_t = [a for a in entries if a["mins"]]
        if not with_t:
            return self.say("transit.direction", "none", dest=dest, route=route)
        if s.get("station"):
            with_t = [a for a in with_t if a["from"] == s["station"]] or with_t
        if len(with_t) >= 2:
            a, b = with_t[0], with_t[1]
            return f"The next {route} to {dest}: from {spoken(a['from'])} in {self.mins_text(a['mins'])}, " \
                   f"or from {spoken(b['from'])} in {self.mins_text(b['mins'])}."
        a = with_t[0]
        if a["mins"][0] <= 0:
            nxt = f" The next one is in {a['mins'][1]}." if len(a["mins"]) > 1 else ""
            return f"A {route} to {dest} is arriving now at {spoken(a['from'])}.{nxt}"
        n2 = a["mins"][1] if len(a["mins"]) > 1 else None
        text = f"The next {route} to {dest} is in {self.mins_text(a['mins'])} from {spoken(a['from'])}"
        return text + (f", then {n2}." if n2 is not None else ".")

    def a_transit_station(self, s, q, now, snap):
        here = [a for a in self.arrivals(snap) if a["from"] == s.get("station")]
        if not here:
            return self.a_transit_next(s, q, now, snap)
        parts = [f"the {a['route'] if a['kind'] == 'subway' else bus_spoken(a['route'])} to {spoken(a['dest'])} "
                 f"{'arriving now' if a['mins'] and a['mins'][0] <= 0 else 'in ' + self.mins_text(a['mins']) if a['mins'] else 'not showing'}"
                 for a in here]
        return f"At {spoken(s['station'])}: " + "; ".join(parts) + "."

    def a_transit_bus(self, s, q, now, snap):
        buses = self.arrivals(snap, "bus")
        if s.get("buses"):
            buses = [b for b in buses if b["route"] in s["buses"]] or buses
        if not buses:
            return "I don't have any buses set up."
        if any(b.get("note") for b in buses):
            return "I need a Bus Time key in my settings to see the buses."
        if s.get("bus_dest"):
            buses = [b for b in buses if b["dest"] == s["bus_dest"]] or buses
        prefix = self.stale_prefix(snap, "buses")
        parts = []
        for b in buses[:2]:
            name = bus_spoken(b["route"])
            if not b["mins"]:
                parts.append(self.say("transit.bus", "none", bus_spoken=name).rstrip(".") + f" to {spoken(b['dest'])}.")
            elif b["mins"][0] <= 0:
                parts.append(f"The {name} to {spoken(b['dest'])} is arriving now at {spoken(b['from'])}.")
            else:
                parts.append(self.say("transit.bus", "ok", bus_spoken=name, dest=spoken(b["dest"]), n=b["mins"][0],
                                      stop=spoken(b["from"])).replace(" 1 minutes", " 1 minute"))
        text = " ".join(parts)
        return cap(prefix + text[0].lower() + text[1:]) if prefix else text

    def leave_plan(self, a, cfg_buffer):
        """(case, values) for catching [a] (one direction at one stop)."""
        walk = a["walkMin"]
        need = walk + cfg_buffer
        mins = a["mins"]
        catch = next((n for n in mins if n >= need), None)
        missed = [n for n in mins if n < need]
        run = next((n for n in missed if n >= walk * 0.7 and n >= 1), None)
        if catch is None:
            return None
        wait = catch - need
        later = [n for n in mins if n > catch]
        if run is not None:
            return "run", {"n": run, "n2": catch, "catch": run}
        if wait <= 0:
            return "leave_now", {"n": catch, "catch": catch}
        if missed:
            return "missed", {"n": missed[-1], "wait": wait, "catch": catch}
        return "leave_in", {"wait": wait, "n": catch, "later": later, "catch": catch}

    def a_transit_leave(self, s, q, now, snap):
        buffer = (self.config.get("brain") or {}).get("bufferMin", 1)
        if s.get("buses") or (has(q, r"\bbus\b") and not s.get("routes")):
            pool = self.arrivals(snap, "bus")
            if s.get("bus_dest"):
                pool = [b for b in pool if b["dest"] == s["bus_dest"]] or pool
            label = lambda a: f"the {bus_spoken(a['route'])} to {spoken(a['dest'])}"  # noqa: E731
        else:
            pool = self.subway_for(s, snap)
            d = s.get("direction")
            if d:
                pool = [a for a in pool if a.get("direction") == d] or pool
            elif pool:
                pool = [a for a in pool if a.get("direction") == pool[0].get("direction")]
            label = lambda a: f"the {a['route']} to {spoken(a['dest'])}"  # noqa: E731
        if not pool:
            return "I don't have any trains set up."
        if all(a.get("walkMin") is None for a in pool):
            return ("I don't know how long your walk to the station is yet. "
                    "Add walkMin to the stations in my settings.")
        pool = [a for a in pool if a.get("walkMin") is not None]
        best = None
        for a in pool:
            plan = self.leave_plan(a, buffer)
            if plan:
                case, v = plan
                score = v["catch"]   # the train you'd be on soonest
                if best is None or score < best[0]:
                    best = (score, a, case, v)
        if not best:
            return f"Nothing you can catch is showing for {label(pool[0])} right now."
        _, a, case, v = best
        where = f" from {spoken(a['from'])}" if len({p['from'] for p in pool}) > 1 else ""
        lab = label(a)
        if case == "leave_now":
            return f"Leave now to catch {lab}{where} in {v['n']} minutes!"
        if case == "run":
            return f"If you run, you might make {lab}{where} in {v['n']} minutes. Otherwise the next is in {v['n2']}."
        if case == "missed":
            return f"You'll miss the one in {v['n']} minute{'s' if v['n'] != 1 else ''}. " \
                   f"Leave in {v['wait']} minute{'s' if v['wait'] != 1 else ''} to catch {lab}{where} after it."
        return f"Leave in {v['wait']} minute{'s' if v['wait'] != 1 else ''} to catch {lab}{where}."

    def a_transit_compare(self, s, q, now, snap):
        trains = self.subway_for(s, snap)
        buses = self.arrivals(snap, "bus")
        if not trains or not buses:
            return self.a_transit_next(s, q, now, snap)

        def soonest(pool):
            best = None
            for a in pool:
                walk = a.get("walkMin") or 0
                n = next((m for m in a["mins"] if m >= walk), None)
                if n is not None and (best is None or n < best[0]):
                    best = (n, a)
            return best
        t, b = soonest(trains), soonest(buses)
        if not t and not b:
            return "Nothing's showing for the train or the bus right now."
        if not b:
            return f"Take the train: the {t[1]['route']} is in {t[0]} minutes. No buses showing."
        if not t:
            return f"Take the bus: the {bus_spoken(b[1]['route'])} is in {b[0]} minutes. No trains showing."
        if abs(t[0] - b[0]) <= 1:
            return self.say("transit.compare", "same", route=t[1]["route"], n=t[0],
                            bus_spoken=bus_spoken(b[1]["route"]), m=b[0])
        if t[0] < b[0]:
            return f"The train comes first. You can catch the {t[1]['route']} in {t[0]} minutes; the bus is {b[0]}."
        return f"The bus comes first. You can catch the {bus_spoken(b[1]['route'])} in {b[0]} minutes; " \
               f"the train is {t[0]}."

    def short_alert(self, text):
        text = re.sub(r"^\s*(\[[A-Z0-9]+\]\s*)+", "", text or "")     # "[G] No trains..." → "No trains..."
        text = spoken(re.sub(r"\[([A-Z0-9]+)\]", r"\1", text))
        first = re.split(r"(?<=[.!?])\s", text.strip())[0]
        return first if first.endswith((".", "!", "?")) else first + "."

    def a_transit_status(self, s, q, now, snap):
        routes = set(s.get("routes") or []) | set(s.get("buses") or [])
        alerts = [a for a in snap.get("alerts") or [] if not routes or routes & set(a.get("routes", []))]
        if alerts:
            return "Heads up: " + " ".join(self.short_alert(a["text"]) for a in alerts[:2])
        route = (s.get("routes") or s.get("buses") or [None])[0]
        subs = self.subway_for(s, snap) if not s.get("buses") else []
        name = route or (subs[0]["route"] if subs else "trains")
        if subs and not any(a["mins"] for a in subs) and self.age_min(snap, "subway") is not None:
            return self.say("transit.status", "no_trains", route=name)
        return f"No alerts for the {name}. It looks normal right now." if route or subs else \
            "No alerts for your trains or buses right now."

    def a_transit_weekend(self, s, q, now, snap):
        routes = set(s.get("routes") or []) | set(s.get("buses") or [])
        planned = [a for a in snap.get("plannedAlerts") or [] if not routes or routes & set(a.get("routes", []))]
        name = next(iter(routes), None) or "your lines"
        if s.get("day") in ("tomorrow", "weekday") and s.get("date"):
            day = s["date"]
            planned = [a for a in planned if datetime.fromtimestamp(a["start"] / 1000).date() <= day]
        if not planned:
            return f"I don't see any planned changes for the {name}." if routes else \
                "I don't see any planned service changes coming up."
        a = planned[0]
        start = datetime.fromtimestamp(a["start"] / 1000)
        when = "tonight" if start.date() == now.date() and start.hour >= 17 else \
            ("today" if start.date() == now.date() else
             "tomorrow" if start.date() == now.date() + timedelta(days=1) else start.strftime("%A"))
        return f"Starting {when} at {clock(start)}: {self.short_alert(a['text'])}"

    # ── Time ────────────────────────────────────────────────────

    def a_time_now(self, s, q, now, snap):
        return self.say("time.now", "ok", clock=clock(now))

    def a_time_date(self, s, q, now, snap):
        d = s.get("date") or now.date()
        if has(q, r"\bwhat month\b"):
            return f"It's {MONTHS[now.month - 1]}."
        if has(q, r"\bwhat year\b"):
            return f"It's {now.year}."
        if d == now.date():
            return self.say("time.date", "today", weekday=d.strftime("%A"), month=MONTHS[d.month - 1],
                            ordinal=ordinal(d.day))
        phrase = self.day_phrase(s, now).replace("on ", "")
        verb = "was" if d < now.date() else "is"
        return f"{cap(phrase)} {verb} {d.strftime('%A')}, {MONTHS[d.month - 1]} {ordinal(d.day)}." \
            if phrase in ("tomorrow", "yesterday") else \
            f"{cap(phrase.split(',')[0])} is {MONTHS[d.month - 1]} {ordinal(d.day)}."

    def a_time_until(self, s, q, now, snap):
        today = now.date()
        target, name = None, None
        for h, (m, d) in HOLIDAYS.items():
            if h in q:
                target = date(today.year, m, d)
                if target < today:
                    target = date(today.year + 1, m, d)
                name = {"new year": "New Year's", "new year's": "New Year's", "july 4th": "the Fourth of July",
                        "fourth of july": "the Fourth of July", "independence day": "the Fourth of July",
                        "valentine": "Valentine's Day", "valentine's": "Valentine's Day"}.get(h, h.title())
                break
        if target is None and s.get("date"):
            target = s["date"]
            name = "the weekend" if s.get("day") == "weekend" else target.strftime("%A")
        if target is None:
            return self.a_fallback_lookup(s, q, now, snap)
        n = (target - today).days
        if n == 0:
            return self.say("time.until", "today", target=cap(name))
        return f"{n} day{'s' if n != 1 else ''} until {name}."

    def a_math_calc(self, s, q, now, snap):
        return calc.convert(q) or calc.calculate(q) or self.a_fallback_lookup(s, q, now, snap)

    def a_fallback_unclear(self, s, q, now, snap):
        return random.choice(["Sorry, I didn't catch that. Can you say it again?",
                              "Hmm, I didn't quite hear that. Try again?"])

    # ── Briefings, chat and control ─────────────────────────────

    def a_briefing_morning(self, s, q, now, snap):
        hello = "Good morning!" if now.hour < 12 else "Hi!"
        parts = [hello]
        wx = self.wx(snap)
        if wx:
            t, _ = self.rain_line(wx, now.date(), now)
            rain = f" Rain is likely around {clock(t)}." if t else ""
            parts.append(f"It's {round(wx['temp'])} degrees, with a high of {wx['hi']}.{rain}")
        subs = self.subway_for(Slots(), snap)
        if subs and any(a["mins"] for a in subs):
            a = next(a for a in subs if a["mins"])
            parts.append(f"The next {a['route']} to {spoken(a['dest'])} is in {self.mins_text(a['mins'])}.")
        for t in self.teams(snap):
            if t.get("live"):
                parts.append(self.a_sports_live(Slots(teams=[t["name"]]), q, now, snap))
            elif t.get("next") and self.when(t["next"]).date() == now.date():
                parts.append(self.next_line(t, now))
            elif t.get("last") and (now.date() - self.when(t["last"]).date()).days <= 1:
                parts.append(self.result(t, t["last"], now))
        return " ".join(parts[:5])

    def a_briefing_leaving(self, s, q, now, snap):
        leave = self.a_transit_leave(Slots(), q, now, snap)
        wear = self.a_weather_wear(Slots(), q, now, snap) if self.wx(snap) else ""
        return f"{leave} {wear}".strip()

    def a_chat_greeting(self, s, q, now, snap):
        return self.say("chat.greeting", "ok")

    def a_chat_thanks(self, s, q, now, snap):
        return self.say("chat.thanks", "ok")

    def a_chat_identity(self, s, q, now, snap):
        return self.say("chat.identity", "how" if has(q, r"\bhow\b") else "who")

    def a_chat_help(self, s, q, now, snap):
        names = join([team_spoken(t.get("name", "")) for t in self.config.get("sports", [])]) or "your teams"
        return self.say("chat.help", "ok", team_list=names)

    def a_control_repeat(self, s, q, now, snap):
        return self.last_answer or self.say("control.repeat", "none")

    def a_control_cancel(self, s, q, now, snap):
        self.ctx = None
        self.timers.stop_ringing()
        return self.say("control.cancel", "ok")

    # ── Timers ──────────────────────────────────────────────────

    def a_timer_set(self, s, q, now, snap):
        seconds = bmo_timers.parse_duration(q)
        if not seconds:
            self.ctx_asked = True
            return self.say("timer.set", "ask")
        t = self.timers.set(seconds, hold=True)   # counts from when BMO's said so
        if not t:
            return self.say("timer.set", "full", n=bmo_timers.MAX_TIMERS)
        name = bmo_timers.label(t["seconds"])
        return self.say("timer.set", "ok", name=name[0].upper() + name[1:], length=bmo_timers.spoken(t["seconds"]))

    def a_timer_left(self, s, q, now, snap):
        running = self.timers.running()
        if not running:
            if self.timers.ringing():
                return "It's done!"
            return self.say("timer.left", "none")
        if len(running) == 1:
            left = bmo_timers.left_spoken(self.timers.left(running[0]))
            return self.say("timer.left", "one", left=left[0].upper() + left[1:])
        parts = [f"the {t_label} timer has {bmo_timers.left_spoken(self.timers.left(t))} left"
                 for t, t_label in ((t, bmo_timers.label(t["seconds"])) for t in running)]
        text = ", ".join(parts[:-1]) + " and " + parts[-1]
        return self.say("timer.left", "many", list=text[0].upper() + text[1:])

    def a_timer_cancel(self, s, q, now, snap):
        if self.timers.stop_ringing() and not re.search(TIMER_W, q):
            return self.say("timer.cancel", "stopped")
        seconds = bmo_timers.parse_duration(q)
        n = self.timers.cancel(seconds) if seconds else 0
        if not n:
            n = self.timers.cancel()
        if not n:
            return self.say("timer.cancel", "none")
        return self.say("timer.cancel", "ok") if n == 1 else self.say("timer.cancel", "many", n=n)

    def a_control_more(self, s, q, now, snap):
        ctx = self.ctx
        if not ctx or time.time() - ctx["at"] > FOLLOWUP_S:
            return "More about what?"
        intent, ls = ctx["intent"], ctx["slots"]
        ctx["more"] += 1
        k = ctx["more"]
        if intent.startswith("transit."):
            pool = [a for a in (self.arrivals(snap, "bus") if intent == "transit.bus" else self.subway_for(ls, snap))
                    if a["mins"]]
            if ls.get("direction"):
                pool = [a for a in pool if a.get("direction") == ls["direction"]] or pool
            if not pool:
                return "Nothing else is showing."
            a = pool[0]
            if len(a["mins"]) > k:
                name = a["route"] if a["kind"] == "subway" else bus_spoken(a["route"])
                return f"After that, a {name} to {spoken(a['dest'])} in {a['mins'][k]} minutes."
            return "That's all that's showing for now."
        if intent.startswith("sports."):
            team = self.team_of(ls, snap)
            games = (team or {}).get("upcoming") or []
            if len(games) > k:
                g = games[k]
                return f"After that, {opp_spoken(g)} {self.game_day(g, now)} at {clock(self.when(g))}."
            return "That's all the games I can see."
        if intent.startswith("weather."):
            d = (ls.get("date") or now.date()) + timedelta(days=k)
            info = self.day_info(self.wx(snap) or {}, d)
            if info:
                return self.day_sentence(info, self.day_phrase(Slots(day="weekday", date=d), now).replace("on ", ""))
            return "That's as far ahead as I can see."
        return "That's all I've got!"

    def a_fallback_lookup(self, s, q, now, snap):
        return self.fallback.answer(q) or self.say("fallback.lookup", "unknown")


def plural(n, word):
    return f"{n} {word}" if n == 1 else f"{n} {word}es" if word.endswith("s") else f"{n} {word}s"


def standing_words(text):
    """'3rd in Atlantic Division' → 'third in the Atlantic Division'."""
    words = {"1st": "first", "2nd": "second", "3rd": "third", "4th": "fourth", "5th": "fifth", "6th": "sixth",
             "7th": "seventh", "8th": "eighth", "9th": "ninth", "10th": "tenth"}
    m = re.match(r"^(\d+(?:st|nd|rd|th))\s+in\s+(.*)$", text or "")
    if not m:
        return (text or "")[:1].lower() + (text or "")[1:]
    where = m.group(2)
    return f"{words.get(m.group(1), m.group(1))} in {'' if where.lower().startswith('the ') else 'the '}{where}"


def join(items):
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


# ── Questions BMO can't answer from its own data ────────────────

class Lookup:
    """Claude with web search (when config.json has brain.cloud.apiKey), else
    Wikipedia's first sentence. None when neither has an answer."""

    def __init__(self, config, log=print):
        self.cfg = (config.get("brain") or {})
        self.cloud = self.cfg.get("cloud") or {}
        self.log = log

    def cloud_ready(self):
        return bool(self.cloud.get("apiKey")) and self.cloud.get("enabled", True)

    def answer(self, question):
        offline = False
        # One budget for the whole lookup: each Claude request (and its
        # continuations) and the two Wikipedia requests get what's left, so
        # BMO never "thinks" for minutes on a bad connection (was up to
        # 3 x 25 s + 2 x 10 s).
        end = time.monotonic() + self.cfg.get("lookupS", LOOKUP_S)
        left = lambda: end - time.monotonic()  # noqa: E731
        if self.cloud_ready():
            # keep a few seconds for Wikipedia in case Claude doesn't answer
            spare = WIKI_SPARE_S if self.cfg.get("wikipedia", True) else 0
            try:
                text = self.ask_claude(question, lambda: left() - spare)
                if text:
                    return text
            except OSError as e:
                offline = isinstance(e, urllib.error.URLError) and not isinstance(e, urllib.error.HTTPError)
                self.log(f"brain: cloud failed: {e}")
            except Exception as e:  # noqa: BLE001 - any failure falls back to Wikipedia
                self.log(f"brain: cloud failed: {e}")
        if self.cfg.get("wikipedia", True) and left() >= 1:
            try:
                text = self.ask_wikipedia(question, left)
                if text:
                    return text
            except urllib.error.HTTPError as e:
                self.log(f"brain: wikipedia failed: {e}")
            except OSError as e:
                self.log(f"brain: wikipedia failed: {e}")
                offline = True
        if left() < 1:
            self.log("brain: lookup ran out of time")
        return "I can't reach the internet right now." if offline else None

    # Claude over plain HTTPS: the Pi's Python (3.9, 32-bit) can't run the
    # current Anthropic SDK, and this is one request.
    def ask_claude(self, question, left=lambda: LOOKUP_S):
        now = datetime.now()
        body = {
            "model": self.cloud.get("model", "claude-haiku-5-5"),
            "max_tokens": 2000,
            "system": ("You are BMO, a friendly little robot on a kitchen display in New York. Your answer is "
                       "read aloud, so reply in one or two short spoken sentences: no lists, no markdown, no "
                       "links, no sources. If you aren't sure, say you don't know. "
                       f"Today is {now.strftime('%A, %B')} {now.day}, {now.year}."),
            "messages": [{"role": "user", "content": question}],
            "output_config": {"effort": self.cloud.get("effort", "low")},
        }
        if self.cloud.get("webSearch", True):
            body["tools"] = [{"type": self.cloud.get("webSearchTool", "web_search_20250305"), "name": "web_search",
                              "max_uses": 2,
                              "user_location": {"type": "approximate", "city": "New York", "region": "New York",
                                                "country": "US", "timezone": "America/New_York"}}]
        headers = {"content-type": "application/json", "x-api-key": self.cloud["apiKey"],
                   "anthropic-version": "2026-10-21"}
        def spoken(content):
            text = " ".join(b.get("text", "") for b in content if b.get("type") == "text")
            text = re.sub(r"[*_#`]+", "", text)
            return re.sub(r"\s+", " ", text).strip() or None

        for _ in range(3):   # a long web search can pause; send it back to continue
            if left() < 1:
                break
            req = urllib.request.Request("https://api.anthropic.com/v1/messages",
                                         data=json.dumps(body).encode(), headers=headers)
            with urllib.request.urlopen(req, timeout=min(self.cloud.get("timeout", 25), left())) as r:
                msg = json.loads(r.read())
            if msg.get("stop_reason") == "pause_turn":
                body["messages"] = body["messages"][:1] + [{"role": "assistant", "content": msg["content"]}]
                continue
            if msg.get("stop_reason") == "refusal":
                return None
            return spoken(msg.get("content", []))
        # A paused search's text so far is only "let me look that up", not an
        # answer: say nothing rather than that.
        return None

    def ask_wikipedia(self, question, left=lambda: LOOKUP_S):
        q = clean(question)
        topic = re.sub(r"^(tell me about|who (won|wins|win)( the)?|who (is|was|were|are)|what (is|was|are|were)( a| an| the)?|what's( a| an)?|"
                       r"where (is|was)|when (is|was|were|did)|how (tall|big|far|old|long|high|deep) (is|was|are)|"
                       r"do you know( about)?|explain|define)\s+", "", q)
        topic = re.sub(r"\b(built|made|born|founded|invented|discovered|created|written|from|located)\b$", "", topic).strip()
        search = urllib.parse.urlencode({"action": "query", "list": "search", "srsearch": topic or q,
                                         "srlimit": 1, "format": "json", "utf8": 1})
        hits = json.loads(fetch(f"https://en.wikipedia.org/w/api.php?{search}",
                                timeout=max(0.5, min(10, left()))))["query"]["search"]
        if not hits:
            return None
        title = hits[0]["title"]
        page = json.loads(fetch("https://en.wikipedia.org/api/rest_v1/page/summary/" +
                                urllib.parse.quote(title.replace(" ", "_")), timeout=max(0.5, min(10, left()))))
        if page.get("type") == "disambiguation":
            return None
        extract = page.get("extract") or ""
        extract = re.sub(r"\s*\([^()]*(?:/|listen|pronounced|lit\.|;)[^()]*\)", "", extract)
        sentences = [x.strip() for x in re.split(r"(?<=[.!?])\s+(?=[A-Z])", extract) if x.strip()]
        if not sentences:
            return None
        # The article has to be about something the question named: "the next
        # B48" found the BMW X1, "this size" grain size (2026-12-17).
        if not (topic_words(topic or q) & topic_words(title + " " + " ".join(sentences[:2]))):
            self.log(f"brain: wikipedia's {title!r} isn't about {q!r}")
            return None
        pick = sentences[0]
        if re.match(r"^who (won|wins|win)\b", q):
            pick = next((x for x in sentences if re.search(r"\b(won|win|winners?|champions?|defeat\w*|beat|title)\b",
                                                           x)), pick)
        if q.startswith("when"):
            pick = next((x for x in sentences[:5] if re.search(r"\b1\d{3}\b|\b20\d{2}\b", x)), pick)
        elif re.match(r"^how (tall|big|far|old|long|high|deep|many|much)", q):
            pick = next((x for x in sentences[:5] if re.search(r"\d", x)), pick)
        pick = pick.replace("–", " to ")
        return pick if len(pick) < 400 else pick[:400].rsplit(" ", 1)[0] + "."


def topic_words(text):
    """The words that say what [text] is about (no numbers alone: "5 + 5"
    isn't about GPT-5.5)."""
    return {stem(w) for w in re.findall(r"[a-z0-9]+", text.lower())
            if w not in STOP and not w.isdigit() and (len(w) >= 3 or re.search(r"\d", w))}


def fetch(url, timeout=10):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def main():
    """Ask BMO from the command line, against live data fetched once."""
    import sys
    import display_server as ds
    state = ds.State()
    for name, fn in (("subway", state.fetch_subway), ("buses", state.fetch_buses), ("alerts", state.fetch_alerts),
                     ("weather", state.fetch_weather), ("sports", state.fetch_sports),
                     ("standings", state.fetch_standings)):
        try:
            fn()
            ds.FETCHED[name] = int(time.time() * 1000)
        except Exception as e:  # noqa: BLE001
            print(f"({name} failed: {e})")
    bmo = Brain(state.snapshot, ds.CONFIG, log=lambda m: None)
    questions = sys.argv[1:] and [" ".join(sys.argv[1:])]
    if questions:
        r = bmo.ask(questions[0])
        print(f"[{', '.join(r['intents'])}] {r['answer']}")
        return
    print("Ask BMO (Ctrl-D to stop):")
    for line in sys.stdin:
        if line.strip():
            r = bmo.ask(line)
            print(f"[{', '.join(r['intents'])}] {r['answer']}")


if __name__ == "__main__":
    main()
