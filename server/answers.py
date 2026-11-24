"""BMO's answers from what the board already knows: weather, trains and
buses, scores, the time and date. Written to be spoken (no symbols or
abbreviations BMO would read out oddly).

answer(question, snapshot, config) returns the words to say, or None when
it's not one of these (general questions go to the language model, next).
"""
import re
import time
from datetime import datetime

WEATHER_WORDS = {"weather", "temperature", "rain", "raining", "umbrella", "cold", "hot", "warm", "outside",
                 "forecast", "snow", "snowing", "sunny", "degrees", "jacket", "coat", "wear"}
RAIN_WORDS = {"rain", "raining", "umbrella", "wet"}
SPORTS_WORDS = {"score", "scores", "game", "games", "match", "play", "playing", "won", "win", "lost", "lose"}
TRANSIT_WORDS = {"train", "trains", "subway", "bus", "buses", "commute", "leave", "arrive", "arriving"}
TIME_WORDS = {"time"}
DATE_WORDS = {"date", "day", "today's"}
HELLO_WORDS = {"hello", "hi", "hey", "how are you", "who are you"}

# Spoken forms of the short names stations and stops use.
SPOKEN = [(r"\bSq\b", "Square"), (r"\bAv\b|\bAve\b", "Avenue"), (r"\bSt\b", "Street"),
          (r"\bBlvd\b", "Boulevard"), (r"\bPkwy\b", "Parkway"), (r"\bHts\b", "Heights"),
          (r"\bAvs\b", "Avenues"), (r"\bSts\b", "Streets"),
          (r"\bBK\b|\bBklyn\b", "Brooklyn"), (r"\bCtr\b", "Center"), (r"&", "and"),
          (r"\s*/\s*", " and "), (r"[-–—]", " ")]


