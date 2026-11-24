#!/usr/bin/env python3
"""Transit Display backend.

Serves the board (web/) and /api/state: live subway arrivals and alerts from
the MTA's free real-time feeds, B38-style bus arrivals from MTA Bus Time
(needs a free key in config.json), and weather from Open-Meteo (free, no key).
Feeds are refreshed in the background, so the page always gets an instant
answer, and the last good data is kept if a feed fails.

Run:  python3 server/display_server.py [--port 8080]
"""
import argparse
import json
import os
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
import answers as bmo_answers  # noqa: E402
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
                if not any(p.get("start", 0) <= now <= (p.get("end") or now + 1) for p in periods):
                    continue  # planned work for another day
                text = next((t.get("text", "") for t in a.get("header_text", {}).get("translation", [])
                             if t.get("language", "en") in ("en", "")), "")
                if text:
                    alerts.append({"routes": hit, "text": " ".join(text.split())})
        with self.lock:
            self.alerts = alerts[:4]

    def fetch_weather(self):
        loc = CONFIG["location"]
        q = urllib.parse.urlencode({
            "latitude": loc["lat"], "longitude": loc["lon"],
            "current": "temperature_2m,weather_code",
            "hourly": "precipitation_probability,weather_code",
            "daily": "temperature_2m_max,temperature_2m_min",
            "temperature_unit": "fahrenheit", "timezone": "America/New_York", "forecast_days": 1,
        })
        w = json.loads(get(f"https://api.open-meteo.com/v1/forecast?{q}"))
        icon, words = WEATHER.get(w["current"]["weather_code"], ("cloudy", ""))
        hi, lo = w["daily"]["temperature_2m_max"][0], w["daily"]["temperature_2m_min"][0]
        nxt = "No rain expected today"
        rain_at = None
        hour_now = datetime.now().strftime("%Y-%m-%dT%H")
        for t, p in zip(w["hourly"]["time"], w["hourly"]["precipitation_probability"]):
            if t[:13] >= hour_now and (p or 0) >= 50:
                h = int(t[11:13])
                label = "now" if t[:13] == hour_now else f"around {h % 12 or 12} {'AM' if h < 12 else 'PM'}"
                nxt = f"Rain likely {label} ({p}%)"
                rain_at = "now" if t[:13] == hour_now else f"{h % 12 or 12}{'AM' if h < 12 else 'PM'}"
                break
        with self.lock:
            self.weather = {
                "temp": w["current"]["temperature_2m"], "icon": icon,
                "summary": f"{words} · H {round(hi)}° L {round(lo)}°", "next": nxt,
                "words": words, "hi": round(hi), "lo": round(lo), "rainAt": rain_at,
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
            teams.append({
                **{k: t[k] for k in ("name", "short", "icon", "color")},
                "live": next((g for g in games if g["state"] == "in"), None),
                "last": next((g for g in reversed(games) if g["state"] == "post"), None),
                "next": next((g for g in games if g["state"] == "pre"), None),
            })
        with self.lock:
            self.sports = teams

    # ── What the page gets ──────────────────────────────────────

    def snapshot(self):
        with self.lock:
            arrivals = []
            for s in CONFIG["subway"]:
                arrivals.append({
                    "kind": "subway", "route": s["route"], "dest": s["dest"],
                    "label": s.get("label") or f"{s['station']} → {s['dest']}",
                    "from": s["station"],
                    "times": self.subway.get(f"{s['stop']}{s['direction']}", []),
                })
            for b in CONFIG["buses"]:
                times = self.buses.get(b["stop"], [])
                arrivals.append({
                    "kind": "bus", "route": b["route"], "dest": b["dest"], "from": b["stopName"],
                    "label": b.get("label") or f"→ {b['dest']}",
                    "times": times or [],
                    "note": "Add a Bus Time key for live times" if times is None else None,
                })
            return {
                "arrivals": arrivals, "weather": self.weather, "alerts": self.alerts,
                "updatedAt": int(self.updated * 1000), "nightDim": CONFIG.get("nightDim"),
                "errors": dict(ERRORS),
                "sports": self.sports,
                "pageSeconds": CONFIG.get("pageSeconds", 20),
                # false: stay on BMO's face, back to it 10 s after a swipe.
                "autoAdvance": CONFIG.get("autoAdvance", False),
            }


# Last failure per source ("weather": "timed out"), for the status report.
ERRORS = {}

# After a failure (e.g. Wi-Fi not up yet at boot), try again this soon
# instead of waiting the source's normal interval.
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
        # Spoken by BMO ("the Pacers"); the board shows "opp".
        "oppName": them["team"].get("shortDisplayName") or them["team"].get("displayName") or "",
        "home": us.get("homeAway") == "home",
        "us": score(us),
        "them": score(them),
        "comp": (e.get("league") or {}).get("abbreviation") or (e.get("league") or {}).get("name") or "",
    }


def every(seconds, fn, name):
    """Runs [fn] now and then every [seconds], forever; retries failures sooner."""
    def loop():
        while True:
            try:
                fn()
                ERRORS.pop(name, None)
                wait = seconds
            except Exception as e:
                print(f"{name} failed: {e}", flush=True)
                ERRORS[name] = f"{type(e).__name__}: {e}"[:200]
                wait = min(seconds, RETRY_SECONDS)
            time.sleep(wait)
    threading.Thread(target=loop, daemon=True, name=name).start()


class Handler(SimpleHTTPRequestHandler):
    state: State = None
    voice = None

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/api/state", "/api/voice"):
            if path == "/api/state":
                data = self.state.snapshot()
            else:  # polled a few times a second by the board
                data = self.voice.snapshot() if self.voice else {"state": "off", "text": "", "at": 0}
            body = json.dumps(data).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def log_message(self, *args):  # quiet: the page polls every 20 s
        pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()

    state = State()
    every(30, state.fetch_subway, "subway")
    every(30, state.fetch_buses, "buses")
    every(120, state.fetch_alerts, "alerts")
    every(600, state.fetch_weather, "weather")
    every(60, state.fetch_sports, "sports")

    Handler.state = state
    Handler.voice = bmo_voice.start(
        CONFIG, ROOT, answer=lambda q: bmo_answers.answer(q, state.snapshot(), CONFIG))
    server = ThreadingHTTPServer((args.host, args.port), partial(Handler, directory=str(WEB)))
    print(f"Transit Display on http://{args.host}:{args.port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
