// BMO Assistant: BMO's face, then LED dot-matrix pages you swipe between
// (or that advance by themselves): transit, sports, today, settings (volume,
// shut down). The face is home:
// the board starts there and slides back to it 5 minutes after the last touch. Data comes from
// /api/state (the Pi's service); without it (?demo, or a laptop preview)
// it shows demo data.
"use strict";

const { LedMatrix, LedScreen, textWidth } = window.Led;

const COLS = 170;
const ROWS = 100;
const PITCH = 6;
const REFRESH_MS = 20_000;
const STALE_AFTER_MS = 2 * 60_000;
const SLIDE_MS = 380;
// How long a page stays after the last touch before sliding back to BMO's
// face (config.json "homeAfterSeconds"; 10 s was too short to read the
// weather or scores).
const HOME_AFTER_S = 300;
const pauseAfterTouchMs = () => (state?.homeAfterSeconds ?? HOME_AFTER_S) * 1000;

const C = {
  amber: "#ffb000",
  yellow: "#ffe14d",
  pink: "#ff8ad8",
  green: "#3dff7a",
  red: "#ff3b30",
  white: "#f2f2f2",
  dim: "#7a7a7a",
  faint: "#3a3a3a",
  blue: "#2f7bff",
};

// Official MTA line colors.
const LINE_COLORS = {
  A: "#0039A6", C: "#0039A6", E: "#0039A6", B: "#FF6319", D: "#FF6319", F: "#FF6319", M: "#FF6319",
  G: "#6CBE45", J: "#996633", Z: "#996633", L: "#A7A9AC", N: "#FCCC0A", Q: "#FCCC0A", R: "#FCCC0A",
  W: "#FCCC0A", 1: "#EE352E", 2: "#EE352E", 3: "#EE352E", 4: "#00933C", 5: "#00933C", 6: "#00933C",
  7: "#B933AD", S: "#808183",
};
const DARK_TEXT = new Set(["N", "Q", "R", "W"]);

const params = new URLSearchParams(location.search);
// Opened by the Pi's kiosk.sh: hide the mouse pointer (style.css).
if (params.has("kiosk")) document.body.classList.add("kiosk");
const demo = params.has("demo");
let state = null;
let lastOk = 0;

// ── Data ──────────────────────────────────────────────────────────

async function refresh() {
  if (!demo) {
    try {
      const res = await fetch("/api/state", { cache: "no-store" });
      if (res.ok) {
        state = await res.json();
        lastOk = Date.now();
        if (typeof state.volume === "number" && Date.now() - volumeChangedAt > 5000) volume = state.volume;
        return;
      }
    } catch (_) {
      // No backend (laptop preview) or offline: fall through.
    }
  }
  if (!state || state.demo) {
    state = state?.demo ? advanceDemo(state) : demoState();
    lastOk = Date.now();
  }
}

function demoState() {
  const now = Date.now();
  const at = (...m) => m.map((x) => now + x * 60_000 + Math.random() * 30_000);
  const day = (d, h, min = 0) => {
    const t = new Date(); t.setDate(t.getDate() + d); t.setHours(h, min, 0, 0); return t.toISOString();
  };
  return {
    demo: true,
    arrivals: [
      { kind: "subway", route: "G", label: "CLASSON → CT SQ", times: at(0.4, 9, 19) },
      { kind: "subway", route: "G", label: "CLASSON → CHURCH", times: at(7, 15, 24) },
      { kind: "subway", route: "G", label: "BED-NOS → CT SQ", times: at(2, 11, 21) },
      { kind: "subway", route: "G", label: "BED-NOS → CHURCH", times: at(6, 14, 23) },
      { kind: "bus", route: "B38", label: "→ RIDGEWOOD", times: at(3, 12, 22) },
      { kind: "bus", route: "B38", label: "→ DOWNTOWN BK", times: at(5, 16, 27) },
    ],
    weather: { temp: 54, icon: "partly", words: "Partly cloudy", hi: 58, lo: 47, rainAt: "3PM" },
    alerts: [{ routes: ["G"], text: "[G] trains are running with delays in both directions while we address signal problems near Court Sq." }],
    sports: [
      { name: "ARSENAL", short: "ARS", icon: "ball", color: C.red, live: null,
        last: { state: "post", opp: "HUL", home: true, us: "1", them: "0", date: day(-3, 10) },
        next: { state: "pre", opp: "NEW", home: false, date: day(11, 12, 30), comp: "Premier League" } },
      { name: "KNICKS", short: "NYK", icon: "hoop", color: "#f58426",
        live: { state: "in", opp: "MIL", home: true, us: "54", them: "49", detail: "3rd 7:42", date: day(0, 19, 30) },
        last: { state: "post", opp: "CLE", home: false, us: "109", them: "97", date: day(-2, 20) },
        next: { state: "pre", opp: "CLE", home: true, date: day(1, 19), comp: "" } },
    ],
    updatedAt: now,
    pageSeconds: 20,
  };
}

