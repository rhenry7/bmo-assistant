#!/usr/bin/env python3
"""Sorts what BMO heard (its logs) into material for training and testing a
"Hey BMO" wake-word model.

BMO's logs keep whisper's text, never the audio (each clip is deleted once
it's transcribed), so this can't make training clips. What it gives:

  woke.txt       lines that woke BMO at the time
  missed.txt     lines that didn't wake BMO then but do with today's
                 data/wake-words.json: real "Hey BMO"s it missed
  wake-now.txt   every line today's rules count as "Hey BMO" (woke + missed);
                 how whisper writes the name: spellings for the synthetic voice
  overheard.txt  everything else people said near BMO: negative phrases, so
                 the model learns what *isn't* "Hey BMO"
  near.txt       overheard lines with a greeting or a name-like word in them
                 ("hey be more careful", "b mail"): the hardest negatives
  summary.json   counts

The output folder is git-ignored: overheard.txt is people's conversations.

  python3 scripts/wake-corpus.py backups/*/bmo-log.txt        # saved logs
  python3 scripts/wake-corpus.py --pi                         # + the Pi's journal
  python3 scripts/wake-corpus.py --out wake-model/corpus ...
"""
import argparse
import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))
import voice  # noqa: E402  (the wake rules BMO runs today)

HEARD = re.compile(r"voice: heard (.+)$")
WOKE = re.compile(r"voice: woke \((.+)\)$")
NEAR = re.compile(r"\b(hey|hi|ok|okay|yo|hello)\W+[bv]\w*"
                  r"|\bb[\s.-]*(mo|mail|male|more|now|ono|emo|eemo)\b|\bbeemo\b|\bbmo\b", re.I)


def text_of(literal):
    """The Python repr from the log ("'Hey BMO.'" or '"what\'s up"') → the text."""
    # Newer logs add "(level 20803, voice band ...)" after the text.
    m = re.match(r"""\s*('(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")""", literal)
    if not m:
        return None
    try:
        v = ast.literal_eval(m.group(1))
        return v if isinstance(v, str) else None
    except (ValueError, SyntaxError):
        return None


def pi_journal():
    user = os.environ.get("PI_USER", os.environ.get("USER", "pi"))
    host = os.environ.get("PI_HOST", "raspberrypi.local")
    cmd = ["ssh", "-i", str(Path.home() / ".ssh/bmo_pi"), "-o", "IdentitiesOnly=yes",
           "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", f"{user}@{host}",
           "journalctl -u transit-display --no-pager -o short"]
    out = subprocess.run(cmd, capture_output=True, text=True)
    if out.returncode:
        sys.exit(f"can't read the Pi's journal: {out.stderr.strip()}")
    return out.stdout.splitlines()


def sort_lines(lines):
    heard, woke = [], set()
    for line in lines:
        m = WOKE.search(line)
        if m and (t := text_of(m.group(1))) is not None:
            woke.add(t)
            continue
        m = HEARD.search(line)
        if m and (t := text_of(m.group(1))) is not None:
            heard.append(t)
    out = {k: [] for k in ("woke", "missed", "wake-now", "overheard", "near")}
    empty = loops = 0
    for t in dict.fromkeys(heard):           # each distinct line once, in order
        clean = voice.clean_transcript(t)
        if not clean:
            empty += 1 if not t.strip() else 0
            loops += 1 if t.strip() else 0
            continue
        now = voice.find_wake(clean)[0]
        then = t in woke
        if then:
            out["woke"].append(clean)
        elif now:
            out["missed"].append(clean)
        if now or then:
            out["wake-now"].append(clean)
        else:
            out["overheard"].append(clean)
            if NEAR.search(clean):
                out["near"].append(clean)
    summary = {"lines heard": len(heard), "distinct": len(dict.fromkeys(heard)),
               "blank": empty, "noise loops": loops, **{k: len(v) for k, v in out.items()}}
    return out, summary


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("logs", nargs="*", help="bmo-log.txt files (default: every backups/*/bmo-log.txt)")
    ap.add_argument("--pi", action="store_true", help="also read the Pi's journal over SSH")
    ap.add_argument("--out", default=str(ROOT / "wake-model" / "corpus"))
    a = ap.parse_args()
    files = a.logs or sorted(str(p) for p in ROOT.glob("backups/*/bmo-log.txt"))
    lines = []
    for f in files:
        lines += Path(f).read_text(errors="replace").splitlines()
    if a.pi:
        lines += pi_journal()
    out, summary = sort_lines(lines)
    dest = Path(a.out)
    dest.mkdir(parents=True, exist_ok=True)
    for k, v in out.items():
        (dest / f"{k}.txt").write_text("".join(x + "\n" for x in v))
    (dest / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    print(f"→ {dest}")


if __name__ == "__main__":
    main()
