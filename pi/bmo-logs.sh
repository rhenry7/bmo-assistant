#!/bin/bash
# Copies BMO's voice and answer lines from the journal to the card
# (bmo-log.txt, readable on a Mac). The board runs as the desktop user, who
# can't write to /boot. Written to a temporary file first and only swapped in
# when something changed, so pulling the power can't leave it half-written.
OUT=/boot/transit-display/bmo-log.txt
journalctl -u transit-display.service --since "-3 days" -o short --no-pager 2>/dev/null \
  | grep -E "voice:|brain:|volume:|shutdown:|Traceback|Error" | tail -n 3000 > /tmp/bmo-log.txt
if ! cmp -s /tmp/bmo-log.txt "$OUT"; then
  cp /tmp/bmo-log.txt "$OUT.new" && sync && mv "$OUT.new" "$OUT" && sync
fi
