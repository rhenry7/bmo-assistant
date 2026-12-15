# Current work: context and status

Last updated: 2026-12-07.

## What this repo is
BMO Assistant is a copy of `transit-display`, the Raspberry Pi LED dot-matrix departure board. It adds BMO's blinking face as the default first page.

- **Hardware:**
  - Raspberry Pi 4 (4 GB).
  - Waveshare 10.1" 1024×600 touchscreen.
  - The card runs **64-bit Raspberry Pi OS Bookworm** (2026-12-05 image, flashed 2026-12-08; boot partition `/boot/firmware`, linked as `/boot/transit-display` by firstrun; mounts on the Mac as `/Volumes/bootfs`). Before that it was 32-bit Bullseye (2023-05-03); its BMO files are backed up in `backups/card-bullseye-2026-12-08/`.
  - First boot: `firstrun.sh` on the card sets the user, Wi-Fi (NetworkManager), keymap and time zone, then runs `pi/firstrun.sh --chained` (added by `install-to-card.sh`), which switches the desktop to X11 and turns off screen blanking.
- **Pages:**
  - 0 BMO face (blinking).
  - 1 transit.
  - 2 sports.
  - 3 today.
- **Navigation:**
  - Swipe or tap to change pages.
  - 5 minutes after the last touch, the board goes back to the face (`homeAfterSeconds`, default 300; was 10 s, too short to read the weather or scores; `autoAdvance` defaults to false).

## Decisions
- **Voice assistant removed for now, with a new plan to bring it back.** The "Hey BMO" mic, whisper.cpp, Piper TTS, Ollama/Gemma, Wikipedia lookup, sounds and the L2-ARCTIC training kit were all removed because Gemma 3 1B's answers weren't accurate enough. They're still in git history at commit `6182eef`. The plan to rebuild it is in **Voice plan (v2)** below.
- **Faces:**
  - `web/faces/face.png` and `face-blink.png` are 800×480 on background `#bdffcb`.
  - They come from be-more-agent's `faces/listening/` (MIT; credit in `web/faces/README.md`).
  - BMO blinks for 160 ms every 4 s (`web/app.js`).
- **Leaving the full-screen browser (kiosk):**
  - Press and hold anywhere on the board for 5 s; a green bar shows after 1 s. This calls `POST /api/exit-kiosk` (localhost only), which does `pkill -f '^[^ ]*chromium[^ ]* .*--kiosk'`.
  - Back to the board: Raspberry menu → Accessories → BMO, or restart the Pi.
  - Wi-Fi without a keyboard: put `pi/wpa_supplicant.conf` on the boot partition.

## Voice plan (v2), decided 2026-12-03, steps 1–5 built 2026-12-07

### Why v1 failed
- **"Weather tomorrow" and "what day is tomorrow" were bugs in the rules, not the model.**
  - The weather request asks for `forecast_days: 1`, so the board only has today.
  - `answers.py` sent every "weather" question to today's weather, and "what day…" to today's date.
- **Scores and history facts:** a 1B model has no live data and makes up facts. No small model fixes that.
- **The 32-bit OS** made any local LLM slow. Ollama doesn't officially support 32-bit ARM.

### Core decisions
1. **The model never supplies facts.** Facts come from the board's own data (Open-Meteo, MTA, Bus Time, ESPN) or from a lookup. The model at most decides *which* answer to give.
2. **Intent matrix first.** `data/intents.json` lists 43 intents with example phrasings, slots, needed data and spoken answer templates. Answers are filled-in templates, not model output.
3. **Matching, cheapest first:**
   - keyword rules;
   - embedding nearest-example (all-MiniLM);
   - optional small LLM that may only output `{intent, slots}` JSON (Qwen3 0.6B or 1.7B, thinking off; it beats Gemma 3 1B at tool calling);
   - fallback lookup.
4. **Fallback for questions outside the matrix:**
   - Wikipedia's first sentence (free, no key);
   - optional cloud AI: Claude Haiku 5.5 with web search. That's about 1–1.5¢ per question ($0.10/$0.50 per million tokens, plus $10 per 1,000 searches). Set a monthly spending limit (~$5).
   - Don't use the Mac (it isn't always on) or a hidden Chrome searching Google (heavy, gets blocked).
5. **Dates and times are resolved in code**, never by a model.
6. **Reflash the Pi to 64-bit Raspberry Pi OS**: about 1.5–2× faster local models and official Ollama/llama.cpp builds. It makes things faster, not smarter. Boot the current card once first to confirm the face and board work.

