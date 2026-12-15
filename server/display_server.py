#!/usr/bin/env python3
"""Transit Display backend.

Serves the board (web/) and /api/state: live subway arrivals and alerts from
the MTA's free real-time feeds, B38-style bus arrivals from MTA Bus Time
(needs a free key in config.json), weather from Open-Meteo and scores from
ESPN (both free, no key). Feeds are refreshed in the background, so the page
always gets an instant answer, and the last good data is kept if a feed fails.

Also BMO's brain (brain.py) and ears (voice.py):
  GET  /api/voice        what BMO is doing (listening, thinking, the answer), and its timers
  GET  /api/ask?q=...    ask BMO a question in text (also POST {"q": ...});
                         &quiet=1: answer without showing or saying it

The board's settings page (from the Pi itself only):
  POST /api/volume {"volume": 0-100}   speaker volume (kept across restarts)
  POST /api/shutdown                   shuts the Pi down
  POST /api/timer/stop                 silences a timer that's ringing

Run:  python3 server/display_server.py [--port 8080]
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Packages are bundled in vendor/ (pure Python), so the Pi needs no internet
# to install anything.
sys.path.insert(0, str(ROOT / "vendor"))
os.environ.setdefault("PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION", "python")
from google.transit import gtfs_realtime_pb2  # noqa: E402
sys.path.insert(0, str(ROOT / "server"))
import brain as bmo_brain  # noqa: E402
import timers as bmo_timers  # noqa: E402
import voice as bmo_voice  # noqa: E402
WEB = ROOT / "web"
# On the Pi, settings live on the card's boot partition (editable from a Mac):
# TRANSIT_CONFIG=/boot/transit-display/config.json. Otherwise the repo copy.
CONFIG_PATH = Path(os.environ.get("TRANSIT_CONFIG", ROOT / "config.json"))
CONFIG = json.loads(CONFIG_PATH.read_text())
UA = {"User-Agent": "transit-display/1.0 (personal departure board)"}

# Which MTA real-time feed carries each subway line.
FEEDS = {
    **{r: "nyct%2Fgtfs-ace" for r in "ACE"}, "H": "nyct%2Fgtfs-ace", "FS": "nyct%2Fgtfs-ace",
    **{r: "nyct%2Fgtfs-bdfm" for r in "BDFM"}, "FX": "nyct%2Fgtfs-bdfm",
    "G": "nyct%2Fgtfs-g",
    **{r: "nyct%2Fgtfs-jz" for r in "JZ"},
    **{r: "nyct%2Fgtfs-nqrw" for r in "NQRW"},
    "L": "nyct%2Fgtfs-l",
    **{r: "nyct%2Fgtfs" for r in ["1", "2", "3", "4", "5", "6", "6X", "7", "7X", "GS"]},
    "SI": "nyct%2Fgtfs-si",
}
FEED_BASE = "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/"
SUBWAY_ALERTS = FEED_BASE + "camsys%2Fsubway-alerts.json"
BUS_ALERTS = FEED_BASE + "camsys%2Fbus-alerts.json"
BUS_TIME = "https://bustime.mta.info/api/siri/stop-monitoring.json"
# ESPN's public scores feed (no key).
ESPN = "https://site.api.espn.com/apis/site/v2/sports"

# Open-Meteo weather codes → (icon name the page knows, words).
WEATHER = {
    0: ("clear", "Clear"), 1: ("partly", "Mostly clear"), 2: ("partly", "Partly cloudy"),
    3: ("cloudy", "Cloudy"), 45: ("fog", "Fog"), 48: ("fog", "Fog"),
    51: ("drizzle", "Drizzle"), 53: ("drizzle", "Drizzle"), 55: ("drizzle", "Drizzle"),
    61: ("rain", "Light rain"), 63: ("rain", "Rain"), 65: ("rain", "Heavy rain"),
    66: ("rain", "Freezing rain"), 67: ("rain", "Freezing rain"),
    71: ("snow", "Light snow"), 73: ("snow", "Snow"), 75: ("snow", "Heavy snow"), 77: ("snow", "Snow"),
    80: ("rain", "Showers"), 81: ("rain", "Showers"), 82: ("rain", "Heavy showers"),
    85: ("snow", "Snow showers"), 86: ("snow", "Snow showers"),
    95: ("storm", "Thunderstorms"), 96: ("storm", "Thunderstorms"), 99: ("storm", "Thunderstorms"),
}


def get(url, timeout=15):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


class State:
    """Latest data from each source; each refreshes on its own schedule."""

    def __init__(self):
        self.lock = threading.Lock()
        self.subway = {}      # (stop+direction) -> [epoch ms]
        self.buses = {}       # stop -> [epoch ms] (None = no key)
        self.alerts = []
        self.planned = []     # planned work starting in the next 3 days
        self.standings = {}   # team id -> {record, standing, wins, losses, ties}
        self.weather = None
        self.sports = []
        self.updated = 0

    # ── Fetchers ─────────────────────────────────────────────────

    def fetch_subway(self):
        wanted = {f"{s['stop']}{s['direction']}" for s in CONFIG["subway"]}
        feeds = {FEEDS.get(s["route"], "nyct%2Fgtfs") for s in CONFIG["subway"]}
        found = {k: [] for k in wanted}
        now = time.time()
        for feed in feeds:
            msg = gtfs_realtime_pb2.FeedMessage()
            msg.ParseFromString(get(FEED_BASE + feed))
            for e in msg.entity:
                if not e.HasField("trip_update"):
                    continue
                for u in e.trip_update.stop_time_update:
                    if u.stop_id in found:
                        t = u.arrival.time or u.departure.time
                        if t > now - 30:
                            found[u.stop_id].append(t * 1000)
        with self.lock:
            self.subway = {k: sorted(v)[:4] for k, v in found.items()}
            self.updated = time.time()

    def fetch_buses(self):
        key = CONFIG.get("busTimeKey", "").strip()
        if not key:
            with self.lock:
                self.buses = {b["stop"]: None for b in CONFIG["buses"]}
            return
        found = {}
        for b in CONFIG["buses"]:
            q = urllib.parse.urlencode({
                "key": key, "MonitoringRef": b["stop"], "LineRef": f"MTA NYCT_{b['route']}",
                "MaximumStopVisits": 4,
            })
            data = json.loads(get(f"{BUS_TIME}?{q}"))
            visits = (data.get("Siri", {}).get("ServiceDelivery", {})
                      .get("StopMonitoringDelivery", [{}])[0].get("MonitoredStopVisit", []))
            times = []
            for v in visits:
                call = v.get("MonitoredVehicleJourney", {}).get("MonitoredCall", {})
                when = call.get("ExpectedArrivalTime") or call.get("AimedArrivalTime")
                if when:
                    times.append(datetime.fromisoformat(when).timestamp() * 1000)
            found[b["stop"]] = sorted(times)[:4]
        with self.lock:
            self.buses = found

    def fetch_alerts(self):
        routes = {s["route"] for s in CONFIG["subway"]} | {b["route"] for b in CONFIG["buses"]}
        now = time.time()
        alerts = []
        planned = []
        for url in (SUBWAY_ALERTS, BUS_ALERTS):
            try:
                feed = json.loads(get(url))
            except Exception as e:  # one feed failing shouldn't drop the other
                print("alerts feed failed:", url, e)
                continue
            for ent in feed.get("entity", []):
                a = ent.get("alert", {})
                hit = sorted({i.get("route_id") for i in a.get("informed_entity", [])
                              if i.get("route_id") in routes})
                if not hit:
                    continue
                periods = a.get("active_period") or [{}]
                text = next((t.get("text", "") for t in a.get("header_text", {}).get("translation", [])
                             if t.get("language", "en") in ("en", "")), "")
                if not text:
                    continue
                text = " ".join(text.split())
                if any(p.get("start", 0) <= now <= (p.get("end") or now + 1) for p in periods):
                    alerts.append({"routes": hit, "text": text})
                else:
                    # Planned work for another day: kept (separately) when it
                    # starts in the next 3 days, for "is the G running this weekend?".
                    soon = [p for p in periods if now < p.get("start", 0) <= now + 3 * 86400]
                    if soon:
                        start = min(p["start"] for p in soon)
                        end = next((p.get("end") for p in soon if p["start"] == start), None)
                        planned.append({"routes": hit, "text": text, "start": start * 1000,
                                        "end": end * 1000 if end else None})
        with self.lock:
            self.alerts = alerts[:4]
            self.planned = sorted(planned, key=lambda a: a["start"])[:6]

    def fetch_weather(self):
        loc = CONFIG["location"]
        q = urllib.parse.urlencode({
            "latitude": loc["lat"], "longitude": loc["lon"],
            "current": "temperature_2m,weather_code,apparent_temperature,wind_speed_10m",
            "hourly": "precipitation_probability,weather_code,temperature_2m",
            "daily": "temperature_2m_max,temperature_2m_min,weather_code,precipitation_probability_max,"
                     "sunrise,sunset",
            "temperature_unit": "fahrenheit", "wind_speed_unit": "mph",
            "timezone": "America/New_York", "forecast_days": 7, "past_days": 1,
        })
        w = json.loads(get(f"https://api.open-meteo.com/v1/forecast?{q}"))
        cur = w["current"]
        today = cur["time"][:10]          # local date (the forecast's timezone)
        hour_now = cur["time"][:13]
        icon, words = WEATHER.get(cur["weather_code"], ("cloudy", ""))

        d = w["daily"]
        days = []
        for i, date in enumerate(d["time"]):
            code = d["weather_code"][i]
            days.append({
                "date": date, "hi": _round(d["temperature_2m_max"][i]), "lo": _round(d["temperature_2m_min"][i]),
                "code": code, "icon": WEATHER.get(code, ("cloudy", ""))[0], "words": WEATHER.get(code, ("", ""))[1],
                "rain": d["precipitation_probability_max"][i],
                "sunrise": (d["sunrise"][i] or "")[11:16], "sunset": (d["sunset"][i] or "")[11:16],
            })
        td = next((x for x in days if x["date"] == today), days[0])

        h = w["hourly"]
        hourly = []
        for t, p, code, temp in zip(h["time"], h["precipitation_probability"], h["weather_code"], h["temperature_2m"]):
            if today <= t[:10]:
                hourly.append({"t": t[:13], "rain": p or 0, "code": code, "temp": _round(temp)})
        hourly = hourly[:24 * 3]          # today, tomorrow and the day after

        # The board's line: rain later *today* only.
        nxt = "No rain expected today"
        rain_at = None
        for x in hourly:
            if x["t"][:10] == today and x["t"] >= hour_now and x["rain"] >= 50:
                hr = int(x["t"][11:13])
                label = "now" if x["t"] == hour_now else f"around {hr % 12 or 12} {'AM' if hr < 12 else 'PM'}"
                nxt = f"Rain likely {label} ({x['rain']}%)"
                rain_at = "now" if x["t"] == hour_now else f"{hr % 12 or 12}{'AM' if hr < 12 else 'PM'}"
                break
        with self.lock:
            self.weather = {
                "temp": cur["temperature_2m"], "icon": icon,
                "summary": f"{words} · H {td['hi']}° L {td['lo']}°", "next": nxt,
                "words": words, "hi": td["hi"], "lo": td["lo"], "rainAt": rain_at,
                # For BMO's answers:
                "code": cur["weather_code"], "feelsLike": _round(cur.get("apparent_temperature")),
                "wind": _round(cur.get("wind_speed_10m")), "today": today, "now": cur["time"],
                "sunrise": td["sunrise"], "sunset": td["sunset"],
                "days": days, "hourly": hourly,
            }

    def fetch_sports(self):
        teams = []
        for t in CONFIG.get("sports", []):
            events = json.loads(get(f"{ESPN}/{t['league']}/teams/{t['team']}/schedule")).get("events", [])
            if t["league"].startswith("soccer"):
                # Soccer schedules list results only; fixtures come separately.
                events += json.loads(
                    get(f"{ESPN}/{t['league']}/teams/{t['team']}/schedule?fixture=true")
                ).get("events", [])
            games = sorted(
                {g["date"] + g["opp"]: g for g in (summarize_game(e, t["team"]) for e in events) if g}.values(),
                key=lambda g: g["date"],
            )
            done = [g for g in games if g["state"] == "post"]
            ahead = [g for g in games if g["state"] == "pre"]
            teams.append({
                **{k: t[k] for k in ("name", "short", "icon", "color")},
                "id": t["team"], "league": t["league"],
                "live": next((g for g in games if g["state"] == "in"), None),
                "last": done[-1] if done else None,
                "next": ahead[0] if ahead else None,
                "recent": done[-5:][::-1],       # newest first
                "upcoming": ahead[:3],
                **self.standings.get(t["team"], {}),
            })
        with self.lock:
            self.sports = teams

    def fetch_standings(self):
        """Record and place in the league, from ESPN's team page. A soccer team
        listed under "soccer/all" needs its league in config ("standingsLeague":
        "soccer/eng.1")."""
        found = {}
        for t in CONFIG.get("sports", []):
            league = t.get("standingsLeague") or t["league"]
            if league.endswith("/all"):
                continue
            team = json.loads(get(f"{ESPN}/{league}/teams/{t['team']}")).get("team", {})
            items = (team.get("record") or {}).get("items") or []
            total = next((i for i in items if i.get("type") == "total"), items[0] if items else {})
            stats = {s.get("name"): s.get("value") for s in total.get("stats", [])}
            found[t["team"]] = {
                "record": total.get("summary"), "standing": team.get("standingSummary"),
                "wins": _int(stats.get("wins")), "losses": _int(stats.get("losses")),
                "ties": _int(stats.get("ties")), "points": _int(stats.get("points")),
            }
        with self.lock:
            self.standings = found
            self.sports = [{**s, **found.get(s.get("id"), {})} for s in self.sports]

    # ── What the page gets ──────────────────────────────────────

    def snapshot(self):
        with self.lock:
            arrivals = []
            for s in CONFIG["subway"]:
                arrivals.append({
                    "kind": "subway", "route": s["route"], "dest": s["dest"],
                    "label": s.get("label") or f"{s['station']} → {s['dest']}",
                    "from": s["station"], "direction": s["direction"], "walkMin": s.get("walkMin"),
                    "aliases": s.get("aliases", []),
                    "times": self.subway.get(f"{s['stop']}{s['direction']}", []),
                })
            for b in CONFIG["buses"]:
                times = self.buses.get(b["stop"], [])
                arrivals.append({
                    "kind": "bus", "route": b["route"], "dest": b["dest"], "from": b["stopName"],
                    "label": b.get("label") or f"→ {b['dest']}",
                    "times": times or [],
                    "note": "Add a Bus Time key for live times" if times is None else None,
                    "walkMin": b.get("walkMin"), "aliases": b.get("aliases", []),
                })
            return {
                "arrivals": arrivals, "weather": self.weather, "alerts": self.alerts,
                "updatedAt": int(self.updated * 1000), "nightDim": CONFIG.get("nightDim"),
                "errors": dict(ERRORS),
                "fetchedAt": dict(FETCHED),
                "plannedAlerts": self.planned,
                "sports": self.sports,
                "pageSeconds": CONFIG.get("pageSeconds", 20),
                "homeAfterSeconds": CONFIG.get("homeAfterSeconds", 300),
                # false: stay on BMO's face, back to it 10 s after a swipe.
                "autoAdvance": CONFIG.get("autoAdvance", False),
                # true: draw the board upside down (screen mounted the other way up).
                "flip": CONFIG.get("flip", False),
                "restFace": CONFIG.get("restFace", "smile"),
            }


# Last failure per source ("weather": "timed out"), for the status report.
ERRORS = {}
# Last success per source (epoch ms), so BMO can tell when its data is old.
FETCHED = {}


def _round(x):
    return None if x is None else round(x)


def _int(x):
    return None if x is None else int(x)

# After a failure (e.g. Wi-Fi not up yet at boot: the board starts without
# waiting for it), try again soon instead of waiting the source's normal
# interval: after 5 s, then 10, 20, and every 30 s while it keeps failing.
FIRST_RETRY_SECONDS = 5
RETRY_SECONDS = 30


def summarize_game(e, team_id):
    """One ESPN event from [team_id]'s side: opponent, score, when, status."""
    try:
        c = e["competitions"][0]
        us = next(x for x in c["competitors"] if x["team"]["id"] == team_id)
        them = next(x for x in c["competitors"] if x["team"]["id"] != team_id)
    except (KeyError, IndexError, StopIteration):
        return None
    st = c.get("status", {}).get("type", {})

    def score(x):
        s = x.get("score")
        return s.get("displayValue") if isinstance(s, dict) else s

    return {
        "state": st.get("state"),  # pre / in / post
        "detail": st.get("shortDetail") or st.get("detail") or "",
        "date": e["date"],
        "opp": them["team"].get("abbreviation", "?"),
        # Spoken by BMO ("the Hornets"); the board shows "opp".
        "oppName": them["team"].get("shortDisplayName") or them["team"].get("displayName") or "",
        "home": us.get("homeAway") == "home",
        "city": ((c.get("venue") or {}).get("address") or {}).get("city") or "",
        "tv": next((b.get("media", {}).get("shortName") for b in c.get("broadcasts") or []
                    if b.get("media", {}).get("shortName")), None),
        "us": score(us),
        "them": score(them),
        "comp": (e.get("league") or {}).get("abbreviation") or (e.get("league") or {}).get("name") or "",
    }


