# BMO: a kitchen transit board that answers when you talk to it

**Raspberry Pi · Python · on-device speech** · Nov 11 – Dec 9, 2026

A Raspberry Pi 4 with a 10-inch touchscreen, styled as an old LED departure sign and dressed as BMO. It shows live NYC subway and bus arrivals, the weather and sports scores. Say "Hey BMO, when's the next train?" and it answers out loud in about two seconds. Speech recognition and the voice both run on the Pi, and an AI model never supplies a fact.

## At a glance

| | |
|---|---|
| **~20 s → 1.8 s** | Time from when you stop talking to the first spoken word, measured on the Pi (range 1.8–5.1 s) |
| **43 intents** | 326 example phrasings, matched by rules first; facts come only from live data |
| **7 of 7** | Real "Hey BMO" questions that woke it, with 0 false wakes, across 230 lines of overheard room talk |
| **96 tests** | Covering speech detection, wake words, answers and the speaking pipeline, all passing |

## What it is

A board you can read at a glance first, and an assistant second. It started as a departure board and grew a voice.

- The board has pages you swipe between: BMO's face (home), transit, sports, today and settings. Ten seconds after the last touch it slides back to the face.
- BMO's face shows what it's doing with expressions only (listening, thinking, speaking). It never shows captions.
- Spoken questions are answered from the same live data the board shows. Questions outside its world go to Wikipedia, or to a cloud model with web search if a key is set, within a strict time budget.

### Design rules

- **The model never supplies facts.** Answers are templates filled in from live feeds, and dates and times are worked out in code.
- **Speech runs on the device.** Recognition (whisper.cpp) and the voice (Piper) don't need the internet. Only open-ended lookups do.
- **No keyboard, ever.** Setup runs by itself on first boot, and updates arrive over Wi-Fi.
- **It survives having its power pulled.** Nothing important is written to the fragile boot partition while it runs.

## How it works

One small Python server feeds the board and runs the voice loop.

```
Listening:  Mic (WM8960 audio board) → speech detector (learns the room's noise)
            → whisper.cpp tiny.en (~1 s per 3 s of audio) → wake-word map ("Hey BMO" in two dozen spellings)

Answering:  Intent matcher (rules, then nearest example) → answer templates filled from live data
            → Piper voice, kept loaded, with common answers made ahead → speaker

Board:      MTA subway, alerts and Bus Time (every 30 s), Open-Meteo (every 10 min), ESPN (every 60 s)
            → Python server /api/state → Chromium kiosk drawing LEDs on a canvas
```

## Timeline

The voice was rebuilt twice, and each time because of a failure that was measured, not guessed.

| Date | Milestone |
|---|---|
| Nov 11 | LED departure board: live subway, bus, weather and sports pages on a Pi kiosk |
| Nov 24 | BMO's face, and a first voice assistant using a small on-device language model (Gemma 3 1B) |
| Dec 3 | Voice taken out because the 1B model got facts wrong. New rule: the model never supplies facts |
| Dec 7 | Intent matrix and answer engine: 43 intents, follow-ups, two-part questions, Wikipedia/cloud fallback |
| Dec 8 | Reflashed to 64-bit and reworked speech recognition, which at first took 12–16 s per clip |
| Dec 9 | Voice live on 64-bit with answers in 1.8–5.1 s. Wake-word map, answers made ahead, deploys over the network, and an optimization pass led by simulations |

## Problems solved

The Pi writes its logs to the SD card's boot partition so they can be read on a Mac. Every fix below started from those logs.

### 1. A small AI model made up facts (accuracy)
**Problem:** Gemma 3 1B got weather and sports answers wrong. Some of what looked like model errors were really bugs in the rules (the forecast only covered today).
**Fix:** The assistant was rebuilt around an intent matrix. The model may pick which intent was meant, but every fact comes from a live feed or from code.

### 2. Answers took about 20 seconds (speed)
**Problem:** On 32-bit Raspberry Pi OS, speech recognition alone took 12–16 s per clip.
**Fix:** These changes together brought the first spoken word down to 1.8–5.1 s:
- reflashing to 64-bit;
- greedy decoding and a short listening window;
- keeping the Piper process loaded;
- splitting answers into pieces so speaking starts before the whole answer is ready;
- preparing common answers ahead of time.

### 3. The SD card lost the app's whole folder (reliability)
**Problem:** The voice installer logged straight to the FAT boot partition during a 30-minute build. The power was pulled, and the Pi's boot-time repair broke the folder into fragments.
**Fix:** Logs moved to the ext4 partition. A safe copy is made to the boot partition every 2 minutes, by writing a temp file and then renaming it.

