#!/bin/bash
# Runs once, on the Pi's next boot (from cmdline.txt, the way Raspberry Pi
# Imager does it). Everything here works offline: the board's packages are
# bundled on the card. Then it removes itself from cmdline.txt and reboots
# straight into the board.
set +e
APP=/boot/transit-display
USER_NAME=$(getent passwd 1000 | cut -d: -f1)
LOG=$APP/firstrun-log.txt
{
  echo "=== firstrun $(date) user=$USER_NAME ==="

  # The board's service: serves the page + fetches live data, on every boot.
  sed "s/__USER__/$USER_NAME/" "$APP/pi/transit-display.service" > /etc/systemd/system/transit-display.service
  cp "$APP/pi/transit-display-status.service" /etc/systemd/system/
  # BMO's ears: built once, on the first boot with internet (see setup-voice.sh).
  cp "$APP/pi/bmo-voice-setup.service" /etc/systemd/system/
  systemctl enable transit-display.service transit-display-status.service bmo-voice-setup.service

  # The earlier, internet-dependent installer isn't needed any more.
  systemctl disable transit-display-setup.service 2>/dev/null
  rm -f /etc/systemd/system/transit-display-setup.service

  # Open the board full-screen when the desktop starts.
  cp "$APP/pi/transit-display-kiosk.desktop" /etc/xdg/autostart/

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

rm -f /boot/firstrun.sh
sed -i 's| systemd.run.*||g' /boot/cmdline.txt
exit 0