function advanceDemo(s) {
  const now = Date.now();
  for (const a of s.arrivals) {
    a.times = a.times.filter((t) => t > now - 30_000);
    while (a.times.length < 3) a.times.push((a.times.at(-1) ?? now) + (6 + Math.random() * 6) * 60_000);
  }
  s.updatedAt = now;
  return s;
}

// ── Helpers ───────────────────────────────────────────────────────

const minutesUntil = (t) => Math.max(0, Math.floor((t - Date.now()) / 60_000));
const blink = (ms = 1000) => Math.floor(Date.now() / ms) % 2 === 0;

function clockParts(d = new Date()) {
  const h = d.getHours();
  return { hm: `${h % 12 || 12}:${String(d.getMinutes()).padStart(2, "0")}`, ampm: h < 12 ? "AM" : "PM" };
}

function shortTime(d) {
  const h = d.getHours(), m = d.getMinutes();
  return `${h % 12 || 12}${m ? ":" + String(m).padStart(2, "0") : ""}${h < 12 ? "AM" : "PM"}`;
}

/** "TONIGHT 7:30PM", "TMRW 7PM", "SAT 12:30PM", "NOV 21 12:30PM". */
function whenLabel(iso) {
  const d = new Date(iso), now = new Date();
  const days = Math.round((new Date(d).setHours(0, 0, 0, 0) - new Date(now).setHours(0, 0, 0, 0)) / 86_400_000);
  const time = shortTime(d);
  if (days === 0) return (d.getHours() >= 17 ? "TONIGHT " : "TODAY ") + time;
  if (days === 1) return "TMRW " + time;
  if (days < 7) return d.toLocaleDateString("en-US", { weekday: "short" }).toUpperCase() + " " + time;
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric" }).toUpperCase() + " " + time;
}

/** A subway bullet (round) or bus badge (block) at (x, y), 11 tall. */
function routeIcon(m, a, x, y) {
  if (a.kind === "bus") {
    const w = textWidth(a.route) + 4;
    m.rect(x, y, w, 11, C.blue);
    m.text(a.route, x + 2, y + 2, C.white);
    return w;
  }
  const color = LINE_COLORS[a.route] || "#808183";
  m.disc(x, y, 11, color);
  m.text(a.route, x + 3, y + 2, DARK_TEXT.has(a.route) ? "#000000" : C.white);
  return 11;
}

// ── Pages ─────────────────────────────────────────────────────────

let tickerX = COLS;
let tickerKey = "";

function drawTransit(m) {
  const { hm, ampm } = clockParts();
  const w = m.text(hm, 3, 1, C.amber, 2);
  m.text(ampm, 3 + w + 3, 8, C.dim);

  const wx = state?.weather;
  if (wx) {
    const temp = `${Math.round(wx.temp)}°`;
    const tw = textWidth(temp, 2);
    m.text(temp, 167 - tw, 1, C.white, 2);
    m.icon(wx.icon, 167 - tw - 13, 3);
  }
  m.rect(0, 17, COLS, 1, C.faint);

  const rows = state?.arrivals || [];
  rows.slice(0, 6).forEach((a, i) => {
    const y = 19 + i * 12;
    routeIcon(m, a, 3, y);
    m.text(a.label || a.dest || "", 26, y + 2, C.white, 1, [26, 122]);
    if (a.note) {
      m.textRight("KEY NEEDED", 167, y + 2, C.dim);
      return;
    }
    const upcoming = (a.times || []).filter((t) => t > Date.now() - 30_000).sort((p, q) => p - q).map(minutesUntil);
    if (upcoming.length === 0) {
      m.textRight("--", 167, y + 2, C.dim);
      return;
    }
    const [first, ...rest] = upcoming;
    let later = rest.slice(0, 2);
    const firstText = first === 0 ? "NOW" : String(first);
    while (later.length && textWidth(firstText + " " + later.join(" ")) > 46) later.pop();
    let right = 167;
    if (later.length) {
      const lt = later.join(" ");
      m.textRight(lt, right, y + 2, C.dim);
      right -= textWidth(lt) + 6;
    }
    if (first === 0) {
      if (blink(700)) m.textRight("NOW", right, y + 2, C.green);
    } else {
      m.textRight(firstText, right, y + 2, C.amber);
    }
  });

  // Alerts ticker (or a steady "good service").
  const alerts = state?.alerts || [];
  const y = 91;
  if (alerts.length === 0) {
    const routes = [...new Set(rows.map((a) => a.route))].join(", ");
    m.disc(3, y + 1, 5, C.green);
    m.text(`GOOD SERVICE ON ${routes}`, 11, y, C.green);
  } else {
    const text = alerts.map((a) => a.text).join("   ·   ");
    if (text !== tickerKey) { tickerKey = text; tickerX = COLS; }
    drawRich(m, text, tickerX, y, C.amber);
    const width = textWidth(text.replace(/\[([A-Z0-9]{1,3})\]/g, "$1"));
    tickerX -= 1;
    if (tickerX < -width) tickerX = COLS;
  }
  if (Date.now() - lastOk > STALE_AFTER_MS) m.textRight("OFFLINE", 120, 8, C.red);
}