### 4. "Hey BMO" was often missed with a TV on (listening)
**Problem:** The speech detector only learned the room's noise level during silence, which never came with a TV on. All sound turned into back-to-back 10 s slices.
**Fix:**
- The detector now learns the background continuously.
- The slices overlap, and a question cut off at a slice boundary is held back and joined to the next slice.
- It decides you've stopped talking by comparing against your own voice instead of a fixed level.

Noticing that you've stopped talking went from 3.4 s to 0.9 s with a TV 15 dB quieter than you (simulated).

### 5. Whisper wrote "Hey, PMO" (wake words)
**Problem:** Speech recognition spells "BMO" many different ways.
**Fix:** An editable map of greetings, names and sound-alikes that the code turns into one forgiving pattern. Replayed against 230 real overheard lines, it woke on all 7 real questions and nothing else. A review caught "IBM, oh well" as a false wake before it shipped.

### 6. Every change meant moving the SD card (deploys)
**Problem:** Updating the Pi meant taking out the card, writing to it from a Mac and putting it back.
**Fix:** First boot now turns on SSH and installs a deploy key from the card. One script then syncs the code, restarts the service and reopens the screen over Wi-Fi, with nothing typed on the Pi. A review caught that the restart step would have killed its own SSH connection.

### 7. The board competed with the voice for CPU (performance)
**Problem:** On a Pi 4, Chromium drawing the face, Piper making speech and whisper listening all compete for four cores.
**Fix:**
- The face page only redraws when something changes, cutting its own CPU use by about 85%.
- Chromium and Piper run at lower priority, and a cgroup CPU weight keeps the desktop session from crowding out speech recognition.
- Ready pieces of an answer are joined into one audio file, so there's no gap of about 0.4 s while the player restarts between them.

## Results

Time from when you stop talking to BMO's first word. Where two numbers are shown, they're the median and the slow case (90th percentile).

| Situation | Before | After | Source |
|---|---|---|---|
| 32-bit OS, first voice build | ~20 s | — | measured |
| 64-bit, first day of real use | — | 1.8–5.1 s | measured |
| Quiet room, common question | 1.8 / 2.1 s | 1.8 / 2.1 s | simulated |
| TV 15 dB quieter than you | 3.3 / 3.7 s | 2.3 / 2.9 s | simulated |
| TV as loud as you | 5.8 / 9.5 s | 4.9 / 8.4 s | simulated |
| Noticing you stopped talking (TV 15 dB quieter) | 3.4 s | 0.9 s | simulated |
| Face page's own CPU use while resting | — | ~85% lower | measured* |

"Simulated" rows come from a model of the full pipeline that uses timings measured on the Pi. They haven't been confirmed on the device yet.
\*The face-page CPU figure was measured in headless Chrome on a laptop, not on the Pi.

## How the work was done

- **Logs first:** every fix started from what the Pi logged, not from guesses.
- **Simulation before hardware:** a model of the listening pipeline, using the Pi's measured timings, was used to compare changes before they were deployed.
- **Parallel work with cross-review:** the optimization pass was split across parallel AI agents (Claude Code). Each agent critiqued another's work, and the results were merged and reviewed again. That review caught real bugs before they shipped, including:
  - a question that could be lost in a timeout;
  - a false wake word ("IBM, oh well");
  - a lookup time budget that left nothing for Wikipedia;
  - a deploy step that would have cut its own connection.

## Next steps

- **Range:** BMO sometimes needs you to be close before it hears you. Each line it logs of what it heard now records how loud the speech was compared with what it needs. A test at 1, 2 and 4 metres will show whether far-off speech goes unnoticed or gets misheard. That decides the fix:
  - listening to voice frequencies only;
  - a lower bar for what counts as speech;
  - more misheard spellings in the wake-word map;
  - a USB conference mic.
- **Privacy:** decide whether to log only what follows "Hey BMO", weighed against losing the room talk that built the wake-word map.
- **Speech recognition server:** decide whether to keep whisper loaded between questions, using the timing breakdown BMO now logs.
- **Confirm on the device:** replace the simulated results with numbers measured on the Pi.

## Built with

- Raspberry Pi 4 (64-bit Raspberry Pi OS), WM8960 audio board, 10.1" 1024×600 touchscreen
- Python 3 (standard-library server), unittest (96 tests)
- whisper.cpp (speech recognition), Piper (text-to-speech)
- JavaScript canvas LED renderer, Chromium kiosk
- systemd, cgroup CPU weights, rsync over SSH
- MTA GTFS-realtime and Bus Time, Open-Meteo, ESPN, Wikipedia, Claude API (fallback)
- Claude Code (AI-assisted development and multi-agent review)

BMO's face artwork comes from the MIT-licensed [be-more-agent](https://github.com/brenpoly/be-more-agent) project.