# Each feed's wake-up, so a clock jump can refetch everything at once.
WAKERS = []
CLOCK_JUMP_S = 60


def clock_jumped(delta_s):
    """The wall clock moved [delta_s] without time passing. The Pi has no clock
    battery: it boots on the time it shut down, and the network sets it right a
    minute or so later. On 2026-12-10 that made the weather fetched at boot
    look 1428 minutes old ("As of 1428 minutes ago, ...") until its next
    refresh 10 minutes on. Keep each fetch's true age, and refetch everything
    now (anything worked out from the old clock is wrong too)."""
    for name in list(FETCHED):
        FETCHED[name] = int(FETCHED[name] + delta_s * 1000)
    for wake in WAKERS:
        wake.set()


def watch_clock(check_s=5):
    """Watches for the wall clock jumping (against the monotonic clock)."""
    def loop():
        offset = time.time() - time.monotonic()
        while True:
            time.sleep(check_s)
            now = time.time() - time.monotonic()
            if abs(now - offset) > CLOCK_JUMP_S:
                print(f"clock moved {now - offset:+.0f} s; refetching everything", flush=True)
                clock_jumped(now - offset)
            offset = now
    threading.Thread(target=loop, daemon=True, name="clock").start()


def every(seconds, fn, name):
    """Runs [fn] now and then every [seconds], forever; retries failures sooner."""
    wake = threading.Event()
    WAKERS.append(wake)

    def loop():
        retry = FIRST_RETRY_SECONDS
        while True:
            try:
                fn()
                ERRORS.pop(name, None)
                FETCHED[name] = int(time.time() * 1000)
                wait = seconds
                retry = FIRST_RETRY_SECONDS
            except Exception as e:
                print(f"{name} failed: {e}", flush=True)
                ERRORS[name] = f"{type(e).__name__}: {e}"[:200]
                wait = min(seconds, retry)
                retry = min(retry * 2, RETRY_SECONDS)
            wake.wait(wait)
            wake.clear()
    threading.Thread(target=loop, daemon=True, name=name).start()


