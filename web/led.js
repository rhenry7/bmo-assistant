// LED dot-matrix renderer: a grid of round "LEDs", a 5×7 pixel font and
// pixel-art icons. Pages draw into an LedMatrix (colors per cell); the
// screen paints unlit dots once and only the lit ones each frame, which keeps
// it smooth on a Raspberry Pi without GPU drawing.
"use strict";
(() => {

// ── 5×7 font ───────────────────────────────────────────────────────
// Each glyph: 7 rows of 5 columns ("#" = lit). Lowercase draws as uppercase.
const FONT = {
  "A": [".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
  "B": ["####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."],
  "C": [".###.", "#...#", "#....", "#....", "#....", "#...#", ".###."],
  "D": ["####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."],
  "E": ["#####", "#....", "#....", "####.", "#....", "#....", "#####"],
  "F": ["#####", "#....", "#....", "####.", "#....", "#....", "#...."],
  "G": [".###.", "#...#", "#....", "#.###", "#...#", "#...#", ".####"],
  "H": ["#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
  "I": [".###.", "..#..", "..#..", "..#..", "..#..", "..#..", ".###."],
  "J": ["..###", "...#.", "...#.", "...#.", "...#.", "#..#.", ".##.."],
  "K": ["#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"],
  "L": ["#....", "#....", "#....", "#....", "#....", "#....", "#####"],
  "M": ["#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"],
  "N": ["#...#", "#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#"],
  "O": [".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
  "P": ["####.", "#...#", "#...#", "####.", "#....", "#....", "#...."],
  "Q": [".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"],
  "R": ["####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"],
  "S": [".####", "#....", "#....", ".###.", "....#", "....#", "####."],
  "T": ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."],
  "U": ["#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
  "V": ["#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."],
  "W": ["#...#", "#...#", "#...#", "#.#.#", "#.#.#", "#.#.#", ".#.#."],
  "X": ["#...#", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "#...#"],
  "Y": ["#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."],
  "Z": ["#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"],
  "0": [".###.", "#...#", "#..##", "#.#.#", "##..#", "#...#", ".###."],
  "1": ["..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."],
  "2": [".###.", "#...#", "....#", "...#.", "..#..", ".#...", "#####"],
  "3": ["#####", "...#.", "..#..", "...#.", "....#", "#...#", ".###."],
  "4": ["...#.", "..##.", ".#.#.", "#..#.", "#####", "...#.", "...#."],
  "5": ["#####", "#....", "####.", "....#", "....#", "#...#", ".###."],
  "6": ["..##.", ".#...", "#....", "####.", "#...#", "#...#", ".###."],
  "7": ["#####", "....#", "...#.", "..#..", ".#...", ".#...", ".#..."],
  "8": [".###.", "#...#", "#...#", ".###.", "#...#", "#...#", ".###."],
  "9": [".###.", "#...#", "#...#", ".####", "....#", "...#.", ".##.."],
  " ": [".....", ".....", ".....", ".....", ".....", ".....", "....."],
  ".": [".....", ".....", ".....", ".....", ".....", ".##..", ".##.."],
  ",": [".....", ".....", ".....", ".....", ".##..", "..#..", ".#..."],
  ":": [".....", ".##..", ".##..", ".....", ".##..", ".##..", "....."],
  ";": [".....", ".##..", ".##..", ".....", ".##..", "..#..", ".#..."],
  "-": [".....", ".....", ".....", "#####", ".....", ".....", "....."],
  "+": [".....", "..#..", "..#..", "#####", "..#..", "..#..", "....."],
  "/": ["....#", "....#", "...#.", "..#..", ".#...", "#....", "#...."],
  "'": [".##..", "..#..", ".#...", ".....", ".....", ".....", "....."],
  "\"": [".#.#.", ".#.#.", ".....", ".....", ".....", ".....", "....."],
  "!": ["..#..", "..#..", "..#..", "..#..", "..#..", ".....", "..#.."],
  "?": [".###.", "#...#", "....#", "...#.", "..#..", ".....", "..#.."],
  "(": ["...#.", "..#..", ".#...", ".#...", ".#...", "..#..", "...#."],
  ")": [".#...", "..#..", "...#.", "...#.", "...#.", "..#..", ".#..."],
  "&": [".##..", "#..#.", "#.#..", ".#...", "#.#.#", "#..#.", ".##.#"],
  "%": ["##...", "##..#", "...#.", "..#..", ".#...", "#..##", "...##"],
  "°": [".##..", "#..#.", "#..#.", ".##..", ".....", ".....", "....."],
  "·": [".....", ".....", ".....", ".##..", ".##..", ".....", "....."],
  ">": [".#...", "..#..", "...#.", "....#", "...#.", "..#..", ".#..."],
  "<": ["...#.", "..#..", ".#...", "#....", ".#...", "..#..", "...#."],
  "@": [".###.", "#...#", "#.###", "#.#.#", "#.###", "#....", ".###."],
  "#": [".#.#.", ".#.#.", "#####", ".#.#.", "#####", ".#.#.", ".#.#."],
  "↑": ["..#..", ".###.", "#.#.#", "..#..", "..#..", "..#..", "..#.."],
  "↓": ["..#..", "..#..", "..#..", "..#..", "#.#.#", ".###.", "..#.."],
  "→": [".....", "..#..", "...#.", "#####", "...#.", "..#..", "....."],
  "–": [".....", ".....", ".....", "#####", ".....", ".....", "....."],
};
const GLYPH_W = 5;
const GLYPH_H = 7;
const SPACING = 1;

/** Width in cells of [text] at [scale]. */
function textWidth(text, scale = 1) {
  const n = [...text].length;
  return n === 0 ? 0 : (n * (GLYPH_W + SPACING) - SPACING) * scale;
}

// ── Icons: rows of characters, each mapped to a color by a palette ─────
const ICONS = {
  calendar: {
    rows: [
      "..w.......w..",
      "rrwrrrrrrrwrr",
      "rrrrrrrrrrrrr",
      "rrrrrrrrrrrrr",
      "wwwwwwwwwwwww",
      "w.w.w.w.w.w.w",
      "wwwwwwwwwwwww",
      "w.w.w.w.w.w.w",
      "wwwwwwwwwwwww",
      "w.w.w.w.w.w.w",
      "wwwwwwwwwwwww",
    ],
    palette: { r: "#ff3b30", w: "#f5f5f5" },
  },
  sun: {
    rows: [
      "....y....",
      ".y..y..y.",
      "..yyyyy..",
      "..yyyyy..",
      "yyyyyyyyy",
      "..yyyyy..",
      "..yyyyy..",
      ".y..y..y.",
      "....y....",
    ],
    palette: { y: "#ffc83d" },
  },
  cloud: {
    rows: [
      ".........",
      "...www...",
      "..wwwww..",
      ".wwwwwww.",
      "wwwwwwwww",
      "wwwwwwwww",
      ".wwwwwww.",
      ".........",
      ".........",
    ],
    palette: { w: "#d9dde2" },
  },
  partly: {
    rows: [
      "y...y....",
      ".yyy.....",
      "yyyy.ww..",
      ".yy.wwww.",
      "...wwwwww",
      "..wwwwwww",
      "..wwwwww.",
      ".........",
      ".........",
    ],
    palette: { y: "#ffc83d", w: "#d9dde2" },
  },
  rain: {
    rows: [
      "...www...",
      "..wwwww..",
      ".wwwwwww.",
      "wwwwwwwww",
      ".wwwwwww.",
      ".........",
      ".b..b..b.",
      "b..b..b..",
      ".........",
    ],
    palette: { w: "#b8bfc7", b: "#4aa8ff" },
  },
  snow: {
    rows: [
      "...www...",
      "..wwwww..",
      ".wwwwwww.",
      "wwwwwwwww",
      ".wwwwwww.",
      ".........",
      ".s..s..s.",
      "...s..s..",
      ".s.......",
    ],
    palette: { w: "#b8bfc7", s: "#ffffff" },
  },
  storm: {
    rows: [
      "...www...",
      "..wwwww..",
      ".wwwwwww.",
      "wwwwwwwww",
      ".wwyywww.",
      "...yy....",
      "..yyyy...",
      "....yy...",
      "....y....",
    ],
    palette: { w: "#9aa1a9", y: "#ffc83d" },
  },
  fog: {
    rows: [
      ".........",
      ".ggggggg.",
      ".........",
      "ggggggggg",
      ".........",
      ".ggggggg.",
      ".........",
      "ggggggggg",
      ".........",
    ],
    palette: { g: "#9aa1a9" },
  },
  ball: { // football
    rows: [
      "..wwwww..",
      ".wwkkkww.",
      "wwwkkkwww",
      "wkwwwwwkw",
      "kkwwwwwkk",
      "wkwwkwwkw",
      "wwwkkkwww",
      ".wwkkkww.",
      "..wwwww..",
    ],
    palette: { w: "#f5f5f5", k: "#3a3a3a" },
  },
  hoop: { // basketball
    rows: [
      "..ooooo..",
      ".oookooo.",
      "oooookooo",
      "ooookoooo",
      "kkkkkkkkk",
      "ooookoooo",
      "oooookooo",
      ".oookooo.",
      "..ooooo..",
    ],
    palette: { o: "#f58426", k: "#5a2a00" },
  },
};
ICONS.clear = ICONS.sun;
ICONS.drizzle = ICONS.rain;

class LedMatrix {
  constructor(cols, rows) {
    this.cols = cols;
    this.rows = rows;
    this.cells = new Array(cols * rows).fill(null);
  }

  clear() { this.cells.fill(null); }

  set(x, y, color) {
    x = Math.round(x); y = Math.round(y);
    if (x < 0 || y < 0 || x >= this.cols || y >= this.rows) return;
    this.cells[y * this.cols + x] = color;
  }

  rect(x, y, w, h, color) {
    for (let j = 0; j < h; j++) for (let i = 0; i < w; i++) this.set(x + i, y + j, color);
  }

  /** Draws [text] with its top-left at (x, y); returns the width drawn. */
  text(text, x, y, color, scale = 1, clip = null) {
    let cx = x;
    for (const ch of String(text).toUpperCase()) {
      const g = FONT[ch] || FONT["?"];
      for (let row = 0; row < GLYPH_H; row++) {
        for (let col = 0; col < GLYPH_W; col++) {
          if (g[row][col] !== "#") continue;
          for (let sy = 0; sy < scale; sy++) {
            for (let sx = 0; sx < scale; sx++) {
              const px = cx + col * scale + sx;
              if (clip && (px < clip[0] || px >= clip[1])) continue;
              this.set(px, y + row * scale + sy, color);
            }
          }
        }
      }
      cx += (GLYPH_W + SPACING) * scale;
    }
    return cx - x - SPACING * scale;
  }

  /** [text] right-aligned so it ends at [right]. */
  textRight(text, right, y, color, scale = 1) {
    return this.text(text, right - textWidth(text, scale), y, color, scale);
  }

  icon(name, x, y, scale = 1) {
    const ic = ICONS[name];
    if (!ic) return;
    ic.rows.forEach((row, j) => {
      [...row].forEach((c, i) => {
        const color = ic.palette[c];
        if (color) this.rect(x + i * scale, y + j * scale, scale, scale, color);
      });
    });
  }

  /** A filled circle of diameter [d] (subway bullet). */
  disc(x, y, d, color) {
    const r = d / 2;
    for (let j = 0; j < d; j++) {
      for (let i = 0; i < d; i++) {
        const dx = i + 0.5 - r, dy = j + 0.5 - r;
        if (dx * dx + dy * dy <= r * r + 0.3) this.set(x + i, y + j, color);
      }
    }
  }
}

/** Paints LedMatrix frames onto a canvas as round glowing dots. */
class LedScreen {
  constructor(canvas, cols, rows, pitch) {
    this.canvas = canvas;
    this.cols = cols;
    this.rows = rows;
    this.pitch = pitch;
    canvas.width = cols * pitch;
    canvas.height = rows * pitch;
    this.ctx = canvas.getContext("2d");
    this.sprites = new Map();
    this.background = this.makeBackground();
    this.dim = 1;
  }

  /** All the unlit dots, drawn once. */
  makeBackground() {
    const c = document.createElement("canvas");
    c.width = this.canvas.width;
    c.height = this.canvas.height;
    const g = c.getContext("2d");
    g.fillStyle = "#050505";
    g.fillRect(0, 0, c.width, c.height);
    g.fillStyle = "#141414";
    const r = this.pitch * 0.36;
    for (let y = 0; y < this.rows; y++) {
      for (let x = 0; x < this.cols; x++) {
        g.beginPath();
        g.arc((x + 0.5) * this.pitch, (y + 0.5) * this.pitch, r, 0, Math.PI * 2);
        g.fill();
      }
    }
    return c;
  }

  /** A lit dot of [color] with a soft glow, drawn once per color. */
  sprite(color) {
    let s = this.sprites.get(color);
    if (s) return s;
    const size = this.pitch * 2;
    s = document.createElement("canvas");
    s.width = s.height = size;
    const g = s.getContext("2d");
    const c = size / 2;
    const glow = g.createRadialGradient(c, c, 0, c, c, this.pitch);
    glow.addColorStop(0, color + "55");
    glow.addColorStop(1, color + "00");
    g.fillStyle = glow;
    g.fillRect(0, 0, size, size);
    g.fillStyle = color;
    g.beginPath();
    g.arc(c, c, this.pitch * 0.4, 0, Math.PI * 2);
    g.fill();
    this.sprites.set(color, s);
    return s;
  }

  /** Paints [m], shifted [offset] cells sideways (for page slides), plus [m2] beside it. */
  paint(m, offset = 0, m2 = null) {
    const g = this.ctx;
    g.globalAlpha = 1;
    g.drawImage(this.background, 0, 0);
    g.globalAlpha = this.dim;
    const draw = (mat, shift) => {
      for (let y = 0; y < mat.rows; y++) {
        for (let x = 0; x < mat.cols; x++) {
          const color = mat.cells[y * mat.cols + x];
          if (!color) continue;
          const sx = x + shift;
          if (sx < 0 || sx >= this.cols) continue;
          g.drawImage(this.sprite(color), (sx + 0.5) * this.pitch - this.pitch, (y + 0.5) * this.pitch - this.pitch);
        }
      }
    };
    draw(m, offset);
    if (m2) draw(m2, offset + (offset < 0 ? this.cols : -this.cols));
  }
}

window.Led = { LedMatrix, LedScreen, textWidth, ICONS };
})();
