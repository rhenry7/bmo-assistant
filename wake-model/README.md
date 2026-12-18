# "Hey BMO" wake-word model

A small openWakeWord model that hears "Hey BMO" from the sound itself, so
whisper only runs on the question. Today whisper transcribes every burst of
talk and a regex looks for "Hey BMO" in the text (`data/wake-words.json`).

## Why (from BMO's logs, Dec 8 and Dec 15)

`python3 scripts/wake-corpus.py` sorts every line BMO heard:

| | lines |
|---|---|
| distinct lines heard | 237 |
| "Hey BMO" that woke BMO | 19 |
| "Hey BMO" that didn't wake it then, does with today's spellings | 4 |
| "Hey BMO" that still doesn't wake it ("Hey B intro", "Hey B-M-", "Hey, Bsop", "Hey, Be Mal") | 4 |
| everything else overheard (TV, talk) | 208 |

So 8 of 27 real "Hey BMO"s (30%) were missed when they were said, and every
fix so far has been one more spelling. Each overheard line also ran whisper
(about a second of CPU each), which is when real "Hey BMO"s wait in line.

The logs keep text only (each clip is deleted after it's transcribed), so they
can't be training audio. They give the evaluation numbers above and the
pronunciation and near-miss words in `hey_bmo.yml`. The corpus files are in
`wake-model/corpus/`, git-ignored: they're people's conversations.

## 1. Train in Colab (about 45 min, free T4 GPU)

openWakeWord's `automatic_model_training.ipynb` no longer runs as-is on Colab
(Dec 2026): Colab's Python 3.13 can't install its pinned packages, AudioSet
moved to parquet files, piper-sample-generator's layout changed, and the
DeepPhonemizer model it downloads is gone. `colab.sh` works around all four
and runs the notebook's own `train.py` in a Python 3.11 environment.

1. Open the notebook in Colab (github.com/dscripka/openWakeWord →
   notebooks/automatic_model_training.ipynb → Open in Colab),
   Runtime → Change runtime type → **T4 GPU**. Don't run its cells.
2. Add a cell with `%%writefile /content/colab.sh` and the contents of
   `colab.sh`, run it, then in the terminal (or one cell per line):
   `bash colab.sh setup`, `data`, `config`, `clips`, `augment`, `train`.
3. Download `/content/my_custom_model/hey_bmo.onnx` into this folder.

(`hey_bmo.yml`, `colab-config-cell.py` and `colab-listen-cell.py` are the
same settings in the notebook's own format.)

### First model: `hey_bmo.onnx` (2026-12-17)

5,000 synthetic "hey beemo" clips, 20,000 steps.

- train.py's own test: accuracy 0.68, recall 0.37, 0.88 false
  activations per hour, on its noisy synthetic test set at threshold 0.5.
  These are below its targets (0.7 / 0.5 / 0.2).
- On voices it never trained on, 18 macOS `say` voices (scratch test):
  - "Hey Beemo" phrasings: median score 0.73–0.89.
  - "Hey BMO" as text: median 0.24, because `say` spells it out as letters.
  - Ordinary sentences: 0.00.
  - Near-misses: "Hey Nemo" (median 0.44) and "Hey memo" (max 0.86) are
    its weak spots.
- Next: a bigger run (20k clips, 50k steps), then real recordings (step 2).

## 2. Add real voices (makes it work for *your* voice, at a distance)

The synthetic voices get it most of the way. Real ones, on BMO's own mic:

1. `./scripts/record-wake.sh me` — BMO stops listening and beeps once: say
   "Hey BMO" (only that) every couple of seconds for 2.5 min, near and far,
   loud and quiet. Two beeps: talk normally for 2.5 min, with near-misses
   ("hey Nemo", "be more careful"). Three beeps: done, BMO restarts. Run it
   again with another name for other people. WAVs: `corpus/recordings/`.
2. `/usr/bin/python3 scripts/cut-clips.py wake-model/corpus/recordings/*.wav`
   → `corpus/clips/positive/` (one "Hey BMO" each), `negative/` (2 s of talk),
   `check/` (odd lengths: listen, move real ones into positive/).
3. `wake-model/.venv/bin/python scripts/wake-score.py --misses` — how the
   live model does on them (the baseline to beat).
4. `./scripts/pack-clips.sh` → `corpus/real.zip`. In Colab: setup, data,
   config, clips, then upload real.zip to /content and `colab.sh real`
   (copies each training clip 10×; a fifth is kept for testing), augment, train.
5. Score the new model against the old:
   `scripts/wake-score.py --model ~/Downloads/hey_bmo.onnx --model data/wake/hey_bmo.onnx`.
   Better on both counts → copy it to `data/wake/hey_bmo.onnx` and deploy.

Recordings and clips stay in `corpus/` (not in git); they only leave the Mac
as real.zip in your own Colab session.

## 3. On BMO

`server/wakeword.py` runs the model on every 80 ms of mic audio (numpy and
onnxruntime only; `pi/setup-voice.sh` installs them into
`/opt/bmo-voice/wake-py`). `voice.py`:
- the face turns to listening the moment the model scores ≥ 0.5;
- "Hey BMO, what's the weather?": whisper only hears what came after it;
- a bare "Hey BMO": the beep, with no whisper at all.

Config `voice.wake`: `"both"` (default: the model, or "Hey BMO" in whisper's
text as before), `"model"` (whisper hears nothing until the model fires),
`"text"` (model off). `voice.wakeThreshold`: 0.5. Every burst's best score
is in the log ("heard '…' (…; wake model 0.12)", "woke (wake model 0.91)"),
so misses and near-wakes show up there.