class Handler(SimpleHTTPRequestHandler):
    state: State = None
    brain = None
    voice = None
    volume = None
    timers = None

    def send_json(self, data, code=200):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def ask(self, question, quiet=False):
        """A typed question: answered like a spoken one (shown under BMO's face,
        and said out loud when BMO has a voice). quiet: just the answer."""
        question = (question or "").strip()[:300]
        if not question:
            return self.send_json({"error": "ask with ?q=your question"}, 400)
        answer = self.brain.answer(question) if quiet else self.voice.respond(question)
        if quiet:
            self.timers.release()   # nothing to say: a new timer starts now
        self.send_json({"question": question, "answer": answer, **self.brain.last_debug()})

    def do_POST(self):
        if self.path.split("?")[0] == "/api/ask":
            try:
                n = int(self.headers.get("Content-Length") or 0)
                q = json.loads(self.rfile.read(min(n, 10_000)) or b"{}").get("q")
            except (ValueError, AttributeError):
                return self.send_json({"error": "send JSON like {\"q\": \"will it rain?\"}"}, 400)
            return self.ask(q)
        # Press-and-hold on the board: close the full-screen browser so the
        # Raspberry Pi desktop shows (e.g. to change Wi-Fi). Only from the Pi
        # itself (the server listens on 127.0.0.1 anyway).
        local = self.client_address[0] in ("127.0.0.1", "::1")
        if self.path.split("?")[0] == "/api/timer/stop" and local:
            # A touch on the screen while a timer rings silences it.
            self.timers.stop_ringing()
            self.send_response(204)
            self.end_headers()
            return
        if self.path.split("?")[0] == "/api/volume" and local:
            try:
                n = int(self.headers.get("Content-Length") or 0)
                v = json.loads(self.rfile.read(min(n, 1000)) or b"{}").get("volume")
                v = int(v)
            except (ValueError, TypeError, AttributeError):
                return self.send_json({"error": "send JSON like {\"volume\": 60}"}, 400)
            percent = self.volume.set(v)
            # A beep at the new volume, so you hear it.
            threading.Thread(target=self.voice.play, args=(bmo_voice.beep_wav(),), daemon=True).start()
            return self.send_json({"volume": percent})
        if self.path.split("?")[0] == "/api/shutdown" and local:
            ok = shutdown_pi()
            return self.send_json({"ok": ok}, 200 if ok else 501)
        if self.path.split("?")[0] == "/api/exit-kiosk" and local:
            # Only a process whose program is Chromium, started with --kiosk.
            subprocess.Popen(["pkill", "-f", "^[^ ]*chromium[^ ]* .*--kiosk"])
            self.send_response(204)
            self.end_headers()
            return
        self.send_error(404)

    def do_GET(self):
        path, _, query = self.path.partition("?")
        if path == "/api/state":
            return self.send_json({**self.state.snapshot(), "volume": self.volume.percent})
        if path == "/api/voice":  # polled a few times a second by the board
            return self.send_json({**self.voice.snapshot(), "timers": self.timers.snapshot()})
        if path == "/api/ask":
            qs = urllib.parse.parse_qs(query)
            return self.ask(qs.get("q", [""])[0], quiet="quiet" in qs or qs.get("quiet") == ["1"])
        super().do_GET()

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def log_message(self, *args):  # quiet: the page polls every 20 s
        pass


