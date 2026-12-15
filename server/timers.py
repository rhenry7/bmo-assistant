"""BMO's kitchen timers: "Hey BMO, set a timer for 10 minutes".

Timers live here (one Timers for the server); the brain sets, checks and
cancels them, the board's timer page shows them (/api/voice: "timers"), and
the voice rings when one is done. Durations are worked out in code from what
whisper wrote ("ten minutes", "10-minute", "a minute and a half", "1:30")."""
import itertools
import re
import threading
import time

MAX_TIMERS = 5
MAX_SECONDS = 12 * 3600
RING_S = 60            # a done timer rings this long unless stopped
HOLD_MAX_S = 15        # a held timer starts by itself if nothing releases it

# ── Durations ─────────────────────────────────────────────────────

ONES = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
        "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
        "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
        "nineteen": 19, "a": 1, "an": 1, "one more": 1, "couple": 2, "a couple": 2,
        "a couple of": 2, "couple of": 2, "few": 3, "a few": 3}
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fourty": 40, "fifty": 50, "sixty": 60,
        "seventy": 70, "eighty": 80, "ninety": 90}
UNIT = r"(hours?|hrs?|hr|h|minutes?|mins?|min|m|seconds?|secs?|sec|s)\b"

_num_words = sorted(list(ONES) + list(TENS), key=len, reverse=True)
NUM = (r"\b(\d+(?:\.\d+)?|(?:(?:" + "|".join(TENS) + r")[- ]?(?:" + "|".join(k for k in ONES if ONES[k] < 10 and " " not in k
       and k not in ("a", "an", "zero", "few")) + r")?)|(?:" + "|".join(re.escape(w) for w in _num_words) + r"))")


def to_number(word):
    """'10' → 10, 'twenty five' → 25, 'a' → 1, '1.5' → 1.5."""
    w = word.strip().lower().replace("-", " ")
    try:
        return float(w)
    except ValueError:
        pass
    if w in ONES:
        return ONES[w]
    parts = w.split()
    if parts and parts[0] in TENS:
        return TENS[parts[0]] + (ONES.get(" ".join(parts[1:]), 0) if len(parts) > 1 else 0)
    return None


def unit_seconds(unit):
    u = unit.lower()
    if u.startswith("h"):
        return 3600
    if u.startswith("m"):
        return 60
    return 1


def parse_duration(q):
    """Seconds in [q] ("set a timer for ten minutes" → 600), or None.
    Adds up parts ("1 hour and 30 minutes", "2 minutes 15 seconds") and
    halves ("a minute and a half", "half an hour", "one and a half hours")."""
    q = (q or "").lower().replace("-", " ")
    # "1:30" (whisper's way of writing "a minute thirty") → minutes:seconds
    m = re.search(r"\b(\d{1,2}):([0-5]\d)\b", q)
    if m and not re.search(r"\b(am|pm|o'?clock)\b", q):
        return int(m.group(1)) * 60 + int(m.group(2))
    total = 0
    found = False
    m = re.search(r"\bhalf (?:an? )?(hour|minute)\b", q)
    if m:
        total += unit_seconds(m.group(1)) // 2
        found = True
        q = q[:m.start()] + " " + q[m.end():]
    for m in re.finditer(NUM + r"(?: and a half| and one half)? ?" + UNIT + r"(?: and a half)?", q):
        n = to_number(m.group(1))
        if n is None:
            continue
        unit = unit_seconds(m.group(2))
        if "and a half" in m.group(0) or "and one half" in m.group(0):
            n += 0.5
        # "m" or "s" alone only right after a digit ("10m", "30s"): not the word "a"
        if len(m.group(2)) == 1 and not re.match(r"\d", m.group(1)):
            continue
        total += n * unit
        found = True
    if not found:
        return None
    seconds = int(round(total))
    return seconds if seconds > 0 else None


def spoken(seconds):
    """600 → '10 minutes', 90 → '1 minute and 30 seconds', 5400 → '1 hour and 30 minutes'."""
    seconds = int(round(seconds))
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    parts = [f"{n} {name}{'' if n == 1 else 's'}" for n, name in ((h, "hour"), (m, "minute"), (s, "second")) if n]
    if not parts:
        return "0 seconds"
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def label(seconds):
    """What a timer is called: '10 minute', '1 hour 30 minute', '45 second'."""
    seconds = int(round(seconds))
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return " ".join(f"{n} {name}" for n, name in ((h, "hour"), (m, "minute"), (s, "second")) if n)


