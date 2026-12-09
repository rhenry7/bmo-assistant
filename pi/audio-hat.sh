#!/bin/bash
# Turns on the WM8960 audio HAT's mics and speaker, on every boot (before the
# board starts). The chip starts with its inputs and speaker paths switched
# off; this switches them on and sets the volumes. Safe to run again by hand:
#   sudo bash /boot/transit-display/pi/audio-hat.sh
# Logs to /boot/transit-display/audio-log.txt (readable on a Mac).
#
# Too quiet or too loud? Change these, then restart the Pi:
SPEAKER=121      # speaker volume, 0-127 (121 = 0 dB, 127 = +6 dB)
HEADPHONE=110    # headphone jack volume, 0-127
MIC=45           # mic level, 0-63 (BMO not waking up? raise it; hears everything? lower it)
MIC_BOOST=2      # mic preamp, 0-3 (0, +13, +20, +29 dB)

CARD=wm8960soundcard
LOG=/boot/transit-display/audio-log.txt
{
  echo "=== audio HAT $(date) ==="
  # The driver can take a moment to appear after boot.
  for _ in $(seq 20); do aplay -l 2>/dev/null | grep -q "$CARD" && break; sleep 1; done
  if ! aplay -l 2>/dev/null | grep -q "$CARD"; then
    echo "WM8960 not found. Is the HAT seated, and does config.txt have dtoverlay=wm8960-soundcard?"
    echo "Sound cards:"; aplay -l 2>&1
    exit 0
  fi
  set_() {  # one mixer control; a name this chip doesn't have is logged, not fatal
    if amixer -q -c "$CARD" cset name="$1" "$2" 2>/dev/null; then echo "  ok   $1 = $2"
    else echo "  FAIL $1 = $2"; fi
  }
  echo "Speaker and headphones:"
  set_ 'Left Output Mixer PCM Playback Switch' on
  set_ 'Right Output Mixer PCM Playback Switch' on
  set_ 'Playback Volume' 255,255
  set_ 'Speaker Playback Volume' $SPEAKER,$SPEAKER
  set_ 'Headphone Playback Volume' $HEADPHONE,$HEADPHONE
  set_ 'Speaker AC Volume' 3
  set_ 'Speaker DC Volume' 3
  echo "Microphones:"
  set_ 'Left Boost Mixer LINPUT1 Switch' on
  set_ 'Right Boost Mixer RINPUT1 Switch' on
  set_ 'Left Input Mixer Boost Switch' on
  set_ 'Right Input Mixer Boost Switch' on
  set_ 'Left Input Boost Mixer LINPUT1 Volume' $MIC_BOOST
  set_ 'Right Input Boost Mixer RINPUT1 Volume' $MIC_BOOST
  set_ 'Capture Switch' on,on
  set_ 'Capture Volume' $MIC,$MIC
  set_ 'ADC PCM Capture Volume' 195,195
  set_ 'Noise Gate Switch' off
  set_ 'ALC Function' Off
  alsactl store "$CARD" 2>/dev/null

  # Can the mic hear anything? Loudest level 0-32767 for each channel. Even a
  # silent room gives a few (noise); exactly 0 means no sound reaches the Pi.
  # Speech needs about 250+ for BMO to notice it.
  rec() {  # [label] [device] [channels] [rate]
    if timeout 8 arecord -D "$2" -f S16_LE -r "$4" -c "$3" -t raw -d 2 -q /tmp/bmo-mic.raw 2>/tmp/bmo-mic.err; then
      python3 -c "
import array, sys
a = array.array('h', open('/tmp/bmo-mic.raw', 'rb').read()); n = int(sys.argv[2])
def avg(c):
    x = a[c::n]
    return int((sum(v * v for v in x) / len(x)) ** 0.5) if x else 0
print('  ' + sys.argv[1] + ': ' + ', '.join('ch%d loudest %d average %d' % (c + 1, max(map(abs, a[c::n])) if a else 0, avg(c)) for c in range(n)))
" "$1" "$3"
    else
      echo "  $1: FAILED $(head -c 200 /tmp/bmo-mic.err | tr '\n' ' ')"
    fi
  }
  loudest() { python3 -c "import array; a = array.array('h', open('/tmp/bmo-mic.raw', 'rb').read()); print(max(map(abs, a)) if a else 0)" 2>/dev/null || echo 0; }
  echo "Mic test:"
  rec "as BMO hears it (16 kHz mono)" "plughw:CARD=$CARD,DEV=0" 1 16000
  # BMO averages the two mics: if one is blocked (or dead), its "average"
  # here is far below the other's, and BMO hears everything at half strength.
  rec "each mic (ch1 left, ch2 right)" "plughw:CARD=$CARD,DEV=0" 2 16000
  if [ "$(loudest)" -lt 5 ]; then
    # Silent: try other ways, to find out where the sound stops.
    echo "  Silent. Trying other settings (each is undone after):"
    rec "raw 48 kHz stereo" "hw:CARD=$CARD,DEV=0" 2 48000
    rec "raw 16 kHz stereo" "hw:CARD=$CARD,DEV=0" 2 16000
    amixer -q -c "$CARD" cset name='Capture Volume' 63,63
    for s in 'Left Input Boost Mixer LINPUT1 Volume' 'Right Input Boost Mixer RINPUT1 Volume'; do amixer -q -c "$CARD" cset name="$s" 3; done
    rec "mic gain at maximum" "plughw:CARD=$CARD,DEV=0" 2 16000
    for s in 'Left Boost Mixer LINPUT2 Switch' 'Left Boost Mixer LINPUT3 Switch' 'Right Boost Mixer RINPUT2 Switch' 'Right Boost Mixer RINPUT3 Switch'; do amixer -q -c "$CARD" cset name="$s" on; done
    rec "all inputs on (1, 2 and 3)" "plughw:CARD=$CARD,DEV=0" 2 16000
    for s in 'Left Boost Mixer LINPUT2 Switch' 'Left Boost Mixer LINPUT3 Switch' 'Right Boost Mixer RINPUT2 Switch' 'Right Boost Mixer RINPUT3 Switch'; do amixer -q -c "$CARD" cset name="$s" off; done
    # The chip may only clock its recorder while it's also playing.
    head -c 320000 /dev/zero | aplay -D "plughw:CARD=$CARD,DEV=0" -f S16_LE -r 16000 -c 2 -q 2>/dev/null &
    sleep 0.3
    rec "while playing silence" "plughw:CARD=$CARD,DEV=0" 2 16000
    wait
    alsactl restore "$CARD" 2>/dev/null
  fi
  # The speaker: a short beep (did you hear it at start-up?).
  python3 -c "
import math, struct, wave
w = wave.open('/tmp/bmo-beep.wav', 'wb'); w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
w.writeframes(b''.join(struct.pack('<h', int(8000 * math.sin(2 * math.pi * 880 * i / 16000))) for i in range(8000)))"
  if aplay -D "plughw:CARD=$CARD,DEV=0" -q /tmp/bmo-beep.wav 2>/tmp/bmo-beep.err; then echo "Speaker test: beep played"
  else echo "Speaker test FAILED: $(head -c 200 /tmp/bmo-beep.err)"; fi
  # Does sound really come out? Play a tone and listen for it with the mic.
  python3 /boot/transit-display/pi/speaker-check.py "$CARD"
  echo "Mixer settings now:"
  amixer -c "$CARD" contents 2>&1 | awk '/^numid/ { match($0, /name=.*/); n = substr($0, RSTART + 5) } /: values=/ { sub(/^ *: values=/, ""); print "  " n " = " $0 }'
  echo "Sound cards:"; aplay -l 2>&1 | grep '^card'; arecord -l 2>&1 | grep '^card'
} >> "$LOG" 2>&1
exit 0
