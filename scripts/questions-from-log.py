#!/usr/bin/env python3
"""Every question BMO has heard and what it did, from its logs: to find the
wrong ones and add them to data/misheard.json (whose tests then keep them right).

  /usr/bin/python3 scripts/questions-from-log.py bmo-log.txt backups/*/bmo-log.txt
  /usr/bin/python3 scripts/questions-from-log.py --pi        # BMO's journal, over SSH

Questions already in data/misheard.json are left out. Marked "?": BMO looked
it up or didn't catch it, which is where most wrong answers are.
"""
import argparse
import ast
import json
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LINE = re.compile(r"brain: (.+?) → \[(.*?)\] → (.+)$")


def literal(text):
    m = re.match(r"""\s*('(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")""", text)
    return ast.literal_eval(m.group(1)) if m else text.strip()


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("logs", nargs="*", type=Path)
    p.add_argument("--pi", action="store_true", help="read BMO's journal over SSH")
    a = p.parse_args()
    lines = []
    for f in a.logs:
        lines += f.read_text(errors="replace").splitlines()
    if a.pi:
        host = os.environ.get("PI", f"{os.environ['USER']}@raspberrypi.local")
        out = subprocess.run(["ssh", "-i", str(Path.home() / ".ssh/bmo_pi"), "-o", "BatchMode=yes", host,
                              "journalctl -u transit-display -o cat --no-pager | grep '^brain: '"],
                             capture_output=True, text=True, timeout=60)
        lines += out.stdout.splitlines()
    known = json.loads((ROOT / "data/misheard.json").read_text())
    seen = {c["heard"].lower() for c in known["cases"]} | {c["q"].lower() for c in known["keep_working"]}
    rows = {}
    for line in lines:
        m = LINE.search(line)
        if not m:
            continue
        q, intents, answer = literal(m.group(1)), m.group(2).replace("'", ""), literal(m.group(3))
        if q.lower() in seen:
            continue
        rows.setdefault(q.lower(), (q, intents, answer))
    for q, intents, answer in sorted(rows.values(), key=lambda r: r[1]):
        flag = "?" if intents.startswith("fallback") else " "
        print(f"{flag} {q[:60]!r:62} {intents:20} {answer[:70]!r}")
    print(f"\n{len(rows)} questions not in data/misheard.json yet")


if __name__ == "__main__":
    main()