class Volume:
    """BMO's speaker volume, 0-100, kept in ~/.config/bmo/volume.

    On the WM8960 HAT each 10% is 6 dB: 100% = +6 dB (the chip's maximum),
    90% = 0 dB (what audio-hat.sh sets at boot), 0% = off."""

    FILE = Path.home() / ".config" / "bmo" / "volume"
    CARD = "wm8960soundcard"
    CONTROLS = ("Speaker Playback Volume", "Headphone Playback Volume")

    def __init__(self, config):
        self.hat = config.get("audioHat") == "wm8960" and shutil.which("amixer")
        try:
            self.percent = max(0, min(100, int(self.FILE.read_text().strip())))
            self.apply()  # a volume chosen before: over audio-hat.sh's default
        except (OSError, ValueError):
            self.percent = 90

    @staticmethod
    def level(percent):
        """The chip's setting (0-127; 48 and below is off) for [percent]."""
        return 0 if percent <= 0 else round(67 + 0.6 * percent)

    def apply(self):
        if not self.hat:
            return
        v = self.level(self.percent)
        for control in self.CONTROLS:
            subprocess.run(["amixer", "-q", "-c", self.CARD, "cset", f"name={control}", f"{v},{v}"],
                           capture_output=True, timeout=5)

    def set(self, percent):
        self.percent = max(0, min(100, int(percent)))
        self.apply()
        try:
            self.FILE.parent.mkdir(parents=True, exist_ok=True)
            self.FILE.write_text(str(self.percent))
        except OSError as e:
            print(f"volume: couldn't save: {e}", flush=True)
        print(f"volume: {self.percent}%", flush=True)
        return self.percent


