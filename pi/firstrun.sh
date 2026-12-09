#!/bin/bash
# Runs once, on the Pi's next boot (from cmdline.txt, the way Raspberry Pi
# Imager does it). Everything here works offline: the board's packages are
# bundled on the card. Then it removes itself from cmdline.txt and reboots
# straight into the board.
#
# Also runs from inside Raspberry Pi Imager's own first-boot script (your
# user and Wi-Fi), with --chained: then Imager's script cleans up after.
set +e
# The card's boot partition is /boot on Bullseye and /boot/firmware on
# Bookworm. Everything else refers to /boot/transit-display, so on Bookworm
# that becomes a link to the real folder.
BOOT=/boot
[ -d /boot/firmware/transit-display ] && BOOT=/boot/firmware
[ "$BOOT" = /boot ] || ln -sfn "$BOOT/transit-display" /boot/transit-display
APP=/boot/transit-display
USER_NAME=$(getent passwd 1000 | cut -d: -f1)
LOG=$APP/firstrun-log.txt
{
  echo "=== firstrun $(date) user=$USER_NAME boot=$BOOT $* ==="

  # The board's service: serves the page + fetches live data, on every boot.
  sed "s/__USER__/$USER_NAME/" "$APP/pi/transit-display.service" > /etc/systemd/system/transit-display.service
  cp "$APP/pi/transit-display-status.service" /etc/systemd/system/
  # BMO's ears and voice: built once, on the first boot with internet (see setup-voice.sh).
  cp "$APP/pi/bmo-voice-setup.service" /etc/systemd/system/
  # The WM8960 audio HAT's mics and speaker, switched on each boot (audio-hat.sh).
  cp "$APP/pi/bmo-audio.service" /etc/systemd/system/
  cp "$APP/pi/bmo-logs.service" "$APP/pi/bmo-logs.timer" /etc/systemd/system/
  systemctl enable transit-display.service transit-display-status.service bmo-voice-setup.service bmo-audio.service bmo-logs.timer

  # When the CPU is busy, BMO's ears and voice (whisper and Piper, run by
  # transit-display.service in system.slice) come before the desktop and the
  # board's browser (user.slice): half the default share. Only matters while
  # both want the CPU; an idle share is never wasted.
  mkdir -p /etc/systemd/system/user.slice.d
  printf '[Slice]\nCPUWeight=50\n' > /etc/systemd/system/user.slice.d/50-bmo-cpu.conf

  # The board's Shut down button (settings page): let the desktop user shut
  # the Pi down without a password. Checked with visudo before it's put in place.
  echo "$USER_NAME ALL=(root) NOPASSWD: /sbin/shutdown, /usr/sbin/shutdown" > /tmp/bmo-shutdown
  if visudo -cf /tmp/bmo-shutdown; then install -m 0440 /tmp/bmo-shutdown /etc/sudoers.d/bmo-shutdown; fi
  rm -f /tmp/bmo-shutdown

  # The Mac's key for scripts/deploy.sh (put on the card by
  # install-to-card.sh): the Mac can then log in without a password.
  if [ -s "$APP/authorized_keys" ]; then
    HOME_DIR=$(getent passwd 1000 | cut -d: -f6)
    install -d -m 700 -o "$USER_NAME" -g "$USER_NAME" "$HOME_DIR/.ssh"
    touch "$HOME_DIR/.ssh/authorized_keys"
    while read -r key; do
      [ -n "$key" ] && ! grep -qxF "$key" "$HOME_DIR/.ssh/authorized_keys" && echo "$key" >> "$HOME_DIR/.ssh/authorized_keys"
    done < "$APP/authorized_keys"
    chown "$USER_NAME:$USER_NAME" "$HOME_DIR/.ssh/authorized_keys"
    chmod 600 "$HOME_DIR/.ssh/authorized_keys"
    echo "deploy key: installed"
  fi

  # The earlier, internet-dependent installer isn't needed any more.
  systemctl disable transit-display-setup.service 2>/dev/null
  rm -f /etc/systemd/system/transit-display-setup.service

  # Open the board full-screen when the desktop starts.
  cp "$APP/pi/transit-display-kiosk.desktop" /etc/xdg/autostart/
  # ...and in the menu (Raspberry menu → Accessories → BMO), to reopen it after
  # closing it with a 5-second press.
  cp "$APP/pi/transit-display-kiosk.desktop" /usr/share/applications/

  # Bookworm's desktop runs on Wayland, where kiosk.sh's screen settings
  # don't work: use the X11 desktop, as on Bullseye. Never blank the screen.
  # (Bullseye's raspi-config has no do_wayland; that's fine.)
  if command -v raspi-config >/dev/null; then
    raspi-config nonint do_wayland W1 && echo "desktop: X11"
    raspi-config nonint do_blanking 1 && echo "screen blanking: off"
    # SSH on, so the Mac can send changes over Wi-Fi (scripts/deploy.sh).
    raspi-config nonint do_ssh 0 && echo "ssh: on"
  fi

  # Boot to the desktop, logged in automatically (no password prompt).
  systemctl set-default graphical.target
  CONF=/etc/lightdm/lightdm.conf
  if grep -q '^autologin-user=' "$CONF"; then
    sed -i "s/^autologin-user=.*/autologin-user=$USER_NAME/" "$CONF"
  elif grep -q '^#autologin-user=' "$CONF"; then
    sed -i "s/^#autologin-user=.*/autologin-user=$USER_NAME/" "$CONF"
  else
    sed -i "/^\[Seat:\*\]/a autologin-user=$USER_NAME" "$CONF"
  fi
  grep -n '^autologin-user=' "$CONF"

  # Never blank the screen.
  mkdir -p /etc/X11/xorg.conf.d
  printf 'Section "ServerFlags"\n  Option "BlankTime" "0"\n  Option "StandbyTime" "0"\n  Option "SuspendTime" "0"\n  Option "OffTime" "0"\nEndSection\n' \
    > /etc/X11/xorg.conf.d/10-transit-display-noblank.conf

  echo "=== done ==="
} >> "$LOG" 2>&1

# Inside Imager's script, it removes itself; otherwise remove this one.
if [ "${1:-}" != --chained ]; then
  rm -f "$BOOT/firstrun.sh"
  sed -i 's| systemd.run.*||g' "$BOOT/cmdline.txt"
fi
exit 0