/** Text where "[G]" draws as the line letter in its color. */
function drawRich(m, text, x, y, color) {
  const parts = text.split(/(\[[A-Z0-9]{1,3}\])/);
  for (const part of parts) {
    const route = part.match(/^\[([A-Z0-9]{1,3})\]$/)?.[1];
    const t = route || part;
    if (!t) continue;
    const c = route ? LINE_COLORS[route] || color : color;
    x += m.text(t, x, y, c) + 1; // +1: the gap after the last letter
  }
}

function drawSports(m) {
  const teams = state?.sports || [];
  if (teams.length === 0) {
    m.text("SCORES LOADING...", 3, 45, C.dim);
    return;
  }
  teams.slice(0, 2).forEach((t, i) => {
    const y = 3 + i * 48;
    m.icon(t.icon, 3, y + 1, 2);
    m.text(t.name, 26, y, t.color, 2);

    const g = t.live || t.last;
    if (g) {
      const live = g.state === "in";
      const us = Number(g.us), them = Number(g.them);
      const result = live ? "" : us > them ? "W" : us < them ? "L" : "D";
      const resColor = { W: C.green, L: C.red, D: C.amber }[result] || C.green;
      const score = `${g.us}-${g.them} ${g.opp}`;
      let x = 26;
      if (result) x += m.text(result, x, y + 17, resColor, 2) + 12;
      m.text(score, x, y + 17, live ? C.green : C.white, 2);
      const status = live ? `LIVE · ${String(g.detail || "").toUpperCase()}` : "FINAL";
      if (live) {
        if (blink(800)) m.disc(26, y + 34, 5, C.red);
        m.text(status, 34, y + 33, C.red);
      }
    }
    if (t.next && !t.live) {
      const nx = t.next;
      const comp = /champions/i.test(nx.comp || "") ? " UCL" : "";
      let line = `→ ${whenLabel(nx.date)} ${nx.home ? "VS" : "@"} ${nx.opp}${comp}`;
      if (textWidth(line) > 142) line = line.replace(comp, "");
      m.text(line, 26, y + 34, C.dim, 1, [0, 168]);
    }
    if (i === 0) m.rect(0, 49, COLS, 1, C.faint);
  });
}

function drawToday(m) {
  const now = new Date();
  m.icon("calendar", 4, 4, 2);
  const date = now.toLocaleDateString("en-US", { month: "short", day: "numeric" }).toUpperCase();
  m.text(date, 36, 4, C.pink, 3);
  m.text(now.toLocaleDateString("en-US", { weekday: "long" }).toUpperCase(), 37, 28, C.pink);

  const wx = state?.weather;
  if (!wx) {
    m.text("WEATHER LOADING...", 4, 45, C.dim);
    return;
  }
  const words = String(wx.words || "").toUpperCase();
  const line1 = `${Math.round(wx.temp)}° ${words}`;
  m.text(line1, 4, 42, C.yellow, 2, [0, 146]);
  m.icon(wx.icon, 150, 40, 2);
  if (wx.hi != null) m.text(`HI ${wx.hi}° LO ${wx.lo}°`, 4, 60, C.yellow, 2);
  m.text(wx.rainAt ? (wx.rainAt === "now" ? "RAIN NOW :(" : `RAIN AROUND ${wx.rainAt}`) : "NO RAIN TODAY :)", 4, 78, C.yellow, 2);
}

// ── Settings: volume and shut down ────────────────────────────────
// Buttons in LED dots (x, y, w, h). Shut down takes two taps: the first arms
// it for 4 s ("TAP AGAIN"), the second shuts the Pi down.

const BUTTONS = {
  quieter: { x: 3, y: 22, w: 30, h: 26 },
  louder: { x: 137, y: 22, w: 30, h: 26 },
  shutdown: { x: 3, y: 58, w: 164, h: 30 },
};
const ARM_MS = 4000;
let volume = 90;          // 0-100, from /api/state; changed here at once
let volumeChangedAt = 0;  // keep ours a moment over a slightly older /api/state
let shutdownArmedAt = 0;
let shuttingDown = false;
let pressed = null;       // { name, until }: a button lit for a moment after a tap

function outline(m, b, color) {
  m.rect(b.x, b.y, b.w, 1, color);
  m.rect(b.x, b.y + b.h - 1, b.w, 1, color);
  m.rect(b.x, b.y, 1, b.h, color);
  m.rect(b.x + b.w - 1, b.y, 1, b.h, color);
}

function button(m, name, label, scale, color, fill = null) {
  const b = BUTTONS[name];
  const lit = pressed?.name === name && Date.now() < pressed.until;
  if (fill || lit) m.rect(b.x, b.y, b.w, b.h, fill || C.faint);
  outline(m, b, color);
  const w = textWidth(label, scale);
  m.text(label, b.x + Math.round((b.w - w) / 2), b.y + Math.round((b.h - 7 * scale) / 2), fill ? C.white : color, scale);
}

