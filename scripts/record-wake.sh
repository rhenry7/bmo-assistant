#!/bin/bash
# Records real "Hey BMO"s and everyday talk on BMO's own mic, to train the
# wake model on (wake-model/README.md, "Real voices"). BMO stops listening
# while it records (only one program can have the mic), then restarts.
#
#   ./scripts/record-wake.sh [who] [wake seconds] [talk seconds]
#   ./scripts/record-wake.sh me 150 150     # the default: 2.5 min each
#
# BMO beeps once: start saying "Hey BMO" (just that, a second or two apart,
# near and far, loud and quiet, fast and slow). Two beeps: talk normally
# (include "hey Nemo", "be more careful", "maybe more"; a TV on is good).
# Three beeps: done. The WAVs go to wake-model/corpus/recordings/ (not in git).
# Then: /usr/bin/python3 scripts/cut-clips.py wake-model/corpus/recordings/<file>...
set -euo pipefail
cd "$(dirname "$0")/.."
WHO=${1:-me}
WAKE_S=${2:-150}
TALK_S=${3:-150}
PI=${PI:-$USER@raspberrypi.local}
APP=/boot/transit-display
KEY=$HOME/.ssh/bmo_pi
SSH=(ssh -i "$KEY" -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=5 -o ServerAliveCountMax=6)
OUT=wake-model/corpus/recordings
mkdir -p "$OUT"
STAMP=$(date +%Y%m%d-%H%M)

# BMO's mic and speaker, as config.json names them ("auto": the Pi's default).
read -r MIC SPEAKER < <(/usr/bin/python3 -c "
import json; v = json.load(open('config.json')).get('voice', {})
d = lambda k: v.get(k, 'auto') if v.get(k, 'auto') != 'auto' else 'default'
print(d('mic'), d('speaker'))")

"${SSH[@]}" "$PI" true || { echo "Can't reach $PI: is BMO on?"; exit 1; }

restart() {
  echo "Restarting BMO..."
  ./scripts/deploy.sh --restart >/dev/null || echo "Restart failed: run ./scripts/deploy.sh --restart"
}
trap restart EXIT

beeps() {  # [how many]
  "${SSH[@]}" "$PI" "python3 -c \"
import sys; sys.path.insert(0, '$APP/server'); import voice
open('/tmp/bmo-rec-beep.wav', 'wb').write(voice.beep_wav())\"
    for i in \$(seq $1); do aplay -q -D '$SPEAKER' /tmp/bmo-rec-beep.wav; sleep 0.15; done" || true
}

record() {  # [kind] [seconds]
  local file="$OUT/$STAMP-$WHO-$1.wav"
  "${SSH[@]}" "$PI" "arecord -q -D '$MIC' -f S16_LE -r 16000 -c 1 -d $2 -t wav" > "$file"
  echo "  saved $file ($(( $(stat -f %z "$file") / 32000 )) s)"
}

echo "Stopping BMO's listening (the board goes blank until it restarts)..."
"${SSH[@]}" "$PI" "sudo systemctl stop transit-display.service"
sleep 1

echo
echo "=== 1/2: say \"Hey BMO\" — just that — every couple of seconds for $WAKE_S s ==="
echo "    near and far, loud and quiet, fast and slow; leave a gap between them"
beeps 1
record wake "$WAKE_S"

echo
echo "=== 2/2: now talk normally for $TALK_S s (no \"Hey BMO\") ==="
echo "    include near-misses: \"hey Nemo\", \"hey memo\", \"be more careful\", \"maybe more\""
beeps 2
sleep 1
record talk "$TALK_S"
beeps 3
echo
echo "Done. Next: /usr/bin/python3 scripts/cut-clips.py $OUT/$STAMP-$WHO-*.wav"
