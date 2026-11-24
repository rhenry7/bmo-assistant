# Notes: brenpoly/be-more-agent

What [be-more-agent](https://github.com/brenpoly/be-more-agent) does, how it
compares with BMO Assistant, and what's worth reusing. Read Nov 24, 2026
(`agent.py` at `main`, ~1,100 lines). Code is MIT; the 3D enclosure files
are CC BY-NC-SA 4.0 (personal use, no selling).

## What it is

A single Python script (`agent.py`) that turns a Pi into a talking robot
with a Tkinter full-screen face:

```
openWakeWord ("wakeword.onnx") or push-to-talk (Enter)
  → record until 1.5 s of silence (sounddevice)
  → whisper.cpp base.en (subprocess)
  → Ollama: gemma3:1b, streamed; replies are text, or a JSON "action"
      get_time · search_web (DuckDuckGo) · capture_image (Pi camera → moondream)
  → Piper, one sentence at a time, played while the model keeps writing
  → face PNG sequences per state, plus short "okay" / "let me think" sounds
```

States: warmup, idle, listening, thinking, speaking, capturing, error.
Hardware: Pi 5 recommended, Pi 4 4 GB "minimum", USB mic + speaker, small
800×480 LCD, Pi camera.

## Side by side

| | be-more-agent | BMO Assistant (this repo) |
|---|---|---|
| Wake word | openWakeWord model (`wakeword.onnx`, ~200 KB, custom; Hey Jarvis if missing) | whisper on each burst of speech, "Hey BMO" text match |
| Fallback trigger | Enter key / stdin (push-to-talk) | none yet |
| Speech to text | whisper.cpp **base.en** | whisper.cpp **tiny.en**, primed with config names |
| Brain | Ollama gemma3:1b for everything, few-shot JSON tools | deterministic answers (weather, trains, scores, time) first; LLM not added yet |
| Live data | time, one DuckDuckGo result | MTA, Bus Time, Open-Meteo, ESPN (already fetched for the board) |
| Voice | Piper (`en_GB-semaine-medium`, or their `bmo.onnx`) streamed to sounddevice | Piper per sentence, pitched up, optional console effect, aplay |
| Face | Tkinter + PNG frames; random frame while speaking | canvas face in the board page, states from `/api/voice` |
| Memory | last 10 turns in `memory.json`, "forget everything" wipes | none |
| Interrupt | Space bar stops speech | none |
| Sounds | greeting / ack / thinking WAVs, random pick | one beep |
| Vision | rpicam-still → moondream | none |
| Setup | `setup.sh` (apt, venv, Piper, Ollama pulls) | first boot runs `setup-voice.sh` offline-safe, logs to the card |
| Tests | none | 36 unit tests |

## Worth leveraging (in priority order)

1. **Stream the LLM into speech by sentence.** They feed Ollama's stream into
   a TTS queue at each `.!?` so BMO starts talking after the first sentence,
   not the whole answer. We already speak per sentence (`speak.Speaker`), but
   only after the whole answer exists; for Gemma, wire the stream straight in.
   Biggest felt-speed win on a Pi 4.
2. **Ollama with `keep_alive: -1` and a warm-up call at boot** (`ollama.generate(model, prompt="")`)
   so the model is already in memory for the first question. Also confirms
   `gemma3:1b` is their pick for a Pi 4/5, the same as our plan.
3. **Few-shot "tool" prompt.** The system prompt shows the model examples of
   replying with `{"action": ...}` JSON vs plain chat. For us: keep our
   deterministic router first (faster, never wrong about the weather), and
   give Gemma only tools it needs (`search_web`, maybe `get_time`).
4. **Push-to-talk.** On our touchscreen: tap BMO's face to start listening.
   Useful when it's noisy, and as a fallback if the wake word misses.
5. **Interrupt.** Tap the face while BMO talks to stop it (they kill the Piper
   process and clear the queue). Long train answers make this worth having.
6. **Short-term memory.** Last ~10 turns as chat history so follow-ups work
   ("and tomorrow?"), plus a spoken "forget everything". Save after each turn,
   not only on exit as they do.
7. **Little sounds per state.** Short "okay!" when it heard you, a soft hum or
   "let me think" while Gemma works (they loop one every 5 s), a greeting at
   boot. **Done:** their clips (a stock Piper voice) are in `sounds/` with
   credit; greeting at startup and "let me think" on slow answers are wired
   in, ack clips wait for the Gemma hand-off.
8. **A trained openWakeWord model** instead of whisper-as-wake-word. Their
   `wakeword.onnx` is a custom ~200 KB "Hey BMO" model (stock Hey Jarvis is
   1.27 MB; confirmed by their issues, see below). Try theirs first; if it's
   unreliable, train our own with openWakeWord's notebook (synthetic voices,
   ~1 hour). Either way it uses far less CPU than running whisper on every
   burst of speech, and should mean fewer false wakes from the TV.
