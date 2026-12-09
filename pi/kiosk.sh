#!/bin/bash
# Opens the board full-screen when the desktop starts.
xset s off; xset s noblank; xset -dpms
# Once: scripts/deploy.sh reruns this script, which mustn't add another one.
command -v unclutter >/dev/null && ! pgrep -x unclutter >/dev/null && unclutter -idle 0.5 -root &

# Wait for the board's service (up to two minutes): Chromium doesn't retry a
# page that didn't answer.
for _ in $(seq 120); do
  curl -sf http://127.0.0.1:8080/api/state >/dev/null && break
  sleep 1
done

# --disable-gpu: Chromium's GPU drawing garbles the screen on some Pi +
# HDMI panel setups; a departure board doesn't need it.
# --password-store=basic: with automatic login the desktop's keyring stays
# locked, and Chromium asks for its password ("Authentication required") on
# every boot. The board saves no passwords, so it doesn't need the keyring.
# --no-first-run, --disable-background-networking, --disable-component-update:
# no first-run setup, update checks or downloads in the background; the board
# only talks to its own service.
# nice: when the CPU is busy, BMO's ears (whisper) come first; see also
# firstrun.sh's user.slice CPUWeight.
# Bullseye/Bookworm call it chromium-browser; newer Pi OS, chromium.
BROWSER=$(command -v chromium-browser || command -v chromium)
exec nice -n 10 "$BROWSER" --kiosk --password-store=basic --incognito --noerrdialogs --disable-infobars \
  --no-first-run --disable-background-networking --disable-component-update \
  --disable-gpu --disable-gpu-compositing --disable-features=VizDisplayCompositor \
  --disable-session-crashed-bubble --overscroll-history-navigation=0 \
  --disable-pinch --check-for-update-interval=31536000 \
  "http://127.0.0.1:8080/?kiosk"