def left_spoken(seconds):
    """How long's left, rounded the way people say it."""
    seconds = max(0, int(round(seconds)))
    return spoken(round(seconds / 60) * 60) if seconds >= 120 else spoken(seconds)


# ── Timers ────────────────────────────────────────────────────────

class Timers:
    """The running timers. on_ring(timers): called (in its own thread) when one
    is done; it keeps ringing while ringing() is true."""

    def __init__(self, clock=time.time):
        self.clock = clock
        self.lock = threading.Lock()
        self.timers = []            # {"id", "seconds", "ends" (None: held), "done": bool, "doneAt"}
        self.ids = itertools.count(1)
        self.on_ring = None

    def set(self, seconds, hold=False):
        """A new timer. [hold]: it waits at its full length until release()
        (BMO counts from the end of "...starting now", not from when it heard
        the question: on 2026-12-15 a 10 second timer showed 6 when the board
        got to it)."""
        seconds = max(1, min(int(seconds), MAX_SECONDS))
        with self.lock:
            running = [t for t in self.timers if not t["done"]]
            if len(running) >= MAX_TIMERS:
                return None
            now = self.clock()
            t = {"id": next(self.ids), "seconds": seconds, "ends": None if hold else now + seconds,
                 "done": False, "setAt": now}
            self.timers.append(t)
            return dict(t)

    def release(self):
        """Starts the held timers' countdown now. Returns how many."""
        now = self.clock()
        with self.lock:
            held = [t for t in self.timers if t["ends"] is None]
            for t in held:
                t["ends"] = now + t["seconds"]
            return len(held)

    def _end(self, t):
        return t["ends"] if t["ends"] is not None else self.clock() + t["seconds"]

    def running(self):
        """Timers still counting down (or held), soonest first."""
        with self.lock:
            return sorted((dict(t) for t in self.timers if not t["done"]), key=self._end)

    def left(self, t):
        return max(0.0, self._end(t) - self.clock())

    def cancel(self, seconds=None):
        """Cancels the running timers (only those of [seconds] if given), and
        stops any ringing. Returns how many running timers were cancelled."""
        with self.lock:
            hit = [t for t in self.timers if not t["done"] and (seconds is None or t["seconds"] == seconds)]
            if seconds is not None and not hit:
                return 0
            self.timers = [t for t in self.timers if t not in hit and not t["done"]]
            return len(hit)

    def ringing(self):
        with self.lock:
            return [dict(t) for t in self.timers if t["done"]]

    def stop_ringing(self):
        """Silences done timers (they're removed). True if any was ringing."""
        with self.lock:
            done = [t for t in self.timers if t["done"]]
            self.timers = [t for t in self.timers if not t["done"]]
            return bool(done)

    def check(self):
        """Marks timers that have ended, and ends rings that went on too long.
        Returns the timers that just ended."""
        now = self.clock()
        with self.lock:
            for t in self.timers:
                if t["ends"] is None and now - t["setAt"] > HOLD_MAX_S:
                    t["ends"] = now + t["seconds"]
            ended = [t for t in self.timers if not t["done"] and t["ends"] is not None and t["ends"] <= now]
            for t in ended:
                t["done"], t["doneAt"] = True, now
            self.timers = [t for t in self.timers if not (t["done"] and now - t["doneAt"] > RING_S)]
            return [dict(t) for t in ended]

    def snapshot(self):
        """For the board: each timer's length and end (epoch ms; None while
        it's held), and whether it's ringing."""
        with self.lock:
            ts = sorted(self.timers, key=self._end)
            return [{"id": t["id"], "seconds": t["seconds"],
                     "endsAt": None if t["ends"] is None else int(t["ends"] * 1000),
                     "label": label(t["seconds"]), "ringing": t["done"]} for t in ts]

    def start(self, every_s=0.2):
        """Watches for timers ending, in the background."""
        def loop():
            while True:
                time.sleep(every_s)
                try:
                    ended = self.check()
                    if ended and self.on_ring:
                        threading.Thread(target=self.on_ring, args=(self,), daemon=True, name="ring").start()
                except Exception as e:  # never stop the timers over this
                    print(f"timers: {e}", flush=True)
        threading.Thread(target=loop, daemon=True, name="timers").start()
        return self