function drawSettings(m) {
  if (shuttingDown) {
    const lines = [["SHUTTING DOWN", 2, C.pink, 24], ["UNPLUG BMO WHEN THE", 1, C.white, 52], ["GREEN LIGHT STOPS", 1, C.white, 62]];
    for (const [t, s, c, y] of lines) m.text(t, Math.round((COLS - textWidth(t, s)) / 2), y, c, s);
    return;
  }
  m.text("VOLUME", 4, 3, C.amber, 2);
  m.textRight(volume === 0 ? "OFF" : `${volume}%`, 167, 3, C.amber, 2);
  button(m, "quieter", "-", 3, C.white);
  button(m, "louder", "+", 3, C.white);
  for (let k = 0; k < 10; k++) {
    const on = volume >= (k + 1) * 10;
    m.rect(40 + k * 9, 28, 8, 14, on ? (k >= 9 ? C.red : C.green) : C.faint);
  }
  const armed = Date.now() - shutdownArmedAt < ARM_MS;
  if (armed) button(m, "shutdown", "TAP AGAIN", 2, C.red, C.red);
  else button(m, "shutdown", "SHUT DOWN", 2, C.red);
}

/** A tap on the settings page at LED dot (x, y): true if it hit a button. */
function tapSettings(x, y) {
  if (shuttingDown) return true;
  const hit = Object.entries(BUTTONS).find(([, b]) =>
    x >= b.x - 3 && x < b.x + b.w + 3 && y >= b.y - 3 && y < b.y + b.h + 3)?.[0];
  if (!hit) return false;
  pressed = { name: hit, until: Date.now() + 200 };
  if (hit === "shutdown") {
    if (Date.now() - shutdownArmedAt < ARM_MS) {
      shuttingDown = true;
      fetch("/api/shutdown", { method: "POST" }).catch(() => {});
    } else {
      shutdownArmedAt = Date.now();
    }
    return true;
  }
  const change = hit === "louder" ? 10 : -10;
  volume = Math.max(0, Math.min(100, Math.round((volume + change) / 10) * 10));
  volumeChangedAt = Date.now();
  fetch("/api/volume", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ volume }),
  }).then((r) => r.json()).then((d) => { if (typeof d.volume === "number") volume = d.volume; }).catch(() => {});
  return true;
}

// ── BMO's face ────────────────────────────────────────────────────
// BMO's smile (web/faces/, 800×480), drawn smooth onto the canvas, blinking
// for 160 ms every 4 s.

const FACE_BG = "#bdffcb"; // the pictures' background, for the screen's edges
// wake(): repaint as soon as a picture arrives.
const picture = (name) => Object.assign(new Image(), { onload: () => wake(), src: `faces/${name}.png` });
const FACE = picture("face");             // BMO's resting smile
const FACE_BLINK = picture("face-blink");
const SLEEPY = picture("sleepy");          // resting face with "restFace": "sleepy"
const SPEAK = [picture("speak-1"), picture("speak-2"), picture("speak-3")];
const THINK = [picture("think-1"), picture("think-2"), picture("think-3"), picture("think-4")];
const MOUTH_MS = 110;  // speaking: a new mouth shape this often
const THINK_MS = 500;  // thinking: the next frame this often
const LISTEN = [THINK[2], THINK[3]];  // listening (after "Hey BMO"): think-3 and think-4
const LISTEN_MS = 500; // listening: the next frame this often
const BLINK_EVERY_MS = 4000;
const BLINK_MS = 160;

// What BMO's doing (/api/voice): idle, listening, thinking, speaking,
// answered. Shown by the face's expression (faceFrame).
let voice = { state: "idle", text: "" };

async function pollVoice() {
  if (demo) {
    // ?demo&voice=listening | thinking:will it rain | speaking:No rain expected today.
    const v = params.get("voice");
    if (v) voice = { state: v.split(":")[0], text: v.split(":").slice(1).join(":") };
    // ?demo&timer=600 : a 10 minute timer (timer=0: one that's ringing)
    if (params.has("timer") && !voice.timers) {
      const secs = Number(params.get("timer")) || 0;
      voice.timers = [{ id: 1, seconds: secs || 600, endsAt: Date.now() + secs * 1000,
        label: `${Math.round((secs || 600) / 60)} minute`, ringing: secs === 0 }];
      timerIds = new Set([1]);
      newTimer = true;
    }
    return;
  }
  try {
    const res = await fetch("/api/voice", { cache: "no-store" });
    if (res.ok) {
      const was = voice.state, wasActive = voiceActive();
      voice = await res.json();
      if (voice.state !== was) wake();
      if (voiceActive() && !wasActive) { voiceWoke = true; wokeFrom = page; }
      const ids = (voice.timers || []).map((t) => t.id);
      if (ids.some((id) => !timerIds.has(id))) newTimer = true;   // slide to it once BMO's said so
      timerIds = new Set(ids);
    }
  } catch (_) {
    // Server restarting: keep the last state.
  }
}

