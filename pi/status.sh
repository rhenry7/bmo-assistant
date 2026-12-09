#!/bin/bash
# Writes a status report to the boot partition (readable on a Mac) on every
# boot: Wi-Fi, internet, and how far the Transit Display setup got.
OUT=/boot/transit-display/status.txt
{
  echo "=== Transit Display status $(date) ==="
  echo "Pi model: $(tr -d '\0' </proc/device-tree/model 2>/dev/null)"
  echo "OS: $(. /etc/os-release; echo "$PRETTY_NAME")"
  echo "First user: $(getent passwd 1000 | cut -d: -f1)"
  echo
  echo "--- Wi-Fi ---"
  echo "Radio blocked?"; rfkill list wifi 2>/dev/null | sed 's/^/  /'
  if iwgetid -r >/dev/null 2>&1; then echo "Connected to Wi-Fi: yes"; else echo "Connected to Wi-Fi: NO"; fi
  echo "Wi-Fi country: $(wpa_cli -i wlan0 get country 2>/dev/null)"
  wpa_cli -i wlan0 status 2>/dev/null | grep -E '^(wpa_state|ip_address)=' | sed 's/^/  /'
  echo "Wi-Fi config has a network: $(grep -c 'ssid=' /etc/wpa_supplicant/wpa_supplicant.conf 2>/dev/null)"
  # Bookworm: Wi-Fi is NetworkManager's.
  command -v nmcli >/dev/null && nmcli -t -f NAME,TYPE,DEVICE connection show --active 2>/dev/null | sed 's/^/  nm: /'
  echo
  echo "--- Internet ---"
  ip -4 -o addr show | awk '{print "  " $2 " " $4}'
  if curl -sf --max-time 15 -o /dev/null "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-g"; then
    echo "  MTA train feed reachable: yes"
  else
    echo "  MTA train feed reachable: NO"
  fi
  echo "  board's live data:"
  curl -sf --max-time 10 http://127.0.0.1:8080/api/state | python3 -c '
import json, sys, time
d = json.load(sys.stdin); now = time.time() * 1000
for a in d["arrivals"]:
    mins = [round((t - now) / 60000) for t in a["times"]][:3]
    print("    %s %s: %s %s" % (a["route"], a["dest"], mins, a.get("note") or ""))
w = d.get("weather") or {}
print("    weather: %s %s" % (w.get("temp"), w.get("summary")))
for name, err in (d.get("errors") or {}).items():
    print("    FAILING %s: %s" % (name, err))
' 2>&1 || echo "    (board service not answering)"
  echo
  echo "--- Touch & USB ---"
  echo "  USB devices:"; lsusb 2>/dev/null | sed 's/^/    /'
  echo "  input devices (touch shows here when it's detected):"
  grep -E '^N: Name=' /proc/bus/input/devices 2>/dev/null | sed 's/^N: Name=/    /'
  echo
  echo "--- BMO (voice and answers) ---"
  echo "  voice setup: $(systemctl is-active bmo-voice-setup.service 2>&1); installed: $([ -f /opt/bmo-voice/.done-v6 ] && echo yes || echo no)"
  echo "  microphones:"; arecord -l 2>/dev/null | grep '^card' | sed 's/^/    /'
  echo "  speakers:"; aplay -l 2>/dev/null | grep '^card' | sed 's/^/    /'
  echo "  audio HAT log:"; tail -n 22 /boot/transit-display/audio-log.txt 2>/dev/null | grep -v '^  [a-z]*id=' | sed 's/^/    /'
  echo "  voice now: $(curl -sf --max-time 5 http://127.0.0.1:8080/api/voice || echo '(no answer)')"
  echo "  test question: $(curl -sf --max-time 30 'http://127.0.0.1:8080/api/ask?quiet=1&q=what%27s%20the%20weather' || echo '(no answer)')"
  echo "  BMO log (all of it: bmo-log.txt on the card):"; journalctl -u transit-display.service -b --no-pager 2>/dev/null | grep -E 'voice:|brain:' | tail -n 20 | sed 's/^/    /'
  echo
  echo "--- Heat & power ---"
  echo "  temperature: $(vcgencmd measure_temp 2>/dev/null | cut -d= -f2)"
  T=$(vcgencmd get_throttled 2>/dev/null | cut -d= -f2)
  echo "  throttled flags: $T  (0x0 = never slowed down; anything else = low power or heat at some point)"
  echo
  echo "--- Setup ---"
  echo "  setup service: $(systemctl is-enabled transit-display-setup.service 2>&1) / $(systemctl is-active transit-display-setup.service 2>&1)"
  echo "  board service: $(systemctl is-enabled transit-display.service 2>&1) / $(systemctl is-active transit-display.service 2>&1)"
  echo "  autologin: $(grep -h '^autologin-user' /etc/lightdm/lightdm.conf 2>/dev/null || echo off)"
  echo "  last setup log lines:"; tail -n 25 /var/log/transit-display-setup.log 2>/dev/null | sed 's/^/    /'
  echo "  setup service journal:"; journalctl -u transit-display-setup.service -b --no-pager -n 15 2>/dev/null | sed 's/^/    /'
} > "$OUT" 2>&1
