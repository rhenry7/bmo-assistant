#!/usr/bin/env python3
"""Scores wake models on real clips: how many "Hey BMO"s each catches, and how
often it would wake on talk. Compare the live model with a new one before it
goes on BMO.

  wake-model/.venv/bin/python scripts/wake-score.py                       # data/wake/hey_bmo.onnx
  wake-model/.venv/bin/python scripts/wake-score.py --model new.onnx --model data/wake/hey_bmo.onnx

Reads wake-model/corpus/clips/positive and negative (scripts/cut-clips.py),
and any *-talk.wav in wake-model/corpus/recordings as one long stream.
(numpy and onnxruntime: python3 -m venv wake-model/.venv &&
 wake-model/.venv/bin/pip install numpy onnxruntime)
"""
import argparse
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))
import voice  # noqa: E402
import wakeword  # noqa: E402

QUIET = b"\0" * voice.RATE * 2   # a second of silence around each clip


def read(path):
    with wave.open(str(path)) as w:
        return w.readframes(w.getnframes())


def best(model, pcm):
    model.reset()
    top = 0.0
    pcm = QUIET + pcm + QUIET
    for i in range(0, len(pcm), voice.FRAME * 2):    # BMO's 30 ms frames
        top = max(top, model.feed(pcm[i:i + voice.FRAME * 2]))
    return top


def wakes(model, pcm, threshold, gap_s=2.0):
    """Times (s) the model would wake BMO in one long recording."""
    model.reset()
    out, step = [], voice.FRAME * 2
    for i in range(0, len(pcm), step):
        t = i / 2 / voice.RATE
        if model.feed(pcm[i:i + step]) >= threshold and (not out or t - out[-1] > gap_s):
            out.append(t)
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--model", action="append", type=Path)
    p.add_argument("--clips", type=Path, default=ROOT / "wake-model/corpus/clips")
    p.add_argument("--recordings", type=Path, default=ROOT / "wake-model/corpus/recordings")
    p.add_argument("--threshold", type=float, default=voice.WAKE_THRESHOLD)
    p.add_argument("--misses", action="store_true", help="list the clips each model gets wrong")
    a = p.parse_args()
    models = a.model or [voice.WAKE_DATA / "hey_bmo.onnx"]
    pos = sorted((a.clips / "positive").glob("*.wav"))
    neg = sorted((a.clips / "negative").glob("*.wav"))
    talks = sorted(a.recordings.glob("*-talk.wav"))
    talk_s = sum(len(read(t)) for t in talks) / 2 / voice.RATE
    print(f"{len(pos)} \"Hey BMO\" clips, {len(neg)} talk pieces, {talk_s / 60:.1f} min of talk recordings; "
          f"threshold {a.threshold}\n")
    for path in models:
        m = wakeword.WakeWord(voice.WAKE_DATA, model=str(path.resolve()))
        ps = {c.name: best(m, read(c)) for c in pos}
        ns = {c.name: best(m, read(c)) for c in neg}
        caught = sum(s >= a.threshold for s in ps.values())
        false = sum(s >= a.threshold for s in ns.values())
        streams = [(t.name, wakes(m, read(t), a.threshold)) for t in talks]
        n_wakes = sum(len(w) for _, w in streams)
        print(f"{path}")
        if ps:
            med = sorted(ps.values())[len(ps) // 2]
            print(f"  caught {caught}/{len(ps)} \"Hey BMO\"s ({100 * caught / len(ps):.0f}%), median score {med:.2f}")
        if ns:
            print(f"  woke on {false}/{len(ns)} talk pieces")
        if talks:
            per_hour = n_wakes / (talk_s / 3600) if talk_s else 0
            print(f"  false wakes in the talk recordings: {n_wakes} ({per_hour:.0f} an hour of nonstop talk)")
        if a.misses:
            for name, s in sorted(ps.items(), key=lambda kv: kv[1]):
                if s < a.threshold:
                    print(f"    missed {name} ({s:.2f})")
            for name, s in sorted(ns.items(), key=lambda kv: -kv[1]):
                if s >= a.threshold:
                    print(f"    woke on {name} ({s:.2f})")
            for name, ts in streams:
                for t in ts:
                    print(f"    woke in {name} at {int(t // 60)}:{t % 60:04.1f}")
        print()


if __name__ == "__main__":
    main()
