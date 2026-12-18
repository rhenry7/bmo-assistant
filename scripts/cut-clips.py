#!/usr/bin/env python3
"""Cuts record-wake.sh's recordings into training clips for the wake model.

  /usr/bin/python3 scripts/cut-clips.py wake-model/corpus/recordings/*.wav

  *-wake.wav → wake-model/corpus/clips/positive/<name>-NNN.wav: one "Hey BMO"
               each, trimmed tight (openWakeWord lines a clip up to end where
               its 2 s window ends, so trailing talk or silence would blur it)
  *-talk.wav → wake-model/corpus/clips/negative/<name>-NNN.wav: 2 s pieces
               that have speech in them (what BMO should *not* wake on)

Bursts that are too short or long for one "Hey BMO" go to clips/check/ to
listen to (two run together, a cough, a question after it). Then:
  ./scripts/pack-clips.sh   → wake-model/corpus/real.zip, for Colab
"""
import argparse
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))
import voice  # noqa: E402

FRAME = voice.FRAME * 2          # bytes in BMO's 30 ms frame
LEAD_MS, TAIL_MS = 150, 150      # kept before the first and after the last loud frame
SHORTEST_MS, LONGEST_MS = 350, 1800
PIECE_S = 2


def read(path):
    with wave.open(str(path)) as w:
        assert w.getframerate() == voice.RATE and w.getnchannels() == 1 and w.getsampwidth() == 2, \
            f"{path}: needs 16 kHz mono 16-bit"
        return w.readframes(w.getnframes())


def write(path, pcm):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(voice.RATE)
        w.writeframes(pcm)


def bursts(pcm):
    """Each stretch of speech, as BMO's own detector hears it."""
    det = voice.SpeechDetector()
    pcm += b"\0" * voice.RATE * 2   # a second of quiet so the last one ends
    for i in range(0, len(pcm) - FRAME + 1, FRAME):
        b = det.feed(pcm[i:i + FRAME])
        if b:
            yield b, det.threshold()


def trim(pcm, needs):
    """From LEAD_MS before the first loud frame to TAIL_MS after the last."""
    loud = [i for i in range(0, len(pcm) - FRAME + 1, FRAME) if voice.rms(pcm[i:i + FRAME]) > needs]
    if not loud:
        return b""
    start = max(0, loud[0] - LEAD_MS * 32)
    end = min(len(pcm), loud[-1] + FRAME + TAIL_MS * 32)
    return pcm[start - start % 2:end - end % 2]


def cut_wake(path, out):
    kept = odd = 0
    for n, (b, needs) in enumerate(bursts(read(path))):
        clip = trim(b, needs)
        ms = len(clip) // 32
        good = SHORTEST_MS <= ms <= LONGEST_MS
        write(out / ("positive" if good else "check") / f"{path.stem}-{n:03d}.wav", clip)
        kept += good
        odd += not good
    print(f"{path.name}: {kept} \"Hey BMO\" clips, {odd} to check by ear (clips/check/)")


def cut_talk(path, out):
    pcm = read(path)
    step = PIECE_S * voice.RATE * 2
    det_needs = voice.MIN_RMS
    kept = 0
    for n, i in enumerate(range(0, len(pcm) - step + 1, step)):
        piece = pcm[i:i + step]
        speech = sum(voice.rms(piece[j:j + FRAME]) > det_needs for j in range(0, len(piece) - FRAME + 1, FRAME))
        if speech * voice.FRAME_MS >= 300:
            write(out / "negative" / f"{path.stem}-{n:03d}.wav", piece)
            kept += 1
    print(f"{path.name}: {kept} pieces of talk ({PIECE_S} s each)")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("recordings", nargs="+", type=Path)
    p.add_argument("--out", type=Path, default=ROOT / "wake-model/corpus/clips")
    a = p.parse_args()
    for path in a.recordings:
        if path.stem.endswith("-wake"):
            cut_wake(path, a.out)
        elif path.stem.endswith("-talk"):
            cut_talk(path, a.out)
        else:
            print(f"{path.name}: skipped (name should end in -wake or -talk)")


if __name__ == "__main__":
    main()
