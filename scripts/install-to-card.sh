#!/bin/bash
# Copies the board onto a Raspberry Pi OS (Bullseye) SD card mounted on a Mac
# as "bootfs", sets up the one-time first boot (see pi/firstrun.sh), and
# ejects it. Safe to re-run: it only updates files and adds the first-boot
# step once; the original cmdline.txt is kept as cmdline.txt.before-transit-display.
#
#   ./scripts/install-to-card.sh            # full install (first time)
#   ./scripts/install-to-card.sh --update   # just update the board's files
#   NO_EJECT=1 ./scripts/install-to-card.sh --update   # ...and leave the card mounted
set -euo pipefail
cd "$(dirname "$0")/.."
CARD=/Volumes/bootfs
[ -d "$CARD" ] || { echo "No card at $CARD. Insert the SD card first."; exit 1; }
[ -f config.json ] || { echo "Create config.json first (copy config.example.json)."; exit 1; }
[ -d vendor ] || ./scripts/vendor.sh

export COPYFILE_DISABLE=1   # no macOS ._ files on the card
mkdir -p "$CARD/transit-display"
rsync -r --delete --exclude '__pycache__' --exclude '.DS_Store' --exclude 'wpa_supplicant.conf' \
  web server pi vendor data sounds "$CARD/transit-display/"
cp config.json "$CARD/transit-display/config.json"

# An audio HAT ("audioHat": "wm8960" in config.json): its driver is switched on
# in config.txt (read at boot), once.
HAT=$(/usr/bin/python3 -c 'import json; print(json.load(open("config.json")).get("audioHat", ""))')
if [ "$HAT" = "wm8960" ] && ! grep -q '^dtoverlay=wm8960-soundcard' "$CARD/config.txt"; then
  [ -f "$CARD/overlays/wm8960-soundcard.dtbo" ] || echo "Warning: this card's Pi OS has no wm8960-soundcard driver."
  [ -f "$CARD/config.txt.before-audio-hat" ] || cp "$CARD/config.txt" "$CARD/config.txt.before-audio-hat"
  printf '
[all]
# WM8960 audio HAT (BMO'"'"'s mics and speaker)
dtparam=i2c_arm=on
dtparam=i2s=on
dtoverlay=wm8960-soundcard
' >> "$CARD/config.txt"
  echo "Turned on the WM8960 audio HAT in config.txt."
fi

if [ "${1:-}" != "--update" ]; then
  # A fresh card from Raspberry Pi Imager has its own first-boot script (your
  # username, password and Wi-Fi). Ours would replace it, so boot the Pi once first.
  if [ -f "$CARD/firstrun.sh" ] && ! grep -q "transit-display" "$CARD/firstrun.sh"; then
    echo "This card still has Raspberry Pi Imager's first-boot setup (user, Wi-Fi)."
    echo "Put it in the Pi, let it start up to the desktop once, then run this again."
    exit 1
  fi
  cp pi/firstrun.sh "$CARD/firstrun.sh"
  [ -f "$CARD/cmdline.txt.before-transit-display" ] || cp "$CARD/cmdline.txt" "$CARD/cmdline.txt.before-transit-display"
  if ! grep -q 'systemd.run=' "$CARD/cmdline.txt"; then
    printf '%s systemd.run=/boot/firstrun.sh systemd.run_success_action=reboot systemd.unit=kernel-command-line.target\n' \
      "$(tr -d '\n' < "$CARD/cmdline.txt")" > "$CARD/cmdline.txt"
  fi
  if [ ! -f "$CARD/wpa_supplicant.conf" ]; then
    echo "Tip: for Wi-Fi, copy pi/wpa_supplicant.conf to $CARD/ and fill in your network (keep the quotes)."
  fi
fi

dot_clean -m "$CARD" 2>/dev/null || true
sync
if [ -n "${NO_EJECT:-}" ]; then echo "Done; the card is still mounted (NO_EJECT)."; exit 0; fi
for _ in 1 2 3; do diskutil eject "$CARD" && exit 0; sleep 3; done
echo "Couldn't eject yet; eject the card in Finder."
