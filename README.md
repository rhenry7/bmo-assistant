# Transit Display

A desk departure board for a Raspberry Pi and a small HDMI screen, drawn as
an 80s/90s LED dot-matrix sign. Swipe between pages:

1. **Transit**: live NYC subway and bus arrivals (MTA), time, weather, and
   service alerts scrolling along the bottom.
2. **Sports**: live score, last result and next game for your teams (ESPN).
3. **Today**: a pixel calendar, the date and the day's weather.

It starts on the transit page; pages change only when you swipe (or tap)
unless `autoAdvance` is on.

Built for a Raspberry Pi 4 running Raspberry Pi OS Bullseye (desktop) with a
Waveshare 10.1" 1024×600 HDMI touchscreen, but any 1024×600 screen works.

## How it works

- `server/display_server.py`: a small Python service on the Pi. It fetches
  the MTA subway feeds and alerts (free, no key), MTA Bus Time (free key),
  Open-Meteo weather (free, no key) and ESPN scores (no key), keeps the last
  good data if a feed fails, and serves the board plus `/api/state`.
- `web/`: the board. `led.js` is the dot-matrix renderer (5×7 pixel font,
  pixel-art icons); `app.js` draws the pages and the carousel.
- `pi/`: Pi setup. `firstrun.sh` runs once on first boot (offline): it
  enables the service, logs in automatically and opens the board full-screen
  in Chromium (`kiosk.sh`, GPU drawing off, which avoids garbled screens on
  some Pi + HDMI panel setups). `status.sh` writes a status report to the
  card's boot partition on every boot (Wi-Fi, live data, touch devices,
  temperature) so it can be checked from a Mac.

## Setup

```
cp config.example.json config.json   # then edit: your stops, location, teams
./scripts/vendor.sh                  # bundle the Python packages (once)
python3 server/display_server.py --port 8098   # preview at http://127.0.0.1:8098
```

Add `?demo` to the preview URL for demo data, `?page=1` to open a page.

### config.json

- `subway`: `stop` + `direction` from the MTA's GTFS `stops.txt`
  (e.g. `G34` + `N`); `label` is what the board shows.
- `buses`: MTA Bus Time stop codes; needs `busTimeKey`
  (free from the MTA developer site).
- `sports`: ESPN `league` (`soccer/all`, `basketball/nba`, …) and team id.
- `autoAdvance` / `pageSeconds`: rotate pages automatically, and how often.
- `nightDim`: hours to dim the screen.

Keep `config.json` private: it has your key and location (it's gitignored).

### Putting it on the Pi

1. Insert the Pi's SD card into your Mac (it mounts as `bootfs`).
2. For Wi-Fi, copy `pi/wpa_supplicant.conf` to the card and fill in your
   network name and password, keeping the quotes.
3. `./scripts/install-to-card.sh`
4. Put the card in the Pi and power it on. It restarts once, then opens the
   board. Later changes: `./scripts/install-to-card.sh --update`.

If something's off, put the card back in the Mac and read
`bootfs/transit-display/status.txt` and `firstrun-log.txt`.
