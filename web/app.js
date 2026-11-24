// BMO Assistant: BMO's face, then LED dot-matrix pages you swipe between
// (or that advance by themselves): transit, sports, today. The face is home:
// the board starts there and slides back to it 10 s after the last touch. Data comes from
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
const PAUSE_AFTER_TOUCH_MS = 10_000;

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

// ── BMO's face ────────────────────────────────────────────────────
// Drawn smooth (not in LED dots) straight onto the canvas, from the
// 800×480 face.gif: eyes open for 2 s, then a quick blink.

const FACE = {
  bg: "#80e6d1",
  ink: "#211f20",
  eyes: [250.5, 535.5],
  eyeY: 122,
  eyeW: 26,
};
// [until ms in the 2320 ms loop, eye height]; 0 = closed (a small arc).
const BLINK = [[2000, 29], [2070, 19], [2140, 10], [2240, 0], [2310, 10], [2320, 19]];

// What BMO's doing (/api/voice): idle, listening, thinking (text = the
// question), speaking, answered (text = the answer).
let voice = { state: "idle", text: "" };

async function pollVoice() {
  if (demo) {
    // ?demo&voice=listening | thinking:who wrote the jungle book | speaking:Rudyard Kipling!
    const v = params.get("voice");
    if (v) voice = { state: v.split(":")[0], text: v.split(":").slice(1).join(":") };
    return;
  }
  try {
    const res = await fetch("/api/voice", { cache: "no-store" });
    if (res.ok) voice = await res.json();
  } catch (_) {
    // Server restarting: keep the last state.
  }
}

const voiceActive = () => ["listening", "thinking", "speaking", "answered", "heard"].includes(voice.state);

/** Words wrapped to [maxW] px, at most [maxLines] lines (the last ends in "…"). */
function wrapLines(g, text, maxW, maxLines) {
  const lines = [];
  let line = "";
  for (const word of text.split(/\s+/).filter(Boolean)) {
    const next = line ? line + " " + word : word;
    if (g.measureText(next).width <= maxW || !line) { line = next; continue; }
    lines.push(line);
    line = word;
  }
  if (line) lines.push(line);
  if (lines.length > maxLines) {
    lines.length = maxLines;
    let last = lines[maxLines - 1];
    while (last && g.measureText(last + "…").width > maxW) last = last.slice(0, -1);
    lines[maxLines - 1] = last.trimEnd() + "…";
  }
  return lines;
}

/** Under BMO's smile: "Listening…", the question while it thinks, then the answer. */
function drawCaption(g) {
  const dots = ".".repeat(1 + (Math.floor(Date.now() / 400) % 3));
  const font = (size) => `600 ${size}px "DejaVu Sans", "Helvetica Neue", Arial, sans-serif`;
  g.textAlign = "center";
  g.textBaseline = "top";
  const block = (text, y, size, maxLines) => {
    g.font = font(size);
    const lines = wrapLines(g, text, 700, maxLines);
    lines.forEach((l, i) => g.fillText(l, 400, y + i * size * 1.25));
    return y + lines.length * size * 1.25;
  };
  if (voice.state === "listening") block("Listening" + dots, 330, 34, 1);
  else if (voice.state === "thinking") {
    const y = block(`“${voice.text}”`, 320, 26, 2);
    block("Hmm" + dots, y + 10, 34, 1);
  } else if (["speaking", "answered", "heard"].includes(voice.state)) {
    const size = voice.text.length > 140 ? 24 : voice.text.length > 70 ? 28 : 34;
    block(voice.text, 320, size, 4);
  }
}

/** 0 (closed) to 1 (wide): a chattering mouth while BMO talks. */
function mouthOpen() {
  if (voice.state !== "speaking") return 0;
  const t = Date.now() / 1000;
  return Math.max(0, 0.55 + 0.45 * Math.sin(t * 17) * Math.sin(t * 5.3 + 1));
}

/** Paints the face with its left edge at canvas x [left] (for slides). */
function drawFace(g, left, dim) {
  const W = COLS * PITCH, H = ROWS * PITCH;
  const s = H / 480;
  g.save();
  g.beginPath();
  g.rect(left, 0, W, H);
  g.clip();
  g.globalAlpha = 1;
  g.fillStyle = FACE.bg;
  g.fillRect(left, 0, W, H);
  g.translate(left + (W - 800 * s) / 2, 0);
  g.scale(s, s);
  g.fillStyle = g.strokeStyle = FACE.ink;
  g.lineCap = "round";

  const t = Date.now() % BLINK.at(-1)[0];
  const listening = voice.state === "listening";
  // Wide open while listening; no blinking while BMO is busy.
  const h = listening ? 36 : voiceActive() ? 29 : BLINK.find(([until]) => t < until)[1];
  const w = listening ? 32 : FACE.eyeW;
  for (const x of FACE.eyes) {
    g.beginPath();
    if (h === 0) {
      g.lineWidth = 2.5;
      g.moveTo(x - 12, FACE.eyeY + 2);
      g.quadraticCurveTo(x, FACE.eyeY - 5, x + 12, FACE.eyeY + 2);
      g.stroke();
    } else {
      g.ellipse(x, FACE.eyeY, w / 2, h / 2, 0, 0, Math.PI * 2);
      g.fill();
    }
  }
  g.beginPath();
  g.lineWidth = 6;
  g.moveTo(293, 213);
  g.quadraticCurveTo(400, 283, 506, 213);
  const open = mouthOpen();
  if (open > 0.05) {
    // Talking: the smile becomes an open mouth, the lower lip dropping.
    g.quadraticCurveTo(400, 283 + open * 70, 293, 213);
    g.fill();
  }
  g.stroke();
  drawCaption(g);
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
const PAGES = [null, drawTransit, drawSports, drawToday];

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
  if (i === FACE_PAGE) return;
  PAGES[i](m);
  // Page dots along the bottom edge.
  const n = PAGES.length, w = n * 4 - 2, x0 = Math.round((COLS - w) / 2);
  for (let k = 0; k < n; k++) m.rect(x0 + k * 4, 99, 2, 1, k === i ? C.white : C.faint);
}