// Listening, working out or saying an answer ("answered", the 8 s after,
// is BMO at rest again: it shows the resting face).
const voiceActive = () => ["listening", "thinking", "speaking"].includes(voice.state);
// BMO just woke: show its face, once. A swipe after that is the person's
// choice (2026-12-10: the board kept pulling back to the face while BMO
// spoke and for 8 s after, so a page swiped to after a question wouldn't stay).
let voiceWoke = false;
let wokeFrom = null;      // the page BMO woke on (back to the timer page after)

// ── Timers ("Hey BMO, set a timer for 10 minutes"): their own page ──
let timerIds = new Set();
let newTimer = false;
let timersGoneAt = null;
const timers = () => voice.timers || [];
const ringing = () => timers().some((t) => t.ringing);
const TIMER_INK = "#000000";   // the face's dark lines (its background is FACE_BG)

/** 605 s → "10:05"; 3725 s → "1:02:05". */
function clock(s) {
  s = Math.max(0, Math.ceil(s));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  const mm = h ? String(m).padStart(2, "0") : String(m);
  return (h ? h + ":" : "") + mm + ":" + String(sec).padStart(2, "0");
}

/** Seconds left on timer [t] (its full length while it waits for BMO to say so). */
const timerLeft = (t, now) => (t.endsAt == null ? t.seconds : (t.endsAt - now) / 1000);

/** What the timer page shows now (its "look": repainted only when it changes). */
function timerView(now = Date.now()) {
  const ts = timers();
  const ring = ts.find((t) => t.ringing);
  const main = ring || ts[0];
  if (!main) return null;
  const left = ring ? 0 : timerLeft(main, now);
  // "1 HOUR 2 MINUTE 5 SECOND TIMER" won't fit across: "1:02:05 TIMER".
  let name = `${main.label} timer`.toUpperCase();
  if (textWidth(name) > 164) name = `${clock(main.seconds)} TIMER`;
  return {
    text: clock(left),
    label: ring ? "TIME'S UP!" : name,
    part: ring ? 0 : Math.max(0, Math.min(1, left / main.seconds)),
    flash: ring && Math.floor(now / 500) % 2 === 1,
    others: ts.filter((t) => t !== main && !t.ringing).map((t) => clock(timerLeft(t, now))),
    hint: ring ? "TAP TO STOP" : "",
  };
}

// The timer page is drawn in the board's LED font, on the same dot grid, but
// in BMO's colours: dark dots on the face's mint (mint on dark while it rings).
const timerDots = new LedMatrix(COLS, ROWS);
const timerGrounds = {};
/** The page's background with its unlit dots, drawn once per colour pair. */
function timerGround(bg, dot) {
  const key = bg + dot;
  if (timerGrounds[key]) return timerGrounds[key];
  const c = document.createElement("canvas");
  c.width = COLS * PITCH;
  c.height = ROWS * PITCH;
  const g = c.getContext("2d");
  g.fillStyle = bg;
  g.fillRect(0, 0, c.width, c.height);
  g.fillStyle = dot;
  for (let y = 0; y < ROWS; y++) {
    for (let x = 0; x < COLS; x++) {
      g.beginPath();
      g.arc((x + 0.5) * PITCH, (y + 0.5) * PITCH, PITCH * 0.36, 0, Math.PI * 2);
      g.fill();
    }
  }
  return (timerGrounds[key] = c);
}

/** The biggest LED-font scale at which [text] fits [width] cells. */
const fitScale = (text, width, most) => {
  for (let s = most; s > 1; s--) if (textWidth(text, s) <= width) return s;
  return 1;
};

/** The timer page: the countdown big, its name above, how much is left as a bar. */
function drawTimer(g, left, dim, v = timerView()) {
  const W = COLS * PITCH, H = ROWS * PITCH;
  const dark = v?.flash;
  const colors = {
    ink: dark ? FACE_BG : TIMER_INK,
    faint: dark ? "#2a3a2e" : "#9fdcae",
  };
  const m = timerDots;
  m.clear();
  if (v) {
    const centre = (text, y, scale, color) => m.text(text, Math.round((COLS - textWidth(text, scale)) / 2), y, color, scale);
    const ls = fitScale(v.label, 160, 2);
    centre(v.label, 10, ls, "ink");
    const bs = fitScale(v.text, 164, 6);
    centre(v.text, 47 - Math.round((7 * bs) / 2), bs, "ink");
    // How much is left, as a bar of dots.
    const bw = 130, bx = Math.round((COLS - bw) / 2), lit = Math.round(bw * v.part);
    m.rect(bx, 76, bw, 3, "faint");
    if (lit) m.rect(bx, 76, lit, 3, "ink");
    const foot = v.hint || v.others.join("  ");
    if (foot) centre(foot, 88, fitScale(foot, 160, 1), "ink");
  }
  g.save();
  g.beginPath();
  g.rect(left, 0, W, H);
  g.clip();
  g.drawImage(timerGround(dark ? TIMER_INK : FACE_BG, dark ? "#141a16" : "#b6f8c4"), left, 0);
  for (let y = 0; y < ROWS; y++) {
    for (let x = 0; x < COLS; x++) {
      const c = m.cells[y * COLS + x];
      if (!c) continue;
      g.fillStyle = colors[c];
      g.beginPath();
      // Lit dots nearly touch, so the numbers read dark from across a room.
      g.arc(left + (x + 0.5) * PITCH, (y + 0.5) * PITCH, PITCH * 0.5, 0, Math.PI * 2);
      g.fill();
    }
  }
  g.restore();
  if (dim < 1) {
    g.save();
    g.globalAlpha = 1 - dim;
    g.fillStyle = "#000";
    g.fillRect(left, 0, W, H);
    g.restore();
  }
}

