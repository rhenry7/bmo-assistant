"""Does BMO's speaker really make sound? Plays a 1 kHz tone through the HAT
while its mic records, and checks whether the mic picks up the tone.
"Played" only means the Pi sent the sound; this tells whether it came out.
Run by audio-hat.sh at boot:  python3 speaker-check.py wm8960soundcard"""
import array
import math
import subprocess
import sys
import time
import wave

RATE = 16000
TONE_HZ = 1000
WINDOW = RATE // 10  # 0.1 s


def power(samples, hz=TONE_HZ):
    """Strength of [hz] in [samples] (Goertzel)."""
    k = 2 * math.cos(2 * math.pi * hz / RATE)
    s1 = s2 = 0.0
    for x in samples:
        s1, s2 = x + k * s1 - s2, s1
    return s1 * s1 + s2 * s2 - k * s1 * s2


def main(card):
    device = f"plughw:CARD={card},DEV=0"
    tone = ([0] * int(0.6 * RATE)
            + [int(12000 * math.sin(2 * math.pi * TONE_HZ * i / RATE)) for i in range(int(1.2 * RATE))]
            + [0] * int(0.4 * RATE))
    with wave.open("/tmp/bmo-tone.wav", "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(array.array("h", tone).tobytes())
    rec = subprocess.Popen(["arecord", "-D", device, "-f", "S16_LE", "-r", str(RATE), "-c", "1",
                            "-t", "raw", "-d", "3", "-q", "/tmp/bmo-loop.raw"],
                           stderr=subprocess.PIPE)
    time.sleep(0.3)
    played = subprocess.run(["aplay", "-D", device, "-q", "/tmp/bmo-tone.wav"], capture_output=True)
    try:
        _, err = rec.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        rec.kill()
        err = b"timed out"
    if played.returncode != 0:
        print("Speaker-to-mic check: playing FAILED:", played.stderr.decode(errors="replace")[:200])
        return
    if rec.returncode != 0:
        print("Speaker-to-mic check: recording FAILED:", err.decode(errors="replace")[:200])
        return
    a = array.array("h", open("/tmp/bmo-loop.raw", "rb").read())
    levels = sorted(power(a[i:i + WINDOW]) for i in range(0, len(a) - WINDOW, WINDOW))
    if not levels:
        print("Speaker-to-mic check: nothing recorded")
        return
    quiet = levels[len(levels) // 5] or 1.0
    db = 10 * math.log10(max(levels[-1], 1.0) / quiet)
    # Room noise alone scores up to about 18 dB; a tone you could hear, 30+.
    verdict = ("the mic heard the tone: the speaker WORKS" if db >= 30
               else "unclear: maybe very quiet, or far from the mic" if db >= 20
               else "the mic did NOT hear the tone: no sound is coming out")
    print(f"Speaker-to-mic check: tone {db:.0f} dB above the room; {verdict}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "wm8960soundcard")
