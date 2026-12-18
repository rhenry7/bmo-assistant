"""Sums and unit conversions BMO answers itself, instead of a slow (and, for
"what is 5 + 5", wrong: 2026-12-17 it found GPT-5.5) Wikipedia lookup.

  calculate("what is 5 + 5")           → "5 plus 5 is 10."
  convert("how many ounces in a cup")  → "There are 8 fluid ounces in a cup."

Questions come cleaned (brain.clean: lowercase, no "?"). No eval(): a small
parser for numbers (digits or words), + - × ÷, "half of", "percent of",
"squared", "square root of".
"""
import math
import re

ONES = {"zero": 0, "oh": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
        "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
        "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
        "ninety": 90}
SCALES = {"hundred": 100, "thousand": 1000, "million": 1_000_000}
NUMBER_WORDS = set(ONES) | set(TENS) | set(SCALES) | {"a", "and"}

OPS = [  # (pattern, op): longest first
    (r"multiplied by|times|x|\*|×", "*"),
    (r"divided by|over|÷|/", "/"),
    (r"plus|\+", "+"),
    (r"minus|take away|less|-|−", "-"),
    (r"to the power of|to the", "^"),
]
SAY = {"+": "plus", "-": "minus", "*": "times", "/": "divided by", "^": "to the power of"}

ASK = re.compile(r"^(?:what'?s|what is|what does|how much is|how much does|calculate|compute|work out|"
                 r"can you (?:do|calculate|work out)|do you know what)\s+")
TAIL = re.compile(r"\s+(?:equal|equals|make|makes|come to|is)$")


def words_to_number(words):
    """['twenty', 'five'] → 25; None if they aren't one number."""
    total = current = 0
    seen = False
    for w in words:
        if w == "and":
            continue
        if w == "a" and not seen:
            current, seen = 1, True
        elif w in ONES:
            current += ONES[w]
            seen = True
        elif w in TENS:
            current += TENS[w]
            seen = True
        elif w == "hundred":
            current = (current or 1) * 100
            seen = True
        elif w in SCALES:
            total += (current or 1) * SCALES[w]
            current = 0
            seen = True
        else:
            return None
    return total + current if seen else None


def number_at(text):
    """(value, rest) for a number at the start of [text] (digits or words)."""
    m = re.match(r"(-?\d[\d,]*(?:\.\d+)?|\.\d+)\s*", text)
    if m:
        return float(m.group(1).replace(",", "")), text[m.end():]
    words = text.split()
    best = None
    for n in range(len(words), 0, -1):
        if words[n - 1] in ("a", "and"):
            continue
        v = words_to_number(words[:n])
        if v is not None:
            best = (float(v), " ".join(words[n:]))
            break
    return best


def tokenize(text):
    """'5 plus 5' → [5.0, '+', 5.0]; None if it isn't only numbers and operators."""
    out = []
    text = text.strip()
    while text:
        text = text.lstrip()
        if not text:
            break
        if out and not isinstance(out[-1], str):          # after a number: an operator
            m = re.match(r"(squared|cubed)\b", text)
            if m:
                out += ["^", 2.0 if m.group(1) == "squared" else 3.0]
                text = text[m.end():]
                continue
            m = re.match(r"percent of\b|% of\b", text)
            if m:
                out += ["/", 100.0, "*"]
                text = text[m.end():]
                continue
            for pat, op in OPS:
                m = re.match(rf"(?:{pat})(?=\s|\d|$|-)", text)
                if m:
                    out.append(op)
                    text = text[m.end():]
                    break
            else:
                return None
            continue
        m = re.match(r"(?:the )?square root of\b", text)
        if m:
            out.append("sqrt")
            text = text[m.end():]
            continue
        m = re.match(r"half of\b|half\b", text)
        if m:
            out += [0.5, "*"]
            text = text[m.end():]
            continue
        got = number_at(text)
        if not got:
            return None
        out.append(got[0])
        text = got[1]
    return out