### What was built (2026-12-07)
- **Steps 1–5 are done**, tested on the Mac with live data, and copied to the SD card. Step 6: the 64-bit reflash was done on 2026-12-08 (not yet booted); the local model comparison was not started.
- **Data feeds** (`display_server.py`):
  - 7-day forecast plus yesterday, sunrise/sunset, wind and "feels like"; the rain-hour scan is limited to today.
  - ESPN standings for both teams (`fetch_standings`, every 30 min).
  - Next 3 and last 5 games, opponent names, TV channel, venue city.
  - Planned MTA work in the next 3 days (`plannedAlerts`), and `fetchedAt` timestamps.
- **`server/brain.py`:**
  - Matching: phrase rules, keyword domain scores plus slots, sub-intent rules, then word-overlap nearest example, then lookup.
  - Follow-ups last 60 s and only apply to slot-only questions ("what about tomorrow", "and Arsenal").
  - Two-part questions are split.
  - Answers come from the `intents.json` templates plus code.
  - Lookup: Claude with web search first when `brain.cloud.apiKey` is set (raw HTTPS, since there's no SDK on Python 3.9/armv7), otherwise Wikipedia.
- **Endpoints:** `/api/ask?q=` (typed questions; `&quiet=1` doesn't show or speak), `/api/voice`. The face shows the question and answer in a band along the bottom.
- **Voice** restored from `6182eef` and wired to the brain. `setup-voice.sh` now downloads the Piper build for the Pi's CPU; v1 always fetched aarch64, which can't run on this 32-bit OS.
- **Tests:** `tests/test_brain.py` (made-up snapshot, no internet) covers all 326 example phrasings, the held-out tests, follow-ups and two-part questions. Run with `/usr/bin/python3 -m unittest discover -s tests`.
- **Differences from the plan:**
  - No embedding model (all-MiniLM needs onnxruntime/torch, which isn't practical on 32-bit Pi OS). Word-overlap matching on the examples does that job; rules already cover all the tests.
  - The intent matrix was corrected: rain, snow and clothing questions take a day slot, so "will it rain tomorrow" is `weather.rain`, not `weather.tomorrow`.

### Implementation order (original plan)
1. **Data feeds** (`server/display_server.py`, `config.json`). This also improves the board pages. Details are in the gaps table in `docs/brain.md`.
   - Open-Meteo: `forecast_days: 7`; daily `weather_code`, `precipitation_probability_max`, `sunrise`, `sunset`; current `wind_speed_10m`, `apparent_temperature`; `past_days: 1`. Limit the rain-hour scan to the day asked about.
   - ESPN team endpoint `/{sport}/{league}/teams/{id}` for `record.items[0].summary` and `standingSummary` (checked working 2026-12-03). Arsenal needs `eng.1`, not `soccer/all`. Confirm the soccer record order (W-D-L?).
   - Keep the next 3 and last 5 games, and `broadcasts`.
   - `walkMin` (+ optional `bufferMin`) per station/stop, and optional `aliases`, in `config.json` (and `config.example.json`).
   - Keep MTA planned-work alerts for the next 3 days.
   - Store a fetch timestamp per feed (for stale-data handling).
2. **Matcher plus test script.** Load `intents.json`, expand the `{team}`/`{route}` tokens from config, score against `held_out_tests`, `followup_examples` and `multi_intent_examples`. Start with rules alone, then add embeddings. Run on the Mac with `/usr/bin/python3`.
3. **Answer layer.** Slot defaults, follow-up memory (60 s), splitting two-part questions, spoken-form rules, data-age checks (all in `docs/brain.md`).
4. **Bring back the voice** from `6182eef` (`voice.py`, `speak.py`, `setup-voice.sh`, sounds), wired to the new matcher.
5. **Fallback:** Wikipedia first, then an optional cloud call.
   - The Python on Bullseye is 3.9. The Anthropic SDK 1.x needs ≥3.10, so pin an older SDK or call the API with `requests`.
   - Check whether Haiku 5.5 supports the web search tool (the newest `web_search_20260209` version is listed for Sonnet/Opus).
   - The API key goes in `config.json` (gitignored).
6. **Optional:** 64-bit reflash, then compare Qwen3 0.6B, Qwen3 1.7B and Gemma 3 1B on the same test set.

### Open questions
- Cloud AI or Wikipedia-only for unknown questions (privacy vs. answer quality)?
- Is a local LLM needed at all, if rules plus embeddings score well enough on the tests?

## Key files
- `server/brain.py`: BMO's answers (matching, slots, follow-ups, answers, Wikipedia/Claude lookup); `python3 server/brain.py "question"` asks against live data.
- `server/voice.py`, `server/speak.py`, `sounds/`, `pi/setup-voice.sh`, `pi/bmo-voice-setup.service`: "Hey BMO" (whisper.cpp) and BMO's voice (Piper).
- `data/intents.json`: the voice intent matrix (intents, phrasings, slots, answer templates, test sets).
- `docs/brain.md`: how a question becomes an answer (pipeline, matching thresholds, follow-ups, defaults, data checks, data gaps).
- `web/app.js`: face page, blink, swipe/tap, hold-to-exit (`HOLD_TO_EXIT_MS`, `drawHold`).
- `server/display_server.py`: MTA, Bus Time, Open-Meteo and ESPN data, `/api/state` and `/api/exit-kiosk`.
- `pi/firstrun.sh`: installs the services, autostart and the menu entry (`/usr/share/applications`).
- `scripts/install-to-card.sh`: copies the app to the card.
  - **Any argument other than `--update` runs a FULL install**, so there is no dry-run flag.
  - It refuses to run on a card that still has Raspberry Pi Imager's first-boot setup (`firstrun.sh`).
  - It removes the leftover `sounds/` folder.
- `config.json` and `vendor/` are gitignored; they were copied from `~/Coding/Projects/transit-display`.

## Status
- **2026-12-08 (evening): timings measured.**
  - The NEON build was installed, Piper speaks (pinned voice), and the speaker-to-mic check reads 63 dB. BMO answered "what's the weather" correctly in both one-shot and two-step use.
  - **Whisper is the bottleneck:** 16 s for 3 s of silence, at the full 1500 context. Every clip took about 12–16 s.
    - It also transcribed TV and background talk all the time, delaying wake words.
    - The two-step question was ignored twice: the 8 s ask timeout ran out while the question was still being captured.
  - Fixes:
    - `-ac` auto.
    - Download `ggml-tiny.en-q8_0` and have setup time f16 and q8 at `-ac 512`; the faster one goes in `/opt/bmo-voice/whisper-model`, which voice.py reads.
    - Ask timeout of 10 s, never while in speech.
    - While not asking, only the first 6 s of a burst are transcribed.
    - Marker `.done-v6`. Full install done (firstrun re-armed: sudoers shut-down rule, new faces, settings page).
  - If it's still slow: reflash with 64-bit Pi OS (likely 2–3× for whisper), or a dedicated wake-word step.
- **2026-12-08: no words on the face** (the user doesn't want text on screen). The caption is removed.
  - The face shows the state: listening is the smile (`face.png` = be-more-agent `listen 01`), thinking is `think-1…4`, speaking is `speak-1…3`. Optional `"restFace": "sleepy"` uses idle 01.
  - "Speaking" is now set only when the first sound plays (`Speaker(on_start=…)`), not while Piper is generating.
  - **Latency** (the user reported about 20 s for "Hey BMO, what's the weather"):
    - Added `-ac` (audio_ctx: `max(512, 50·s+128)`, `voice.audioCtx`, 0 = off). It wasn't tested on a Pi: there's no local whisper build, and the Mac piper test was blocked (quarantine).
    - Added timing logs: "N s of speech understood in X s", "first sentence made in X s", "speaking X s after the question".
    - Next: read them and consider keeping Piper running (`--json-input`, untested).
- **2026-12-08 (eighth boot): voice works end to end, but slowly.** The user heard the boot beep (so the speaker and pin 40 are fine) and "Hey BMO" answered with lag.
  - Timings not read yet. Suspects: whisper's 30 s encoder window (`-ac`), and Piper reloading its model for every sentence.
  - **Added a settings page** (`PAGES[4]`, `drawSettings`/`tapSettings` in `web/app.js`):
    - volume −/+ via `POST /api/volume`, the `Volume` class in `display_server.py`. Percent maps to the WM8960 speaker and headphone level: `67 + 0.6·p`, 0 = mute.
    - two-tap shut-down via `POST /api/shutdown`, `shutdown_pi()`. It's refused off a Pi (`/etc/rpi-issue`) and uses `sudo -n /sbin/shutdown`, allowed by firstrun's `/etc/sudoers.d/bmo-shutdown` (checked with visudo).
    - Taps are mapped to LED dots with the flip undone (`toDots`). Tested in headless Chrome through CDP.
- **2026-12-08 (seventh boot):**
  - **The NEON build compiled,** but `cp` over the running `whisper-cli` failed ("Text file busy"). `set -e` then aborted the script, which looped every minute. The fix copies to `$CLI.new` and renames it into place.
  - **Speaker silent to the user** even though aplay succeeded. Mic sharing pins 12 and 35 means only pin 40 or the speaker plug can be at fault, or the level:
    - DAC 230 (−12.5 dB) and SPK 110 (−11 dB) were too quiet. Now 255 (0 dB) and 121 (0 dB).
    - Added `pi/speaker-check.py`: it plays a 1 kHz tone while recording and runs a Goertzel check. ≥30 dB means it works; room noise alone reaches about 18 dB.
  - aplay failures are now logged (they were silent), and the greeting is logged too.
  - Copied with `--update`: no firstrun, since `.done-v5` isn't reached yet.
- **2026-12-08 (sixth boot): the mic works after re-wiring pin 38.** Background is 200–500, speech peaks about 11k.
  - **whisper-cli timed out (>60 s) on every clip.** whisper.cpp v1.8.6 never adds `-mfpu=neon` for 32-bit ARM, and Raspbian's gcc defaults to VFP only, so it ran without NEON.
    - `setup-voice.sh` now builds `build-neon` (`GGML_NATIVE=OFF`, `-mcpu=native -mfpu=neon-fp-armv8 -mfloat-abi=hard`) and copies it over `$CLI` if it works, else keeps the slow one (`.whisper-neon-tried`). It also logs "whisper speed" on 3 s of silence.
  - **The voice stayed on espeak:** "Already installed" accepted it. Now done needs Piper (or `.piper-failed-v5`). The marker is now `.done-v5`.
- **2026-12-08 (fifth boot): diagnosis.**
  - **Mic:** exactly 0 in every test (raw hw, maximum gain, all inputs, while playing). The beep played without error.
  - **The HAT is wired with jumper leads, not stacked** (photos). Most likely Pi pin 38 (GPIO 20, I2S data in) isn't wired to the HAT's pin 38.
    - The pins it needs: 5V, 3V3, GND, 3 (SDA), 5 (SCL), 12 (BCLK), 35 (LRCLK), 38 (ADC→Pi), 40 (Pi→DAC).
  - **Piper:** both builds failed because the `en_GB-semaine-medium` voice on Hugging Face was retrained on 2026-12-05 for Piper 1.5 (multi-codepoint phonemes).
    - `setup-voice.sh` pins `VOICE_REV=0e65c26a78…` and re-downloads a newer-format model. The marker is now `.done-v4`.
  - **`bmo-log.txt` got corrupted on the FAT partition** (power pulled mid-write). Repaired with `diskutil repairVolume`. `pi/bmo-logs.sh` now writes a temp file and renames it, only when changed, every 2 min.
- **2026-12-08 (fourth boot): BMO listens, but the mic records pure silence (loudest 0).**
  - The right 32-bit Piper crashed (`"aɪ" is not a single codepoint`). The "Already installed" check only ran `--help`, so it marked the install done anyway.
  - Fixes:
    - BMO speaks through `/opt/bmo-voice/bmo-tts`. That's the first of Piper 2023.11, Piper 1.2.0 or espeak-ng that passes a real synthesis test.
    - The install marker is now `.done-v3`.
    - `audio-hat.sh` runs a sweep when the mic is silent: raw hw, maximum gain, all inputs, and recording while playing. It also plays a beep and dumps every mixer value.
    - `bmo-logs.timer` (root) copies the journal's voice lines to `bmo-log.txt` every minute, because the desktop user can't write to `/boot`.
  - Next: read the sweep in `audio-log.txt` to find where the mic signal stops.
- **2026-12-08 (third boot): whisper built; Piper didn't run.**
  - `setup-voice.sh` picked Piper's build from `uname -m`. The Pi 4 runs a 64-bit kernel under 32-bit Pi OS, so it downloaded the aarch64 Piper, which can't run ("No such file"). It also marked the install done anyway.
  - Fix: pick the build from `dpkg --print-architecture`, remove a Piper that can't run, only mark it done (`.done-v2`) when both checks pass, and otherwise retry.
  - New logs on the card: `bmo-log.txt` (what BMO heard, mic level every 5 min) and a 3-second mic test in `audio-log.txt`.
  - Firstrun was re-armed so the Pi copies in the new service file.
- **2026-12-08 (later): the WM8960 HAT works.** The driver loads as card `wm8960soundcard`, and every mixer setting in `audio-hat.sh` applied ("ok").
  - The voice setup failed because whisper.cpp wouldn't link on 32-bit ARM (`undefined reference to __atomic_load_8`). The installer also deleted the build and started over every minute, ~20 minutes per build.
  - Fix in `setup-voice.sh`: link with `-latomic` (`CMAKE_{C,CXX}_STANDARD_LIBRARIES`), keep the existing clone and build, and only rebuild from scratch if the build fails. Copied to the card with `--update`.
- **2026-12-08: status after the first v2 boot.**
  - Wi-Fi works, the live data is OK, and `/api/ask` answers.
  - The voice setup failed twice: apt was locked by packagekitd, then "Release file not valid yet" because the clock wasn't synced at boot. `setup-voice.sh` now waits for NTP and retries apt, and the service restarts on failure.
  - **Audio is a Waveshare WM8960 HAT** (`"audioHat": "wm8960"`).
    - The install script adds `dtparam=i2c_arm=on`, `dtparam=i2s=on` and `dtoverlay=wm8960-soundcard` to the card's `config.txt` (the original is kept as `config.txt.before-audio-hat`).
    - `pi/audio-hat.sh` (`bmo-audio.service`) turns on the mic and speaker mixer paths on every boot and logs to `audio-log.txt`. The mixer control names are from the wm8960 driver but haven't been checked on this HAT; the log lists any that FAIL and all real control names.
  - `"flip": true` turns the board 180°.
  - A full install was written with firstrun re-armed. Next boot: firstrun, one restart, then the voice setup runs (10–20 min).
- **2026-12-07: a full install with the v2 brain and voice was written to the SD card.**
  - Firstrun runs on the next boot and enables `bmo-voice-setup.service`. That service needs internet, takes 10–20 minutes, and builds whisper.cpp on 32-bit ARM, which hasn't been tried on this Pi.
  - **The card's last status report (2026-11-25) showed Wi-Fi NOT connected** (`wpa_state=SCANNING`). Fix Wi-Fi first: nothing live works without it.
  - `lsusb` showed **no USB mic or speaker**. Typed questions (`/api/ask`) work without them; "Hey BMO" needs a USB mic.
  - **`walkMin` isn't set** in `config.json` yet. Until it is, "when should I leave" asks for it.
- Earlier: a full install was written on 2026-11-30 but never confirmed on the Pi.
  - If something's wrong, read `bootfs/transit-display/status.txt` and `firstrun-log.txt` from the card.
- **2026-12-09: faster answers (not yet tried on the Pi).** The data was already cached: background fetches every 30 s to 30 min, and answers never wait on the network. The slow part was Piper making the sound (0.9–3.2 s).
  - **Answers ready ahead** (`voice.Prepare`, every 15 s):
    - `brain.preview()` works out the answers to `prepare_questions(config)`: weather, next train, each subway route, bus and team (or `voice.prepare` as a list). It uses only weather, transit and sports data, never a lookup, and doesn't touch the follow-up context, `last_answer` or the log.
    - `Speaker.prepare()` makes only the sentences that changed and keeps them in `Speaker.ready`. It steps aside while someone is talking to BMO.
  - **Stable wording:** `Brain.say` keeps one wording per intent/case for 10 min (`WORDING_S`, a seeded random), so the prepared text matches word for word.
  - **Acknowledgment:** `chirp_wav()`, a soft two-note sound, plays while an answer's first sentence is being made, never when it's ready. Off with `voice.ack: false`; the prepare loop is off with `voice.prepare: false`.
  - 73 tests pass. On live data, the 6 questions gave 5 different answers (the next train and next G train are the same).
  - **Pieces (later on 2026-12-09, simulated, not yet heard on the Pi):** `speak.pieces()` also cuts sentences after `: ` and `; ` (not a lead of one or two words), so "At Classon Avenue:" is its own, never-changing piece. It's always made ahead, so BMO starts at once while the changed minutes are made.
    - Simulated hour (fake Piper timed from the Pi log, trains changing every minute): first-sound ready 72% → 95% (quiet room) and 58% → 89% (TV room); mean wait for the first sound 0.85 → 0.12 s and 1.26 → 0.27 s; Piper busy 27% → 23% of the time.
    - The cost: in about 1 answer in 5, a ~0.15 s longer pause at a colon or semicolon. Listen for it on the Pi.
    - Also fixed: `make()` could raise a KeyError (and say nothing) if `prepare()` swapped `ready` between its two reads. A cut-short round now drops pieces no answer says any more.
    - Lookups (Claude, then Wikipedia) share one 30 s budget (`LOOKUP_S`, `brain.lookupS`). Before, they could take up to 3 × 25 + 2 × 10 s.
- **2026-12-09 (evening): optimization pass with simulations (nothing tried on the Pi yet).** Three agents worked in parallel (listening, answers, system), each critiqued by another; fixes from the critiques and an end-to-end simulation were merged. 94 tests pass. Simulation scripts: the session scratchpad (`listen/`, `answer/`, `system/`, `final/`), not kept in the repo.
  - **Listening (`voice.py`):**
    - A burst also ends after `END_SOFT_MS` (900 ms) under `END_RATIO` (a quarter) of the talker's own recent loud level, so a TV well under the talker no longer holds it open. Simulated, TV 15 dB under: the end is heard after 0.86 s instead of 3.4 s (median). No gain when the TV is within about 10 dB of the talker.
    - A 10 s slice whose question looks unfinished (`cut_short`: "what's the–") is held (`Voice.carry`) and joined with the next slice: once at most, capped at `CARRY_MAX_S`. The slice after a cut keeps the speech it carries over, so it's never dropped as too short. A held question gets a fresh `ASK_TIMEOUT_S` wait, and speech still waiting to be understood counts as talking in `tick()` (it used to be dropped).
    - Weak greetings added: high, i, im, k, say, so. A one-letter greeting needs a space or comma before the name, so "IBM, oh well" doesn't wake. `kbmo` is a name.
    - Whisper logs its load/encode/decode split on runs 2 and 200: "whisper run took …". Use it to decide on a resident whisper-server.
    - Rejected, with numbers: a shorter end wait (splits questions at 0.55 s pauses), a full audio context (2.75× slower on the Pi), dropping the name prompt (wakes 134 → 88), 2 threads (slower).
  - **Answers (`speak.py`, `voice.Prepare`):**
    - With a TV on, the mic hears speech 96–99 % of the time, so Prepare never ran. `Prepare.busy()` now waits only while someone is talking to BMO (waiting for a question, a held question, or not idle), and Piper runs at `PIPER_NICE` (10) so it doesn't slow whisper (simulated: 1.7× slower without it, 1.02× with it). Answers aren't slowed, because whisper never runs while BMO answers.
    - Prepare checks every 3 s (`PREPARE_EVERY_S`) and only runs when an answer's text changed. Each piece is usable as soon as it's made.
    - Simulated "stop talking → first word" (p50/p90): quiet room 1.79/2.07 s (unchanged). TV 15 dB under: 3.29/3.70 → 2.26/2.91 s. TV as loud as the talker: 5.76/9.51 → 4.92/8.44 s. A whole train answer is ready 77–89 % of the time. Piper is busy about 32–39 % of the time, at low priority.
    - Pieces already made play as one sound (`join_wavs`, quiet trimmed to `SENTENCE_GAP_MS` = 150 ms), so there's no extra gap from starting `aplay` again. `pieces()` never leaves a piece of one or two words on either side of a cut.
    - Lookups keep `WIKI_SPARE_S` (6 s) of the 30 s budget for Wikipedia.
  - **System:**
    - The face page sleeps between picture changes and only after a paint. Headless Chrome on the Mac: page CPU down about 85 % while resting.
    - `user.slice` `CPUWeight=50` (from firstrun) and Chromium `nice 10`, so whisper and Piper win.
    - `transit-display.service` no longer waits for network-online. Feeds retry after 5, 10, 20 s, then every 30 s.
    - `deploy.sh`: fixed a `pkill` that killed its own remote shell (the screen would stay closed after every deploy). Also checks the board folder, uses ssh keep-alive, and waits for Chromium to exit.
    - `install-to-card.sh` keeps file times, so it doesn't rewrite unchanged files on the FAT card.
    - The unit and slice changes reach an already-set-up Pi only with `./scripts/deploy.sh --setup` (or a card reinstall).
  - **Check on the Pi:**
    - The pause at colons in train answers.
    - "first sentence made in 0.0 s" with the TV on.
    - "whisper run took …".
    - `systemctl show user.slice -p CPUWeight` shows 50.
    - The first deploy reopens the board.
    - Booting without Wi-Fi still shows the face.
  - **Range ("I have to be close"), round 1: measure first.**
    - Every "heard" line now gives the burst's level and voice-band level (`speech_level`, `voice_band_rms`: −3 dB at ~150 Hz, cuts hum and TV bass) next to the background and what speech needs. Said from 1, 2 and 4 m, this shows whether far "Hey BMO" is missed by not being noticed (no line at all, or a level under "needs") or by being misheard (garbled text).
    - `audio-hat.sh` also records each mic on its own (ch1/ch2 average), in `audio-log.txt`. BMO averages the two, so a blocked one costs 6 dB.
    - Next, depending on the numbers: base detection on the voice band, a lower `NOISE_RATIO`, wake spellings for far-off mishearings, or hardware (open the shell over the mics, or a USB conference mic with `"mic": "auto"`). Mic gain isn't the limit: the log shows peaks of 16–29k.
  - **Not done (a privacy/log decision for the user):** log only what comes after "Hey BMO". With a TV, the "heard" lines are 500–1300 an hour, the card log holds only a few hours, and it keeps TV transcripts. Those lines are also what built the wake-word map.
- **2026-12-09: "Hey BMO" was often missed.** The log showed "background 0, speech needs 250" all day: the room (TV, a meeting) never dropped below `MIN_RMS`, and the detector only learned the background while it was quiet, so it never learned it.
  - So no pause was ever found, and all sound became back-to-back 10 s slices. Only the first 6 s of each was understood (`WAKE_LISTEN_S`), and "Hey," could land in one slice and the rest in the next. Whisper also wrote "Hey, PMO".
  - Fixes in `voice.py`:
    - The background is now the quietest 5 % of the last 10 s (`NOISE_WINDOW_FRAMES`, `NOISE_PERCENTILE`), learned all the time.
    - A burst cut at `MAX_BURST_MS` starts the next one 2 s back (`CUT_OVERLAP_FRAMES`).
    - `WAKE_LISTEN_S` is 10, so whole slices are heard.
    - `WAKE` also accepts p/v·m·o and "bee mo".
  - **Wake words are now a map you can edit:** `data/wake-words.json`.
    - `greetings` (hey, hi, ok, yo…): with any spelling, even mid-sentence.
    - `weakGreetings` (a, eh, he): with `names` only, at the start of a sentence.
    - `names` (bmo, bemo, beamo…): also wake with no greeting, at the start.
    - `soundalikes` (pmo, vmo, demo, emo…): only after a real greeting.
    - Each spelling also matches with letters stretched, spaced or dotted, joined to the greeting, and with a trailing h/e/w (`build_wake`).
    - `examples.wake` and `examples.notWake` are checked by `test_wake_words_file_examples`.
    - Replayed on the 230 heard lines from 12-09: it woke on all 7 real questions (including "Hey, PMO") and on none of the room talk.
  - Tests: 60 pass, with a `talk()` helper (syllables with dips), because a steady tone now becomes background after about 10 s. Not yet tried on the Pi; check "mic level … background" in `bmo-log.txt`.
- **2026-12-09 (later): the voice works on 64-bit.** `setup-voice.sh` finished at 10:04 with Piper and `ggml-tiny.en-q8_0` (1.07 s for 3 s of audio).
  - Spoken answers start 1.8–5.1 s after the user stops talking (it was about 20 s on 32-bit). 6 s of speech is understood in about 1.2 s.
  - It still transcribes all room talk: 230 "heard" lines in the log.
  - A full install was then written (firstrun re-armed) with the pointer fix (`?kiosk`), SSH on and the deploy key (`~/.ssh/bmo_pi`). After that boot, `./scripts/deploy.sh` should work with no card swaps (not yet tried).
- **2026-12-09: the card lost the whole `transit-display` folder** (no autostart, no beep).
  - The first 64-bit boots worked: firstrun, the HAT (beep, mic), Wi-Fi. The voice build (whisper) restarted after a broken clone, then the power was cut at about 37 %.
  - On the next boot, the Pi's `fsck.repair` found the folder's entry broken and turned its files into 130 `FSCK*.REC` fragments in the card's top folder. Those and the broken folder were deleted, and a full install was written again (firstrun re-armed).
  - Cause: `bmo-voice-setup.service` appended its log straight to the FAT partition, with thousands of writes over a 30-minute build, while the power gets pulled. It now logs to `/var/log/bmo-voice-setup.log`, and `bmo-logs.sh` copies it to the card as `voice-setup-log.txt` every 2 min (temp file, then rename). `install-to-card.sh` also puts `.metadata_never_index` on the card so Spotlight stays off it.
  - The voice build in `/opt/bmo-voice` (ext4) should resume. Don't pull the power while it builds; shut down from the settings page.
  - **Mouse pointer still showed:** the page hid it only at exactly 1024×600 (other sizes count as a laptop preview), and `unclutter` only arrives with the voice install, after the kiosk has started. Now `kiosk.sh` opens `/?kiosk`, which sets `body.kiosk` (`cursor: none !important`) at any size. On the card since the later 12-09 install.
- **2026-12-08 latency work (not yet verified on the Pi):** whisper now runs greedy with no fallback (`-bs 1 -bo 1 -nf`; whisper-cli's default is a 5-way beam search plus retries). Piper now stays running (`speak.LivePiper`, `--output_dir` mode, one line in and a WAV path out), is warmed up at start, and keeps the last 40 phrases. If the live mode fails, it falls back to one Piper run per sentence and logs "keeping Piper running didn't work". Check `bmo-log.txt` for "Piper is ready", "understood in" and "speaking X s after".
  - Also on 2026-12-08: the mic is now read in real time (`Voice.run_live`) while another thread runs whisper. Bursts that pile up meanwhile (the room has a TV; on 12-08 whisper was busy on TV talk all the time) are understood together (`merge_bursts`, newest 10 s; `find_wake` finds "Hey BMO" after other talk).
  - Fixed a lost-question bug: after "Hey BMO", a pause, then the question, BMO used to beep and drop the question it had already recorded. Now it skips the beep when more speech is waiting.
  - `END_SILENCE_MS` is now 600 (was 800).
  - The board repaints only when the picture changes (it used to repaint at 30 fps), which frees CPU for whisper.
  - Logs now include "speaking X s after you stopped talking" and "catching up on N bursts".
- **2026-12-15: kitchen timers** ("Hey BMO, set a timer for 10 minutes"):
  - A new timer is held at its full length until BMO has finished saying "...starting now" (`Timers.set(hold=True)`, released by `Voice.said`; on its own after `HOLD_MAX_S`). Before, a 10 second timer showed 6 by the time the board slid to it.
  - `server/timers.py`: `Timers` (up to 5, at most 12 h each), and `parse_duration` for what whisper writes ("ten minutes", "10-minute", "a minute and a half", "half an hour", "1:30", "10m").
  - Brain: `timer.set`, `timer.left` and `timer.cancel` (`timer_intent`, checked before everything else). Mishearings like "said a timer", "set a time for", "tymer" and "count down" are handled. "Set a timer" with no length gets "For how long?", and the voice then listens for the answer without "Hey BMO" (`Brain.expecting`, `Voice.expects_reply`).
  - A done timer: "Time's up!", then three-beep alarms (`voice.alarm_wav`) for up to 60 s. "Hey BMO" silences it at once, and so does a touch on the screen (`POST /api/timer/stop`) or "Hey BMO, stop". `Voice.talk` keeps one sound at a time, so an answer and the alarm don't fight over the speaker.
  - Board: page 1 is the timer, in the board's 5×7 LED font on the same dot grid, but in BMO's colours: dark dots (`TIMER_INK`) on the face's mint (`FACE_BG`), flashing while it rings. Swipes skip it when no timer is going. The board slides to it once BMO has said "Timer set", stays on it while a timer runs (no 5-minute return home), comes back to it after a question, shows it when a timer rings, and goes home 2 s after the last timer ends. `/api/voice` carries `timers`. Preview: `?demo&timer=600` (`timer=0`: ringing).
- **Open offers to the user:**
  - Uninstall Homebrew cmake/sox/ollama.
  - Restore the deleted `gemma:latest` Ollama model with `ollama pull gemma`.

## Deploying over the network (no SD card)
`./scripts/deploy.sh` sends the changes over Wi-Fi: it rsyncs the same files as `install-to-card.sh` to `/boot/transit-display` on the Pi, then restarts `transit-display.service` and reopens the kiosk.
- `--setup` also re-runs `pi/firstrun.sh --chained` (service files, autostart).
- `--reboot` restarts the whole Pi afterwards.
- `--logs` shows BMO's logs.
- The host is `PI=user@host` (default `$USER@raspberrypi.local`).
- `config.txt` changes (the audio HAT lines) still go through the card.

One-time setup (2026-12-09), with nothing typed on the Pi:
- `install-to-card.sh` makes a BMO-only key on the Mac (`~/.ssh/bmo_pi`, no passphrase) and copies its public half to the card (`transit-display/authorized_keys`).
- A full install re-arms firstrun, which turns SSH on (`raspi-config nonint do_ssh 0`) and adds the key to the Pi user's `~/.ssh/authorized_keys`.
- An `--update` copy puts the key on the card but doesn't install it: firstrun has to run once.
- `deploy.sh` needs password-free sudo and rsync on the Pi (both normal on Pi OS); it says so if either is missing.
- After a reflash the Pi's host key changes: `ssh-keygen -R raspberrypi.local`.

## Gotchas
- On the Mac, use `/usr/bin/python3` (3.9). Homebrew's python3 is 3.15.
- Run scripts from the repo root (`cd ~/Coding/Projects/bmo-assistant`).
- If the Mac's built-in SD reader shows nothing after an eject, take the card out and put it back in.
