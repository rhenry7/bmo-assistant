# Transit Display

A desk departure board for a Raspberry Pi and a small HDMI screen, drawn as
an 80s/90s LED dot-matrix sign. Swipe between pages:

0. **BMO**: BMO's face (teal, blinking). This is home: the board starts
   here and slides back to it 10 seconds after the last touch.
1. **Transit**: live NYC subway and bus arrivals (MTA), time, weather, and
   service alerts scrolling along the bottom.
2. **Sports**: live score, last result and next game for your teams (ESPN).
3. **Today**: a pixel calendar, the date and the day's weather.

It starts on BMO's face; pages change only when you swipe (or tap), and it
returns to the face after 10 seconds without a touch, unless `autoAdvance`
is on (then pages rotate instead).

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

## Voice: "Hey BMO"

With a USB mic and speaker plugged in, say **"Hey BMO"**: the board jumps to
BMO's face and BMO answers out loud, mouth moving, with the answer on screen.
Say it all at once ("Hey BMO, what's the weather?"), or say "Hey BMO", wait
for the beep, then ask.

BMO answers from what the board already knows (`server/answers.py`): the
weather and rain, the next trains and buses (by line or "my bus"), your
teams' scores and next games, the time and the date. Anything else gets
"I don't know that one yet" until the language model is added.

- `sounds/`: short clips BMO plays: a greeting at startup, and "let me
  think" when an answer is slow (credit in `sounds/README.md`). Add your own
  `.wav` files to any folder; `"clips": false` in `voice` turns them off.
- `server/speak.py` is BMO's voice: Piper (offline text to speech), raised
  in pitch. Hear it on a Mac: `python3 server/speak.py "Hi, I'm BMO"`
  (Piper's Python package in `voice/.venv`; `--pitch`, `--voice`).

- `server/voice.py` listens with `arecord`, finds bursts of speech by
  loudness, and transcribes each with whisper.cpp (`tiny.en`). A burst that
  starts with "Hey BMO" wakes BMO; nothing else is acted on. There's no
  trained wake-word model: whisper only runs while someone is talking.
- The board polls `/api/voice` (`idle`, `listening`, `thinking`, `speaking`,
  `answered`). Preview the face with `?demo&voice=listening`,
  `?demo&voice=thinking:who wrote the jungle book` or
  `?demo&voice=speaking:Rudyard Kipling`.
- `pi/setup-voice.sh` builds whisper.cpp and downloads the speech model,
  Piper and BMO's voice into `/opt/bmo-voice`. It needs internet, takes 10-20 minutes on a Pi 4, and
  runs by itself on the first boot with Wi-Fi (`bmo-voice-setup.service`,
  log in `voice-setup-log.txt` on the card). The status report has a Voice
  section: setup, the sound cards found, and what BMO last heard.
- `config.json` → `voice`: `mic` / `speaker` are `auto` (the first USB sound
  card) or an ALSA device like `plughw:CARD=Device,DEV=0`; `beep` plays the
  "I'm listening" sound; `voiceName` / `speaker_id` / `pitch` pick BMO's voice
  (default: Piper's `en_GB-semaine-medium`, speaker 3 "Poppy", a young British
  woman; license CC BY-NC-SA 4.0, personal use); `enabled: false` turns voice off.
- Tests: `python3 -m unittest discover tests` (made-up audio, no mic needed).
  To try real speech on a laptop: `python3 server/voice.py --file q.wav`
  (16 kHz mono) with whisper.cpp built in `voice/`.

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