def evaluate(toks):
    """Numbers and + - * / ^ sqrt with the usual precedence."""
    pos = 0

    def peek():
        return toks[pos] if pos < len(toks) else None

    def take():
        nonlocal pos
        pos += 1
        return toks[pos - 1]

    def atom():
        t = take()
        if t == "sqrt":
            v = atom()
            if v < 0:
                raise ValueError("negative root")
            return math.sqrt(v)
        if t == "-":
            return -atom()
        if isinstance(t, float):
            return t
        raise ValueError(f"unexpected {t!r}")

    def power():
        v = atom()
        if peek() == "^":
            take()
            v = v ** power()
        return v

    def product():
        v = power()
        while peek() in ("*", "/"):
            op = take()
            r = power()
            if op == "/" and r == 0:
                raise ZeroDivisionError
            v = v * r if op == "*" else v / r
        return v

    def total():
        v = product()
        while peek() in ("+", "-"):
            v = v + product() if take() == "+" else v - product()
        return v

    v = total()
    if pos != len(toks):
        raise ValueError("left over")
    return v


def number_spoken(v):
    if abs(v) >= 1e12:
        return f"{v:.3g}"
    if abs(v - round(v)) < 1e-9:
        return f"{int(round(v))}"
    return f"{v:.4g}" if abs(v) < 1 else f"{round(v, 2):g}"


def expression_spoken(toks):
    out = []
    for t in toks:
        out.append(number_spoken(t) if isinstance(t, float) else "the square root of" if t == "sqrt" else SAY[t])
    text = " ".join(out).replace("0.5 times", "half of").replace(" divided by 100 times ", " percent of ")
    return text.replace(" to the power of 2", " squared").replace(" to the power of 3", " cubed")


def calculate(q):
    """The answer to a sum in [q] ("what is 5 + 5"), or None if it isn't one."""
    text = TAIL.sub("", ASK.sub("", q.strip())).strip(" ?.")
    if not re.search(r"\d|\b(" + "|".join(list(ONES) + list(TENS)) + r")\b", text):
        return None
    toks = tokenize(text)
    if not toks or not any(isinstance(t, str) for t in toks) or sum(isinstance(t, float) for t in toks) < 1:
        return None
    try:
        v = evaluate(toks)
    except ZeroDivisionError:
        return "You can't divide by zero! Even BMO knows that."
    except (ValueError, IndexError, OverflowError):
        return None
    return f"{expression_spoken(toks)} is {number_spoken(v)}."


# ── Units ────────────────────────────────────────────────────────

# name → (kind, how many of the kind's base unit)
UNITS = {
    # length (metres)
    "millimeter": ("length", 0.001), "centimeter": ("length", 0.01), "meter": ("length", 1),
    "kilometer": ("length", 1000), "inch": ("length", 0.0254), "foot": ("length", 0.3048),
    "yard": ("length", 0.9144), "mile": ("length", 1609.344),
    # mass (grams)
    "gram": ("mass", 1), "kilogram": ("mass", 1000), "milligram": ("mass", 0.001),
    "ounce": ("mass", 28.349523125), "pound": ("mass", 453.59237), "ton": ("mass", 907184.74),
    # volume (millilitres, US)
    "milliliter": ("volume", 1), "liter": ("volume", 1000), "teaspoon": ("volume", 4.92892159),
    "tablespoon": ("volume", 14.7867648), "fluid ounce": ("volume", 29.5735296), "cup": ("volume", 236.588236),
    "pint": ("volume", 473.176473), "quart": ("volume", 946.352946), "gallon": ("volume", 3785.41178),
    # time (seconds)
    "second": ("time", 1), "minute": ("time", 60), "hour": ("time", 3600), "day": ("time", 86400),
    "week": ("time", 604800), "year": ("time", 31557600),
    # temperature (special)
    "fahrenheit": ("temperature", None), "celsius": ("temperature", None),
}
ALIASES = {"mm": "millimeter", "cm": "centimeter", "m": "meter", "km": "kilometer", "in": "inch",
           "feet": "foot", "ft": "foot", "g": "gram", "kg": "kilogram", "kilo": "kilogram", "mg": "milligram",
           "oz": "ounce", "lb": "pound", "lbs": "pound", "ml": "milliliter", "l": "liter", "tsp": "teaspoon",
           "tbsp": "tablespoon", "fl oz": "fluid ounce", "litre": "liter", "metre": "meter",
           "kilometre": "kilometer", "centimetre": "centimeter", "millimetre": "millimeter",
           "millilitre": "milliliter", "degrees fahrenheit": "fahrenheit", "degrees celsius": "celsius",
           "f": "fahrenheit", "c": "celsius", "centigrade": "celsius", "sec": "second", "min": "minute",
           "hr": "hour"}