let mouth = { frame: 0, at: 0 };

/** Which picture to show now. No words on the face: just BMO's expression.
 * listening (after "Hey BMO"): think-3 and think-4 in turn · thinking: eyes
 * glancing, while BMO works out the question · speaking: the mouth moving,
 * while sound plays · else: resting (the smile, blinking; or the sleepy face
 * with "restFace": "sleepy"). */
function faceFrame(now = Date.now()) {
  const blinking = now % BLINK_EVERY_MS >= BLINK_EVERY_MS - BLINK_MS;
  if (voice.state === "speaking") {
    if (now - mouth.at >= MOUTH_MS) {
      let next = Math.floor(Math.random() * (SPEAK.length - 1));
      if (next >= mouth.frame) next += 1; // never the same shape twice running
      mouth = { frame: next, at: now };
    }
    return SPEAK[mouth.frame];
  }
  if (voice.state === "listening") return LISTEN[Math.floor(now / LISTEN_MS) % LISTEN.length];
  if (voice.state === "thinking") return THINK[Math.floor(now / THINK_MS) % THINK.length];
  if (state?.restFace === "sleepy") return SLEEPY;
  return blinking ? FACE_BLINK : FACE;
}

/** Paints the face with its left edge at canvas x [left] (for slides). */
function drawFace(g, left, dim, img = faceFrame()) {
  const W = COLS * PITCH, H = ROWS * PITCH;
  g.save();
  g.beginPath();
  g.rect(left, 0, W, H);
  g.clip();
  g.globalAlpha = 1;
  g.fillStyle = FACE_BG;
  g.fillRect(left, 0, W, H);
  if (img && img.complete && img.naturalWidth) {
    const s = H / img.naturalHeight; // fill the height, centred
    g.drawImage(img, left + (W - img.naturalWidth * s) / 2, 0, img.naturalWidth * s, H);
  }
  g.restore();

  if (dim < 1) {
    g.save();
    g.globalAlpha = 1 - dim;
    g.fillStyle = "#000";
    g.fillRect(left, 0, W, H);
    g.restore();
  }
}

// Page 0 is the face (drawn by drawFace, not into the LED matrix).
const FACE_PAGE = 0;
const TIMER_PAGE = 1;   // only in the carousel while a timer is going
const PAGES = [null, null, drawTransit, drawSports, drawToday, drawSettings];
/** Pages drawn on the canvas (the face, the timer), not in LEDs. */
const canvasPage = (i) => (i === FACE_PAGE ? drawFace : i === TIMER_PAGE ? drawTimer : null);
const SETTINGS_PAGE = PAGES.indexOf(drawSettings);

// ── Carousel ──────────────────────────────────────────────────────

const canvas = document.getElementById("board");
const screen = new LedScreen(canvas, COLS, ROWS, PITCH);
const frame = new LedMatrix(COLS, ROWS);
const other = new LedMatrix(COLS, ROWS);
let page = 0;
let slide = null; // { from, to, dir, start }
let pausedUntil = 0;
let shownSince = Date.now();

function drawPage(m, i) {
  m.clear();
  if (canvasPage(i)) return;
  PAGES[i](m);
  // Page dots along the bottom edge.
  const n = PAGES.length, w = n * 4 - 2, x0 = Math.round((COLS - w) / 2);
  for (let k = 0; k < n; k++) m.rect(x0 + k * 4, 99, 2, 1, k === i ? C.white : C.faint);
}

function go(dir) {
  if (slide) return;
  const wrap = (i) => ((i % PAGES.length) + PAGES.length) % PAGES.length;
  let to = wrap(page + dir);
  // No timer going: swipes skip its page.
  if (to === TIMER_PAGE && !timers().length && Math.abs(dir) === 1) to = wrap(to + dir);
  if (to === page) return;
  slide = { from: page, to, dir: Math.sign(dir), start: performance.now() };
  wake();
}

let painted = "", paintedAt = 0;  // what's on the screen, and when it was painted

