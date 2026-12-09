#!/bin/bash
# Copies the board onto a Raspberry Pi OS SD card (Bullseye, or 64-bit
# Bookworm) mounted on a Mac as "bootfs", sets up the one-time first boot
# (see pi/firstrun.sh), and ejects it. Safe to re-run: it only updates files and adds the first-boot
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
# Keep Spotlight from writing its index onto the card (less to go wrong on
# the FAT partition).
touch "$CARD/.metadata_never_index"
mkdir -p "$CARD/transit-display"
# -t and --modify-window: only changed files are written (FAT keeps times to
# 2 s); without them every file was rewritten on each install. Fewer writes
# to the FAT partition = less to lose if the power goes.
rsync -rt --modify-window=2 --delete --exclude '__pycache__' --exclude '.DS_Store' --exclude 'wpa_supplicant.conf' \
  web server pi vendor data sounds "$CARD/transit-display/"
cp config.json "$CARD/transit-display/config.json"

# A key just for BMO, so scripts/deploy.sh can send changes over Wi-Fi without
# a password. Its public half goes on the card; pi/firstrun.sh installs it
# (and turns SSH on) at the next first boot.
KEY=$HOME/.ssh/bmo_pi
if [ ! -f "$KEY" ]; then
  mkdir -p "$HOME/.ssh" && chmod 700 "$HOME/.ssh"
  ssh-keygen -q -t ed25519 -N "" -C "bmo-deploy" -f "$KEY"
  echo "Made the deploy key $KEY."
fi
cp "$KEY.pub" "$CARD/transit-display/authorized_keys"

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
  # The Pi sees this partition as /boot on Bullseye, /boot/firmware on
  # Bookworm (whose card has the Pi 5's kernel_2712.img).
  PI_BOOT=/boot
  [ -f "$CARD/kernel_2712.img" ] && PI_BOOT=/boot/firmware
  echo "Pi OS boot folder: $PI_BOOT"
  if [ -f "$CARD/firstrun.sh" ] && ! grep -q "transit-display" "$CARD/firstrun.sh"; then
    # A fresh card from Raspberry Pi Imager: its first-boot script sets up
    # your user and Wi-Fi. Run ours from inside it, before it cleans up.
    awk -v boot="$PI_BOOT" '
      !done && /^rm -f .*firstrun\.sh/ {
        print "# Transit Display / BMO setup (added by install-to-card.sh)"
        print "bash " boot "/transit-display/pi/firstrun.sh --chained"
        done = 1
      }
      { print }
      END { if (!done) exit 1 }' "$CARD/firstrun.sh" > "$CARD/firstrun.sh.new" \
      || { rm -f "$CARD/firstrun.sh.new"; echo "Couldn't find the end of Imager's first-boot script; nothing changed."; exit 1; }
    mv "$CARD/firstrun.sh.new" "$CARD/firstrun.sh"
    echo "Added the board's setup to Imager's first-boot script."
  elif [ -f "$CARD/firstrun.sh" ]; then
    echo "First-boot setup already in place."
  else
    # A card that has already started up once: our own first boot.
    cp pi/firstrun.sh "$CARD/firstrun.sh"
    [ -f "$CARD/cmdline.txt.before-transit-display" ] || cp "$CARD/cmdline.txt" "$CARD/cmdline.txt.before-transit-display"
    if ! grep -q 'systemd.run=' "$CARD/cmdline.txt"; then
      printf '%s systemd.run=%s/firstrun.sh systemd.run_success_action=reboot systemd.unit=kernel-command-line.target\n' \
        "$(tr -d '\n' < "$CARD/cmdline.txt")" "$PI_BOOT" > "$CARD/cmdline.txt"
    fi
  fi
  if [ ! -f "$CARD/wpa_supplicant.conf" ] && [ "$PI_BOOT" = /boot ] && ! grep -q 'imager_custom set_wlan\|wpa_supplicant' "$CARD/firstrun.sh"; then
    echo "Tip: for Wi-Fi, copy pi/wpa_supplicant.conf to $CARD/ and fill in your network (keep the quotes)."
  fi
fi

dot_clean -m "$CARD" 2>/dev/null || true
sync
if [ -n "${NO_EJECT:-}" ]; then echo "Done; the card is still mounted (NO_EJECT)."; exit 0; fi
for _ in 1 2 3; do diskutil eject "$CARD" && exit 0; sleep 3; done
echo "Couldn't eject yet; eject the card in Finder."