def unit(word):
    w = (word or "").strip()
    if w not in ALIASES and w.startswith("degrees "):
        w = w[len("degrees "):]
    w = ALIASES.get(w, w)
    if w in UNITS:
        return w
    for suffix, cut in (("ies", "y"), ("es", ""), ("s", "")):
        if w.endswith(suffix) and w[: len(w) - len(suffix)] + cut in UNITS:
            return w[: len(w) - len(suffix)] + cut
        if w.endswith(suffix) and ALIASES.get(w[: len(w) - len(suffix)] + cut) in UNITS:
            return ALIASES[w[: len(w) - len(suffix)] + cut]
    if w in ("feet", "inches"):
        return {"feet": "foot", "inches": "inch"}[w]
    return None


def plural(name, n):
    if abs(n - 1) < 1e-9:
        return name
    if name in ("foot",):
        return "feet"
    if name in ("inch",):
        return "inches"
    if name in ("celsius", "fahrenheit"):
        return name
    return name + "s" if not name.endswith("s") else name


UNIT_W = r"([a-z]+(?: [a-z]+)??)"   # one word, or two ("fluid ounces"): as few as fit
HOW_MANY = re.compile(rf"^how many {UNIT_W} (?:are )?(?:there )?(?:in|per|to) (?:a |an |one )?(.*?)\s*{UNIT_W}$")
HOW_MANY_IS = re.compile(rf"^how many {UNIT_W} (?:is|are|in) (.+?)\s*{UNIT_W}$")   # "how many miles is 10 km"
CONVERT = re.compile(rf"^(?:what'?s|what is|convert|how much is|how many is)?\s*(.+?)\s*{UNIT_W} "
                     rf"(?:in|to|into|as) {UNIT_W}$")


def convert(q):
    """The answer to a unit conversion in [q], or None if it isn't one."""
    q = q.strip(" ?.")
    m = HOW_MANY.match(q)
    m2 = None if m else HOW_MANY_IS.match(q)
    if m:
        to, amount, frm = m.group(1), m.group(2), m.group(3)
    elif m2 and number_at(m2.group(2).strip()):
        to, amount, frm = m2.group(1), m2.group(2), m2.group(3)
    else:
        m = CONVERT.match(q)
        if not m:
            return None
        amount, frm, to = m.group(1), m.group(2), m.group(3)
    frm_u, to_u = unit(frm), unit(to)
    if not frm_u or not to_u:
        return None
    # "ounces in a cup": fluid ounces
    if "ounce" in (frm_u, to_u) and "volume" in (UNITS[frm_u][0], UNITS[to_u][0]):
        frm_u = "fluid ounce" if frm_u == "ounce" else frm_u
        to_u = "fluid ounce" if to_u == "ounce" else to_u
    kind = UNITS[frm_u][0]
    if kind != UNITS[to_u][0]:
        return None
    n = 1.0
    if amount.strip():
        got = number_at(amount.strip())
        if not got or got[1].strip():
            return None
        n = got[0]
    if kind == "temperature":
        v = n * 9 / 5 + 32 if frm_u == "celsius" else (n - 32) * 5 / 9
        return f"{number_spoken(n)} degrees {frm_u.title()} is {number_spoken(round(v, 1))} degrees {to_u.title()}."
    v = n * UNITS[frm_u][1] / UNITS[to_u][1]
    if HOW_MANY.match(q) and abs(n - 1) < 1e-9:
        return f"There {'is' if abs(v - 1) < 1e-9 else 'are'} {number_spoken(v)} {plural(to_u, v)} in a {frm_u}."
    return f"{number_spoken(n)} {plural(frm_u, n)} is {number_spoken(v)} {plural(to_u, v)}."