function render(t) {
  if (slide) {
    const p = Math.min(1, (t - slide.start) / SLIDE_MS);
    const ease = 1 - Math.pow(1 - p, 3);
    drawPage(frame, slide.from);
    drawPage(other, slide.to);
    const offset = -Math.round(ease * COLS) * slide.dir;
    screen.paint(frame, offset, other);
    const otherOffset = offset + (offset < 0 ? COLS : -COLS);
    if (canvasPage(slide.from)) canvasPage(slide.from)(screen.ctx, offset * PITCH, screen.dim);
    if (canvasPage(slide.to)) canvasPage(slide.to)(screen.ctx, otherOffset * PITCH, screen.dim);
    if (p >= 1) {
      page = slide.to;
      slide = null;
      shownSince = Date.now();
    }
    painted = "";
    drawHold(screen.ctx);
  } else {
    // Only paint when the picture changes (LED pages: also once a second
    // regardless): painting every frame keeps a core busy that whisper could use.
    drawPage(frame, page);
    const face = page === FACE_PAGE;
    const img = face ? faceFrame() : null;
    const tv = page === TIMER_PAGE ? timerView() : null;
    const held = holdStart === null ? -1 : Math.floor((Date.now() - holdStart) / 50);
    // The face's look includes whether its picture has loaded, so it's
    // repainted once it arrives (no need for the once-a-second repaint).
    const look = [page, screen.dim, held, img ? img.src + img.complete :
      page === TIMER_PAGE ? JSON.stringify(tv) : frame.cells.join()].join("|");
    if (look !== painted || (!face && page !== TIMER_PAGE && t - paintedAt > 1000)) {
      painted = look;
      paintedAt = t;
      // The face covers the whole canvas, so the LED dots under it are skipped.
      if (face) drawFace(screen.ctx, 0, screen.dim, img);
      else if (page === TIMER_PAGE) drawTimer(screen.ctx, 0, screen.dim, tv);
      else screen.paint(frame);
      drawHold(screen.ctx);
    }
  }
  const pageMs = (state?.pageSeconds || 20) * 1000;
  const auto = state?.autoAdvance === true;
  const idle = !slide && Date.now() > pausedUntil;
  if (auto && idle && Date.now() - shownSince > pageMs) go(1);
  // Not rotating: BMO's face is home; come back to it 5 minutes after the
  // last touch.
  // (The timer page stays while a timer is going.)
  const timing = timers().length > 0;
  if (!auto && idle && page !== FACE_PAGE && !(page === TIMER_PAGE && timing) && !shuttingDown) go(-page);
  // A timer rings: show it, wherever the board was.
  if (ringing() && !slide && page !== TIMER_PAGE && !voiceActive() && !shuttingDown) go(TIMER_PAGE - page);
  // A new timer: slide to it once BMO's done saying so.
  if (newTimer && !voiceActive() && !slide && !shuttingDown) {
    newTimer = false;
    if (page !== TIMER_PAGE) go(TIMER_PAGE - page);
  }
  // Asked something while the timer was up ("how long's left?"): back to it.
  if (wokeFrom === TIMER_PAGE && !voiceActive() && !voiceWoke && !slide) {
    wokeFrom = null;
    if (timing && page === FACE_PAGE) go(TIMER_PAGE - page);
  }
  // The last timer was stopped or cancelled: back to the face a moment later.
  timersGoneAt = timing ? null : timersGoneAt ?? Date.now();
  if (page === TIMER_PAGE && !timing && !slide && Date.now() - timersGoneAt > 2000 && !shuttingDown) go(-page);
  // BMO just woke: show the face, wherever the board was (once per wake).
  if (voiceWoke && !slide && !shuttingDown) {
    voiceWoke = false;
    if (page !== FACE_PAGE) go(-page);
  }
}

// ~30 fps is plenty for dots, and easier on the Pi. While BMO's face just
// rests (or listens/thinks: a new picture every 500 ms), nothing moves
// between its picture changes, so the loop sleeps until the next one instead
// of waking 60 times a second: that CPU goes to whisper. Anything that changes
// the picture sooner (a touch, BMO's state, new data) wakes it (wake()).
let lastFrame = 0;
let sleeping = null; // the timer while the loop sleeps

/** How long the picture stays as it is, in ms (0: animating, keep drawing). */
function stillFor(now = Date.now()) {
  if (slide || holdStart !== null || page !== FACE_PAGE || voice.state === "speaking") return 0;
  const img = faceFrame(now);
  if (!img || !img.complete) return 0;
  let ms = 1000; // at least once a second: auto-advance and the like
  if (voice.state === "listening") ms = LISTEN_MS - (now % LISTEN_MS);
  else if (voice.state === "thinking") ms = THINK_MS - (now % THINK_MS);
  else if (state?.restFace !== "sleepy") {
    const p = now % BLINK_EVERY_MS, closeAt = BLINK_EVERY_MS - BLINK_MS;
    ms = p < closeAt ? closeAt - p : BLINK_EVERY_MS - p;
  }
  return Math.min(ms, 1000);
}

function loop(t, woken = false) {
  sleeping = null;
  const drew = woken || t - lastFrame > 33;
  if (drew) {
    lastFrame = t;
    render(t);
  }
  // only sleep right after a paint, so the newest picture is what stays up
  const ms = drew ? stillFor() : 0;
  if (ms > 0) {
    sleeping = setTimeout(() => {
      sleeping = null;
      requestAnimationFrame((t2) => loop(t2, true));
    }, ms + 1);
  } else {
    requestAnimationFrame((t2) => loop(t2));
  }
}