def shutdown_pi():
    """Shuts the Pi down a moment from now (after the reply is sent). Only on a
    Raspberry Pi: never the laptop the board is being previewed on."""
    if not Path("/etc/rpi-issue").exists():
        print("shutdown: not a Raspberry Pi; ignored", flush=True)
        return False

    def later():
        time.sleep(1.5)
        print("shutdown: shutting down (board button)", flush=True)
        # Allowed without a password by firstrun.sh (/etc/sudoers.d/bmo-shutdown).
        for cmd in (["sudo", "-n", "/sbin/shutdown", "-h", "now"], ["systemctl", "poweroff"]):
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
            if out.returncode == 0:
                return
            print(f"shutdown: {' '.join(cmd)} failed: {out.stderr.strip()[-200:]}", flush=True)
    threading.Thread(target=later, daemon=True).start()
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()

    state = State()
    watch_clock()
    every(30, state.fetch_subway, "subway")
    every(30, state.fetch_buses, "buses")
    every(120, state.fetch_alerts, "alerts")
    every(600, state.fetch_weather, "weather")
    every(60, state.fetch_sports, "sports")
    every(1800, state.fetch_standings, "standings")

    Handler.state = state
    Handler.volume = Volume(CONFIG)
    timers = bmo_timers.Timers().start()
    Handler.timers = timers
    Handler.brain = bmo_brain.Brain(state.snapshot, CONFIG, timers=timers)
    # BMO's ears and voice when they're set up (pi/setup-voice.sh); typed
    # questions (/api/ask) work either way.
    Handler.voice = bmo_voice.start(CONFIG, ROOT, answer=Handler.brain.answer, preview=Handler.brain.preview) or \
        bmo_voice.Voice(transcribe=None, answer=Handler.brain.answer)
    Handler.voice.expects_reply = lambda: Handler.brain.expecting
    timers.on_ring = Handler.voice.ring
    Handler.voice.said = timers.release
    server = ThreadingHTTPServer((args.host, args.port), partial(Handler, directory=str(WEB)))
    print(f"Transit Display on http://{args.host}:{args.port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
