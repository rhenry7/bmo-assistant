# BMO Assistant

A desk departure board for a Raspberry Pi and a small HDMI screen, drawn as
an 80s/90s LED dot-matrix sign, with BMO's face in front. Swipe between pages:

0. **BMO**: BMO's smile, blinking every few seconds (`web/faces/`). This is
   home: the board starts here and slides back to it 5 minutes after the
   last touch.
1. **Transit**: live NYC subway and bus arrivals (MTA), time, weather, and
   service alerts scrolling along the bottom.
2. **Sports**: live score, last result and next game for your teams (ESPN).
3. **Today**: a pixel calendar, the date and the day's weather.

It starts on BMO's face; pages change only when you swipe (or tap), and it
returns to the face after 5 minutes without a touch (`homeAfterSeconds`), unless `autoAdvance` is
on (then pages rotate instead).

**Ask BMO**: say "Hey BMO, will it rain tomorrow?" (with a USB mic and
speaker) or type a question, and BMO answers from the board's own data:
weather, trains, buses, your teams' scores and standings, the date. Anything
else is looked up on Wikipedia (or Claude with web search, if you add a key).
The question and answer show under BMO's face.

Built for a Raspberry Pi 4 running Raspberry Pi OS Bullseye (desktop) with a
Waveshare 10.1" 1024×600 HDMI touchscreen, but any 1024×600 screen works.

## How it works

- `server/display_server.py`: a small Python service on the Pi. It fetches
  the MTA subway feeds and alerts (free, no key), MTA Bus Time (free key),
  Open-Meteo weather (free, no key) and ESPN scores (no key), keeps the last
  good data if a feed fails, and serves the board plus `/api/state`.
- `server/brain.py`: BMO's answers. Matches a question to one of the intents
  in `data/intents.json` (rules first, then the nearest example phrasing),
  fills in the details (day, team, train, direction), and fills in a spoken
  answer from the board's data. Never makes facts up: how it works is in
  `docs/brain.md`.
- `server/voice.py`, `speak.py`: "Hey BMO" with a USB mic (whisper.cpp) and
  BMO's voice (Piper), both installed on the Pi by `pi/setup-voice.sh` on the
  first boot with internet.
- `web/`: the board. `led.js` is the dot-matrix renderer (5×7 pixel font,
  pixel-art icons); `app.js` draws the pages, BMO's face and the carousel.
- **BMO's face** shows what BMO is doing, with no words on screen:
  - **listening** (after "Hey BMO"): `think-3` and `think-4` in turn
  - **thinking:** eyes glancing
  - **speaking:** the mouth moving, only while sound plays

  `"restFace": "sleepy"` in config.json rests on a sleepy face instead, instead of the smile.
- **Settings page** (the last page, after weather):
  - **− / +** change the speaker volume in 10% steps, with a beep at the new level. 90% is the chip's 0 dB. The setting is kept in `~/.config/bmo/volume` on the Pi.
  - **SHUT DOWN** asks for a second tap within 4 s, then shuts the Pi down. Unplug once the green light stops.
  - `firstrun.sh` allows the desktop user to run `shutdown` without a password (`/etc/sudoers.d/bmo-shutdown`).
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

Add `?demo` to the preview URL for demo data, `?page=2` to open a page (`?demo&timer=600` shows a 10 minute timer).

Ask BMO without a mic:

```
python3 server/brain.py "will it rain tomorrow"     # one question, live data
python3 server/brain.py                             # type questions
curl "http://127.0.0.1:8098/api/ask?q=did+the+knicks+win"   # the running board
/usr/bin/python3 -m unittest discover -s tests      # tests (no internet needed)
```

### config.json

- `subway`: `stop` + `direction` from the MTA's GTFS `stops.txt`
  (e.g. `G34` + `N`); `label` is what the board shows.
- `buses`: MTA Bus Time stop codes; needs `busTimeKey`
  (free from the MTA developer site).
- `sports`: ESPN `league` (`soccer/all`, `basketball/nba`, …) and team id.
  For standings, a soccer team under `soccer/all` also needs
  `standingsLeague` (`soccer/eng.1` for the Premier League). `aliases`: other
  names BMO should know the team by (`gunners`).
- `walkMin` on each subway stop and bus stop: minutes to walk there, for
  "when should I leave?". Subway `aliases`: other names for that direction
  (`queens` for Court Sq).
- `brain`: `wikipedia` (look up questions BMO can't answer from its data),
  `bufferMin` (minutes to get out the door), `cloud.apiKey` (an Anthropic API
  key: unknown questions then go to Claude with web search, about 1–1.5¢
  each; empty = Wikipedia only).
- `voice`: the mic and speaker (`auto` = the first USB one), BMO's voice.
- `audioHat`: `"wm8960"` for the Waveshare WM8960 audio HAT. The install
  script switches its driver on in the card's `config.txt`, and
  `pi/audio-hat.sh` switches on its mics and speaker on every boot (volumes at
  the top of that script; log in `audio-log.txt` on the card). Set `voice.mic`
  and `voice.speaker` to `plughw:CARD=wm8960soundcard,DEV=0`.
- `autoAdvance` / `pageSeconds`: rotate pages automatically, and how often.
- `nightDim`: hours to dim the screen.
- `flip`: `true` turns the board (and swipes) upside down, for a screen
  mounted the other way up.

Keep `config.json` private: it has your key and location (it's gitignored).

### Putting it on the Pi

1. Insert the Pi's SD card into your Mac (it mounts as `bootfs`).
2. For Wi-Fi, copy `pi/wpa_supplicant.conf` to the card and fill in your
   network name and password, keeping the quotes.
3. `./scripts/install-to-card.sh` (a card fresh from Raspberry Pi Imager with
   its own user/Wi-Fi settings has to boot in the Pi once first; the script
   says so rather than overwrite them)
4. Put the card in the Pi and power it on. It restarts once, then opens the
   board. Later changes: `./scripts/install-to-card.sh --update`.

### Getting to the Raspberry Pi desktop

The board fills the screen. To get to the desktop (e.g. to change settings):

- **Touch:** press and hold anywhere on the board for 5 seconds (a green bar
  fills along the bottom); it closes and the desktop shows.
- **Keyboard:** Alt+F4.

To bring the board back, open **Raspberry menu → Accessories → BMO**, or
restart the Pi.

**Changing Wi-Fi without a keyboard:** put the card in your Mac, copy
`pi/wpa_supplicant.conf` to it (next to `cmdline.txt`), fill in the new
network name and password (keep the quotes), and put it back in the Pi. On
boot the Pi moves it into place; it replaces the saved networks.

If something's off, put the card back in the Mac and read
`bootfs/transit-display/status.txt` and `firstrun-log.txt`.
