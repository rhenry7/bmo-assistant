#!/bin/bash
# Opens the board full-screen when the desktop starts.
xset s off; xset s noblank; xset -dpms
command -v unclutter >/dev/null && unclutter -idle 0.5 -root &

# Wait for the board's service (up to a minute).
for _ in $(seq 60); do
  curl -sf http://127.0.0.1:8080/api/state >/dev/null && break
  sleep 1
done

# --disable-gpu: Chromium's GPU drawing garbles the screen on some Pi +
# HDMI panel setups; a departure board doesn't need it.
exec chromium-browser --kiosk --incognito --noerrdialogs --disable-infobars \
  --disable-gpu --disable-gpu-compositing --disable-features=VizDisplayCompositor \
  --disable-session-crashed-bubble --overscroll-history-navigation=0 \
  --disable-pinch --check-for-update-interval=31536000 \
  http://127.0.0.1:8080/
