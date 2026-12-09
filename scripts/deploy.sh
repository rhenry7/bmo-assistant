#!/bin/bash
# Sends the board's changes to the Pi over the network (SSH), instead of
# moving the SD card. It copies the same files as install-to-card.sh, then
# restarts BMO so the changes show.
#
#   ./scripts/deploy.sh             # copy, restart the board, reopen the screen
#   ./scripts/deploy.sh --setup     # ...and redo the Pi's setup (service files,
#                                   #    autostart: pi/firstrun.sh), for changes in pi/*.service
#   ./scripts/deploy.sh --reboot    # copy, then restart the whole Pi
#   ./scripts/deploy.sh --logs      # just show the Pi's BMO logs
#
# The Pi: PI=user@host (default: your Mac username @raspberrypi.local).
# One-time setup: see "Deploying over the network" in docs/CONTEXT.md.
set -euo pipefail
cd "$(dirname "$0")/.."
PI=${PI:-$USER@raspberrypi.local}
APP=/boot/transit-display        # a link to /boot/firmware/transit-display on Bookworm
# The key install-to-card.sh made and put on the card (pi/firstrun.sh installs it).
KEY=$HOME/.ssh/bmo_pi
SSH_OPTS="-i $KEY -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=8 -o StrictHostKeyChecking=accept-new"
SSH=(ssh $SSH_OPTS)

"${SSH[@]}" "$PI" true 2>/dev/null || {
  echo "Can't log in to $PI without a password."
  echo "Is the Pi on? Its SSH and key are set up by a full card install"
  echo "(./scripts/install-to-card.sh, then one boot). See docs/CONTEXT.md."
  echo "After a reflash, forget the old Pi first: ssh-keygen -R ${PI#*@}"
  exit 1
}

if [ "${1:-}" = "--logs" ]; then
  "${SSH[@]}" "$PI" "tail -n 25 $APP/bmo-log.txt; echo; tail -n 15 /var/log/bmo-voice-setup.log 2>/dev/null; echo; systemctl --no-pager --lines=0 status transit-display bmo-audio bmo-voice-setup | grep -E '●|Active:'"
  exit 0
fi

"${SSH[@]}" "$PI" "sudo -n true && command -v rsync >/dev/null" || {
  echo "The Pi needs rsync and password-free sudo for $PI (run: sudo apt install -y rsync)."
  exit 1
}

[ -f config.json ] || { echo "Create config.json first (copy config.example.json)."; exit 1; }
[ -d vendor ] || ./scripts/vendor.sh

echo "Copying to $PI:$APP ..."
export COPYFILE_DISABLE=1
# -t and --modify-window: only changed files are sent (the card's FAT
# partition keeps times to 2 s). --delete only inside these folders, so
# the logs next to them stay.
rsync -rt --modify-window=2 --delete --itemize-changes \
  --exclude '__pycache__' --exclude '.DS_Store' --exclude 'wpa_supplicant.conf' \
  -e "ssh $SSH_OPTS" --rsync-path="sudo rsync" \
  web server pi vendor data sounds config.json "$PI:$APP/" | { grep -v '^\.' || true; }
"${SSH[@]}" "$PI" sync

if [ "${1:-}" = "--setup" ]; then
  echo "Redoing the Pi's setup (pi/firstrun.sh)..."
  "${SSH[@]}" "$PI" "sudo bash $APP/pi/firstrun.sh --chained && sudo systemctl daemon-reload && tail -n 20 $APP/firstrun-log.txt"
fi

if [ "${1:-}" = "--reboot" ]; then
  echo "Restarting the Pi..."
  "${SSH[@]}" "$PI" "sudo systemctl reboot" || true
  exit 0
fi

echo "Restarting the board..."
"${SSH[@]}" "$PI" "sudo systemctl restart transit-display.service"
# Reopen the full-screen page so it loads the new files (kiosk.sh waits for
# the board's service to answer first).
"${SSH[@]}" "$PI" 'pkill -f "chromium.*127.0.0.1:8080" || true; sleep 1
  DISPLAY=:0 XAUTHORITY=$HOME/.Xauthority setsid nohup bash '"$APP"'/pi/kiosk.sh >/dev/null 2>&1 < /dev/null &'
echo "Done."