9. **Web search for general questions** (DuckDuckGo, one result, then "summarize
   in one sentence"). Good backstop for things Gemma 1B gets wrong. The package
   has since been renamed (`duckduckgo-search` → `ddgs`); pin a version. Needs
   internet, so keep offline answers working without it.
10. **Warm-up and error faces.** A "waking up" face while models load at boot,
    and an error face ("Brain freeze!") when something fails, rather than
    silence.

## Worth replicating, but better

- **Mouth moving with the audio.** They measure the loudness of each audio
  chunk (`current_volume`) but never use it; the face just flips random
  frames. We can send the answer's loudness over time with the `speaking`
  state so the mouth opens on loud syllables: real lip-sync for free.
- **Whisper output parsing.** They take the last line of whisper's output and
  split on `]`, which drops all but the last sentence of longer questions.
  Ours (`-nt`, whole output, cleaned) is fine; keep it.
- **Audio input.** Their sounddevice stream hit overflows on the Pi (there's a
  comment about `!!!!!!!` and a fallback "safe mode" retry), and they reopen
  the mic for each recording. Our `arecord` + reader thread avoids both.
- **Action detection.** They switch to "tool mode" as soon as a streamed chunk
  contains `{"`, which can misfire on normal text. Ask Gemma for tools in a
  more explicit way (or use Ollama's tool-calling API) and validate the JSON.

## From the issues and pull requests

Read Nov 24, 2026: 1,156 stars, 228 forks, last commit Apr 11, 2026; recent
issues have no reply from the owner, so treat it as a reference to copy from,
not something to depend on.

- **`wakeword.onnx` is a trained "Hey BMO" model**, not Hey Jarvis (issues
  #5, #25, #26: the README is wrong; users trigger it with "Hey BMO" /
  "Hey Beemo"). It's MIT and only *detects* the phrase (no one's voice is
  reproduced), so we can try it directly instead of training our own. Needs
  `openwakeword` + `onnxruntime` on the Pi. Keep whisper for the question.
- **It can be unreliable** (#15: triggers "once in a while", or on any sound at
  threshold 0). The owner's fix: turn the USB mic's input level down; cheap
  mics clip and the model stops recognizing the phrase. For us: set the mic
  capture level (`amixer`) from config, and log the peak level in the status
  report so clipping is visible.
- **The most common failures are setup, not code**: whisper.cpp never built
  (#11, #25: `whisper-cli` missing) and Piper silent (#12, #23; one log shows
  PortAudio "sample format not supported": the USB speaker rejects 22,050 Hz).
  We build whisper.cpp in `setup-voice.sh` with a check at the end, and play
  through ALSA `plughw`, which converts the rate, so both are covered; keep the
  status report showing whether each piece is installed.
- **Separate USB mic and speaker** are common (#15's log: a "USB PnP Sound
  Device" for input and "UACDemoV1.0" for output). Our `auto` already picks
  the capture card from `arecord -l` and the playback card from `aplay -l`
  separately.
- **Thin client** (PRs #17-19, closed unmerged): run the language model on
  another computer and let the Pi only listen and talk. Worth copying as an
  option: `"llmHost": "http://<mac>:11434"` to use a bigger model on the Mac
  over Wi-Fi when it's on, falling back to Gemma 1B on the Pi.
- **Screensaver mode** (#4): a "not listening" mode that just shows faces. For
  us, a "sleep" toggle (tap-and-hold the face, or a schedule like `nightDim`)
  that turns the mic off, e.g. overnight or during calls.
- **Screen mounted upside down** (#9): rotate in the display settings; worth a
  `rotate` option in `kiosk.sh` if the case ends up inverted.

## Hardware ideas

- **The enclosure** (release `v1.0-enclosure`): STL/OBJ for a printed BMO
  body, a button-faceplate PCB (Gerbers) and an Adafruit Feather sketch for the
  buttons. Personal use is allowed (CC BY-NC-SA). It's sized for their small
  800×480 LCD, so it likely won't fit our 10.1" 1024×600 panel; check
  dimensions before printing. The button PCB idea (D-pad and buttons as
  inputs) could map to swiping pages and push-to-talk.
- **Camera + moondream** ("what do you see?"). Fun, but moondream is ~1.7 GB:
  too much next to Gemma and Chromium on a 4 GB Pi 4. Revisit on a Pi 5 8 GB.

## Not using

- **`bmo.onnx`, their "custom BMO voice"**: fine-tuned so it "sounds authentic"
  as the show's character, i.e. trained to imitate the voice actor. We use
  our own voice instead: Piper's `en_GB-semaine-medium`, speaker "Poppy".
- **Their face PNGs**: not needed, since our face is drawn in code (animates,
  fills 1024×600). Their expression ideas (thinking, error) could be redrawn.
- **Tkinter GUI**: our board is a web page in Chromium kiosk mode, which already
  carries the transit, sports and weather pages.

## Suggested order for us

1. Gemma 1B via Ollama: warm-up at boot, `keep_alive -1`, streamed into Piper
   by sentence; our answers first, Gemma for the rest. Short prompt with BMO's
   personality ("short, cheerful sentences").
2. Tap-to-talk and tap-to-stop on the face.
3. State sounds in BMO's voice; warm-up and error faces.
4. Short-term memory with "forget everything".
5. Lip-sync from the audio loudness.
6. "Hey BMO" with their openWakeWord model (whisper stays for the question),
   plus a mic-level setting.
7. Optional web search for questions Gemma can't answer, and an optional
   bigger model on the Mac (`llmHost`).
8. A sleep mode that turns the mic off (overnight, or on demand).