/** Draws now if the loop is sleeping (something changed). */
function wake() {
  if (sleeping === null) return;
  clearTimeout(sleeping);
  sleeping = null;
  requestAnimationFrame((t) => loop(t, true));
}

// Swipe left / right to change page; a tap goes to the next one.
// Press and hold for 5 s (a bar fills along the bottom) to close the board and
// get to the Raspberry Pi desktop, e.g. to change Wi-Fi without a keyboard.
const HOLD_TO_EXIT_MS = 5000;
let downX = null;
let downY = null;
let holdStart = null;
let holdTimer = null;

function endHold() {
  clearTimeout(holdTimer);
  holdTimer = null;
  holdStart = null;
}

function exitToDesktop() {
  holdTimer = null;
  downX = null; // this press isn't a tap
  fetch("/api/exit-kiosk", { method: "POST" }).catch(() => {});
}

/** Where on the board a touch landed, in LED dots (flip and preview scale undone). */
function toDots(clientX, clientY) {
  const r = canvas.getBoundingClientRect();
  let fx = (clientX - r.left) / r.width, fy = (clientY - r.top) / r.height;
  if (flipped()) { fx = 1 - fx; fy = 1 - fy; }
  return { x: fx * COLS, y: fy * ROWS };
}

canvas.addEventListener("pointerdown", (e) => {
  downX = e.clientX;
  downY = e.clientY;
  holdStart = Date.now();
  holdTimer = setTimeout(exitToDesktop, HOLD_TO_EXIT_MS);
  wake();
});
canvas.addEventListener("pointermove", (e) => {
  if (holdStart !== null && downX !== null && Math.abs(e.clientX - downX) > 30) endHold(); // a swipe
});
canvas.addEventListener("pointercancel", () => { endHold(); downX = null; });
canvas.addEventListener("pointerup", (e) => {
  endHold();
  if (downX === null) return;
  const dx = (e.clientX - downX) * (flipped() ? -1 : 1);
  const at = toDots(downX, downY);
  downX = null;
  pausedUntil = Date.now() + pauseAfterTouchMs();
  if (shuttingDown) return;
  if (ringing()) {   // a touch silences a ringing timer
    fetch("/api/timer/stop", { method: "POST" }).catch(() => {});
    return;
  }
  if (dx < -30) go(1);
  else if (dx > 30) go(-1);
  else if (page === SETTINGS_PAGE && !slide && tapSettings(at.x, at.y)) return;
  else go(1);
});

/** While a press is held: a bar filling along the bottom (after 1 s). */
function drawHold(g) {
  if (holdStart === null) return;
  const held = Date.now() - holdStart;
  if (held < 1000) return;
  const W = COLS * PITCH, H = ROWS * PITCH;
  const p = Math.min(1, (held - 1000) / (HOLD_TO_EXIT_MS - 1000));
  g.save();
  g.globalAlpha = 0.85;
  g.fillStyle = "#222";
  g.fillRect(0, H - 14, W, 14);
  g.fillStyle = "#3dff7a";
  g.fillRect(0, H - 14, W * p, 14);
  g.restore();
}
window.addEventListener("keydown", (e) => {
  if (e.key === "ArrowRight") { pausedUntil = Date.now() + pauseAfterTouchMs(); go(1); }
  if (e.key === "ArrowLeft") { pausedUntil = Date.now() + pauseAfterTouchMs(); go(-1); }
});

function nightDim() {
  const h = new Date().getHours();
  const n = state?.nightDim || { from: 23, to: 6 };
  screen.dim = h >= n.from || h < n.to ? 0.5 : 1;
  wake();
}

// Upside down ("flip": true in config.json, or ?flip): for a screen mounted
// the other way up. The touch panel is upside down too, so swipes reverse.
const flipped = () => params.has("flip") || state?.flip === true;
const FLIP = "translate(1020px, 600px) rotate(180deg)";

/** In a desktop browser, scale the board to fit and center it. */
function fitPreview() {
  const exact = window.innerWidth === 1024 && window.innerHeight === 600;
  document.body.classList.toggle("preview", !exact);
  const flip = flipped() ? FLIP : "";
  if (exact) { canvas.style.transform = flip; return; }
  const s = Math.min(window.innerWidth / 1020, window.innerHeight / 600, 1.5) * 0.94;
  canvas.style.left = "0";
  canvas.style.transform = `translate(${(window.innerWidth - 1020 * s) / 2}px, ${(window.innerHeight - 600 * s) / 2}px) scale(${s}) ${flip}`;
}

if (params.has("page")) {
  page = Math.max(0, Math.min(PAGES.length - 1, Number(params.get("page")) || 0));
  pausedUntil = Date.now() + pauseAfterTouchMs(); // stay a moment before going home
}
window.addEventListener("resize", fitPreview);
fitPreview();
refresh().then(() => { fitPreview(); requestAnimationFrame((t) => loop(t)); });
setInterval(() => refresh().then(() => { fitPreview(); wake(); }), REFRESH_MS);
setInterval(nightDim, 60_000);
setInterval(pollVoice, 400);
nightDim();