function go(dir) {
  if (slide) return;
  const to = (((page + dir) % PAGES.length) + PAGES.length) % PAGES.length;
  if (to === page) return;
  slide = { from: page, to, dir: Math.sign(dir), start: performance.now() };
}

function render(t) {
  if (slide) {
    const p = Math.min(1, (t - slide.start) / SLIDE_MS);
    const ease = 1 - Math.pow(1 - p, 3);
    drawPage(frame, slide.from);
    drawPage(other, slide.to);
    const offset = -Math.round(ease * COLS) * slide.dir;
    screen.paint(frame, offset, other);
    const otherOffset = offset + (offset < 0 ? COLS : -COLS);
    if (slide.from === FACE_PAGE) drawFace(screen.ctx, offset * PITCH, screen.dim);
    if (slide.to === FACE_PAGE) drawFace(screen.ctx, otherOffset * PITCH, screen.dim);
    if (p >= 1) {
      page = slide.to;
      slide = null;
      shownSince = Date.now();
    }
  } else {
    drawPage(frame, page);
    screen.paint(frame);
    if (page === FACE_PAGE) drawFace(screen.ctx, 0, screen.dim);
  }
  // "Hey BMO": show the face straight away, and stay on it while BMO's busy.
  if (voiceActive()) {
    pausedUntil = Date.now() + PAUSE_AFTER_TOUCH_MS;
    if (page !== FACE_PAGE || slide) { slide = null; page = FACE_PAGE; shownSince = Date.now(); }
  }
  const pageMs = (state?.pageSeconds || 20) * 1000;
  const auto = state?.autoAdvance === true;
  const idle = !slide && Date.now() > pausedUntil;
  if (auto && idle && Date.now() - shownSince > pageMs) go(1);
  // Not rotating: BMO's face is home; come back to it 10 s after the last
  // touch.
  if (!auto && idle && page !== FACE_PAGE) go(-page);
}

// ~30 fps is plenty for dots, and easier on the Pi.
let lastFrame = 0;
function loop(t) {
  if (t - lastFrame > 33) {
    lastFrame = t;
    render(t);
  }
  requestAnimationFrame(loop);
}

// Swipe left / right to change page; a tap goes to the next one.
let downX = null;
canvas.addEventListener("pointerdown", (e) => { downX = e.clientX; });
canvas.addEventListener("pointerup", (e) => {
  if (downX === null) return;
  const dx = e.clientX - downX;
  downX = null;
  pausedUntil = Date.now() + PAUSE_AFTER_TOUCH_MS;
  if (dx < -30) go(1);
  else if (dx > 30) go(-1);
  else go(1);
});
window.addEventListener("keydown", (e) => {
  if (e.key === "ArrowRight") { pausedUntil = Date.now() + PAUSE_AFTER_TOUCH_MS; go(1); }
  if (e.key === "ArrowLeft") { pausedUntil = Date.now() + PAUSE_AFTER_TOUCH_MS; go(-1); }
});

function nightDim() {
  const h = new Date().getHours();
  const n = state?.nightDim || { from: 23, to: 6 };
  screen.dim = h >= n.from || h < n.to ? 0.5 : 1;
}

/** In a desktop browser, scale the board to fit and center it. */
function fitPreview() {
  const exact = window.innerWidth === 1024 && window.innerHeight === 600;
  document.body.classList.toggle("preview", !exact);
  if (exact) { canvas.style.transform = ""; return; }
  const s = Math.min(window.innerWidth / 1020, window.innerHeight / 600, 1.5) * 0.94;
  canvas.style.left = "0";
  canvas.style.transform = `translate(${(window.innerWidth - 1020 * s) / 2}px, ${(window.innerHeight - 600 * s) / 2}px) scale(${s})`;
}

if (params.has("page")) {
  page = Math.max(0, Math.min(PAGES.length - 1, Number(params.get("page")) || 0));
  pausedUntil = Date.now() + PAUSE_AFTER_TOUCH_MS; // stay a moment before going home
}
window.addEventListener("resize", fitPreview);
fitPreview();
refresh().then(() => requestAnimationFrame(loop));
setInterval(refresh, REFRESH_MS);
setInterval(pollVoice, 300);
pollVoice();
setInterval(nightDim, 60_000);
nightDim();