def spoken(name):
    for pat, word in SPOKEN:
        name = re.sub(pat, word, name, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", name).strip()


def letters(abbr):
    """'MIL' → 'M I L', so it's read out as letters."""
    return " ".join(abbr) if abbr.isupper() and len(abbr) <= 4 else abbr


def opponent(game):
    """'the Pacers' when ESPN gave a name, else the letters ('I N D')."""
    name = game.get("oppName") or ""
    if not name:
        return letters(game.get("opp", ""))
    return f"the {name}" if name.endswith("s") else name


def bus_name(route):
    """'B38' → 'B 38' (said "B thirty-eight")."""
    return re.sub(r"^([A-Za-z]+)(\d+)", r"\1 \2", route)


def words_in(q):
    return set(re.findall(r"[a-z0-9']+", q.lower()))


def clock(dt):
    h = dt.hour % 12 or 12
    m = f":{dt.minute:02d}" if dt.minute else ""
    return f"{h}{m} {'AM' if dt.hour < 12 else 'PM'}"


def answer(question, snap, config, now=None):
    now = now or datetime.now()
    q = question.strip().lower()
    w = words_in(q)
    teams = snap.get("sports") or []
    team_hits = [t for t in teams if t.get("name", "").lower() in q or
                 (t.get("short") or "").lower() in w]
    routes = _routes_asked(question, snap.get("arrivals") or [])

    if team_hits or (w & SPORTS_WORDS and teams):
        return sports(team_hits or teams, now)
    if w & WEATHER_WORDS:
        return weather(snap.get("weather"), rain_only=bool(w & RAIN_WORDS) and "weather" not in w)
    if routes or w & TRANSIT_WORDS:
        return transit(snap.get("arrivals") or [], routes, bus_only="bus" in q and not routes)
    if "time" in w and not w & {"times"}:
        return f"It's {clock(now)}."
    if w & DATE_WORDS and re.search(r"\b(what|which)", q):
        return f"Today is {now.strftime('%A, %B')} {now.day}."
    if re.search(r"\b(hello|how are you|who are you)\b", q) or q in {"hi", "hey"}:
        return "Hi! I'm BMO. Ask me about the weather, the trains, or the game!"
    return None


# ── Weather ──────────────────────────────────────────────────────

def weather(wx, rain_only=False):
    if not wx:
        return "I don't have the weather yet. Try again in a minute."
    rain_at = wx.get("rainAt")
    if rain_at == "now":
        rain = "It's raining right now, so bring an umbrella."
    elif rain_at:
        rain = f"Rain is likely around {rain_at[:-2]} {rain_at[-2:]}, so bring an umbrella."
    else:
        rain = "No rain expected today."
    if rain_only:
        return rain
    words = (wx.get("words") or "").lower()
    now = f"It's {round(wx['temp'])} degrees" + (f" and {words}" if words else "") + "."
    hilo = f" Today's high is {wx['hi']} and the low is {wx['lo']}." if wx.get("hi") is not None else ""
    return f"{now}{hilo} {rain}"


# ── Trains and buses ─────────────────────────────────────────────

def _routes_asked(question, arrivals):
    """Routes named in the question: 'G train', 'the L', 'B38'."""
    found = []
    for a in arrivals:
        r = str(a.get("route", ""))
        if not r or r in found:
            continue
        if len(r) == 1:
            # One letter is only a route next to "train"/"line"/"the" ("G train", "the G").
            pat = rf"(\bthe {re.escape(r)}\b|\b{re.escape(r)}\s*(train|line|trains)\b)"
            if re.search(pat, question, re.IGNORECASE) and (r != "A" or re.search(r"\bA\s*train", question, re.I)):
                found.append(r)
        elif re.search(rf"\b{re.escape(r)}\b", question, re.IGNORECASE):
            found.append(r)
    return found


def _mins(times, now_ms):
    return sorted(max(0, int((t - now_ms) // 60_000)) for t in times if t > now_ms - 30_000)


def _when(mins):
    first = "now" if mins[0] == 0 else f"in {mins[0]} minute{'s' if mins[0] != 1 else ''}"
    return first + (f", then {mins[1]}" if len(mins) > 1 else "")


def transit(arrivals, routes, bus_only=False, now_ms=None):
    now_ms = now_ms or time.time() * 1000
    rows = [a for a in arrivals if not routes or a.get("route") in routes]
    if bus_only:
        rows = [a for a in rows if a.get("kind") == "bus"]
    if not rows:
        return "I don't have any trains or buses for that."
    # One sentence per direction ("G trains to Court Square"), with each
    # station's next one when there are several stations.
    groups = {}
    for a in rows:
        groups.setdefault((a.get("kind"), a.get("route"), a.get("dest")), []).append(a)
    lines = []
    for (kind, route, dest), stops in list(groups.items())[:4]:
        name = f"{bus_name(str(route))} bus" if kind == "bus" else f"{route} train"
        to = spoken(dest or "")
        if any(a.get("note") for a in stops):
            lines.append(f"I can't see the {name} times yet.")
            continue
        timed = [(spoken(a.get("from") or ""), _mins(a.get("times") or [], now_ms)) for a in stops]
        timed = [(at, m) for at, m in timed if m]
        if not timed:
            lines.append(f"No {name} to {to} coming up right now.")
        elif len(timed) == 1:
            lines.append(f"The next {name} to {to} is {_when(timed[0][1])}.")
        else:
            timed.sort(key=lambda x: x[1][0])
            parts = [("now" if m[0] == 0 else f"in {m[0]} minute{'s' if m[0] != 1 else ''}") + f" from {at}"
                     for at, m in timed]
            lines.append(f"The next {name} to {to} is " + ", and ".join(parts) + ".")
    return " ".join(lines)


# ── Sports ───────────────────────────────────────────────────────

def _day(iso, now):
    d = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone()
    days = (d.date() - now.date()).days
    t = clock(d)
    if days == 0 and d.replace(tzinfo=None) < now.replace(tzinfo=None):
        return "earlier today"  # a result from today
    if days == 0:
        return f"{'tonight' if d.hour >= 17 else 'today'} at {t}"
    if days == 1:
        return f"tomorrow at {t}"
    if days == -1:
        return "yesterday"
    if 1 < days < 7:
        return f"{d.strftime('%A')} at {t}"
    if -7 < days < -1:
        return f"on {d.strftime('%A')}"
    return f"on {d.strftime('%B')} {d.day}"


def sports(teams, now):
    out = []
    for t in teams[:2]:
        name = t.get("name", "").title()
        the = "" if name.endswith(("FC", "United", "City")) or not name.endswith("s") else "The "
        who = f"{the}{name}"
        live, last, nxt = t.get("live"), t.get("last"), t.get("next")
        if live:
            us, them = live.get("us"), live.get("them")
            lead = "are up" if _num(us) > _num(them) else "are down" if _num(us) < _num(them) else "are tied"
            if not the:
                lead = {"are up": "is up", "are down": "is down", "are tied": "is tied"}[lead]
            out.append(f"{who} {lead} {us} to {them} against {opponent(live)}, {live.get('detail', '')}.")
            continue
        if last:
            us, them = _num(last.get("us")), _num(last.get("them"))
            verb = "beat" if us > them else "lost to" if us < them else "drew with"
            out.append(f"{who} {verb} {opponent(last)} {last['us']} to {last['them']} {_day(last['date'], now)}.")
        if nxt:
            vs = "against" if nxt.get("home") else "at"
            out.append(f"Next is {vs} {opponent(nxt)} {_day(nxt['date'], now)}.")
    return " ".join(out) or "I don't have the scores yet."


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0
